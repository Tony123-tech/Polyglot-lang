"""Best-effort checks for the safety rules in the fuzz/test audit.

The scanner is intentionally small. It looks for shell execution, unmarked
``exec``/``eval``, secret-shaped data, and test data that uses real network
locations or public IP addresses. It complements ``check_secrets.py``.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {
    ".git",
    ".venv",
    "build",
    "dist",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
}

ALLOWED_URL_HOSTS = {
    "example.com",
    "example.test",
    "example.invalid",
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "a.test",
    "b.test",
    "x.test",
    "other.test",
    "slow.test",
    "gone.test",
    "api.test",
    "host",
    "x",
    "fake",
    "a",
}
ALLOWED_URL_SUFFIXES = (".test", ".example", ".invalid", ".localhost", ".local")
SECRET_PATTERNS = None

try:
    from tools import check_secrets

    SECRET_PATTERNS = check_secrets.PATTERNS
except ImportError:  # pragma: no cover - import fallback for script execution
    from check_secrets import PATTERNS as SECRET_PATTERNS  # type: ignore

SHELL_RE = re.compile(r"shell\s*=\s*True")
SUBPROCESS_STRING_RE = re.compile(
    r"subprocess\.(?:run|Popen|call|check_output|check_call)\s*\(\s*(?:[\"']|f[\"'])"
)
EXEC_RE = re.compile(r"(?<![.\w\"'`])\b(?:exec|eval)\s*\(")
URL_RE = re.compile(r"https?://(?:[^/@]+@)?([A-Za-z0-9._-]+(?::\d+)?)")


def _is_test_path(path: Path) -> bool:
    return path.suffix == ".py" and "tests" in path.parts


def _allowed_url(host: str) -> bool:
    host = host.split(":", 1)[0].lower()
    if host in ALLOWED_URL_HOSTS:
        return True
    if any(host.endswith(suffix) for suffix in ALLOWED_URL_SUFFIXES):
        return True
    return bool(host.replace(".", "").isdigit())


def _allowed_ip(ip: str) -> bool:
    parts = ip.split(".")
    if len(parts) != 4 or not all(part.isdigit() for part in parts):
        return True
    if ip.startswith(("127.", "0.")):
        return True
    if ip.startswith("10."):
        return True
    if ip.startswith(("192.168.", "192.0.2.")):
        return True
    return bool(ip.startswith(("198.51.100.", "203.0.113.")))


def scan_text(path: Path, text: str) -> list[str]:
    findings: list[str] = []
    in_triple = False
    for line_no, line in enumerate(text.splitlines(), 1):
        if in_triple:
            # Count triple-quote closers to leave string literals.
            if line.count('"""') % 2 or line.count("'''") % 2:
                in_triple = False
            continue
        # Track entry into a triple-quoted string literal.
        if line.count('"""') % 2 or line.count("'''") % 2:
            in_triple = True
            # Still scan the code portion before the opening quotes.
        if SHELL_RE.search(line):
            findings.append(f"{path}:{line_no}: shell=True")
        if SUBPROCESS_STRING_RE.search(line):
            findings.append(f"{path}:{line_no}: subprocess string command")
        if (
            EXEC_RE.search(line)
            and "noqa: S102" not in line
            and "test-only" not in line
        ):
            findings.append(f"{path}:{line_no}: unmarked exec/eval")
        for pattern, label in SECRET_PATTERNS:
            if pattern.search(line):
                findings.append(f"{path}:{line_no}: {label}")
        for match in URL_RE.finditer(line):
            host = match.group(1)
            if not _allowed_url(host):
                findings.append(f"{path}:{line_no}: real URL host {host}")
        for ip_match in re.finditer(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", line):
            ip = ip_match.group(0)
            if not _allowed_ip(ip):
                findings.append(f"{path}:{line_no}: real IP {ip}")
    return findings


def scan_file(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    return scan_text(path.relative_to(ROOT), text)


def scan(paths: list[Path] | None = None) -> list[str]:
    if paths is None:
        paths = []
        for path in (ROOT / "tests").rglob("*.py"):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            paths.append(path)
    findings: list[str] = []
    for path in paths:
        findings.extend(scan_file(path))
    return findings


def main(argv: list[str] | None = None) -> int:
    del argv
    findings = scan()
    for finding in findings:
        print(f"test-safety? {finding}")
    if findings:
        print(f"check_test_safety: {len(findings)} finding(s)", file=sys.stderr)
        return 1
    print("check_test_safety: no findings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# Backwards-friendly aliases.
check = scan
run = main
