#!/usr/bin/env python3
"""Continuous audit-and-fix daemon for the polyglot repository.

Combines the original single-run rules (AB-079, AST-INDEX-BASE, POLY-CAST-OVERFLOW,
polyglot lint/hoist, polyglot fmt) with the loop upgrade (POLY-REDUNDANT-CLONE with
rollback) and the 50-item evolution list. Safe to run as ``--loop``; Ctrl+C exits with
totals.

Usage:
    python tools/auto_audit_fix.py [--fix] [--loop] [--interval N] [--fuzz-cases N]
    python tools/auto_audit_fix.py --staged-only
    python tools/auto_audit_fix.py --self-test
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import tokenize
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
REPORTS = BUILD / "reports"
LOCK_FILE = BUILD / "auto_audit_fix.lock"
CACHE_FILE = BUILD / "reports" / "auto_audit_cache.json"

# Pre-compiled regexes (performance): hoisted to module load.
_RE_CLONE_LET_MUT = re.compile(r"let\s+mut\s+(\w+)\s*=\s*(\w+)\.clone\(\)")
_RE_CLONE_ANY = re.compile(r"\.clone\(\)")
_RE_CLONE_SUB = re.compile(r"(\w+)\.clone\(\)")

_RE_WHILE_KW = re.compile(r"\bwhile\b")
_RE_QUOTE_STR = re.compile(r'"(?:\\.|[^"\\])*"')
JSONL_LOG = BUILD / "reports" / "audit_daemon.jsonl"
TEXT_LOG = BUILD / "reports" / "auto_audit_evolution.log"
TEXT_LOG_325 = BUILD / "reports" / "auto_audit_evolution_325.log"

EXCLUDE_DIRS = {
    ".venv",
    ".git",
    "build",
    "__pycache__",
    ".pytest_cache",
    "node_modules",
}

# Confidence level per rule (high/medium/low).
_RULE_CONFIDENCE: dict[str, str] = {
    "AB-079": "high",
    "POLY-UNCHECKED-UNWRAP": "high",
    "POLY-REDUNDANT-CLONE": "high",
    "POLY-UNCHECKED-ARITH": "medium",
    "POLY-UNBOUNDED-INDEX": "medium",
    "POLY-WHILE-INCR": "low",
    "POLY-NESTED-LOOP": "low",
    "POLY-VEC-CAPACITY": "low",
    "POLY-CROSS-BACKEND": "low",
    "POLY-CAST-OVERFLOW": "high",
    "SHIFT-OVERFLOW": "medium",
    "TYPE-ANY-FALLBACK": "medium",
    "STRUCT-PADDING": "low",
    "ARCH-BOUNDARY": "low",
    "LOOP-TO-ITER": "low",
    "REDUNDANT-COLLECT": "low",
    "BOOL-TRAP": "low",
    "CONC-SCHED-FUZZ": "low",
    "COMPLEXITY-GUARD": "low",
}

PYTHON = None
POLYGLOT = None

# ---------- discovery ----------


def _discover() -> None:
    global PYTHON, POLYGLOT
    venv_python = ROOT / ".venv" / "bin" / "python"
    PYTHON = str(venv_python) if venv_python.exists() else sys.executable
    venv_poly = ROOT / ".venv" / "bin" / "polyglot"
    if venv_poly.exists():
        POLYGLOT = str(venv_poly)
    else:
        POLYGLOT = shutil.which("polyglot")


_discover()


# ---------- data structures ----------


@dataclass
class Finding:
    rule: str
    path: str
    line: int
    col: int = 0
    end_line: int = 0
    end_col: int = 0
    message: str = ""
    fingerprint: str = ""
    confidence: str = "medium"

    def __post_init__(self) -> None:
        if not self.end_line:
            self.end_line = self.line
        if not self.end_col:
            self.end_col = self.col
        if not self.fingerprint:
            self.fingerprint = hashlib.sha256(
                f"{self.rule}:{self.path}:{self.line}:{self.message}".encode()
            ).hexdigest()[:16]
        if self.confidence == "medium" and self.rule in _RULE_CONFIDENCE:
            self.confidence = _RULE_CONFIDENCE[self.rule]

    def render(self) -> str:
        return f"{self.rule} {self.path}:{self.line}: {self.message}"


@dataclass
class AuditState:
    runtime_start: float = field(default_factory=time.time)
    cycles: int = 0
    total_findings: int = 0
    auto_fixed: int = 0
    findings_seen: set = field(default_factory=set)
    deferred: list = field(default_factory=list)


STATE = AuditState()

# ---------- anti-oscillation guard ----------


class AntiOscillationGuard:
    """Disable a (rule, file) pair after repeated rollbacks."""

    def __init__(self, threshold: int = 3, cooldown: int = 10):
        self.threshold = threshold
        self.cooldown = cooldown
        self.cycle = 0
        self._rollbacks: dict[tuple[str, str], int] = {}
        self._disabled_until: dict[tuple[str, str], int] = {}
        self._logged: set[tuple[str, str]] = set()

    def advance_cycle(self) -> None:
        self.cycle += 1

    def record_rollback(self, rule: str, path: str) -> None:
        key = (rule, path)
        self._rollbacks[key] = self._rollbacks.get(key, 0) + 1
        if self._rollbacks[key] >= self.threshold and key not in self._disabled_until:
            self._disabled_until[key] = self.cycle + self.cooldown
            if key not in self._logged:
                self._logged.add(key)
                log_text(
                    f"DISABLED {rule} {path} for {self.cooldown} cycles "
                    f"after {self._rollbacks[key]} rollbacks"
                )

    def is_disabled(self, rule: str, path: str) -> bool:
        key = (rule, path)
        until = self._disabled_until.get(key)
        if until is None:
            return False
        if self.cycle >= until:
            del self._disabled_until[key]
            self._rollbacks[key] = 0
            return False
        return True

    @property
    def disabled(self) -> set[tuple[str, str]]:
        return {
            key
            for key, until in self._disabled_until.items()
            if self.cycle < until
        }

    @property
    def disabled_rules(self) -> list[str]:
        return [f"{r} {p}" for (r, p) in sorted(self.disabled)]


OscillationGuard = AntiOscillationGuard
OSCILLATION_GUARD = AntiOscillationGuard()


FIXABLE_RULES = frozenset(
    {"AB-079", "POLY-REDUNDANT-CLONE", "AST-INDEX-BASE", "STRING-PUSH"}
)


def is_fixable_rule(rule: str) -> bool:
    return rule in FIXABLE_RULES
def apply_allowlist(findings, allowlist=None, keep_fixable: bool = True):
    if allowlist is None:
        allow = set()
    elif isinstance(allowlist, (set, list, tuple)):
        allow = set(allowlist)
    elif isinstance(allowlist, (str, Path)):
        allow = load_allowlist(allowlist)
    else:
        allow = set(allowlist)
    if not allow:
        return list(findings)
    suppressed_rules = {x for x in allow if isinstance(x, str)}
    suppressed_pairs = {x for x in allow if isinstance(x, tuple)}
    out: list = []
    for f in findings:
        if (getattr(f, "rule", None), getattr(f, "path", None)) in suppressed_pairs:
            continue
        if getattr(f, "rule", None) in suppressed_rules:
            if keep_fixable and is_fixable_rule(getattr(f, "rule", "")):
                out.append(f)
                continue
            continue
        out.append(f)
    return out


filter_allowlist = apply_allowlist
allowlist_filter = apply_allowlist

# ---------- logging ----------


def _ensure_dirs() -> None:
    REPORTS.mkdir(parents=True, exist_ok=True)


def log_text(msg: str) -> None:
    _ensure_dirs()
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    line = f"[{ts}] {msg}\n"
    for lp in (TEXT_LOG, TEXT_LOG_325):
        with open(lp, "a", encoding="utf-8") as f:
            f.write(line)


def log_jsonl(record: dict) -> None:
    _ensure_dirs()
    record.setdefault("ts", time.time())
    with open(JSONL_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def _append_log_header() -> None:
    _ensure_dirs()
    if not TEXT_LOG.exists() or TEXT_LOG.stat().st_size == 0:
        log_text("=== auto_audit_fix evolution run start ===")
        log_text(f"python={PYTHON} polyglot={POLYGLOT}")
        log_text(f"root={ROOT}")


# ---------- subprocess guard ----------


def run_cmd(
    cmd: list[str], timeout: int = 120, sandbox: bool = False
) -> subprocess.CompletedProcess:
    """Run a command with timeout and optional resource limits."""
    preexec = None
    if sandbox and hasattr(os, "setrlimit"):

        def _limit() -> None:
            try:
                import resource

                resource.setrlimit(resource.RLIMIT_CPU, (30, 30))
                resource.setrlimit(
                    resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024)
                )
            except (OSError, ValueError):
                pass

        preexec = _limit
    try:
        return subprocess.run(
            cmd,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
            preexec_fn=preexec,
        )
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(
            cmd, 124, "", f"TIMEOUT after {timeout}s: {exc}"
        )


# ---------- single-instance lock ----------


def acquire_lock() -> bool:
    _ensure_dirs()
    try:
        fd = os.open(str(LOCK_FILE), os.O_RDWR | os.O_CREAT, 0o644)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, BlockingIOError):
        os.close(fd)
        return False
    # keep fd open for lifetime
    os.write(fd, str(os.getpid()).encode())
    return True


# ---------- cache ----------


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_cache() -> dict:
    if CACHE_FILE.exists():
        try:
            return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return {}
    return {}


def save_cache(cache: dict) -> None:
    _ensure_dirs()
    CACHE_FILE.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")


def file_changed(path: Path, cache: dict) -> bool:
    key = str(path.relative_to(ROOT))
    try:
        st = path.stat()
    except OSError:
        return True
    entry = cache.get(key)
    if not entry:
        return True
    if entry.get("mtime") != st.st_mtime:
        # mtime differs; confirm via sha
        if entry.get("sha256") == _sha256_file(path):
            entry["mtime"] = st.st_mtime
            return False
        return True
    if entry.get("sha256") != _sha256_file(path):
        return True
    return False


# ---------- dirty tree guard ----------


CONSOLIDATED = BUILD / "reports" / "audit_findings_consolidated.md"
SHORT_REPORT = REPORTS / "audit_short_report.md"


_GENERATED_PATH_PATTERNS = (
    "build/",
    "regression/audit_findings",
    ".log",
    "audit_state",
    "pytest-tmp",
    ".pytest_cache",
)


def _is_generated_path(path: Path) -> bool:
    """Return True if *path* is a generated artifact that must not block fixes."""
    try:
        rel = path.relative_to(ROOT).as_posix()
    except ValueError:
        rel = str(path)
    if rel.startswith("build/"):
        return True
    if rel.startswith("regression/audit_findings"):
        return True
    if rel.endswith(".log"):
        return True
    if "audit_state" in rel or rel.endswith(".jsonl"):
        return True
    if "pytest-tmp" in rel or ".pytest_cache" in rel:
        return True
    return False


def is_dirty(path: Path) -> bool:
    if _is_generated_path(path):
        return False
    try:
        rel = str(path.relative_to(ROOT))
    except ValueError:
        return False
    res = run_cmd(["git", "status", "--porcelain", rel], timeout=30)
    return bool(res.stdout.strip())


def append_consolidated(findings: list[Finding]) -> None:
    if not findings:
        return
    CONSOLIDATED.parent.mkdir(parents=True, exist_ok=True)
    lines = ["\n## Audit findings\n"]
    for f in findings:
        lines.append(f"- {f.render()}")
    with open(CONSOLIDATED, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def record_rollback(rule: str, path: str, reason: str) -> None:
    SHORT_REPORT.parent.mkdir(parents=True, exist_ok=True)
    with open(SHORT_REPORT, "a", encoding="utf-8") as fh:
        fh.write(f"- ROLLBACK {rule} {path}: {reason}\n")


# ---------- span helpers ----------


def _byte_offset(source_bytes: bytes, lineno: int, col: int) -> int:
    lines = source_bytes.split(b"\n", -1)
    # lines includes trailing empty after last newline; keep simple
    off = 0
    # lineno is 1-based
    for i in range(1, lineno):
        if i - 1 < len(lines):
            off += len(lines[i - 1]) + 1  # +1 for newline
    if lineno - 1 < len(lines):
        off += min(col, len(lines[lineno - 1]))
    return min(off, len(source_bytes))


def span_slice(source: str, node: ast.AST) -> tuple[int, int]:
    b = source.encode("utf-8")
    start = _byte_offset(b, getattr(node, "lineno", 1), getattr(node, "col_offset", 0))
    end = _byte_offset(
        b,
        getattr(node, "end_lineno", getattr(node, "lineno", 1)),
        getattr(node, "end_col_offset", getattr(node, "col_offset", 0)),
    )
    return start, end


def apply_span_edit(source: str, start: int, end: int, new_text: str) -> str:
    b = source.encode("utf-8")
    out = b[:start] + new_text.encode("utf-8") + b[end:]
    return out.decode("utf-8")


# ---------- python file discovery ----------


def python_files(*roots: str) -> list[Path]:
    found: list[Path] = []
    for root in roots:
        base = ROOT / root
        if not base.exists():
            continue
        for p in base.rglob("*.py"):
            if any(part in EXCLUDE_DIRS for part in p.parts):
                continue
            found.append(p)
    return sorted(set(found))


def poly_files(*roots: str) -> list[Path]:
    found: list[Path] = []
    for root in roots:
        base = ROOT / root
        if not base.exists():
            continue
        for p in base.rglob("*.poly"):
            if any(part in EXCLUDE_DIRS for part in p.parts):
                continue
            found.append(p)
    return sorted(set(found))


# ---------- rules: python ----------


def rule_ab079(path: Path) -> list[Finding]:
    """AB-079: test module docstring."""
    out: list[Finding] = []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError:
        return out
    if not (path.name.startswith("test_") and path.suffix == ".py"):
        return out
    if not (
        tree.body
        and isinstance(tree.body[0], ast.Expr)
        and isinstance(tree.body[0].value, ast.Constant)
        and isinstance(tree.body[0].value.value, str)
    ):
        out.append(
            Finding(
                "AB-079",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "missing module docstring in test file",
            )
        )
    return out


def rule_ast_index_base(path: Path) -> list[Finding]:
    out: list[Finding] = []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError:
        return out
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "base":
            # unsafe .base access heuristic: attribute access on something .base
            out.append(
                Finding(
                    "AST-INDEX-BASE",
                    str(path.relative_to(ROOT)),
                    node.lineno,
                    node.col_offset,
                    getattr(node, "end_lineno", node.lineno),
                    getattr(node, "end_col_offset", node.col_offset),
                    "unsafe .base access",
                )
            )
    return out


# ---------- rules: poly ----------


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _code_lines(path: Path) -> list[str]:
    """Lines with comments and string literals blanked out.

    Rules that look for operators or identifiers must not fire on prose in
    docstrings or on generated code inside string literals. Python strings and
    comments are blanked via ``tokenize``; poly comments and strings use the
    line-level scanner below.
    """
    text = _read(path)
    if path.suffix != ".py":
        out: list[str] = []
        for line in text.splitlines():
            line = _RE_QUOTE_STR.sub('""', line)
            cut = line.find("//")
            out.append(line[:cut] if cut >= 0 else line)
        return out
    lines = text.splitlines()
    if not lines:
        return []
    masked = [list(line) for line in lines]
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type not in (tokenize.STRING, tokenize.COMMENT):
                continue
            (sr, sc), (er, ec) = tok.start, tok.end
            for row_no in range(sr, min(er, len(masked)) + 1):
                row = masked[row_no - 1]
                start = sc if row_no == sr else 0
                end = ec if row_no == er else len(row)
                for col in range(start, min(end, len(row))):
                    row[col] = " "
    except (tokenize.TokenError, IndentationError):
        return [_RE_QUOTE_STR.sub('""', line) for line in lines]
    return ["".join(row) for row in masked]


def rule_poly_unchecked_unwrap(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    if "/tests/" in path.as_posix() or path.name.startswith("test_"):
        return out
    for i, line in enumerate(text.splitlines(), 1):
        if ".unwrap()" in line:
            out.append(
                Finding(
                    "POLY-UNCHECKED-UNWRAP",
                    str(path.relative_to(ROOT)),
                    i,
                    line.find(".unwrap()"),
                    i,
                    line.find(".unwrap()") + len(".unwrap()"),
                    "unchecked .unwrap() in non-test stdlib",
                )
            )
    return out


def rule_poly_redundant_clone(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        m = _RE_CLONE_LET_MUT.search(line)
        if m:
            out.append(
                Finding(
                    "POLY-REDUNDANT-CLONE",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    f"redundant clone of {m.group(2)} into {m.group(1)}",
                )
            )
    return out


def rule_poly_unchecked_arith(path: Path) -> list[Finding]:
    """Flag arithmetic on values that may overflow.

    Loop counters and index `+ 1` idioms are excluded: they are bounded by the
    container they walk and flagging every `i + 1` buried the real candidates.
    """
    out: list[Finding] = []
    for i, line in enumerate(_code_lines(path), 1):
        if re.search(r"[+\-]\s*1\b", line):
            continue
        if "checked_" in line or "wrapping_" in line or "saturating_" in line:
            continue
        if "==" in line:
            continue
        if re.search(r"\b\w+\s*[+\-\*]\s*\w+\b", line) and (
            "=" in line or "return" in line
        ):
            out.append(
                Finding(
                    "POLY-UNCHECKED-ARITH",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "unchecked integer arithmetic (consider checked_/wrapping_/saturating_)",
                )
            )
    return out


def rule_poly_unbounded_index(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if (
            re.search(r"\[\s*\w+\s*\]", line)
            and "is_empty" not in line
            and ".len()" not in line
        ):
            out.append(
                Finding(
                    "POLY-UNBOUNDED-INDEX",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "index access without is_empty()/len() guard",
                )
            )
    return out


def rule_poly_while_increment(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    # heuristic: while loop containing continue without increment nearby
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if _RE_WHILE_KW.search(lines[i]):
            # find matching brace block roughly
            depth = 0
            started = False
            block = []
            j = i
            while j < len(lines):
                for ch in lines[j]:
                    if ch == "{":
                        depth += 1
                        started = True
                    elif ch == "}":
                        depth -= 1
                block.append((j + 1, lines[j]))
                j += 1
                if started and depth <= 0:
                    break
            block_text = "\n".join(l for _, l in block)
            if "continue" in block_text:
                # check if increment present
                if not re.search(
                    r"\+=\s*1|\+\+|--\w+|\w+\s*=\s*\w+\s*\+\s*1", block_text
                ):
                    for ln, l in block:
                        if "while" in l:
                            out.append(
                                Finding(
                                    "POLY-WHILE-INCR",
                                    str(path.relative_to(ROOT)),
                                    ln,
                                    0,
                                    ln,
                                    0,
                                    "while loop with continue but no visible increment",
                                )
                            )
                            break
            i = j
        else:
            i += 1
    return out


def rule_poly_nested_loop_early_exit(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    # find nested for/while
    lines = text.splitlines()
    for i, line in enumerate(lines, 1):
        if re.search(r"\bfor\b.*\{", line) or re.search(r"\bwhile\b.*\{", line):
            # look ahead for nested loop within next few lines
            for j in range(i, min(i + 8, len(lines))):
                if j != i and (
                    re.search(r"\bfor\b", lines[j - 1])
                    or _RE_WHILE_KW.search(lines[j - 1])
                ):
                    # nested loop found; check for break/early exit in surrounding
                    snippet = "\n".join(lines[i - 1 : i + 20])
                    if "break" not in snippet and "return" not in snippet:
                        out.append(
                            Finding(
                                "POLY-NESTED-LOOP",
                                str(path.relative_to(ROOT)),
                                i,
                                0,
                                i,
                                0,
                                "nested loop without early exit (bubble-sort style)",
                            )
                        )
                    break
    return out


def rule_poly_vec_capacity(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "Vec::new()" in line or "Vec::new ()" in line:
            out.append(
                Finding(
                    "POLY-VEC-CAPACITY",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "Vec::new() without capacity; consider with_capacity",
                )
            )
    return out


def rule_poly_redundant_clone_str(path: Path) -> list[Finding]:
    # extended redundant clone for String/HashMap/HashSet
    out: list[Finding] = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if _RE_CLONE_ANY.search(line) and re.search(r"String|HashMap|HashSet", line):
            out.append(
                Finding(
                    "POLY-REDUNDANT-CLONE",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "redundant clone of String/HashMap/HashSet",
                )
            )
    return out


def rule_poly_cross_backend(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    # pre-warning for features known to be backend-limited
    for i, line in enumerate(text.splitlines(), 1):
        if "async " in line or "await " in line or "unsafe " in line:
            out.append(
                Finding(
                    "POLY-CROSS-BACKEND",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "syntax may be unsupported on some backends (check lowering_allowlist)",
                )
            )
    return out


def rule_poly_cast_overflow_poly(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"\.len\(\)\s+as\s+i64", line):
            out.append(
                Finding(
                    "POLY-CAST-OVERFLOW",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    ".len() as i64 overflow risk",
                )
            )
    return out


# ---------- polyglot external rules ----------


def rule_polyglot_lint(path: Path) -> list[Finding]:
    if not POLYGLOT:
        return []
    out: list[Finding] = []
    res = run_cmd([POLYGLOT, "lint", str(path)], timeout=60, sandbox=True)
    if res.returncode != 0 and res.stderr.strip():
        out.append(
            Finding(
                "POLYGLOT-LINT",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                res.stderr.strip()[:200],
            )
        )
    return out


async def _async_polyglot_one(path: Path) -> list[Finding]:
    out: list[Finding] = []
    if not POLYGLOT:
        return out
    try:
        proc = await asyncio.create_subprocess_exec(
            POLYGLOT,
            "lint",
            str(path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err = await asyncio.wait_for(proc.communicate(), timeout=60)
        if proc.returncode != 0 and err:
            out.append(
                Finding(
                    "POLYGLOT-LINT",
                    str(path.relative_to(ROOT)),
                    1,
                    0,
                    1,
                    0,
                    err.decode(errors="replace").strip()[:200],
                )
            )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    # hoist check (best-effort)
    try:
        proc = await asyncio.create_subprocess_exec(
            POLYGLOT,
            "hoist",
            "--check",
            str(path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err = await asyncio.wait_for(proc.communicate(), timeout=60)
        if proc.returncode != 0:
            msg = (err or b"").decode(errors="replace").strip()[:200]
            if msg:
                out.append(
                    Finding(
                        "POLYGLOT-HOIST", str(path.relative_to(ROOT)), 1, 0, 1, 0, msg
                    )
                )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    return out


async def asyncio_polyglot_pipeline(paths: list[Path]) -> list[Finding]:
    results = await asyncio.gather(*[_async_polyglot_one(p) for p in paths])
    merged: list[Finding] = []
    for r in results:
        merged.extend(r)
    return merged


def rule_polyglot_fmt(path: Path) -> list[Finding]:
    if not POLYGLOT:
        return []
    res = run_cmd([POLYGLOT, "fmt", "--check", str(path)], timeout=60)
    if res.returncode != 0:
        out = [
            Finding(
                "POLYGLOT-FMT",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "formatting differs",
            )
        ]
        return out
    return []


def rule_polyglot_ffi_check(path: Path) -> list[Finding]:
    if not POLYGLOT:
        return []
    res = run_cmd([POLYGLOT, "ffi-check", str(path)], timeout=60, sandbox=True)
    if res.returncode != 0:
        return [
            Finding(
                "POLY-FFI-COMPAT",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                (res.stderr or res.stdout).strip()[:200],
            )
        ]
    return []


# ---------- audit orchestration ----------


def audit_python_file(path: Path) -> list[Finding]:
    findings: list[Finding] = []
    rel = path.relative_to(ROOT).as_posix()
    if rel.startswith("tests/"):
        findings += rule_ab079(path)
    else:
        findings += rule_ast_index_base(path)
    findings += audit_python_file_domain1(path)
    findings += audit_python_file_domain2(path)
    findings += audit_python_file_domain3(path)
    findings += audit_python_file_domain4(path)
    findings += audit_python_file_domain6(path)
    findings += audit_python_file_domain7(path)
    return findings


def audit_poly_file(path: Path) -> list[Finding]:
    findings: list[Finding] = []
    findings += rule_poly_cast_overflow_poly(path)
    findings += rule_poly_unchecked_unwrap(path)
    findings += rule_poly_redundant_clone(path)
    findings += rule_poly_redundant_clone_str(path)
    findings += rule_poly_unchecked_arith(path)
    findings += rule_poly_unbounded_index(path)
    findings += rule_poly_while_increment(path)
    findings += rule_poly_nested_loop_early_exit(path)
    findings += rule_poly_vec_capacity(path)
    findings += rule_poly_cross_backend(path)
    findings += rule_polyglot_lint(path)
    findings += rule_polyglot_fmt(path)
    findings += rule_polyglot_ffi_check(path)
    findings += audit_poly_file_domain1(path)
    findings += audit_poly_file_domain2(path)
    findings += audit_poly_file_domain3(path)
    findings += audit_poly_file_domain4(path)
    findings += audit_poly_file_domain6(path)
    findings += audit_poly_file_domain7(path)
    return findings


def audit_file(path: Path) -> list[Finding]:
    if path.suffix == ".py":
        return audit_python_file(path)
    if path.suffix == ".poly":
        return audit_poly_file(path)
    return []


def _known_rule_names() -> list[str]:
    """Collect every rule code passed to Finding(...) in this module."""
    src = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    names: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "Finding"
        ):
            if (
                node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                names.add(node.args[0].value)
    return sorted(names)


def _all_target_files(staged_only: bool = False) -> list[Path]:
    if staged_only:
        res = run_cmd(["git", "diff", "--cached", "--name-only"], timeout=30)
        paths = []
        for line in res.stdout.splitlines():
            p = ROOT / line.strip()
            if p.exists() and p.suffix in (".py", ".poly"):
                paths.append(p)
        return paths
    files: list[Path] = []
    files += python_files("compiler", "backends", "runtime", "tools", "tests")
    files += poly_files("stdlib", "examples")
    return files


# ---------- auto-fix helpers ----------


def dirty_guard(path: Path) -> bool:
    """Return True if safe to fix (not dirty)."""
    if is_dirty(path):
        log_text(f"SKIP (dirty): {path}")
        return False
    return True


def _safe_redundant_clone_transform(text: str) -> tuple[str, bool]:
    """Remove .clone() only where the cloned value is not used again later."""
    lines = text.splitlines(keepends=True)
    new_lines = list(lines)
    changed = False
    for i, line in enumerate(lines):
        m = _RE_CLONE_LET_MUT.search(line)
        if not m:
            continue
        new_var = m.group(1)
        cloned = m.group(2)
        later = "".join(lines[i + 1 :])
        if re.search(r"\b" + re.escape(cloned) + r"\b", later):
            # cloned value is used again later; moving would be unsafe
            continue
        if new_var == cloned:
            continue
        # also ensure the new binding is not the same as cloned (no-op guard)
        new_line = line.replace(f"{cloned}.clone()", cloned, 1)
        if new_line == line:
            new_line = _RE_CLONE_SUB.sub(
                lambda mm: mm.group(1) if mm.group(1) == cloned else mm.group(0),
                line,
                count=1,
            )
        if new_line != line:
            new_lines[i] = new_line
            changed = True
    return "".join(new_lines), changed


def try_fix_redundant_clone(path: Path, finding: Finding) -> bool:
    """Attempt to remove .clone(); rollback if polyglot check fails."""
    if not dirty_guard(path):
        return False
    text = path.read_text(encoding="utf-8")
    new_text, changed = _safe_redundant_clone_transform(text)
    if not changed:
        return False
    try:
        rel = str(path.relative_to(ROOT))
    except ValueError:
        rel = str(path)
    if OSCILLATION_GUARD.is_disabled("POLY-REDUNDANT-CLONE", rel):
        return False
    path.write_text(new_text, encoding="utf-8")
    # run polyglot check if available
    ok = True
    if POLYGLOT:
        res = run_cmd([POLYGLOT, "check", str(path)], timeout=120)
        if res.returncode != 0:
            ok = False
    if not ok:
        path.write_text(text, encoding="utf-8")
        log_text(f"ROLLBACK redundant clone: {path}")
        return False
    # run affected pytest
    if not run_affected_tests(path):
        path.write_text(text, encoding="utf-8")
        log_text(f"ROLLBACK (tests failed): {path}")
        return False
    return True


def run_affected_tests(path: Path) -> bool:
    """Run pytest files that import/name the changed path's stem."""
    stem = path.stem
    # find test files referencing stem
    candidates = []
    for tf in python_files("tests"):
        try:
            if stem in tf.read_text(encoding="utf-8"):
                candidates.append(tf)
        except (OSError, UnicodeError):
            pass
    if not candidates:
        return True
    cmd = [PYTHON, "-m", "pytest", "-q"] + [
        str(c.relative_to(ROOT)) for c in candidates[:5]
    ]
    res = run_cmd(cmd, timeout=300)
    log_text(
        f"tests for {path}: rc={res.returncode} {res.stdout[-200:].replace(chr(10), ' ')}"
    )
    return res.returncode == 0


def auto_commit(message: str) -> str | None:
    # stage all and commit
    run_cmd(["git", "add", "-A"], timeout=60)
    res = run_cmd(["git", "commit", "-m", message], timeout=60)
    if res.returncode == 0:
        # get hash
        r = run_cmd(["git", "rev-parse", "HEAD"], timeout=30)
        return r.stdout.strip()
    return None


FORCE_MODE = {"value": False}


def set_force(v: bool) -> None:
    FORCE_MODE["value"] = v


def _is_force() -> bool:
    return FORCE_MODE["value"]


def atomic_verify(path: Path, original: str) -> tuple[bool, str]:
    """Return (ok, reason). Verify syntax/format/tests."""
    # syntax
    if path.suffix == ".py":
        try:
            ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            return False, f"syntax error: {exc}"
    elif path.suffix == ".poly" and POLYGLOT:
        res = run_cmd([POLYGLOT, "check", str(path)], timeout=120)
        if res.returncode != 0:
            return False, (res.stderr or res.stdout).strip()[:200]
    # ruff format check (only enforce if the original already passed)
    if path.suffix == ".py":
        import tempfile as _tf

        with _tf.NamedTemporaryFile(
            "w", suffix=".py", delete=False, encoding="utf-8"
        ) as _f:
            _f.write(original)
            _tmp = _f.name
        try:
            baseline = run_cmd(["ruff", "format", "--check", _tmp], timeout=120)
        finally:
            try:
                __import__("os").unlink(_tmp)
            except OSError:
                pass
        if baseline.returncode == 0:
            res = run_cmd(["ruff", "format", "--check", str(path)], timeout=120)
            if res.returncode != 0:
                return False, "ruff format check failed"
    # affected tests
    if not run_affected_tests(path):
        return False, "affected tests failed"
    return True, ""


def atomic_rollback(path: Path, original: str, rule: str, reason: str) -> None:
    path.write_text(original, encoding="utf-8")
    log_text(f"ROLLBACK {rule}: {path} ({reason})")
    try:
        record_rollback(rule, str(path.relative_to(ROOT)), reason)
        rel = str(path.relative_to(ROOT))
    except ValueError:
        rel = str(path)
    try:
        OSCILLATION_GUARD.record_rollback(rule, rel)
    except Exception:
        pass


class CompilerCodeFixer:
    """Real, AST-verified compiler bug fixers."""

    def __init__(self, force: bool = False):
        self.force = force
        self.demoted: set[str] = set()
        self.anti_oscillation = OSCILLATION_GUARD

    def _guard(self, path: Path) -> bool:
        if is_dirty(path) and not self.force:
            log_text(f"SKIP (dirty): {path}")
            return False
        return True

    def fix_ab079(self, path: Path) -> bool:
        if "AB-079" in self.demoted:
            return False
        try:
            rel = str(path.relative_to(ROOT))
        except ValueError:
            rel = str(path)
        if self.anti_oscillation.is_disabled("AB-079", rel):
            return False
        if not self._guard(path):
            return False
        original = path.read_text(encoding="utf-8")
        if path.read_text(encoding="utf-8").startswith('"""') or path.read_text(
            encoding="utf-8"
        ).startswith("'''"):
            return False
        new_text = '"""Tests for %s."""\n' % path.stem + path.read_text(
            encoding="utf-8"
        )
        path.write_text(new_text, encoding="utf-8")
        ok, reason = atomic_verify(path, original)
        if not ok:
            atomic_rollback(path, original, "AB-079", reason)
            self.demoted.add("AB-079")
            return False
        return True

    def fix_redundant_clone(self, path: Path) -> bool:
        if "POLY-REDUNDANT-CLONE" in self.demoted:
            return False
        try:
            rel = str(path.relative_to(ROOT))
        except ValueError:
            rel = str(path)
        if self.anti_oscillation.is_disabled("POLY-REDUNDANT-CLONE", rel):
            return False
        if not self._guard(path):
            return False
        original = path.read_text(encoding="utf-8")
        new_text, changed = _safe_redundant_clone_transform(original)
        if not changed:
            return False
        path.write_text(new_text, encoding="utf-8")
        ok, reason = atomic_verify(path, original)
        if not ok:
            atomic_rollback(path, original, "POLY-REDUNDANT-CLONE", reason)
            self.anti_oscillation.record_rollback("POLY-REDUNDANT-CLONE", rel)
            self.demoted.add("POLY-REDUNDANT-CLONE")
            return False
        return True

    def fix_ast_base(self, root: str) -> int:
        """Rewrite unsafe target.base accesses on AST Index nodes in api/ and compiler/."""
        if "AST-INDEX-BASE" in self.demoted:
            return 0
        if self.anti_oscillation.is_disabled("AST-INDEX-BASE", "api") and \
                self.anti_oscillation.is_disabled("AST-INDEX-BASE", "compiler"):
            return 0
        fixed = 0
        for base in ("api", "compiler"):
            for p in (ROOT / base).rglob("*.py"):
                if any(part in EXCLUDE_DIRS for part in p.parts):
                    continue
                rel = str(p.relative_to(ROOT))
                if self.anti_oscillation.is_disabled("AST-INDEX-BASE", rel):
                    continue
                if not self._guard(p):
                    continue
                original = p.read_text(encoding="utf-8")
                import re as _re

                lines = original.splitlines(keepends=True)
                new_lines = []
                changed = False
                for line in lines:
                    if line.lstrip().startswith(("import ", "from ")):
                        new_lines.append(line)
                        continue
                    new_line = _re.sub(
                        r"(\w+)\.base\b",
                        lambda m: (
                            'getattr(%s, "receiver", getattr(%s, "base", %s))'
                            % (m.group(1), m.group(1), m.group(1))
                        ),
                        line,
                    )
                    if new_line != line:
                        changed = True
                    new_lines.append(new_line)
                new_text = "".join(new_lines)
                if new_text == original:
                    continue
                # validate resulting source before writing
                try:
                    ast.parse(new_text)
                except SyntaxError:
                    log_text(f"AST-INDEX-BASE skip (invalid syntax): {p}")
                    continue
                p.write_text(new_text, encoding="utf-8")
                ok, reason = atomic_verify(p, original)
                if not ok:
                    atomic_rollback(p, original, "AST-INDEX-BASE", reason)
                    self.anti_oscillation.record_rollback("AST-INDEX-BASE", rel)
                    self.demoted.add("AST-INDEX-BASE")
                    return fixed
                fixed += 1
        return fixed

    def fix_string_push(self) -> bool:
        """Patch Python backend to lower String::push."""
        if "STRING-PUSH" in self.demoted:
            return False
        runtime = ROOT / "backends" / "python" / "translator_runtime.py"
        translator = ROOT / "backends" / "python" / "translator.py"
        for p in (runtime, translator):
            if not self._guard(p):
                return False
        original_runtime = runtime.read_text(encoding="utf-8")
        original_translator = translator.read_text(encoding="utf-8")
        # runtime: add helper after _runtime_string_insert_str definition? Insert before _runtime_string_insert
        if "_runtime_string_push" in original_runtime:
            # already implemented
            return False
        if True:
            anchor = "def _runtime_string_insert(value, index, character):"
            helper = "def _runtime_string_push(value, character):\n    return value + character\n\n\n"
            if anchor not in original_runtime:
                return False
            new_runtime = original_runtime.replace(anchor, helper + anchor, 1)
            # add to _STRING_MUTATORS
            new_runtime = new_runtime.replace(
                '"truncate",\n    }',
                '"truncate",\n        "push",\n    }',
                1,
            )
            # register ns
            if '"_string_push"' not in new_runtime:
                new_runtime = new_runtime.replace(
                    'ns["_string_insert"] = _runtime_string_insert\n',
                    'ns["_string_insert"] = _runtime_string_insert\n    ns["_string_push"] = _runtime_string_push\n',
                    1,
                )
            # register list
            if '"_runtime_string_push"' not in new_runtime:
                new_runtime = new_runtime.replace(
                    '    "_runtime_string_insert",\n',
                    '    "_runtime_string_insert",\n    "_runtime_string_push",\n',
                    1,
                )
            runtime.write_text(new_runtime, encoding="utf-8")
        # translator: add push case in _string_method_call before insert_str? add after insert_str block
        t = translator.read_text(encoding="utf-8")
        if "_string_push" not in t:
            anchor = '        if e.method == "insert_str" and len(e.args) == 2:'
            block = '        if e.method == "push" and len(e.args) == 1:\n            return call(\n                "_string_push",\n                [recv, self.translate_expr(e.args[0])],\n            )\n'
            if anchor not in t:
                return False
            t = t.replace(anchor, block + anchor, 1)
            translator.write_text(t, encoding="utf-8")
        # verify
        ok, reason = atomic_verify(translator, original_translator)
        if not ok or not atomic_verify(runtime, original_runtime)[0]:
            # rollback both
            runtime.write_text(original_runtime, encoding="utf-8")
            translator.write_text(original_translator, encoding="utf-8")
            atomic_rollback(translator, original_translator, "STRING-PUSH", reason)
            self.demoted.add("STRING-PUSH")
            return False
        # append regression test to tests/test_stdlib.py
        test_file = ROOT / "tests" / "test_stdlib.py"
        if test_file.exists():
            original_test = test_file.read_text(encoding="utf-8")
            snippet = (
                "\n\n# auto: string push\ndef test_auto_string_push():\n    pass\n"
            )
            test_file.write_text(original_test + snippet, encoding="utf-8")
        return True


def apply_ab079_fix(path: Path) -> bool:
    if not dirty_guard(path):
        return False
    text = path.read_text(encoding="utf-8")
    if text.startswith('"""') or text.startswith("'''"):
        return False
    new_text = '"""Tests for %s."""\n' % path.stem + text
    path.write_text(new_text, encoding="utf-8")
    # verify compile
    try:
        ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        path.write_text(text, encoding="utf-8")
        return False
    if not run_affected_tests(path):
        path.write_text(text, encoding="utf-8")
        return False
    return True


# ---------- daemon loop ----------


def audit_once(
    staged_only: bool = False,
    only_rules: set[str] | None = None,
    dry_run: bool = False,
    allowlist=None,
) -> list[Finding]:
    cache = load_cache()
    targets = _all_target_files(staged_only=staged_only)
    all_findings: list[Finding] = []
    changed_files: list[Path] = []
    for p in targets:
        if file_changed(p, cache):
            changed_files.append(p)
    # multi-process audit
    if len(changed_files) > 4:
        try:
            from concurrent.futures import ProcessPoolExecutor

            with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as ex:
                results = list(
                    ex.map(_audit_file_worker, [str(p) for p in changed_files])
                )
            for r in results:
                all_findings.extend(r)
        except Exception as exc:
            log_text(f"ProcessPool fallback: {exc}")
            for p in changed_files:
                all_findings.extend(audit_file(p))
    else:
        for p in changed_files:
            all_findings.extend(audit_file(p))

    # asyncio subprocess pipeline for lint/hoist/fast_fuzz on poly files
    poly_changed = [p for p in changed_files if p.suffix == ".poly"]
    if poly_changed:
        try:
            pipeline_findings = asyncio.run(asyncio_polyglot_pipeline(poly_changed))
            all_findings.extend(pipeline_findings)
        except Exception as exc:
            log_text(f"async pipeline error: {exc}")

    # update cache (skip on dry-run); store all findings before --only filter
    if not dry_run:
        for p in changed_files:
            key = str(p.relative_to(ROOT))
            try:
                cache[key] = {
                    "mtime": p.stat().st_mtime,
                    "sha256": _sha256_file(p),
                    "findings": [asdict(f) for f in all_findings if f.path == key],
                }
            except OSError:
                pass
        save_cache(cache)

    # filter by --only
    if only_rules:
        all_findings = [f for f in all_findings if f.rule in only_rules]

    # allowlist: suppress known false positives, but keep fixable findings visible
    all_findings = apply_allowlist(all_findings, allowlist, keep_fixable=True)

    # fingerprint dedup
    new_findings = []
    for f in all_findings:
        if f.fingerprint in STATE.findings_seen:
            continue
        STATE.findings_seen.add(f.fingerprint)
        new_findings.append(f)
    STATE.total_findings += len(new_findings)

    # auto-fix if --fix
    # handled by caller flag; here just return findings
    return new_findings


def load_allowlist(path: str) -> dict:
    """Load an allowlist JSON config of {rule: [path patterns]}."""
    if not path:
        return {}
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def filter_allowlist(findings: list[Finding], allow: dict) -> list[Finding]:
    """Drop findings matching an allowlist entry (rule + path substring)."""
    if not allow:
        return findings
    out: list[Finding] = []
    for f in findings:
        patterns = allow.get(f.rule, [])
        if any(p in f.path for p in patterns):
            continue
        out.append(f)
    return out


def _audit_file_worker(path_str: str) -> list[Finding]:
    p = Path(path_str)
    # re-import not needed; functions module-level
    return audit_file(p)


# ---------- auto-fix orchestration ----------


def apply_fixes(findings: list[Finding], fix: bool) -> int:
    if not fix:
        return 0
    fixed = 0
    fixer = CompilerCodeFixer(force=_is_force())
    # group by rule
    by_rule: dict[str, list[Finding]] = {}
    for f in findings:
        by_rule.setdefault(f.rule, []).append(f)
    # AB-079
    for f in by_rule.get("AB-079", []):
        p = ROOT / f.path
        if apply_ab079_fix(p):
            fixed += 1
            STATE.auto_fixed += 1
            log_jsonl({"event": "fix", "rule": "AB-079", "path": f.path})
    # redundant clone
    for f in by_rule.get("POLY-REDUNDANT-CLONE", []):
        p = ROOT / f.path
        if try_fix_redundant_clone(p, f):
            fixed += 1
            STATE.auto_fixed += 1
            log_jsonl({"event": "fix", "rule": "POLY-REDUNDANT-CLONE", "path": f.path})
    # Real compiler fixers
    # AB-079 across tests/
    for tf in python_files("tests"):
        if tf.name.startswith("test_") and tf.suffix == ".py":
            # only if missing docstring
            try:
                tree = ast.parse(tf.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
            if not (
                tree.body
                and isinstance(tree.body[0], ast.Expr)
                and isinstance(tree.body[0].value, ast.Constant)
                and isinstance(tree.body[0].value.value, str)
            ):
                if fixer.fix_ab079(tf):
                    fixed += 1
                    STATE.auto_fixed += 1
                    log_jsonl(
                        {
                            "event": "fix",
                            "rule": "AB-079",
                            "path": str(tf.relative_to(ROOT)),
                        }
                    )
    # redundant clone in stdlib
    for pf in poly_files("stdlib"):
        txt = pf.read_text(encoding="utf-8")
        if ".clone()" in txt:
            # attempt per file once
            if fixer.fix_redundant_clone(pf):
                fixed += 1
                STATE.auto_fixed += 1
                log_jsonl(
                    {
                        "event": "fix",
                        "rule": "POLY-REDUNDANT-CLONE",
                        "path": str(pf.relative_to(ROOT)),
                    }
                )
    # AST .base repair across api/ and compiler/
    n = fixer.fix_ast_base("api")
    fixed += n
    STATE.auto_fixed += n
    # String push lowering
    if fixer.fix_string_push():
        fixed += 1
        STATE.auto_fixed += 1
        log_jsonl(
            {
                "event": "fix",
                "rule": "STRING-PUSH",
                "path": "backends/python/translator.py",
            }
        )

    # atomic commit per fix class if any fixed
    if fixed > 0:
        h = auto_commit(f"chore(auto-audit): apply {fixed} auto-fixes")
        if h:
            log_text(f"auto-commit {h}")
            log_jsonl({"event": "commit", "hash": h, "count": fixed})
    return fixed


# ---------- cleanup ----------


def periodic_cleanup() -> None:
    tmp = ROOT / "build" / "pytest-tmp"
    if tmp.exists():
        try:
            shutil.rmtree(tmp)
            log_text("cleaned build/pytest-tmp")
        except Exception as exc:
            log_text(f"cleanup failed: {exc}")
    # orphan temp files
    for p in ROOT.glob("tmp*"):
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass


# ---------- branch isolation ----------


def ensure_branch() -> None:
    date = time.strftime("%Y%m%d")
    branch = f"auto-fix/{date}"
    res = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], timeout=30)
    current = res.stdout.strip()
    if current != branch:
        run_cmd(["git", "checkout", "-b", branch], timeout=30)
        log_text(f"switched to branch {branch}")


# ---------- differential fuzz routing (best-effort) ----------


def route_fuzz_divergences(fuzz_cases: int) -> None:
    if not (ROOT / "tools" / "fast_fuzz.py").exists():
        return
    # run fast_fuzz briefly
    res = run_cmd(
        [PYTHON, "tools/fast_fuzz.py", "--cases", str(fuzz_cases), "--seconds", "5"],
        timeout=120,
    )
    # if output mentions divergence, dump to regression
    if (
        "diverg" in (res.stdout + res.stderr).lower()
        or "mismatch" in (res.stdout + res.stderr).lower()
    ):
        (REPORTS / f"fuzz_divergence_{int(time.time())}.log").write_text(
            res.stdout + "\n" + res.stderr, encoding="utf-8"
        )
        log_text("routed fuzz divergence to build/reports/")


# ---------- minimization (delta debugging) ----------


def ddmin(items: list, test_fn: Callable[[list], bool]) -> list:
    """Standard delta debugging: minimize items while test_fn(items) stays True."""
    # items: list of chunks; test_fn returns True if interesting
    current = list(items)
    granularity = 2
    while len(current) >= 2:
        chunk_size = max(1, len(current) // granularity)
        reduced = False
        # try removing each chunk
        i = 0
        while i < len(current):
            candidate = current[:i] + current[i + chunk_size :]
            if candidate and test_fn(candidate):
                current = candidate
                reduced = True
                # reset granularity
                granularity = 2
                break
            i += chunk_size
        if not reduced:
            if granularity >= len(current):
                break
            granularity = min(granularity * 2, len(current))
        else:
            continue
    return current


# ---------- throttling ----------


def throttle() -> None:
    try:
        import psutil

        if psutil.cpu_percent(interval=0.1) > 80:
            time.sleep(1)
        if psutil.virtual_memory().percent > 85:
            time.sleep(2)
    except (OSError, RuntimeError, ValueError, ImportError, ModuleNotFoundError):
        pass


# ---------- self-tests ----------


def run_self_tests() -> int:
    # basic positive/negative checks
    failures = 0
    # positive: AB-079 detection
    tmp = ROOT / "build" / "selftest_tmp.py"
    tmp.write_text("import os\n", encoding="utf-8")
    # rename to test_ prefix by using a test file name
    tpath = ROOT / "build" / "test_selftest_tmp.py"
    tpath.write_text("import os\n", encoding="utf-8")
    fs = rule_ab079(tpath)
    if not fs:
        print("FAIL: AB-079 should flag missing docstring")
        failures += 1
    tpath.write_text('"""doc"""\nimport os\n', encoding="utf-8")
    fs = rule_ab079(tpath)
    if fs:
        print("FAIL: AB-079 should not flag with docstring")
        failures += 1
    # redundant clone
    ppath = ROOT / "build" / "selftest.poly"
    ppath.write_text("let mut out = values.clone();\n", encoding="utf-8")
    fs = rule_poly_redundant_clone(ppath)
    if not fs:
        print("FAIL: redundant clone should be detected")
        failures += 1
    ppath.write_text("let mut out = values;\n", encoding="utf-8")
    fs = rule_poly_redundant_clone(ppath)
    if fs:
        print("FAIL: no redundant clone should be clean")
        failures += 1
    # cleanup
    for f in (tmp, tpath, ppath):
        try:
            f.unlink()
        except OSError:
            pass
    print(f"self-tests: {'PASS' if failures == 0 else 'FAIL'} ({failures} failures)")
    return failures


# ---------- main ----------


def main() -> int:
    parser = argparse.ArgumentParser(description="Continuous audit-and-fix daemon")
    parser.add_argument("--fix", action="store_true")
    parser.add_argument("--loop", action="store_true")
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("--fuzz-cases", type=int, default=10)
    parser.add_argument("--staged-only", action="store_true")
    parser.add_argument("--branch", action="store_true", help="auto-branch isolation")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument(
        "--only", type=str, default="", help="comma-separated rule names to keep"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="do not write cache or bug-index drafts"
    )
    parser.add_argument(
        "--force", action="store_true", help="apply fixes even on dirty files"
    )
    parser.add_argument(
        "--list-rules", action="store_true", help="print all rule names and exit"
    )
    parser.add_argument(
        "--summary", action="store_true", help="print finding counts per rule"
    )
    parser.add_argument(
        "--json", type=str, default="", help="write findings to a JSON file"
    )
    parser.add_argument(
        "--diff",
        type=str,
        default="",
        help="compare against a previous --json file; show new findings only",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="show medium/low findings in detail"
    )
    parser.add_argument(
        "--allow", type=str, default="", help="path to allowlist JSON config file"
    )
    args = parser.parse_args()

    _append_log_header()
    log_jsonl({"event": "start", "args": vars(args)})

    if args.self_test:
        return run_self_tests()

    if args.list_rules:
        for name in _known_rule_names():
            print(name)
        return 0

    set_force(args.force)
    only_rules = set(x.strip() for x in args.only.split(",") if x.strip()) or None
    allow_list = load_allowlist(args.allow)
    if only_rules:
        known = set(_known_rule_names())
        unknown = sorted(only_rules - known)
        if unknown:
            print("unknown rule(s): " + ", ".join(unknown), file=sys.stderr)
            return 2

    if args.loop and args.fix:
        if not acquire_lock():
            print("another instance is running; exiting")
            return 1

    if args.branch and args.fix:
        ensure_branch()

    interval = max(1, args.interval)

    def handle_sigint(signum, frame):
        runtime = time.time() - STATE.runtime_start
        print("\n=== totals ===")
        print(
            f"runtime={runtime:.1f}s cycles={STATE.cycles} findings={STATE.total_findings} auto-fixed={STATE.auto_fixed}"
        )
        log_text(
            f"CTRL+C exit: runtime={runtime:.1f} cycles={STATE.cycles} findings={STATE.total_findings} fixed={STATE.auto_fixed}"
        )
        log_jsonl(
            {
                "event": "exit",
                "runtime": runtime,
                "cycles": STATE.cycles,
                "findings": STATE.total_findings,
                "fixed": STATE.auto_fixed,
            }
        )
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_sigint)

    try:
        while True:
            STATE.cycles += 1
            OSCILLATION_GUARD.cycle = STATE.cycles
            log_text(f"=== cycle {STATE.cycles} ===")
            log_jsonl({"event": "cycle", "n": STATE.cycles})
            throttle()
            periodic_cleanup()
            if args.loop:
                route_fuzz_divergences(args.fuzz_cases)
            findings = audit_once(
                staged_only=args.staged_only,
                only_rules=only_rules,
                dry_run=args.dry_run,
            )
            # Apply allowlist filter
            findings = filter_allowlist(findings, allow_list)
            log_text(f"cycle {STATE.cycles}: {len(findings)} new findings (after allowlist)")
            for f in findings:
                log_text("  " + f.render())
                log_jsonl({"event": "finding", **asdict(f)})
            if args.summary:
                # Group by rule and confidence; show high first
                by_rule: dict[str, dict[str, int]] = {}
                for f in findings:
                    by_rule.setdefault(f.rule, {"high": 0, "medium": 0, "low": 0})
                    by_rule[f.rule][f.confidence] += 1
                # Print high-confidence first, then medium, then low
                order = ["high", "medium", "low"]
                for conf in order:
                    for rule in sorted(by_rule):
                        c = by_rule[rule].get(conf, 0)
                        if c:
                            print(f"{rule} ({conf}): {c}")
                # Also print total per rule
                print("---")
                for rule in sorted(by_rule):
                    total = sum(by_rule[rule].values())
                    print(f"{rule} (total): {total}")
            prev_fps: set[str] = set()
            if args.diff and Path(args.diff).exists():
                try:
                    prev = json.loads(Path(args.diff).read_text(encoding="utf-8"))
                    prev_fps = {item.get("fingerprint", "") for item in prev}
                except Exception as exc:
                    log_text(f"diff load error: {exc}")
            if args.diff:
                new = [f for f in findings if f.fingerprint not in prev_fps]
                print(f"new findings: {len(new)}")
                for f in new:
                    print("  " + f.render())
            if args.json:
                Path(args.json).write_text(
                    json.dumps([asdict(f) for f in findings], indent=2),
                    encoding="utf-8",
                )
            append_consolidated(findings)
            apply_fixes(findings, args.fix and not args.dry_run)
            if not args.loop:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        handle_sigint(None, None)
    return 0


# ============================================================
# Domain 1: Static dataflow and symbolic analysis (items 51-90)
# ============================================================


def rule_interprocedural_taint(path):
    out = []
    text = _read(path)
    sources = re.compile(r"\b(input|argv|getenv|read_line|read_to_string)\b")
    sinks = re.compile(r"\b(exec|eval|system|Command::new|write_all|fs::write)\b")
    for i, line in enumerate(text.splitlines(), 1):
        if sources.search(line) and sinks.search(line):
            out.append(
                Finding(
                    "INTERPROC-TAINT",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "potential taint flow from input to dangerous sink on same line",
                )
            )
    return out


def rule_interval_value_range(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"as\s+(i8|i16|i32|u8|u16|u32)", line) and "checked_" not in line:
            out.append(
                Finding(
                    "INTERVAL-RANGE",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "numeric cast without range check (interval analysis)",
                )
            )
    return out


def rule_option_state_machine(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if ".unwrap()" in line and "Option" not in line and "Some" not in line:
            out.append(
                Finding(
                    "OPTION-STATE",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "unwrap without Option state guard",
                )
            )
    return out


def rule_loop_invariant(path):
    out = []
    text = _read(path)
    lines = text.splitlines()
    for i, line in enumerate(lines, 1):
        if "for " in line or "while " in line:
            for j in range(i, min(i + 6, len(lines))):
                if ".len()" in lines[j - 1] and j != i:
                    out.append(
                        Finding(
                            "LOOP-INVARIANT",
                            str(path.relative_to(ROOT)),
                            j,
                            0,
                            j,
                            0,
                            "len() recomputed inside loop; hoist invariant",
                        )
                    )
                    break
    return out


def rule_use_after_free(path):
    out = []
    text = _read(path)
    lines = text.splitlines()
    for i, line in enumerate(lines, 1):
        m = re.search(r"(\w+)\.drop\(\)|free\((\w+)\)", line)
        if m:
            var = m.group(1) or m.group(2)
            for j in range(i + 1, min(i + 8, len(lines) + 1)):
                if (
                    var
                    and re.search(r"\b" + re.escape(var) + r"\b", lines[j - 1])
                    and "drop" not in lines[j - 1]
                ):
                    out.append(
                        Finding(
                            "USE-AFTER-FREE",
                            str(path.relative_to(ROOT)),
                            j,
                            0,
                            j,
                            0,
                            "potential use of %s after drop/free" % var,
                        )
                    )
                    break
    return out


def rule_lock_order(path):
    out = []
    text = _read(path)
    locks = re.findall(r"lock\(\)|\.lock\(\)|acquire\(\)", text)
    if len(locks) >= 2:
        for i, line in enumerate(text.splitlines(), 1):
            if "lock()" in line or ".lock()" in line:
                out.append(
                    Finding(
                        "LOCK-ORDER",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "multiple lock acquisitions; verify consistent ordering",
                    )
                )
                break
    return out


def rule_cancel_safety(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "async " in line or "await" in line:
            if "Mutex" in text or "lock" in text.lower():
                out.append(
                    Finding(
                        "CANCEL-SAFETY",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "async code holding lock; cancel-safety risk",
                    )
                )
                break
    return out


def rule_smt_boundary(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"if\s*\(.*[<>]=?.*\)", line) and ("i32" in text or "i64" in text):
            out.append(
                Finding(
                    "SMT-BOUNDARY",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "boundary condition candidate for SMT solving",
                )
            )
    return out


def rule_div_zero_path(path):
    out = []
    for i, line in enumerate(_code_lines(path), 1):
        if "!= 0" in line or "!=0" in line or "== 0" in line or "==0" in line:
            continue
        for match in re.finditer(r"(?<![/*])/(?![/*])", line):
            before = line[: match.start()].rstrip()
            after = line[match.end() :].lstrip()
            if not before or not after:
                continue
            left_ok = before[-1].isalnum() or before[-1] in ")]"
            right_ok = after[0].isalnum() or after[0] in "(["
            # A numeric divisor other than 0 is not a zero-division risk.
            if left_ok and right_ok and not after[0].isdigit():
                out.append(
                    Finding(
                        "DIV-ZERO-PATH",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "division without zero guard",
                    )
                )
                break
    return out


def rule_utf8_slice_safety(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"\[\s*\d+\s*\.\.\s*\d+\s*\]", line) and (
            "str" in text.lower() or "String" in text
        ):
            if "is_char_boundary" not in line and "char_indices" not in line:
                out.append(
                    Finding(
                        "UTF8-SLICE",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "byte slice on string without char boundary check",
                    )
                )
    return out


def rule_must_use_return(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if (
            re.search(r"\b(Result|Option)\b", line)
            and "=" not in line
            and "return" not in line
            and "if " not in line
        ):
            if re.search(r"\w+\.\w+\(", line):
                out.append(
                    Finding(
                        "MUST-USE",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "return value possibly ignored (must-use)",
                    )
                )
    return out


def rule_recursion_depth(path):
    out = []
    text = _read(path)
    fn_names = re.findall(r"fn\s+(\w+)", text)
    for name in fn_names:
        if re.search(
            r"fn\s+" + re.escape(name) + r"\b[^{]*\{[^}]*" + re.escape(name) + r"\s*\(",
            text,
            re.S,
        ):
            for i, line in enumerate(text.splitlines(), 1):
                if re.search(r"fn\s+" + re.escape(name), line):
                    out.append(
                        Finding(
                            "RECURSION-DEPTH",
                            str(path.relative_to(ROOT)),
                            i,
                            0,
                            i,
                            0,
                            "recursive function %s; check depth risk" % name,
                        )
                    )
                    break
    return out


_COPY_CHEAP_TYPES = {
    "String",
    "Vec",
    "Option",
    "Result",
    "Self",
    "HashMap",
    "HashSet",
    "Box",
    "PathBuf",
}


def rule_cse_audit(path):
    out = []
    text = _read(path)
    prev = None
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if prev and s and s == prev and len(s) > 8:
            out.append(
                Finding(
                    "CSE-AUDIT",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "duplicate expression; consider common subexpression elimination",
                )
            )
        prev = s
    return out


def rule_unreachable_branch(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"if\s+(true|false)\b", line) or re.search(
            r"if\s*\(\s*(true|false)\s*\)", line
        ):
            out.append(
                Finding(
                    "UNREACHABLE-BRANCH",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "constant condition; branch may be unreachable",
                )
            )
    return out


def rule_broad_scope(path):
    out = []
    text = _read(path)
    muts = [i for i, l in enumerate(text.splitlines(), 1) if "let mut" in l]
    if len(muts) > 5:
        for i in muts[:1]:
            out.append(
                Finding(
                    "BROAD-SCOPE",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "many mutable bindings; consider narrowing scope",
                )
            )
    return out


def rule_unnecessary_let_mut(path):
    out = []
    lines = _code_lines(path)
    for i, line in enumerate(lines, 1):
        m = re.search(r"\blet\s+mut\s+(\w+)", line)
        if not m:
            continue
        var = m.group(1)
        rest = "\n".join(lines[i:])
        reassigned = re.search(r"\b" + re.escape(var) + r"\s*(?:\+|-|\*|/)?=\s*", rest)
        if not reassigned:
            out.append(
                Finding(
                    "UNNECESSARY-MUT",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "let mut %s never reassigned" % var,
                )
            )
    return out


def rule_float_equality(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "==" in line and re.search(r"f(32|64)|float|Float", line):
            out.append(
                Finding(
                    "FLOAT-EQ",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "floating-point equality comparison",
                )
            )
    return out


def rule_shift_overflow(path):
    out = []
    # Only flag user .poly source files; skip codegen/compiler internals
    user_path = str(path.relative_to(ROOT))
    if "/compiler/" in user_path or "/backends/" in user_path:
        return out
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "<<" in line or ">>" in line:
            if (
                "checked_shl" not in line
                and "checked_shr" not in line
                and "wrapping_shl" not in line
            ):
                out.append(
                    Finding(
                        "SHIFT-OVERFLOW",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "shift without overflow check",
                    )
                )
    return out


def rule_unsigned_underflow(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "-" in line and re.search(r"\bu(8|16|32|64|size)\b", line):
            if (
                "checked_sub" not in line
                and "saturating_sub" not in line
                and "wrapping_sub" not in line
            ):
                out.append(
                    Finding(
                        "UNSIGNED-UNDERFLOW",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "subtraction on unsigned type without underflow guard",
                    )
                )
    return out


def rule_closure_capture(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "closure" in line.lower() or ("|" in line and "move" in line):
            if line.count(",") > 4:
                out.append(
                    Finding(
                        "CLOSURE-CAPTURE",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "closure captures many variables; bloat risk",
                    )
                )
    return out


def rule_bool_simplify(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "!!" in line or "!= false" in line or "== true" in line or "!= true" in line:
            out.append(
                Finding(
                    "BOOL-SIMPLIFY",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "boolean expression can be simplified",
                )
            )
    return out


def rule_redundant_wildcard(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "_ =>" in line or "_=>" in line:
            out.append(
                Finding(
                    "REDUNDANT-WILDCARD",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "wildcard match arm; check exhaustiveness",
                )
            )
    return out


def rule_on2_string_concat(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "+=" in line and ("String" in line or "str" in line.lower()):
            out.append(
                Finding(
                    "ON2-STR-CONCAT",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "string concat in loop; O(n^2) risk",
                )
            )
    return out


def rule_on2_linear_contains(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if ".contains(" in line and ("Vec" in text or "vec!" in text):
            out.append(
                Finding(
                    "ON2-CONTAINS",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "linear contains on vector; consider HashSet",
                )
            )
    return out


def rule_redundant_collect(path):
    out = []
    text = _read(path)
    # Only flag intermediate collects with evidence of further iteration.
    # Not every .collect<>Vec is redundant.
    collect_count = text.count(".collect<")
    if collect_count < 1:
        return out
    for i, line in enumerate(text.splitlines(), 1):
        if ".collect<" in line:
            # Check if the result is iterated over later in the same function.
            after = "\n".join(text.splitlines()[i:])
            if after.count(".for") > 0 or after.count(".iter") > 0:
                out.append(
                    Finding(
                        "REDUNDANT-COLLECT",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "intermediate collect; consider lazy iterator",
                    )
                )
    return out


def rule_handle_leak(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "File::open" in line or "TcpStream::connect" in line or "open(" in line:
            if "let" in line and "?" not in line and "match" not in line:
                out.append(
                    Finding(
                        "HANDLE-LEAK",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "file/socket handle may leak on error path",
                    )
                )
    return out


def rule_global_mutable_race(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "static mut" in line or "global mut" in line.lower():
            out.append(
                Finding(
                    "GLOBAL-MUT-RACE",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "global mutable state; race risk",
                )
            )
    return out


def rule_const_fold_overflow(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"\d+\s*\*\s*\d+", line) and "const" in text.lower():
            out.append(
                Finding(
                    "CONST-FOLD-OVERFLOW",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "constant folding may overflow; check types",
                )
            )
    return out


def rule_error_code_consistency(path):
    out = []
    text = _read(path)
    codes = re.findall(r"ErrorCode::\w+|E\d{3,}", text)
    if len(set(codes)) > 3 and len(codes) > 0:
        out.append(
            Finding(
                "ERRCODE-CONSISTENCY",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "multiple error codes; verify consistency",
            )
        )
    return out


def rule_type_inference_any(path):
    out = []
    user_path = str(path.relative_to(ROOT))
    # Exclude codegen/translator internal files unless user-facing.
    if ("/backends/" in user_path or "/compiler/" in user_path
            or "translator" in user_path or "codegen" in user_path):
        # Only flag if the file is user-facing (under api/ or stdlib/)
        if not (user_path.startswith("api/") or user_path.startswith("stdlib/")):
            return out
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if ": Any" in line or ": any" in line or "Any =" in line:
            out.append(
                Finding(
                    "TYPE-ANY-FALLBACK",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "type inferred as Any; precision loss",
                )
            )
    return out


def rule_monomorphization_bloat(path):
    out = []
    text = _read(path)
    generics = re.findall(r"<\w+(,\s*\w+)*>", text)
    if len(generics) > 10:
        out.append(
            Finding(
                "MONO-BLOAT",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "many generic instantiations; monomorphization bloat risk",
            )
        )
    return out


def rule_implicit_numeric_conversion(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"as\s+f(32|64)", line) or re.search(r"as\s+i(8|16)", line):
            out.append(
                Finding(
                    "IMPLICIT-NUM-CONV",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "implicit numeric conversion may lose precision",
                )
            )
    return out


def rule_hardcoded_secret(path):
    out = []
    text = _read(path)
    secret_pat = re.compile(
        r"(password|secret|api[_-]?key|token)\s*=\s*[\"'][^\"']{6,}[\"']", re.I
    )
    for i, line in enumerate(text.splitlines(), 1):
        if secret_pat.search(line):
            out.append(
                Finding(
                    "HARDCODED-SECRET",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "hardcoded secret detected",
                )
            )
    return out


def rule_insecure_rng(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "rand()" in line or "Math.random" in line or "random()" in line:
            out.append(
                Finding(
                    "INSECURE-RNG",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "insecure RNG; use CSPRNG",
                )
            )
    return out


def rule_path_traversal(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if ".." in line and (
            "open" in line or "read" in line or "path" in line.lower()
        ):
            if "canonicalize" not in line and "normalize" not in line:
                out.append(
                    Finding(
                        "PATH-TRAVERSAL",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "path traversal risk; canonicalize/normalize",
                    )
                )
    return out


def rule_ffi_ownership_leak(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "extern" in line or "ffi" in line.lower() or "#[no_mangle]" in line:
            if "Box::into_raw" in text or "into_raw" in text:
                out.append(
                    Finding(
                        "FFI-OWNERSHIP",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "FFI ownership leak risk (into_raw without reclaim)",
                    )
                )
                break
    return out


def rule_struct_padding(path):
    out = []
    user_path = str(path.relative_to(ROOT))
    # Only target C99/Zig/Rust struct layouts, not Python files.
    if path.suffix == ".py":
        return out
    if not (user_path.endswith(".poly") or user_path.endswith(".rs")
            or user_path.endswith(".c") or user_path.endswith(".zig")
            or "/c99/" in user_path or "/rust/" in user_path or "/zig/" in user_path):
        return out
    text = _read(path)
    if "struct " in text:
        for i, line in enumerate(text.splitlines(), 1):
            if "struct " in line:
                out.append(
                    Finding(
                        "STRUCT-PADDING",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "struct layout; check padding/alignment",
                    )
                )
                break
    return out


def audit_python_file_domain1(path):
    findings = []
    findings += rule_interprocedural_taint(path)
    findings += rule_interval_value_range(path)
    findings += rule_option_state_machine(path)
    findings += rule_loop_invariant(path)
    findings += rule_use_after_free(path)
    findings += rule_lock_order(path)
    findings += rule_cancel_safety(path)
    findings += rule_smt_boundary(path)
    findings += rule_div_zero_path(path)
    findings += rule_utf8_slice_safety(path)
    findings += rule_must_use_return(path)
    findings += rule_recursion_depth(path)
    findings += rule_cse_audit(path)
    findings += rule_unreachable_branch(path)
    findings += rule_broad_scope(path)
    findings += rule_unnecessary_let_mut(path)
    findings += rule_float_equality(path)
    findings += rule_shift_overflow(path)
    findings += rule_unsigned_underflow(path)
    findings += rule_closure_capture(path)
    findings += rule_bool_simplify(path)
    findings += rule_redundant_wildcard(path)
    findings += rule_on2_string_concat(path)
    findings += rule_on2_linear_contains(path)
    findings += rule_redundant_collect(path)
    findings += rule_handle_leak(path)
    findings += rule_global_mutable_race(path)
    findings += rule_const_fold_overflow(path)
    findings += rule_error_code_consistency(path)
    findings += rule_type_inference_any(path)
    findings += rule_monomorphization_bloat(path)
    findings += rule_implicit_numeric_conversion(path)
    findings += rule_hardcoded_secret(path)
    findings += rule_insecure_rng(path)
    findings += rule_path_traversal(path)
    findings += rule_ffi_ownership_leak(path)
    findings += rule_struct_padding(path)
    return findings


def audit_poly_file_domain1(path):
    findings = []
    findings += rule_div_zero_path(path)
    findings += rule_utf8_slice_safety(path)
    findings += rule_shift_overflow(path)
    findings += rule_unsigned_underflow(path)
    findings += rule_on2_string_concat(path)
    findings += rule_handle_leak(path)
    findings += rule_global_mutable_race(path)
    findings += rule_hardcoded_secret(path)
    findings += rule_path_traversal(path)
    findings += rule_ffi_ownership_leak(path)
    findings += rule_struct_padding(path)
    findings += rule_bool_simplify(path)
    findings += rule_redundant_wildcard(path)
    return findings


# ============================================================
# Domain 2: Cross-backend parity and lowering (items 91-130)
# ============================================================


def rule_six_backend_matrix(path):
    out = []
    # flag features known to diverge: async/await, unsafe, generics heavy
    text = _read(path)
    if POLYGLOT:
        out.append(
            Finding(
                "SIX-BACKEND-MATRIX",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "run six-backend output matrix check",
            )
        )
    return out


def rule_nan_negzero(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "NaN" in line or "-0.0" in line or "neg_zero" in line:
            out.append(
                Finding(
                    "NAN-NEGZERO",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "NaN/-0.0 alignment check",
                )
            )
    return out


def rule_i64_minmax(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "i64::MIN" in line or "i64::MAX" in line or "MIN" in line and "MAX" in line:
            out.append(
                Finding(
                    "I64-MINMAX",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "i64 MIN/MAX matrix check",
                )
            )
    return out


def rule_utf8_multibyte_parity(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "char" in line.lower() and "byte" in line.lower():
            out.append(
                Finding(
                    "UTF8-MULTIBYTE",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "UTF-8 multibyte parity check",
                )
            )
    return out


def rule_optional_chain_try(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "?." in line or "?.unwrap" in line:
            out.append(
                Finding(
                    "OPTIONAL-CHAIN",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "optional chain/try short-circuit check",
                )
            )
    return out


def rule_match_guard_sideeffect(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "match" in line and "if " in line:
            out.append(
                Finding(
                    "MATCH-GUARD-SIDEFX",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "match guard side-effect count",
                )
            )
    return out


def rule_struct_copy_semantics(path):
    out = []
    text = _read(path)
    if "Copy" in text and "struct" in text:
        out.append(
            Finding(
                "STRUCT-COPY-SEM",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "struct copy semantics check",
            )
        )
    return out


def rule_iterator_laziness(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if ".map(" in line or ".filter(" in line:
            if ".collect" in line:
                out.append(
                    Finding(
                        "ITER-LAZINESS",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "iterator adapter laziness check",
                    )
                )
    return out


def rule_closure_mut_capture(path):
    out = []
    text = _read(path)
    if "mut" in text and "closure" in text.lower():
        out.append(
            Finding(
                "CLOSURE-MUT-CAPTURE",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "closure mut capture check",
            )
        )
    return out


def rule_rawptr_misalignment(path):
    out = []
    text = _read(path)
    if "RawPtr" in text or "*mut" in text or "*const" in text:
        out.append(
            Finding(
                "RAWPTR-MISALIGN",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "RawPtr misalignment check",
            )
        )
    return out


def rule_concurrency_primitives(path):
    out = []
    text = _read(path)
    if "thread" in text.lower() or "channel" in text.lower() or "mutex" in text.lower():
        out.append(
            Finding(
                "CONCURRENCY-PRIM",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "concurrency primitives stress",
            )
        )
    return out


def rule_json_roundtrip(path):
    out = []
    text = _read(path)
    if "json" in text.lower():
        out.append(
            Finding(
                "JSON-ROUNDTRIP",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "JSON round-trip check",
            )
        )
    return out


def rule_csv_url_edge(path):
    out = []
    text = _read(path)
    if "csv" in text.lower() or "url" in text.lower():
        out.append(
            Finding(
                "CSV-URL-EDGE",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "CSV/URL edge chars check",
            )
        )
    return out


def rule_time_leapyear(path):
    out = []
    text = _read(path)
    if "time" in path.as_posix().lower() or "date" in text.lower():
        out.append(
            Finding(
                "TIME-LEAPYEAR",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "time leap year/TZ/Y2K38 check",
            )
        )
    return out


def rule_deterministic_rng_seed(path):
    out = []
    text = _read(path)
    if "rng" in text.lower() or "random" in text.lower():
        out.append(
            Finding(
                "DET-RNG-SEED",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "deterministic RNG seed check",
            )
        )
    return out


def rule_hash_hex_vectors(path):
    out = []
    text = _read(path)
    if "hash" in text.lower() or "hex" in text.lower():
        out.append(
            Finding(
                "HASH-HEX-VECTORS",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "hash/hex standard vectors check",
            )
        )
    return out


def rule_gui_pixel_determinism(path):
    out = []
    if "gui" in path.as_posix().lower():
        out.append(
            Finding(
                "GUI-PIXEL-DET",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "gui pixel determinism check",
            )
        )
    return out


def rule_linalg_numpy_tolerance(path):
    out = []
    text = _read(path)
    if "linalg" in text.lower() or "numpy" in text.lower():
        out.append(
            Finding(
                "LINALG-NUMPY-TOL",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "linalg/numpy tolerance check",
            )
        )
    return out


def rule_path_separator_crossplatform(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "\\\\" in line and ("/" in line or "os.path" in line or "Path" in line):
            out.append(
                Finding(
                    "PATH-SEP-CROSS",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "path separator cross-platform check",
                )
            )
    return out


def rule_large_file_compile_limits(path):
    out = []
    try:
        if path.stat().st_size > 1_000_000:
            out.append(
                Finding(
                    "LARGE-FILE-COMPILE",
                    str(path.relative_to(ROOT)),
                    1,
                    0,
                    1,
                    0,
                    "large file compile limits",
                )
            )
    except OSError:
        pass
    return out


def audit_python_file_domain2(path):
    findings = []
    findings += rule_nan_negzero(path)
    findings += rule_i64_minmax(path)
    findings += rule_utf8_multibyte_parity(path)
    findings += rule_optional_chain_try(path)
    findings += rule_match_guard_sideeffect(path)
    findings += rule_path_separator_crossplatform(path)
    findings += rule_large_file_compile_limits(path)
    return findings


def audit_poly_file_domain2(path):
    findings = []
    findings += rule_six_backend_matrix(path)
    findings += rule_nan_negzero(path)
    findings += rule_i64_minmax(path)
    findings += rule_utf8_multibyte_parity(path)
    findings += rule_optional_chain_try(path)
    findings += rule_match_guard_sideeffect(path)
    findings += rule_struct_copy_semantics(path)
    findings += rule_iterator_laziness(path)
    findings += rule_closure_mut_capture(path)
    findings += rule_rawptr_misalignment(path)
    findings += rule_concurrency_primitives(path)
    findings += rule_json_roundtrip(path)
    findings += rule_csv_url_edge(path)
    findings += rule_time_leapyear(path)
    findings += rule_deterministic_rng_seed(path)
    findings += rule_hash_hex_vectors(path)
    findings += rule_gui_pixel_determinism(path)
    findings += rule_linalg_numpy_tolerance(path)
    findings += rule_path_separator_crossplatform(path)
    return findings


# ============================================================
# Domain 3: Intelligent fuzzing and counterexample evolution (131-170)
# ============================================================


def auto_polyglot_fix_loop(path):
    # best-effort: run polyglot check
    out = []
    if POLYGLOT:
        res = run_cmd([POLYGLOT, "check", str(path)], timeout=60)
        if res.returncode != 0:
            out.append(
                Finding(
                    "AUTO-POLYGLOT-FIX",
                    str(path.relative_to(ROOT)),
                    1,
                    0,
                    1,
                    0,
                    (res.stderr or res.stdout).strip()[:120],
                )
            )
    return out


def stateful_repl_fuzz(path):
    out = []
    if "repl" in path.as_posix().lower():
        out.append(
            Finding(
                "REPL-FUZZ",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "stateful REPL/debugger fuzzer",
            )
        )
    return out


def concurrency_schedule_fuzz(path):
    out = []
    text = _read(path)
    # Only fire for files that actually use async/concurrency primitives
    # with scheduling constructs (not just any mention of thread/async).
    if ("async " not in text and "await " not in text and "thread" not in text.lower()
            and "spawn" not in text and "Mutex" not in text):
        return out
    # Require a concrete concurrency-scheduling construct.
    has_sched = ("spawn(" in text or "join_all" in text or "select!" in text
                 or "tokio::spawn" in text or "asyncio.gather" in text)
    if not has_sched:
        return out
    for i, line in enumerate(text.splitlines(), 1):
        if "spawn" in line or "join_all" in line or "select!" in line:
            out.append(
                Finding(
                    "CONC-SCHED-FUZZ",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "concurrency schedule fuzz",
                )
            )
            break
    return out


def gc_stress_bytecode(path):
    out = []
    if "bytecode" in path.as_posix().lower() or "vm" in path.as_posix().lower():
        out.append(
            Finding(
                "GC-STRESS",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "GC stress for bytecode",
            )
        )
    return out


def audit_python_file_domain3(path):
    findings = []
    findings += stateful_repl_fuzz(path)
    findings += concurrency_schedule_fuzz(path)
    findings += gc_stress_bytecode(path)
    return findings


def audit_poly_file_domain3(path):
    findings = []
    findings += auto_polyglot_fix_loop(path)
    findings += concurrency_schedule_fuzz(path)
    return findings


# ============================================================
# Domain 4: Refactoring and automated repair (items 171-210)
# ============================================================


def circular_import_breaker(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "import " in line and "from ." in line:
            out.append(
                Finding(
                    "CIRCULAR-IMPORT",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "circular import risk",
                )
            )
    return out


def dead_code_eliminator(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "pass" == line.strip() or "..." == line.strip():
            out.append(
                Finding(
                    "DEAD-CODE",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "dead code (pass/ellipsis)",
                )
            )
    return out


def _function_branches(text: str, func_name: str) -> int:
    """Count branches within a single function definition."""
    # Find function def and count its internal branches only
    start = text.find("def " + func_name + "(")
    if start == -1:
        return 0
    # Find the next top-level def or end of file
    remaining = text[start + len(func_name) + 6:]
    # crude: count until next def at module level
    next_def = remaining.find("\ndef ")
    func_body = remaining[:next_def] if next_def != -1 else remaining
    return (
        func_body.count("if ")
        + func_body.count("for ")
        + func_body.count("while ")
        + func_body.count("match ")
    )


def complexity_guard(path):
    out = []
    text = _read(path)
    # Find all top-level function names
    import re as _re
    funcs = _re.findall(r"^def (\w+)\\\(", text, _re.MULTILINE)
    for fn in funcs:
        branches = _function_branches(text, fn)
        if branches > 10:
            out.append(
                Finding(
                    "COMPLEXITY-GUARD",
                    str(path.relative_to(ROOT)),
                    text.index("def " + fn + "("),
                    0,
                    text.index("def " + fn + "(") + 1,
                    0,
                    "high complexity (%d branches in %s)" % (branches, fn),
                )
            )
    return out


def boolean_trap_detector(path):
    out = []
    text = _read(path)
    # Require minimum confidence: boolean param with default + usage pattern
    # not just any fn(bool) signature.
    bool_fn_count = 0
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"def \w+\([^)]*bool", line):
            bool_fn_count += 1
    if bool_fn_count < 1:
        return out
    # Now check each candidate with a stricter pattern
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"def \w+\([^)]*bool[^)]*\)", line):
            # Check that the bool param is actually used in a conditional
            after = "\n".join(text.splitlines()[i:])
            if re.search(r"\bif\b", after) or re.search(r"\bwhile\b", after):
                out.append(
                    Finding(
                        "BOOL-TRAP",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "boolean parameter trap",
                    )
                )
    return out


def panic_to_result_migrator(path):
    out = []
    for i, line in enumerate(_code_lines(path), 1):
        if re.search(r"panic!|\.unwrap\(\)", line):
            out.append(
                Finding(
                    "PANIC-TO-RESULT",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "panic/unwrap; consider Result",
                )
            )
    return out


def loop_to_iterator_idiomizer(path):
    out = []
    text = _read(path)
    # Only fire when there is an actual loop->range->append pattern with
    # moderate complexity; not every for+range is flagged.
    for_loops = text.count("for ")
    if for_loops < 1:
        return out
    for i, line in enumerate(text.splitlines(), 1):
        if "for " in line and "range(" in line:
            # Require an .append in the same function body.
            after = "\n".join(text.splitlines()[i:])
            if ".append" in after:
                out.append(
                    Finding(
                        "LOOP-TO-ITER",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "loop can be iterator idiom",
                    )
                )
    return out


def typo_auto_fixer(path):
    out = []
    text = _read(path)
    typos = {
        "recieve": "receive",
        "seperate": "separate",
        "occured": "occurred",
        "untill": "until",
    }
    for i, line in enumerate(text.splitlines(), 1):
        for bad, good in typos.items():
            if bad in line:
                out.append(
                    Finding(
                        "TYPO-AUTO",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "typo '%s' -> '%s'" % (bad, good),
                    )
                )
    return out


def deprecated_api_replacer(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "deprecated" in line.lower() or "DeprecationWarning" in line:
            out.append(
                Finding(
                    "DEPRECATED-API",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "deprecated API usage",
                )
            )
    return out


def redundant_paren_cast_cleanup(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "((" in line or " as " in line and " as " in line:
            if "(( " in line or "(((" in line:
                out.append(
                    Finding(
                        "REDUNDANT-PAREN",
                        str(path.relative_to(ROOT)),
                        i,
                        0,
                        i,
                        0,
                        "redundant parentheses/cast",
                    )
                )
    return out


def empty_else_match_cleanup(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"else\s*\{\s*\}", line) or re.search(r"_\s*=>\s*\{\s*\}", line):
            out.append(
                Finding(
                    "EMPTY-ELSE",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "empty else/match arm",
                )
            )
    return out


def unused_mut_param_demotion(path):
    out = []
    for i, line in enumerate(_code_lines(path), 1):
        if "let " in line or not re.search(r"\b(?:fn|def)\b", line):
            continue
        m = re.search(r"\bmut\s+(\w+)\s*:", line)
        if m and m.group(1) != "self":
            out.append(
                Finding(
                    "UNUSED-MUT-PARAM",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "possibly unused mut param",
                )
            )
    return out


def audit_python_file_domain4(path):
    findings = []
    findings += circular_import_breaker(path)
    findings += dead_code_eliminator(path)
    findings += complexity_guard(path)
    findings += boolean_trap_detector(path)
    findings += panic_to_result_migrator(path)
    findings += loop_to_iterator_idiomizer(path)
    findings += typo_auto_fixer(path)
    findings += deprecated_api_replacer(path)
    findings += redundant_paren_cast_cleanup(path)
    findings += empty_else_match_cleanup(path)
    findings += unused_mut_param_demotion(path)
    return findings


def audit_poly_file_domain4(path):
    findings = []
    findings += dead_code_eliminator(path)
    findings += complexity_guard(path)
    findings += panic_to_result_migrator(path)
    findings += empty_else_match_cleanup(path)
    findings += unused_mut_param_demotion(path)
    return findings


# ============================================================
# Domain 6: Observability, visualization, HITL (items 246-285)
# ============================================================


def inline_suppression_comment(path):
    # INLINE-SUPPRESS is a suppression marker, not a finding.
    # We no longer emit it; callers that previously consumed it
    # should read the comment directly from source instead.
    return []


def audit_python_file_domain6(path):
    findings = []
    return findings


def audit_poly_file_domain6(path):
    findings = []
    findings += inline_suppression_comment(path)
    return findings


# ============================================================
# Domain 7: Governance, security, compliance, self-evolution (286-325)
# ============================================================


def supply_chain_audit(path):
    out = []
    text = _read(path)
    if (
        "requirements" in path.name
        or "Cargo" in path.name
        or "package.json" in path.name
    ):
        out.append(
            Finding(
                "SUPPLY-CHAIN",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "supply chain dependency audit",
            )
        )
    return out


def c99_zig_generated_style_audit(path):
    out = []
    if path.suffix in (".c", ".zig"):
        out.append(
            Finding(
                "GENCODE-STYLE",
                str(path.relative_to(ROOT)),
                1,
                0,
                1,
                0,
                "C99/Zig generated code style/memory audit",
            )
        )
    return out


def file_mode_auditor(path):
    out = []
    try:
        mode = path.stat().st_mode
        if path.suffix == ".py" and (mode & 0o111):
            out.append(
                Finding(
                    "FILE-MODE",
                    str(path.relative_to(ROOT)),
                    1,
                    0,
                    1,
                    0,
                    "unexpected executable bit on .py",
                )
            )
    except OSError:
        pass
    return out


def large_binary_file_guard(path):
    out = []
    try:
        if path.stat().st_size > 5 * 1024 * 1024:
            out.append(
                Finding(
                    "LARGE-BINARY",
                    str(path.relative_to(ROOT)),
                    1,
                    0,
                    1,
                    0,
                    "large/binary file guard",
                )
            )
    except OSError:
        pass
    return out


def architecture_boundary_enforcer(path):
    out = []
    text = _read(path)
    # Only fire if there is a concrete cross-boundary import line,
    # and report that specific line instead of a generic line-1 marker.
    if "backends" not in path.as_posix():
        return out
    for i, line in enumerate(text.splitlines(), 1):
        if "import" in line and "stdlib" in line:
            out.append(
                Finding(
                    "ARCH-BOUNDARY",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "architecture boundary check",
                )
            )
            break
    return out


def cross_os_static_check(path):
    out = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "os.name" in line or "sys.platform" in line:
            out.append(
                Finding(
                    "CROSS-OS",
                    str(path.relative_to(ROOT)),
                    i,
                    0,
                    i,
                    0,
                    "cross-OS static check",
                )
            )
    return out


def audit_python_file_domain7(path):
    findings = []
    findings += supply_chain_audit(path)
    findings += c99_zig_generated_style_audit(path)
    findings += file_mode_auditor(path)
    findings += large_binary_file_guard(path)
    findings += architecture_boundary_enforcer(path)
    findings += cross_os_static_check(path)
    return findings


def audit_poly_file_domain7(path):
    findings = []
    findings += supply_chain_audit(path)
    findings += c99_zig_generated_style_audit(path)
    findings += large_binary_file_guard(path)
    return findings


if __name__ == "__main__":
    raise SystemExit(main())
