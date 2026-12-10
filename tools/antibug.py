"""Mechanical half of the anti-bug rules in docs/antibug/rules.md.

The rules marked `auto` in that file are enforced here. The rest are marked
`review`, because no machine can decide them; pretending otherwise would make
the list longer and the gate weaker.

Every finding names the rule id, the file and the line, so a review comment can
cite the same id the rule sheet does.

Usage:
    python tools/antibug.py
    python tools/antibug.py --list      # print the rules this tool enforces
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES = ROOT / "docs" / "antibug" / "rules.md"
ALLOWLIST = Path(__file__).with_name("antibug-allow.json")
ERROR_CODES_DOC = ROOT / "docs" / "error-codes.md"
I18N = ROOT / "i18n"

RULE_LINE = re.compile(r"^- \*\*AB-(\d{3}) ", re.MULTILINE)
CODE_LITERAL = re.compile(r"^E0\d{2}$")
CODE_ROW = re.compile(r"^\| `(E0\d{2})`", re.MULTILINE)
COMMENT_MARKER = re.compile(r"\b(TODO|FIXME|XXX)\b")
ISSUE_REF = re.compile(r"#\d+|https?://")
LIBRARY_ROOTS = ("compiler", "backends")
ENTRY_FUNCTIONS = {"main", "_main", "__main__"}


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    line: int
    message: str

    def render(self) -> str:
        return f"{self.rule} {self.path}:{self.line}: {self.message}"


def _python_files(*roots: str) -> list[Path]:
    found: list[Path] = []
    for root in roots:
        found.extend(sorted((ROOT / root).rglob("*.py")))
    return [p for p in found if "__pycache__" not in p.parts]


def _relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


MARKER = re.compile(r"〔(auto|gate|review)(?::\s*([^〕]+))?〕")
RULE_BLOCK = re.compile(r"- \*\*(AB-\d{3})")


def check_rule_sheet() -> list[Finding]:
    """AB-100: exactly 100 rules, one marker each, and the markers tell the truth."""
    text = RULES.read_text(encoding="utf-8")
    ids = [int(match.group(1)) for match in RULE_LINE.finditer(text)]
    findings: list[Finding] = []
    if ids != list(range(1, 101)):
        findings.append(
            Finding(
                "AB-100",
                _relative(RULES),
                0,
                f"rule ids are not 1..100 in order (got {len(ids)} ids: {ids[:5]}...)",
            )
        )

    implemented = {rule for rule, _ in rules()}
    blocks = re.split(r"\n(?=- \*\*AB-)", text)
    cited: set[str] = set()
    auto_rules: set[str] = set()
    for block in blocks:
        head = RULE_BLOCK.match(block)
        if head is None:
            continue
        rule_id = head.group(1)
        markers = MARKER.findall(block)
        if len(markers) != 1:
            findings.append(
                Finding(
                    "AB-100",
                    _relative(RULES),
                    0,
                    f"{rule_id} has {len(markers)} markers",
                )
            )
            continue
        kind, target = markers[0]
        if kind != "auto":
            continue
        if kind != "auto":
            continue
        if target and target.strip() not in implemented:
            cited.add(target)
            findings.append(
                Finding(
                    "AB-100",
                    _relative(RULES),
                    0,
                    f"{rule_id} claims {target} enforces it, but no such check exists",
                )
            )
        elif not target:
            auto_rules.add(rule_id)

    missing = sorted(implemented - auto_rules)
    for rule_id in missing:
        findings.append(
            Finding(
                "AB-100",
                _relative(RULES),
                0,
                f"check {rule_id} is not cited by its rule",
            )
        )
    return findings


def _table_codes() -> list[str]:
    text = ERROR_CODES_DOC.read_text(encoding="utf-8")
    return [match.group(1) for match in CODE_ROW.finditer(text)]


def check_error_table() -> list[Finding]:
    """AB-067/AB-070: the table is contiguous from E001 and lists what code emits."""
    findings: list[Finding] = []
    codes = _table_codes()
    if not codes:
        return [Finding("AB-067", _relative(ERROR_CODES_DOC), 0, "no error rows found")]
    expected = [f"E{index:03d}" for index in range(1, len(codes) + 1)]
    if codes != expected:
        findings.append(
            Finding(
                "AB-067",
                _relative(ERROR_CODES_DOC),
                0,
                f"table is not contiguous from E001: {codes}",
            )
        )

    emitted: set[str] = set()
    for path in _python_files(*LIBRARY_ROOTS, "api"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and CODE_LITERAL.match(node.value)
            ):
                emitted.add(node.value)
    # E000 is the sentinel `api/why.py` uses when an exception carries no code,
    # so it is deliberately absent from the table.
    orphans = sorted((emitted - {"E000"}) - set(codes))
    for code in orphans:
        findings.append(
            Finding(
                "AB-070",
                _relative(ERROR_CODES_DOC),
                0,
                f"{code} is emitted but not documented",
            )
        )
    duplicates = sorted({c for c in codes if codes.count(c) > 1})
    for code in duplicates:
        findings.append(
            Finding("AB-070", _relative(ERROR_CODES_DOC), 0, f"{code} is listed twice")
        )
    return findings


def _catalogue_keys(path: Path) -> dict[str, int]:
    keys: dict[str, int] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        match = re.match(r'^  "([^"]+)":', line)
        if match:
            keys[match.group(1)] = number
    return keys


def check_catalogues() -> list[Finding]:
    """AB-069: every locale has the same key set."""
    findings: list[Finding] = []
    files = sorted(I18N.glob("*.yaml"))
    if len(files) != 8:
        findings.append(
            Finding("AB-069", "i18n", 0, f"expected 8 catalogues, found {len(files)}")
        )
        return findings
    base = _catalogue_keys(files[0])
    for path in files[1:]:
        keys = _catalogue_keys(path)
        missing = sorted(set(base) - set(keys))
        extra = sorted(set(keys) - set(base))
        if missing or extra:
            findings.append(
                Finding(
                    "AB-069",
                    _relative(path),
                    0,
                    f"key mismatch: missing {missing[:3]}, extra {extra[:3]}",
                )
            )
    return findings


def _enclosing_function(tree: ast.Module, node: ast.AST) -> str | None:
    for candidate in ast.walk(tree):
        if not isinstance(candidate, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if any(child is node for child in ast.walk(candidate)):
            return candidate.name
    return None


def check_no_print(allow: set[tuple[str, str]]) -> list[Finding]:
    """AB-051: a library module does not print; an entry point may."""
    findings: list[Finding] = []
    for path in _python_files(*LIBRARY_ROOTS):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        rel = _relative(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not (isinstance(node.func, ast.Name) and node.func.id == "print"):
                continue
            if (rel, "AB-051") in allow:
                continue
            if _enclosing_function(tree, node) in ENTRY_FUNCTIONS:
                continue
            findings.append(
                Finding("AB-051", rel, node.lineno, "print outside an entry point")
            )
    return findings


def check_except_handlers(allow: set[tuple[str, str]]) -> list[Finding]:
    """AB-061: a broad `except` must report, re-raise or be justified."""
    findings: list[Finding] = []
    for path in _python_files(*LIBRARY_ROOTS):
        rel = _relative(path)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Try):
                continue
            for handler in node.handlers:
                broad = handler.type is None or (
                    isinstance(handler.type, ast.Name)
                    and handler.type.id in {"Exception", "BaseException"}
                )
                if not broad or (rel, "AB-061") in allow:
                    continue
                if _handler_reports(handler):
                    continue
                findings.append(
                    Finding(
                        "AB-061",
                        rel,
                        handler.lineno,
                        "broad except swallows the failure without reporting",
                    )
                )
    return findings


def _handler_reports(handler: ast.ExceptHandler) -> bool:
    for node in ast.walk(handler):
        if isinstance(node, (ast.Raise, ast.Return)):
            return True
        if isinstance(node, ast.Call):
            func = node.func
            name = ""
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            if name in {
                "format_exc",
                "exit",
                "dumps",
                "error",
                "warning",
                "print",
                "_fail",
                "add_note",
            }:
                return True
        # The handler records the failure as data instead of raising: a
        # `report.skipped[...]` entry, an `errors[...]` entry, or a stored
        # `self._error` / `reason`. Recording is reporting.
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Subscript):
                    base = target.value
                    if isinstance(base, ast.Name) and base.id in {"report", "errors"}:
                        return True
                    if isinstance(base, ast.Attribute) and base.attr in {
                        "skipped",
                        "errors",
                    }:
                        return True
                if isinstance(target, ast.Attribute) and target.attr in {
                    "_error",
                    "error",
                }:
                    return True
                if isinstance(target, ast.Name) and target.id in {
                    "reason",
                    "error",
                    "_error",
                }:
                    return True
    return False


def check_markers(allow: set[tuple[str, str]]) -> list[Finding]:
    """AB-096: a TODO/FIXME marker must point at an issue or be justified."""
    findings: list[Finding] = []
    for path in _python_files(*LIBRARY_ROOTS):
        rel = _relative(path)
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if (rel, "AB-096") in allow:
                continue
            if not COMMENT_MARKER.search(line):
                continue
            if line.lstrip().startswith("#") or "#" in line:
                if ISSUE_REF.search(line):
                    continue
                findings.append(
                    Finding(
                        "AB-096", rel, number, "TODO/FIXME without an issue reference"
                    )
                )
    return findings


SOFT_WORDS = {"guard", "with", "unit"}


def check_soft_keywords() -> list[Finding]:
    """AB-020: a soft keyword is not in the lexer table and is read in one place."""
    findings: list[Finding] = []
    lexer = ROOT / "compiler" / "core" / "lexer.py"
    tree = ast.parse(lexer.read_text(encoding="utf-8"))
    table: set[str] = set()
    for node in ast.walk(tree):
        value = None
        if isinstance(node, ast.Assign):
            names = {t.id for t in node.targets if isinstance(t, ast.Name)}
            if "KEYWORDS" in names:
                value = node.value
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "KEYWORDS"
        ):
            value = node.value
        if isinstance(value, ast.Dict):
            for key in value.keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    table.add(key.value)
    if not table:
        findings.append(
            Finding("AB-020", _relative(lexer), 0, "no KEYWORDS table found")
        )
    for word in sorted(SOFT_WORDS & table):
        findings.append(
            Finding(
                "AB-020",
                _relative(lexer),
                0,
                f"{word!r} is a lexer keyword; it must stay an identifier",
            )
        )

    parser = ROOT / "compiler" / "core" / "parser.py"
    if "def check_soft" not in parser.read_text(encoding="utf-8"):
        findings.append(
            Finding(
                "AB-020",
                _relative(parser),
                0,
                "no check_soft(); soft words have no single reader",
            )
        )
    return findings


def check_skip_reasons() -> list[Finding]:
    """AB-085: a skip states why, so the gate output is readable."""
    findings: list[Finding] = []
    for path in sorted((ROOT / "tests").rglob("*.py")):
        rel = _relative(path)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else getattr(func, "id", "")
            )
            if name != "skip":
                continue
            if node.keywords:
                continue
            if not node.args:
                findings.append(
                    Finding("AB-085", rel, node.lineno, "skip() without a reason")
                )
                continue
            first = node.args[0]
            empty = isinstance(first, ast.Constant) and not first.value
            if empty:
                findings.append(
                    Finding("AB-085", rel, node.lineno, "skip('') says nothing")
                )
    return findings


def check_limits_document() -> list[Finding]:
    """AB-050: the list of what is not guaranteed lives in one file."""
    path = ROOT / "SECURITY.md"
    if not path.is_file():
        return [Finding("AB-050", "SECURITY.md", 0, "missing threat model document")]
    body = path.read_text(encoding="utf-8").lower()
    findings: list[Finding] = []
    if "threat model" not in body:
        findings.append(Finding("AB-050", "SECURITY.md", 0, "no threat model section"))
    if "not" in body and "guarantee" not in body:
        findings.append(
            Finding("AB-050", "SECURITY.md", 0, "does not state what is not guaranteed")
        )
    return findings


def check_test_docstrings() -> list[Finding]:
    """AB-079: every test module says what it covers."""
    findings: list[Finding] = []
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if not ast.get_docstring(tree):
            findings.append(
                Finding("AB-079", _relative(path), 1, "test module has no docstring")
            )
    return findings


def check_core_modules() -> list[Finding]:
    """AB-087: every CORE_ONLY_MODULES entry names a test file that exists."""
    source = (ROOT / "conftest.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if "CORE_ONLY_MODULES" in targets and isinstance(
                node.value, (ast.Set, ast.Tuple, ast.List)
            ):
                names = [
                    element.value
                    for element in node.value.elts
                    if isinstance(element, ast.Constant)
                    and isinstance(element.value, str)
                ]
    findings: list[Finding] = []
    files = {path.stem for path in (ROOT / "tests").glob("test_*.py")}
    for name in names:
        if name not in files:
            findings.append(
                Finding("AB-087", "conftest.py", 0, f"{name} has no test file")
            )
    return findings


def load_allowlist() -> set[tuple[str, str]]:
    if not ALLOWLIST.is_file():
        return set()
    entries = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    result: set[tuple[str, str]] = set()
    for entry in entries:
        if not entry.get("reason", "").strip():
            raise SystemExit(f"antibug: allowlist entry without a reason: {entry}")
        result.add((entry["path"], entry["rule"]))
    return result


def rules() -> list[tuple[str, str]]:
    return [
        ("AB-020", "soft keywords are identifiers and read in one place"),
        ("AB-050", "the limits live in SECURITY.md"),
        ("AB-051", "no print outside an entry point"),
        ("AB-061", "broad except reports, re-raises or is justified"),
        ("AB-067", "error table is contiguous from E001"),
        ("AB-069", "catalogues share one key set"),
        ("AB-070", "every emitted code is documented, none listed twice"),
        ("AB-079", "every test module has a docstring"),
        ("AB-087", "CORE_ONLY_MODULES entries exist"),
        ("AB-085", "a skip states why"),
        (
            "AB-096",
            "markers carry an issue reference; allowlist entries carry a reason",
        ),
        ("AB-100", "rule sheet holds exactly 100 ordered rules"),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--list", action="store_true", help="list the rules this tool enforces"
    )
    args = parser.parse_args(argv)

    if args.list:
        for rule, title in rules():
            print(f"{rule}  {title}")
        return 0

    allow = load_allowlist()
    findings: list[Finding] = []
    findings += check_rule_sheet()
    findings += check_error_table()
    findings += check_catalogues()
    findings += check_soft_keywords()
    findings += check_limits_document()
    findings += check_no_print(allow)
    findings += check_except_handlers(allow)
    findings += check_markers(allow)
    findings += check_skip_reasons()
    findings += check_test_docstrings()
    findings += check_core_modules()

    for finding in findings:
        print(f"antibug: {finding.render()}", file=sys.stderr)
    if findings:
        print(f"antibug: {len(findings)} finding(s)", file=sys.stderr)
        return 1
    print(f"antibug: {len(rules())} rule(s) hold")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
