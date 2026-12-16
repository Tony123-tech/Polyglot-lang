"""A conservative auto-fix bot for this repository.

The bot reads a strict pylint JSON report, classifies every finding by risk,
and applies only safe, AST-checked edits. It never rewrites algorithms, type
checking, lowering or the language standard library. A candidate batch is
kept only when the gate passes; otherwise every edited file is restored from
the bytes read before the run.

Usage:
    python tools/bugfix_bot.py lint-audit
    python tools/bugfix_bot.py lint-audit --paths api tools --limit 40
    python tools/bugfix_bot.py fix --report build/bugfix/pylint.json
    python tools/bugfix_bot.py fix --dry-run
    python tools/bugfix_bot.py fix --auto-approve-safe --gate fast
"""

from __future__ import annotations

import argparse
import ast
import difflib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import IntEnum
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build" / "bugfix"
DEFAULT_REPORT = BUILD_DIR / "pylint.json"
LAST_REPORT = BUILD_DIR / "last_report.json"

DEFAULT_PATHS = (
    "api",
    "backends",
    "bootstrap",
    "compiler",
    "debug",
    "diagnostics",
    "distributed",
    "framework_functions",
    "regression",
    "runtime",
    "security",
    "swarm",
    "tools",
    "zig",
)

DENY_PARTS = {"tests", "docs", "stdlib", "gui_platform", "build", "dist", ".venv"}
DENY_FILES = {"tools/bugfix_bot.py", "conftest.py"}

# Only imports from known side-effect-free standard-library roots are removed
# automatically. A local import can re-export or register something, so it is
# reported and left alone.
SAFE_IMPORT_ROOTS = {
    "abc",
    "argparse",
    "ast",
    "asyncio",
    "base64",
    "bisect",
    "collections",
    "concurrent",
    "contextlib",
    "copy",
    "csv",
    "dataclasses",
    "datetime",
    "decimal",
    "enum",
    "functools",
    "hashlib",
    "heapq",
    "html",
    "http",
    "importlib",
    "inspect",
    "io",
    "itertools",
    "json",
    "logging",
    "math",
    "mimetypes",
    "operator",
    "os",
    "pathlib",
    "pickle",
    "platform",
    "pprint",
    "queue",
    "random",
    "re",
    "shutil",
    "signal",
    "socket",
    "sqlite3",
    "statistics",
    "string",
    "struct",
    "subprocess",
    "sys",
    "tempfile",
    "textwrap",
    "threading",
    "time",
    "tokenize",
    "traceback",
    "types",
    "typing",
    "unicodedata",
    "unittest",
    "urllib",
    "uuid",
    "warnings",
    "weakref",
    "xml",
    "zipfile",
}


class Risk(IntEnum):
    LOW = 0
    SAFE = 1
    MEDIUM = 2
    HIGH = 3

    @property
    def label(self) -> str:
        return self.name.lower()


SAFE_SYMBOLS = {
    "unused-import",
    "unused-variable",
    "unnecessary-pass",
    "unreachable",
    "pointless-statement",
}
MEDIUM_SYMBOLS = {
    "used-before-assignment",
    "undefined-loop-variable",
    "unbalanced-tuple-unpacking",
    "bare-except",
    "broad-except",
    "unused-argument",
    "redefined-outer-name",
    "consider-using-with",
    "consider-using-enumerate",
}
HIGH_SYMBOLS = {
    "no-member",
    "undefined-variable",
    "not-callable",
    "too-many-function-args",
    "assignment-from-none",
    "invalid-unary-operand",
    "unsupported-operand-types",
}

FIXERS = {
    "unused-import": "remove unused import",
    "unused-variable": "rename an unused local to _",
    "unnecessary-pass": "remove a redundant pass",
    "unreachable": "remove statements after a terminator",
    "pointless-statement": "remove a pure expression statement",
}


@dataclass(frozen=True)
class Finding:
    message_id: str
    symbol: str
    message: str
    path: Path
    line: int
    column: int
    end_line: int
    end_column: int
    obj: str
    risk: Risk

    @classmethod
    def from_json(cls, item: dict[str, Any], root: Path) -> Finding:
        raw_path = Path(str(item.get("path", "")))
        path = raw_path if raw_path.is_absolute() else root / raw_path
        symbol = str(item.get("symbol", ""))
        message_id = str(item.get("message-id", ""))
        return cls(
            message_id=message_id,
            symbol=symbol,
            message=str(item.get("message", "")),
            path=path.resolve(),
            line=int(item.get("line", 0) or 0),
            column=int(item.get("column", 0) or 0),
            end_line=int(item.get("endLine", item.get("line", 0)) or 0),
            end_column=int(item.get("endColumn", item.get("column", 0)) or 0),
            obj=str(item.get("obj", "") or ""),
            risk=classify(symbol, message_id),
        )

    def key(self) -> tuple[str, int, str]:
        return (self.path.as_posix(), self.line, self.symbol)


@dataclass(frozen=True)
class Edit:
    start: int
    end: int
    replacement: str


@dataclass
class Applied:
    path: Path
    finding: Finding
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "line": self.finding.line,
            "symbol": self.finding.symbol,
            "message_id": self.finding.message_id,
            "message": self.finding.message,
            "reason": self.reason,
        }


@dataclass
class Skipped:
    path: Path
    finding: Finding | None
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "line": self.finding.line if self.finding else 0,
            "symbol": self.finding.symbol if self.finding else "",
            "risk": self.finding.risk.label if self.finding else "unknown",
            "reason": self.reason,
        }


@dataclass
class FixResult:
    changed: dict[Path, str] = field(default_factory=dict)
    applied: list[Applied] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)
    diffs: dict[Path, str] = field(default_factory=dict)


class Source:
    """Character offsets for AST nodes, which use UTF-8 byte columns."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.lines = text.splitlines(keepends=True)
        self.starts: list[int] = []
        offset = 0
        for line in self.lines:
            self.starts.append(offset)
            offset += len(line)

    def line_text(self, number: int) -> str:
        if 1 <= number <= len(self.lines):
            return self.lines[number - 1]
        return ""

    def _char_column(self, number: int, byte_column: int) -> int:
        line = self.line_text(number)
        if byte_column <= 0:
            return 0
        raw = line.encode("utf-8")[:byte_column]
        return len(raw.decode("utf-8", "ignore"))

    def offset(self, line: int, column: int) -> int:
        if line < 1:
            return 0
        index = min(line, len(self.starts)) - 1
        return self.starts[index] + self._char_column(line, column)

    def span(self, node: ast.AST) -> tuple[int, int]:
        return (
            self.offset(node.lineno, node.col_offset),
            self.offset(node.end_lineno or node.lineno, node.end_col_offset or 0),
        )

    def line_span(self, node: ast.AST) -> tuple[int, int]:
        start = self.starts[max(0, node.lineno - 1)]
        end_line = node.end_lineno or node.lineno
        if end_line < len(self.starts):
            end = self.starts[end_line]
        else:
            end = len(self.text)
        return start, end

    def delete_line_edit(self, node: ast.AST) -> Edit:
        start, end = self.line_span(node)
        if end < len(self.text) and self.text[end - 1] != "\n":
            end += 1
        return Edit(start, end, "")


def classify(symbol: str, message_id: str) -> Risk:
    if symbol in HIGH_SYMBOLS or message_id.startswith(("E", "F")):
        return Risk.HIGH
    if symbol in SAFE_SYMBOLS:
        return Risk.SAFE
    if symbol in MEDIUM_SYMBOLS or message_id.startswith("W"):
        return Risk.MEDIUM
    return Risk.LOW


def load_report(path: Path, root: Path = ROOT) -> list[Finding]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SystemExit(
            f"bugfix: cannot read pylint report {path}: {error}"
        ) from error
    if not isinstance(payload, list):
        raise SystemExit(f"bugfix: {path} is not a pylint JSON array")
    findings = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        finding = Finding.from_json(item, root)
        if finding.line < 1 or not finding.path.is_file():
            continue
        findings.append(finding)
    return findings


def _pylint_command() -> list[str] | None:
    explicit = os.environ.get("PYLINT")
    if explicit:
        return shlex.split(explicit)
    if shutil.which("pylint"):
        return ["pylint"]
    probe = subprocess.run(
        [sys.executable, "-m", "pylint", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode == 0:
        return [sys.executable, "-m", "pylint"]
    return None


def run_pylint(paths: Sequence[str], output: Path, root: Path = ROOT) -> int:
    output.parent.mkdir(parents=True, exist_ok=True)
    command = _pylint_command()
    if command is None:
        raise SystemExit("bugfix: pylint is not installed in this environment")
    targets = [
        str(root / path) if not Path(path).is_absolute() else path for path in paths
    ]
    command += [
        "--enable=all",
        "--output-format=json",
        "--reports=no",
        "--score=no",
        "--persistent=no",
        "--exit-zero",
        "--jobs=0",
        "--output",
        str(output),
        "--recursive=y",
        *targets,
    ]
    started = time.monotonic()
    completed = subprocess.run(
        command,
        cwd=root,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    elapsed = time.monotonic() - started
    if completed.returncode not in (0, 1, 2, 4, 8, 16, 32):
        detail = (completed.stderr or completed.stdout).strip()
        raise SystemExit(
            f"bugfix: pylint failed ({completed.returncode}): {detail[:400]}"
        )
    if not output.is_file():
        detail = (completed.stderr or completed.stdout).strip()
        raise SystemExit(f"bugfix: pylint wrote no report: {detail[:400]}")
    print(f"bugfix: pylint finished in {elapsed:.1f}s -> {output}")
    return len(load_report(output, root))


def default_paths(root: Path = ROOT) -> list[str]:
    paths = [name for name in DEFAULT_PATHS if (root / name).exists()]
    for name in ("main.py", "_compat.py", "_native_sources.py"):
        if (root / name).is_file():
            paths.append(name)
    return paths


def _is_allowed_path(path: Path, root: Path) -> tuple[bool, str]:
    try:
        relative = path.resolve().relative_to(root.resolve())
    except ValueError:
        return False, "outside the repository"
    text = relative.as_posix()
    if relative.suffix != ".py":
        return False, "not a Python file"
    if text in DENY_FILES:
        return False, "protected file"
    if any(part in DENY_PARTS for part in relative.parts):
        return False, "protected directory"
    return True, ""


def _parent_map(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def _body_lists(node: ast.AST) -> Iterable[list[ast.stmt]]:
    for field_name in ("body", "orelse", "finalbody"):
        value = getattr(node, field_name, None)
        if isinstance(value, list) and value and isinstance(value[0], ast.stmt):
            yield value
    handlers = getattr(node, "handlers", None)
    if handlers:
        for handler in handlers:
            if handler.body:
                yield handler.body


def _enclosing_body(
    node: ast.AST, parents: dict[ast.AST, ast.AST]
) -> tuple[ast.AST, list[ast.stmt], int] | None:
    parent = parents.get(node)
    if parent is None:
        return None
    for body in _body_lists(parent):
        for index, statement in enumerate(body):
            if statement is node:
                return parent, body, index
    return None


def _decorator_scope(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> ast.AST | None:
    current = node
    while current in parents:
        current = parents[current]
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return current
    return None


def _safe_import_node(
    node: ast.Import | ast.ImportFrom, parents: dict[ast.AST, ast.AST]
) -> tuple[bool, str]:
    parent = parents.get(node)
    if not isinstance(parent, ast.Module):
        return False, "not a module-level import"
    if isinstance(node, ast.ImportFrom):
        if node.level:
            return False, "relative import"
        if node.module == "__future__":
            return False, "__future__ import"
        root = (node.module or "").split(".")[0]
    else:
        roots = {alias.name.split(".")[0] for alias in node.names}
        if not roots:
            return False, "empty import"
        root = next(iter(roots))
    if root not in SAFE_IMPORT_ROOTS:
        return False, f"import root {root!r} is not on the safe list"
    return True, ""


def _all_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id == "__all__"
                    and isinstance(node.value, (ast.List, ast.Tuple))
                ):
                    for element in node.value.elts:
                        if isinstance(element, ast.Constant) and isinstance(
                            element.value, str
                        ):
                            names.add(element.value)
    return names


def _import_alias_name(alias: ast.alias) -> str:
    if alias.asname:
        return alias.asname
    parts = alias.name.split(".")
    return parts[0] if len(parts) > 1 else alias.name


def _alias_edit(source: Source, alias: ast.alias) -> Edit:
    start, end = source.span(alias)
    text = source.text
    while end < len(text) and text[end] in " \t":
        end += 1
    if end < len(text) and text[end] == ",":
        end += 1
        while end < len(text) and text[end] in " \t":
            end += 1
    else:
        while start > 0 and text[start - 1] in " \t":
            start -= 1
        if start > 0 and text[start - 1] == ",":
            start -= 1
    return Edit(start, end, "")


def fix_unused_import(
    finding: Finding,
    source: Source,
    tree: ast.AST,
    parents: dict[ast.AST, ast.AST],
    _root: Path,
) -> Edit | None:
    if finding.path.name == "__init__.py":
        return None
    declared = _all_names(tree)
    candidate = finding.obj.strip()
    if not candidate:
        match = re.search(r"Unused import (.+)$", finding.message)
        candidate = match.group(1).strip() if match else ""
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if not (node.lineno <= finding.line <= (node.end_lineno or node.lineno)):
            continue
        for alias in node.names:
            names = {
                _import_alias_name(alias),
                alias.name,
                alias.name.split(".")[-1],
                alias.asname or "",
            }
            if candidate not in names:
                continue
            if names & declared:
                return None
            allowed, _reason = _safe_import_node(node, parents)
            if not allowed:
                return None
            if len(node.names) == 1:
                return source.delete_line_edit(node)
            return _alias_edit(source, alias)
    return None


def _unused_variable_node(
    finding: Finding, tree: ast.AST, parents: dict[ast.AST, ast.AST]
) -> ast.Name | None:
    matches: list[ast.Name] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name):
            continue
        if not isinstance(node.ctx, ast.Store):
            continue
        if node.id != finding.obj:
            continue
        if (node.lineno or 0) != finding.line:
            continue
        matches.append(node)
    if len(matches) != 1:
        return None
    node = matches[0]
    scope = _decorator_scope(node, parents)
    if isinstance(scope, ast.ClassDef):
        return None
    return node


def _has_global_declaration(tree: ast.AST, name: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, (ast.Global, ast.Nonlocal)) and name in node.names:
            return True
    return False


def fix_unused_variable(
    finding: Finding,
    source: Source,
    tree: ast.AST,
    parents: dict[ast.AST, ast.AST],
    _root: Path,
) -> Edit | None:
    name = finding.obj or ""
    if not name or name == "_" or name.startswith("_"):
        return None
    if _has_global_declaration(tree, name):
        return None
    if re.search(r"\b(?:locals|globals|eval|exec)\s*\(", source.text):
        return None
    node = _unused_variable_node(finding, tree, parents)
    if node is None:
        return None
    start, end = source.span(node)
    return Edit(start, end, "_")


def fix_unnecessary_pass(
    finding: Finding,
    source: Source,
    tree: ast.AST,
    parents: dict[ast.AST, ast.AST],
    _root: Path,
) -> Edit | None:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Pass) or node.lineno != finding.line:
            continue
        line = source.line_text(node.lineno)
        if line.strip() != "pass":
            return None
        located = _enclosing_body(node, parents)
        if located is None:
            return None
        _parent, body, _index = located
        if len(body) <= 1:
            return None
        return source.delete_line_edit(node)
    return None


def _terminator(statement: ast.stmt) -> bool:
    return isinstance(statement, (ast.Return, ast.Raise, ast.Break, ast.Continue))


def fix_unreachable(
    finding: Finding,
    source: Source,
    tree: ast.AST,
    parents: dict[ast.AST, ast.AST],
    _root: Path,
) -> Edit | None:
    target: ast.stmt | None = None
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt) and node.lineno == finding.line:
            target = node
            break
    if target is None:
        return None
    located = _enclosing_body(target, parents)
    if located is None:
        return None
    _parent, body, index = located
    if index == 0 or not _terminator(body[index - 1]):
        return None
    first = body[index]
    last = body[-1]
    start = source.starts[max(0, first.lineno - 1)]
    end_line = last.end_lineno or last.lineno
    end = source.starts[end_line] if end_line < len(source.starts) else len(source.text)
    if end < len(source.text) and source.text[end - 1] != "\n":
        end += 1
    return Edit(start, end, "")


def fix_pointless_statement(
    finding: Finding,
    source: Source,
    tree: ast.AST,
    parents: dict[ast.AST, ast.AST],
    _root: Path,
) -> Edit | None:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Expr) or node.lineno != finding.line:
            continue
        if not isinstance(node.value, (ast.Name, ast.Constant)):
            return None
        line = source.line_text(node.lineno)
        if ";" in line:
            return None
        located = _enclosing_body(node, parents)
        if located is None:
            return None
        _parent, body, _index = located
        if len(body) <= 1:
            return None
        return source.delete_line_edit(node)
    return None


FIX_HANDLERS = {
    "unused-import": fix_unused_import,
    "unused-variable": fix_unused_variable,
    "unnecessary-pass": fix_unnecessary_pass,
    "unreachable": fix_unreachable,
    "pointless-statement": fix_pointless_statement,
}


def _non_overlapping(edits: list[Edit]) -> list[Edit]:
    ordered = sorted(edits, key=lambda edit: (edit.start, edit.end))
    kept: list[Edit] = []
    cursor = -1
    for edit in ordered:
        if edit.start < cursor:
            continue
        kept.append(edit)
        cursor = edit.end
    return kept


def _apply_edits(text: str, edits: Sequence[Edit]) -> str:
    result = text
    for edit in sorted(edits, key=lambda value: value.start, reverse=True):
        result = result[: edit.start] + edit.replacement + result[edit.end :]
    return result


def _unified_diff(path: Path, before: str, after: str, root: Path) -> str:
    try:
        name = path.relative_to(root).as_posix()
    except ValueError:
        name = str(path)
    return "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=name,
            tofile=name,
        )
    )


def fix_file(
    path: Path,
    findings: Sequence[Finding],
    root: Path,
) -> FixResult:
    result = FixResult()
    allowed, reason = _is_allowed_path(path, root)
    if not allowed:
        result.skipped.extend(Skipped(path, finding, reason) for finding in findings)
        return result
    try:
        before = path.read_text(encoding="utf-8")
        tree = ast.parse(before, filename=str(path))
    except (OSError, SyntaxError, UnicodeDecodeError) as error:
        result.skipped.extend(
            Skipped(path, finding, f"cannot parse file: {error}")
            for finding in findings
        )
        return result
    source = Source(before)
    parents = _parent_map(tree)
    candidates: list[tuple[Finding, Edit, str]] = []
    for finding in findings:
        handler = FIX_HANDLERS.get(finding.symbol)
        if handler is None:
            result.skipped.append(
                Skipped(path, finding, "no safe fixer for this symbol")
            )
            continue
        if finding.risk != Risk.SAFE:
            result.skipped.append(
                Skipped(path, finding, f"{finding.risk.label} risk, needs review")
            )
            continue
        try:
            edit = handler(finding, source, tree, parents, root)
        except (
            AttributeError,
            IndexError,
            KeyError,
            RecursionError,
            TypeError,
            ValueError,
        ) as error:
            result.skipped.append(Skipped(path, finding, f"fixer failed: {error}"))
            continue
        if edit is None:
            result.skipped.append(
                Skipped(path, finding, "fix not safe for this source shape")
            )
            continue
        candidates.append((finding, edit, FIXERS[finding.symbol]))
    if not candidates:
        return result
    edits = _non_overlapping([edit for _finding, edit, _reason in candidates])
    accepted_ids = {id(edit) for edit in edits}
    for finding, edit, reason in candidates:
        if id(edit) in accepted_ids:
            result.applied.append(Applied(path, finding, reason))
        else:
            result.skipped.append(
                Skipped(path, finding, "overlaps an earlier edit; rerun after that fix")
            )
    after = _apply_edits(before, edits)
    if after == before:
        return result
    try:
        ast.parse(after, filename=str(path))
    except SyntaxError as error:
        result.applied.clear()
        result.skipped.extend(
            Skipped(path, finding, f"edit would break syntax: {error}")
            for finding in findings
        )
        return result
    result.changed[path] = after
    result.diffs[path] = _unified_diff(path, before, after, root)
    return result


def propose(finding: Finding, root: Path = ROOT) -> FixResult:
    return fix_file(finding.path, [finding], root)


def apply_findings(findings: Sequence[Finding], root: Path = ROOT) -> FixResult:
    grouped: dict[Path, list[Finding]] = {}
    for finding in findings:
        grouped.setdefault(finding.path, []).append(finding)
    combined = FixResult()
    for path, items in grouped.items():
        partial = fix_file(path, items, root)
        combined.changed.update(partial.changed)
        combined.applied.extend(partial.applied)
        combined.skipped.extend(partial.skipped)
        combined.diffs.update(partial.diffs)
    return combined


def write_changes(result: FixResult) -> None:
    for path, text in result.changed.items():
        path.write_text(text, encoding="utf-8")


def restore_originals(originals: dict[Path, str]) -> None:
    for path, text in originals.items():
        path.write_text(text, encoding="utf-8")


def _compile_changed(paths: Sequence[Path]) -> tuple[bool, str]:
    for path in paths:
        completed = subprocess.run(
            [sys.executable, "-m", "py_compile", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            return False, (completed.stderr or completed.stdout).strip()
    return True, ""


def run_gate(kind: str, paths: Sequence[Path], root: Path) -> tuple[bool, str]:
    if kind == "none":
        return True, ""
    ok, detail = _compile_changed(paths)
    if not ok:
        return False, f"py_compile failed: {detail}"
    if kind == "syntax":
        return True, "py_compile passed"
    make = os.environ.get("MAKE", "make")
    completed = subprocess.run(
        [make, "check-fast"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    output = (completed.stdout + completed.stderr).strip()
    return completed.returncode == 0, output[-1200:]


def _git_run(args: Sequence[str], root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


def git_is_clean(root: Path) -> tuple[bool, str]:
    completed = _git_run(["status", "--porcelain", "--untracked-files=no"], root)
    if completed.returncode != 0:
        return False, "not a git work tree"
    if completed.stdout.strip():
        return False, "working tree is dirty; auto-commit is refused"
    return True, ""


def git_commit(paths: Sequence[Path], message: str, root: Path) -> str | None:
    relative = [str(path.relative_to(root)) for path in paths]
    added = _git_run(["add", "--", *relative], root)
    if added.returncode != 0:
        return None
    committed = _git_run(["commit", "-m", message], root)
    if committed.returncode != 0:
        return None
    head = _git_run(["rev-parse", "--short", "HEAD"], root)
    return head.stdout.strip() if head.returncode == 0 else ""


def filter_findings(
    findings: Sequence[Finding],
    root: Path,
    codes: Sequence[str] = (),
    limit: int | None = None,
) -> list[Finding]:
    selected = []
    for finding in findings:
        allowed, _reason = _is_allowed_path(finding.path, root)
        if not allowed:
            continue
        if codes and not any(
            finding.symbol == code or finding.message_id == code for code in codes
        ):
            continue
        selected.append(finding)
        if limit is not None and len(selected) >= limit:
            break
    return selected


def summarize(findings: Sequence[Finding]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding.risk.label] = counts.get(finding.risk.label, 0) + 1
    return counts


def print_audit(findings: Sequence[Finding], limit: int, output: Path) -> None:
    counts = summarize(findings)
    print(
        "bugfix: "
        + ", ".join(
            f"{key}={counts.get(key, 0)}" for key in ("high", "medium", "safe", "low")
        )
        + f" ({len(findings)} findings)"
    )
    print(f"bugfix: report {output}")
    for finding in sorted(
        findings, key=lambda item: (-int(item.risk), item.path.as_posix(), item.line)
    )[:limit]:
        try:
            path = finding.path.relative_to(ROOT).as_posix()
        except ValueError:
            path = str(finding.path)
        print(
            f"  {finding.risk.label:<6} {path}:{finding.line} "
            f"[{finding.message_id} {finding.symbol}] {finding.message}"
        )


def print_fix(result: FixResult, dry_run: bool) -> None:
    if dry_run:
        for diff in result.diffs.values():
            sys.stdout.write(diff)
    print(
        f"bugfix: {len(result.applied)} edit(s) applied, "
        f"{len(result.skipped)} finding(s) left for review"
    )


def _write_last_report(payload: dict[str, Any]) -> None:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    LAST_REPORT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def command_lint(args: argparse.Namespace) -> int:
    paths = args.paths or default_paths()
    output = Path(args.output)
    count = run_pylint(paths, output, ROOT)
    findings = load_report(output, ROOT)
    print_audit(findings, args.limit, output)
    if args.fail_on != "none":
        floor = Risk.HIGH if args.fail_on == "high" else Risk.MEDIUM
        if any(finding.risk >= floor for finding in findings):
            return 1
    return 0 if count >= 0 else 1


def command_fix(args: argparse.Namespace) -> int:
    if args.auto_approve_safe:
        clean, reason = git_is_clean(ROOT)
        if not clean:
            print(f"bugfix: {reason}", file=sys.stderr)
            return 2
    report = Path(args.report) if args.report else DEFAULT_REPORT
    if args.report:
        findings = load_report(report, ROOT)
    else:
        count = run_pylint(args.paths or default_paths(), report, ROOT)
        findings = load_report(report, ROOT)
        if count < 0:
            return 1
    selected = filter_findings(
        findings,
        ROOT,
        codes=args.code,
        limit=args.max_findings,
    )
    result = apply_findings(selected, ROOT)
    print_fix(result, args.dry_run)
    payload: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report": str(report),
        "applied": [item.as_dict() for item in result.applied],
        "skipped": [item.as_dict() for item in result.skipped],
        "gate": None,
        "commit": None,
    }
    if args.dry_run or not result.changed:
        _write_last_report(payload)
        return 0
    originals = {path: path.read_text(encoding="utf-8") for path in result.changed}
    write_changes(result)
    passed, detail = run_gate(args.gate, list(result.changed), ROOT)
    payload["gate"] = {
        "kind": args.gate,
        "passed": passed,
        "detail": detail,
    }
    if not passed:
        restore_originals(originals)
        _write_last_report(payload)
        print("bugfix: gate failed; all edits were rolled back", file=sys.stderr)
        if detail:
            print(detail, file=sys.stderr)
        return 1
    print(f"bugfix: gate {args.gate} passed")
    if args.auto_approve_safe:
        symbols = sorted({item.finding.symbol for item in result.applied})
        message = args.commit_message or f"autofix: {', '.join(symbols)}"
        commit = git_commit(list(result.changed), message, ROOT)
        if commit is None:
            print(
                "bugfix: git commit failed; edits are left in the tree", file=sys.stderr
            )
            _write_last_report(payload)
            return 1
        payload["commit"] = commit
        print(f"bugfix: committed {commit}")
    _write_last_report(payload)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audit pylint findings and apply only conservative, AST-checked fixes."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    audit = subparsers.add_parser("lint-audit", aliases=["scan"])
    audit.add_argument(
        "paths", nargs="*", help="Files or directories; defaults to the source tree."
    )
    audit.add_argument("--output", default=str(DEFAULT_REPORT))
    audit.add_argument("--limit", type=int, default=30)
    audit.add_argument("--fail-on", choices=["none", "medium", "high"], default="none")
    audit.set_defaults(func=command_lint)

    fix = subparsers.add_parser("fix")
    fix.add_argument(
        "--report",
        help="Read an existing pylint JSON report instead of running pylint.",
    )
    fix.add_argument(
        "--paths", nargs="*", help="Files or directories for a fresh pylint run."
    )
    fix.add_argument(
        "--code", action="append", default=[], help="Only these message ids or symbols."
    )
    fix.add_argument("--max-findings", type=int, default=None)
    fix.add_argument(
        "--dry-run", action="store_true", help="Print diffs without writing files."
    )
    fix.add_argument("--gate", choices=["fast", "syntax", "none"], default="fast")
    fix.add_argument("--auto-approve-safe", action="store_true")
    fix.add_argument("--commit-message", default=None)
    fix.set_defaults(func=command_fix)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
