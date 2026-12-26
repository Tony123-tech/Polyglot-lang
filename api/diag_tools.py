"""Small helpers behind diagnostic baselines, ignores and changed-file checks."""

from __future__ import annotations

import fnmatch
import json
import subprocess
from pathlib import Path
from typing import Any

DEFAULT_BASELINE = ".polyglot-baseline.json"


def relative_path(path: str | Path | None) -> str | None:
    """Return a path relative to the current directory when possible."""
    if path is None:
        return None
    text = str(path)
    if not text or text.startswith("<"):
        return text
    try:
        return str(Path(text).resolve().relative_to(Path.cwd().resolve()))
    except (OSError, ValueError):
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
