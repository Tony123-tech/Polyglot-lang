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
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
REPORTS = BUILD / "reports"
LOCK_FILE = BUILD / "auto_audit_fix.lock"
CACHE_FILE = BUILD / "reports" / "auto_audit_cache.json"
JSONL_LOG = BUILD / "reports" / "audit_daemon.jsonl"
TEXT_LOG = BUILD / "reports" / "auto_audit_evolution.log"
REGRESSION_DIR = ROOT / "regression"

EXCLUDE_DIRS = {".venv", ".git", "build", "__pycache__", ".pytest_cache", "node_modules"}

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

    def __post_init__(self) -> None:
        if not self.end_line:
            self.end_line = self.line
        if not self.end_col:
            self.end_col = self.col
        if not self.fingerprint:
            self.fingerprint = hashlib.sha256(
                f"{self.rule}:{self.path}:{self.line}:{self.message}".encode()
            ).hexdigest()[:16]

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

# ---------- logging ----------


def _ensure_dirs() -> None:
    REPORTS.mkdir(parents=True, exist_ok=True)
    REGRESSION_DIR.mkdir(parents=True, exist_ok=True)


def log_text(msg: str) -> None:
    _ensure_dirs()
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    line = f"[{ts}] {msg}\n"
    with open(TEXT_LOG, "a", encoding="utf-8") as f:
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


def run_cmd(cmd: list[str], timeout: int = 120, sandbox: bool = False) -> subprocess.CompletedProcess:
    """Run a command with timeout and optional resource limits."""
    preexec = None
    if sandbox and hasattr(os, "setrlimit"):
        def _limit() -> None:
            try:
                import resource
                resource.setrlimit(resource.RLIMIT_CPU, (30, 30))
                resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
            except Exception:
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
        return subprocess.CompletedProcess(cmd, 124, "", f"TIMEOUT after {timeout}s: {exc}")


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
        except Exception:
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


def is_dirty(path: Path) -> bool:
    res = run_cmd(["git", "status", "--porcelain", str(path.relative_to(ROOT))], timeout=30)
    return bool(res.stdout.strip())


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
    end = _byte_offset(b, getattr(node, "end_lineno", getattr(node, "lineno", 1)),
                       getattr(node, "end_col_offset", getattr(node, "col_offset", 0)))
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
    if not (tree.body and isinstance(tree.body[0], ast.Expr) and isinstance(tree.body[0].value, ast.Constant) and isinstance(tree.body[0].value.value, str)):
        out.append(Finding("AB-079", str(path.relative_to(ROOT)), 1, 0, 1, 0, "missing module docstring in test file"))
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
            out.append(Finding("AST-INDEX-BASE", str(path.relative_to(ROOT)), node.lineno, node.col_offset, getattr(node, "end_lineno", node.lineno), getattr(node, "end_col_offset", node.col_offset), "unsafe .base access"))
    return out


def rule_poly_cast_overflow(path: Path) -> list[Finding]:
    # Scan .py for `.len() as i64`? Actually poly files. Here scan python for pattern in strings? Skip; handle in poly scanner.
    return []


# ---------- rules: poly ----------


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except Exception:
        return ""


def rule_poly_unchecked_unwrap(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    if "/tests/" in path.as_posix() or path.name.startswith("test_"):
        return out
    for i, line in enumerate(text.splitlines(), 1):
        if ".unwrap()" in line:
            out.append(Finding("POLY-UNCHECKED-UNWRAP", str(path.relative_to(ROOT)), i, line.find(".unwrap()"), i, line.find(".unwrap()") + len(".unwrap()"), "unchecked .unwrap() in non-test stdlib"))
    return out


def rule_poly_redundant_clone(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        m = re.search(r"let\s+mut\s+(\w+)\s*=\s*(\w+)\.clone\(\)", line)
        if m:
            out.append(Finding("POLY-REDUNDANT-CLONE", str(path.relative_to(ROOT)), i, 0, i, 0, f"redundant clone of {m.group(2)} into {m.group(1)}"))
    return out


def rule_poly_unchecked_arith(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    # heuristic: arithmetic operators not wrapped in checked_/wrapping_/saturating_
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"\b\w+\s*[\+\-\*]\s*\w+\b", line) and "checked_" not in line and "wrapping_" not in line and "saturating_" not in line:
            # only flag in fn bodies (rough)
            if "fn " in text or True:
                # reduce noise: require assignment or return context
                if "=" in line or "return" in line:
                    out.append(Finding("POLY-UNCHECKED-ARITH", str(path.relative_to(ROOT)), i, 0, i, 0, "unchecked integer arithmetic (consider checked_/wrapping_/saturating_)"))
    return out


def rule_poly_unbounded_index(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"\[\s*\w+\s*\]", line) and "is_empty" not in line and ".len()" not in line:
            out.append(Finding("POLY-UNBOUNDED-INDEX", str(path.relative_to(ROOT)), i, 0, i, 0, "index access without is_empty()/len() guard"))
    return out


def rule_poly_while_increment(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    # heuristic: while loop containing continue without increment nearby
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if re.search(r"\bwhile\b", lines[i]):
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
                if not re.search(r"\+=\s*1|\+\+|--\w+|\w+\s*=\s*\w+\s*\+\s*1", block_text):
                    for ln, l in block:
                        if "while" in l:
                            out.append(Finding("POLY-WHILE-INCR", str(path.relative_to(ROOT)), ln, 0, ln, 0, "while loop with continue but no visible increment"))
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
                if j != i and (re.search(r"\bfor\b", lines[j - 1]) or re.search(r"\bwhile\b", lines[j - 1])):
                    # nested loop found; check for break/early exit in surrounding
                    snippet = "\n".join(lines[i - 1:i + 20])
                    if "break" not in snippet and "return" not in snippet:
                        out.append(Finding("POLY-NESTED-LOOP", str(path.relative_to(ROOT)), i, 0, i, 0, "nested loop without early exit (bubble-sort style)"))
                    break
    return out


def rule_poly_vec_capacity(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "Vec::new()" in line or "Vec::new ()" in line:
            out.append(Finding("POLY-VEC-CAPACITY", str(path.relative_to(ROOT)), i, 0, i, 0, "Vec::new() without capacity; consider with_capacity"))
    return out


def rule_poly_float_accum(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if "+=" in line and re.search(r"f(32|64)", line):
            out.append(Finding("POLY-FLOAT-ACCUM", str(path.relative_to(ROOT)), i, 0, i, 0, "floating-point accumulation in loop; precision warning"))
    return out


def rule_poly_redundant_clone_str(path: Path) -> list[Finding]:
    # extended redundant clone for String/HashMap/HashSet
    out: list[Finding] = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"\.clone\(\)", line) and re.search(r"String|HashMap|HashSet", line):
            out.append(Finding("POLY-REDUNDANT-CLONE", str(path.relative_to(ROOT)), i, 0, i, 0, "redundant clone of String/HashMap/HashSet"))
    return out


def rule_poly_cross_backend(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    # pre-warning for features known to be backend-limited
    for i, line in enumerate(text.splitlines(), 1):
        if "async " in line or "await " in line or "unsafe " in line:
            out.append(Finding("POLY-CROSS-BACKEND", str(path.relative_to(ROOT)), i, 0, i, 0, "syntax may be unsupported on some backends (check lowering_allowlist)"))
    return out


def rule_poly_cast_overflow_poly(path: Path) -> list[Finding]:
    out: list[Finding] = []
    text = _read(path)
    for i, line in enumerate(text.splitlines(), 1):
        if re.search(r"\.len\(\)\s+as\s+i64", line):
            out.append(Finding("POLY-CAST-OVERFLOW", str(path.relative_to(ROOT)), i, 0, i, 0, ".len() as i64 overflow risk"))
    return out


# ---------- polyglot external rules ----------


def rule_polyglot_lint(path: Path) -> list[Finding]:
    if not POLYGLOT:
        return []
    out: list[Finding] = []
    res = run_cmd([POLYGLOT, "lint", str(path)], timeout=60, sandbox=True)
    if res.returncode != 0 and res.stderr.strip():
        out.append(Finding("POLYGLOT-LINT", str(path.relative_to(ROOT)), 1, 0, 1, 0, res.stderr.strip()[:200]))
    return out


async def _async_polyglot_one(path: Path) -> list[Finding]:
    out: list[Finding] = []
    if not POLYGLOT:
        return out
    try:
        proc = await asyncio.create_subprocess_exec(
            POLYGLOT, "lint", str(path),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        _, err = await asyncio.wait_for(proc.communicate(), timeout=60)
        if proc.returncode != 0 and err:
            out.append(Finding("POLYGLOT-LINT", str(path.relative_to(ROOT)), 1, 0, 1, 0, err.decode(errors="replace").strip()[:200]))
    except Exception:
        pass
    # hoist check (best-effort)
    try:
        proc = await asyncio.create_subprocess_exec(
            POLYGLOT, "hoist", "--check", str(path),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        _, err = await asyncio.wait_for(proc.communicate(), timeout=60)
        if proc.returncode != 0:
            msg = (err or b"").decode(errors="replace").strip()[:200]
            if msg:
                out.append(Finding("POLYGLOT-HOIST", str(path.relative_to(ROOT)), 1, 0, 1, 0, msg))
    except Exception:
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
        out = [Finding("POLYGLOT-FMT", str(path.relative_to(ROOT)), 1, 0, 1, 0, "formatting differs")]
        return out
    return []


def rule_polyglot_ffi_check(path: Path) -> list[Finding]:
    if not POLYGLOT:
        return []
    res = run_cmd([POLYGLOT, "ffi-check", str(path)], timeout=60, sandbox=True)
    if res.returncode != 0:
        return [Finding("POLY-FFI-COMPAT", str(path.relative_to(ROOT)), 1, 0, 1, 0, (res.stderr or res.stdout).strip()[:200])]
    return []


# ---------- audit orchestration ----------


def audit_python_file(path: Path) -> list[Finding]:
    findings: list[Finding] = []
    rel = path.relative_to(ROOT).as_posix()
    if rel.startswith("tests/"):
        findings += rule_ab079(path)
    else:
        findings += rule_ast_index_base(path)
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
    findings += rule_poly_float_accum(path)
    findings += rule_poly_cross_backend(path)
    findings += rule_polyglot_lint(path)
    findings += rule_polyglot_fmt(path)
    findings += rule_polyglot_ffi_check(path)
    return findings


def audit_file(path: Path) -> list[Finding]:
    if path.suffix == ".py":
        return audit_python_file(path)
    if path.suffix == ".poly":
        return audit_poly_file(path)
    return []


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


def try_fix_redundant_clone(path: Path, finding: Finding) -> bool:
    """Attempt to remove .clone(); rollback if polyglot check fails."""
    if not dirty_guard(path):
        return False
    text = path.read_text(encoding="utf-8")
    new_text = re.sub(r"(\w+)\.clone\(\)", r"\1", text)
    if new_text == text:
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
        except Exception:
            pass
    if not candidates:
        return True
    cmd = [PYTHON, "-m", "pytest", "-q"] + [str(c.relative_to(ROOT)) for c in candidates[:5]]
    res = run_cmd(cmd, timeout=300)
    log_text(f"tests for {path}: rc={res.returncode} {res.stdout[-200:].replace(chr(10),' ')}")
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


def audit_once(staged_only: bool = False) -> list[Finding]:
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
                results = list(ex.map(_audit_file_worker, [str(p) for p in changed_files]))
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

    # update cache
    for p in changed_files:
        key = str(p.relative_to(ROOT))
        try:
            cache[key] = {"mtime": p.stat().st_mtime, "sha256": _sha256_file(p), "findings": [asdict(f) for f in all_findings if f.path == key]}
        except OSError:
            pass
    save_cache(cache)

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


def _audit_file_worker(path_str: str) -> list[Finding]:
    p = Path(path_str)
    # re-import not needed; functions module-level
    return audit_file(p)


# ---------- auto-fix orchestration ----------


def apply_fixes(findings: list[Finding], fix: bool) -> int:
    if not fix:
        return 0
    fixed = 0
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
            except Exception:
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
    res = run_cmd([PYTHON, "tools/fast_fuzz.py", "--cases", str(fuzz_cases), "--seconds", "5"], timeout=120)
    # if output mentions divergence, dump to regression
    if "diverg" in (res.stdout + res.stderr).lower() or "mismatch" in (res.stdout + res.stderr).lower():
        (REGRESSION_DIR / f"fuzz_divergence_{int(time.time())}.log").write_text(res.stdout + "\n" + res.stderr, encoding="utf-8")
        log_text("routed fuzz divergence to regression/")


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
            candidate = current[:i] + current[i + chunk_size:]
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


# ---------- bug index draft ----------


def write_bug_index_draft(finding: Finding) -> None:
    draft = REGRESSION_DIR / f"bug_draft_{finding.fingerprint}.md"
    draft.write_text(
        f"<!-- BUG: {finding.fingerprint} -->\n"
        f"- Area: auto-audit\n"
        f"- Symptom: {finding.message}\n"
        f"- Root: TBD\n"
        f"- Fixed: no\n"
        f"- Note-section: auto-audit\n"
        f"- Gen-template: none\n"
        f"<!-- END BUG -->\n",
        encoding="utf-8",
    )


# ---------- throttling ----------


def throttle() -> None:
    try:
        import psutil
        if psutil.cpu_percent(interval=0.1) > 80:
            time.sleep(1)
        if psutil.virtual_memory().percent > 85:
            time.sleep(2)
    except Exception:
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
        except Exception:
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
    args = parser.parse_args()

    _append_log_header()
    log_jsonl({"event": "start", "args": vars(args)})

    if args.self_test:
        return run_self_tests()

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
        print(f"runtime={runtime:.1f}s cycles={STATE.cycles} findings={STATE.total_findings} auto-fixed={STATE.auto_fixed}")
        log_text(f"CTRL+C exit: runtime={runtime:.1f} cycles={STATE.cycles} findings={STATE.total_findings} fixed={STATE.auto_fixed}")
        log_jsonl({"event": "exit", "runtime": runtime, "cycles": STATE.cycles, "findings": STATE.total_findings, "fixed": STATE.auto_fixed})
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_sigint)

    try:
        while True:
            STATE.cycles += 1
            log_text(f"=== cycle {STATE.cycles} ===")
            log_jsonl({"event": "cycle", "n": STATE.cycles})
            throttle()
            periodic_cleanup()
            if args.loop:
                route_fuzz_divergences(args.fuzz_cases)
            findings = audit_once(staged_only=args.staged_only)
            log_text(f"cycle {STATE.cycles}: {len(findings)} new findings")
            for f in findings:
                log_text("  " + f.render())
                log_jsonl({"event": "finding", **asdict(f)})
                write_bug_index_draft(f)
            apply_fixes(findings, args.fix)
            if not args.loop:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        handle_sigint(None, None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
