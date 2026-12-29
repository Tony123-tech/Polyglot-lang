"""Small helpers behind diagnostic baselines, ignores and changed-file checks."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

DEFAULT_BASELINE = ".polyglot-baseline.json"

_SENSITIVE_ENV_NAME = re.compile(
    r"(?i)(secret|token|password|passwd|api[_-]?key|credential|auth|private)"
)
#: Values that are switches or log levels rather than credentials. They are also
#: ordinary prose in a diagnostic, and replacing one turned the kind name
#: `false_diag` into `<redacted-env>_diag` on any host that exports a flag set
#: to `false` -- which is most of them.
_INERT_ENV_VALUES = frozenset(
    {
        "auto",
        "default",
        "disabled",
        "enabled",
        "false",
        "info",
        "none",
        "null",
        "off",
        "on",
        "true",
        "warn",
        "warning",
        "error",
        "trace",
        "debug",
        "yes",
        "no",
    }
)
#: A value that is one plain word is prose, not a key, unless it is long enough
#: to be an opaque token (`TOKEN=abcdefghijk` still goes).
_ENV_PLAIN_WORD = re.compile(r"^[A-Za-z][A-Za-z_-]*$")
_PLAIN_WORD_SECRET = 12
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(password|passwd|secret|token|api[_-]?key|authorization|credential)"
    r"\b(\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_ABSOLUTE_PATH = re.compile(
    r"(?<![A-Za-z0-9_./:-])"
    r"((?:/Users|/home|/private|/var|/workspace|/opt|/etc|/usr|/root|/srv|/mnt)"
    r"(?:/[^\s\"'`,;:)\]}]*)?|[A-Za-z]:\\[^\s\"'`,;:)\]}]*)"
)


def relative_path(path: str | Path | None) -> str | None:
    """Return a path relative to the current directory, else its file name."""
    if path is None:
        return None
    text = str(path)
    if not text or text.startswith("<"):
        return text
    candidate = Path(text)
    try:
        return str(candidate.resolve().relative_to(Path.cwd().resolve()))
    except (OSError, ValueError):
        return candidate.name if candidate.is_absolute() else text


def _replace_absolute_path(match: re.Match[str]) -> str:
    raw = match.group(1)
    try:
        return str(Path(raw).resolve().relative_to(Path.cwd().resolve()))
    except (OSError, ValueError):
        return Path(raw).name or "<path>"


def redact_diagnostic_text(text: str) -> str:
    """Remove environment values and credential-shaped text."""
    if not text:
        return text
    preserved: list[tuple[str, str]] = []

    def _stash_resolved(match: re.Match[str]) -> str:
        token = f"__RESOLVED_PATH_{len(preserved)}__"
        preserved.append((token, match.group(0)))
        return token

    text = re.sub(
        r"(resolved path:\s*)(/[^\s\"'`,;:)\]}]+)",
        _stash_resolved,
        text,
    )
    text = _ABSOLUTE_PATH.sub(_replace_absolute_path, text)
    text = _BEARER.sub("Bearer <redacted>", text)
    text = _SECRET_ASSIGNMENT.sub(r"\1\2<redacted>", text)
    for name, value in os.environ.items():
        if not value:
            continue
        sensitive_name = bool(_SENSITIVE_ENV_NAME.search(name))
        if value.lower() in _INERT_ENV_VALUES:
            continue
        if len(value) < 4 or (len(value) < 8 and not sensitive_name):
            continue
        plain_word = _ENV_PLAIN_WORD.match(value) is not None
        if plain_word and (not sensitive_name or len(value) < _PLAIN_WORD_SECRET):
            continue
        if value in text:
            text = text.replace(value, "<redacted-env>")
    for token, original in preserved:
        text = text.replace(token, original)
    return text


def parse_ignore(root: Path | None = None) -> list[tuple[str, str | None]]:
    """Read `.polyglotignore`: each line is `pattern [E0xx]` or `pattern: E0xx`."""
    path = (root or Path.cwd()) / ".polyglotignore"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    rules: list[tuple[str, str | None]] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.replace(":", " ").split()
        pattern = parts[0]
        code = None
        for part in parts[1:]:
            upper = part.upper()
            if len(upper) == 4 and upper.startswith("E") and upper[1:].isdigit():
                code = upper
                break
        rules.append((pattern, code))
    return rules


def is_ignored(
    path: str | Path, code: str | None, rules: list[tuple[str, str | None]]
) -> bool:
    """True when a path/code pair matches one `.polyglotignore` rule."""
    shown = relative_path(path) or str(path)
    name = Path(path).name
    for pattern, ignored_code in rules:
        if ignored_code and ignored_code != (code or "").upper():
            continue
        if fnmatch.fnmatch(shown, pattern) or fnmatch.fnmatch(name, pattern):
            return True
    return False


def diagnostic_key(payload: dict[str, Any], path: str | Path | None = None) -> str:
    """Stable identity used by the baseline file."""
    shown = relative_path(path or payload.get("file") or payload.get("source")) or ""
    return ":".join(
        (
            shown,
            str(payload.get("code") or "ERROR"),
            str(payload.get("line") or 0),
            str(payload.get("col") or 0),
            str(payload.get("message") or "").splitlines()[0][:160],
        )
    )


def load_baseline(path: str | Path | None = None) -> set[str]:
    target = Path(path or DEFAULT_BASELINE)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    if isinstance(data, dict) and isinstance(data.get("keys"), list):
        return {str(item) for item in data["keys"]}
    if isinstance(data, list):
        return {str(item) for item in data}
    return set()


def save_baseline(keys: set[str], path: str | Path | None = None) -> Path:
    target = Path(path or DEFAULT_BASELINE)
    target.write_text(
        json.dumps({"schema_version": 1, "keys": sorted(keys)}, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


def changed_poly_files(ref: str, root: Path | None = None) -> list[str]:
    """Files changed since `ref`, limited to `.poly` paths, via git."""
    result = subprocess.run(
        ["git", "diff", "--name-only", ref, "--", "*.poly"],
        cwd=str(root or Path.cwd()),
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError(result.stderr.strip() or f"git diff {ref} failed")
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def diagnostic_stats(path: str | Path | None = None) -> dict[str, Any]:
    """Aggregate a JSONL diagnostic log (or report an empty history)."""
    import os

    target = Path(path or os.environ.get("POLYGLOT_DIAG_LOG") or "")
    counts: dict[str, int] = {}
    files: dict[str, int] = {}
    total = 0
    if target and target.is_file():
        for raw in target.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                item = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            total += 1
            code = str(item.get("code") or "UNKNOWN")
            counts[code] = counts.get(code, 0) + 1
            source = str(item.get("file") or item.get("source") or "")
            if source:
                files[source] = files.get(source, 0) + 1
    return {
        "schema_version": 1,
        "total": total,
        "codes": sorted(counts.items(), key=lambda item: (-item[1], item[0])),
        "files": sorted(files.items(), key=lambda item: (-item[1], item[0])),
    }
