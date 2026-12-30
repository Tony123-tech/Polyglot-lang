"""Write a candidate out so that it can be replayed without this driver.

A fingerprint in a JSON file is not a bug report. Each candidate gets a
directory that holds the failing program, the two sides' logs, a manifest that
says which hash and which mutation produced it, a `reproduce.sh` that runs the
same program through the same lanes, and — when the driver was asked to — a
`minimized.poly` produced by shrinking the program while the fingerprint holds.

The minimizer is a plain line, statement and literal delta debugger: it knows
nothing about the language, it only asks the oracle "does this still fail the
same way".
That is enough to turn a 20-line mutation into the three lines that matter, and
it avoids the git-history archaeology that a smarter reducer would need.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import stat
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from api.diag_tools import redact_diagnostic_text
from diagnostics.framework import diag_redact_sensitive_paths

_NUMBER = re.compile(r"(?<![\w.])\d+\b")
_COMMENT = re.compile(r"//.*$")

#: Keep one artifact directory below this size after cleanup.
ARTIFACT_MAX_BYTES = 256 * 1024
MAX_ARTIFACT_BYTES = ARTIFACT_MAX_BYTES
OUTPUT_CAP = 64 * 1024
MAX_OUTPUT_BYTES = OUTPUT_CAP
_CREDENTIAL_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|api[_-]?key|authorization|credential)"
    r"\b(\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


@dataclass
class Case:
    """The provenance of a candidate, written next to the program."""

    fingerprint: str
    kind: str
    name: str
    feature: str
    index: int
    mutations: tuple[str, ...]
    compiler_hash: str
    targets_hash: str
    run: int


def write_case(
    directory: Path,
    source: str,
    verdict: dict,
    case: Case,
    *,
    minimized: str | None = None,
    reproduce: Iterable[str] = (),
) -> Path:
    """Create the case directory and return it."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "source.poly").write_text(
        cap_text(redact_text(source), limit=ARTIFACT_MAX_BYTES), encoding="utf-8"
    )
    (directory / "manifest.json").write_text(
        json.dumps(
            redact(
                {
                    "fingerprint": case.fingerprint,
                    "kind": case.kind,
                    "status": verdict["status"],
                    "layer": verdict["layer"],
                    "detail": verdict["detail"],
                    "seed": case.name,
                    "feature": case.feature,
                    "index": case.index,
                    "mutations": list(case.mutations),
                    "compiler_hash": case.compiler_hash,
                    "targets_hash": case.targets_hash,
                    "run": case.run,
                    "deep": bool(verdict.get("deep", False)),
                    "sanitize": bool(verdict.get("sanitize", False)),
                    "origin": list(verdict.get("origin", ())),
                    "extra": verdict.get("extra", {}),
                }
            ),
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    (directory / "lane.log").write_text(
        cap_text(_side_log(verdict["lane"]), limit=ARTIFACT_MAX_BYTES),
        encoding="utf-8",
    )
    (directory / "reference.log").write_text(
        cap_text(_side_log(verdict["reference"]), limit=ARTIFACT_MAX_BYTES),
        encoding="utf-8",
    )
    if minimized is not None:
        (directory / "minimized.poly").write_text(
            cap_text(redact_text(minimized), limit=ARTIFACT_MAX_BYTES),
            encoding="utf-8",
        )
    script = directory / "reproduce.sh"
    script.write_text(_reproduce_script(directory, reproduce), encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)
    return directory


def redact_text(text: str) -> str:
    """Remove paths, credentials, e-mail addresses and IP addresses from text."""
    if not isinstance(text, str):
        text = str(text)
    text = redact_diagnostic_text(text)
    text = diag_redact_sensitive_paths(text)
    text = _CREDENTIAL_RE.sub(r"\1\2<redacted>", text)
    text = re.sub(r"(?i)\bBearer\s+\S+", "Bearer <redacted>", text)
    text = _EMAIL_RE.sub("<email>", text)
    text = _IPV4_RE.sub("<ip>", text)
    return text


def redact(value: Any) -> Any:
    """Redact strings recursively while preserving JSON-like structure."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {redact(key): redact(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return tuple(redact(item) for item in value)
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def cap_text(text: str, limit: int = ARTIFACT_MAX_BYTES) -> str:
    """Truncate *text* to *limit* bytes, keeping the result readable."""
    if not isinstance(text, str):
        text = str(text)
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= limit:
        return text
    clipped = encoded[: max(0, limit - 32)].decode("utf-8", errors="ignore")
    return clipped + "\n...[truncated]\n"


def cap_output(text: str, limit: int = OUTPUT_CAP) -> str:
    return cap_text(text, limit=limit)


def _side_log(side: dict) -> str:
    lines = [
        f"kind: {redact_text(str(side.get('kind', '')))}",
        f"error_type: {redact_text(str(side.get('error_type', '')))}",
        f"detail: {redact_text(str(side.get('detail', '')))}",
        f"value: {redact_text(str(side.get('value', '')))}",
        "stdout:",
        cap_text(redact_text(str(side.get("stdout", ""))), limit=OUTPUT_CAP),
    ]
    return "\n".join(lines) + "\n"


def _reproduce_script(directory: Path, extra: Iterable[str]) -> str:
    name = (
        "minimized.poly" if (directory / "minimized.poly").exists() else "source.poly"
    )
    lines = [
        "#!/bin/sh",
        "set -eu",
        'cd "$(dirname "$0")"',
        "# A case can be copied anywhere, so find the checkout instead of assuming",
        "# it: walk up looking for api/cli.py, or take REPO= from the environment.",
        'REPO="${REPO:-}"',
        'if [ -z "$REPO" ]; then',
        "  d=$(pwd)",
        '  while [ "$d" != "/" ]; do',
        '    if [ -f "$d/api/cli.py" ]; then REPO="$d"; break; fi',
        '    d=$(dirname "$d")',
        "  done",
        "fi",
        'if [ -z "$REPO" ]; then',
        '  echo "set REPO=/path/to/polyglot-lang: no checkout above $(pwd)" >&2',
        "  exit 1",
        "fi",
        'POLY="${POLY:-$REPO/.venv/bin/python}"',
        'poly() { PYTHONPATH="$REPO" "$POLY" -m api.cli "$@"; }',
        f"poly check {name} || true",
        f"poly run {name} || true",
        f"poly lowering emit {name} --lane python --out lane.py || true",
        f"poly lowering emit {name} --lane c99 --out lane.c || true",
        "if command -v cc >/dev/null 2>&1; then",
        "  cc -std=gnu11 -w lane.c -o lane && ./lane || true",
        "fi",
    ]
    lines.extend(extra)
    return "\n".join(lines) + "\n"


def minimize(
    source: str,
    predicate: Callable[[str], bool],
    *,
    attempts: int = 240,
) -> str:
    """Shrink *source* while ``predicate`` keeps answering true.

    Three passes share one budget: delete contiguous line chunks (largest
    first, then halve), delete one line, and rewrite a single statement or
    expression. Every move keeps the program's shape, so a reduced case still
    reads as the bug it is.
    """
    best = source
    spent = 0

    def still(candidate: str) -> bool:
        nonlocal spent
        if candidate.strip() == best.strip():
            return False
        spent += 1
        try:
            return bool(predicate(candidate))
        except Exception:
            return False

    # Coarse pass: a chunk of lines is the cheapest way to drop a block, and
    # halving it is what finds the one line that mattered without asking about
    # every line twice.
    lines = best.splitlines()
    size = max(1, len(lines) // 2)
    while size >= 1 and spent < attempts:
        index = 0
        while index < len(lines) and spent < attempts:
            candidate_lines = lines[:index] + lines[index + size :]
            if len(candidate_lines) == len(lines):
                break
            candidate = "\n".join(candidate_lines) + "\n"
            if still(candidate):
                best = candidate
                lines = best.splitlines()
                index = 0
                continue
            index += size
        size //= 2

    # Local pass: one line, one statement, one expression, one literal.
    changed = True
    while changed and spent < attempts:
        changed = False
        for candidate in _candidates(best):
            if spent >= attempts:
                break
            if still(candidate):
                best = candidate
                changed = True
                break
    return best


def _statements(line: str) -> list[tuple[str, int, int]]:
    """Split a line on ``;`` outside strings, keeping each piece's offsets."""
    pieces: list[tuple[str, int, int]] = []
    start = 0
    index = 0
    quoted = False
    escaped = False
    while index < len(line):
        char = line[index]
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char == ";":
            pieces.append((line[start : index + 1], start, index + 1))
            start = index + 1
        index += 1
    return pieces


_RHS_LET = re.compile(
    r"^(\s*)(let\s+(?:mut\s+)?[A-Za-z_]\w*\s*(?::[^=]+)?=\s*)(.+);(\s*)$"
)
_RHS_ASSIGN = re.compile(r"^(\s*)([A-Za-z_][\w.\[\]\"]*\s*=\s*)(.+);(\s*)$")
_RHS_RETURN = re.compile(r"^(\s*)(return\s+)(.+);(\s*)$")
_LITERALS = ("0", "1", "true", "false", '""')


def _candidates(source: str) -> Iterable[str]:
    lines = source.splitlines()
    for index in range(len(lines)):
        stripped = lines[index].strip()
        if not stripped or stripped in {"{", "}"}:
            continue
        yield "\n".join(lines[:index] + lines[index + 1 :]) + "\n"
    for index, line in enumerate(lines):
        # One statement from a line that holds several: `a = 1; b = 2;` can
        # keep only half of itself.
        pieces = _statements(line)
        if len(pieces) > 1:
            for piece, start, end in pieces:
                shortened = (line[:start] + line[end:]).rstrip()
                if shortened.strip():
                    yield (
                        "\n".join(lines[:index] + [shortened] + lines[index + 1 :])
                        + "\n"
                    )
        # Replace a whole expression with a literal. The predicate decides
        # whether the type still holds, so a wrong guess costs one attempt.
        for pattern in (_RHS_LET, _RHS_ASSIGN, _RHS_RETURN):
            match = pattern.match(line)
            if match is None:
                continue
            for value in _LITERALS:
                if match.group(3).strip() == value:
                    continue
                rewritten = (
                    match.group(1) + match.group(2) + value + ";" + match.group(4)
                )
                yield (
                    "\n".join(lines[:index] + [rewritten] + lines[index + 1 :]) + "\n"
                )
        code, _, comment = line.partition("//")
        for match in _NUMBER.finditer(code):
            for value in ("0", "1"):
                if match.group() != value:
                    yield (
                        "\n".join(
                            lines[:index]
                            + [code[: match.start()] + value + code[match.end() :]]
                            + lines[index + 1 :]
                        )
                        + "\n"
                    )
        if comment:
            yield "\n".join(lines[:index] + [code.rstrip()] + lines[index + 1 :]) + "\n"


def slug(value: str, limit: int = 48) -> str:
    """A directory-safe fragment for a detail string."""
    text = re.sub(r"[^A-Za-z0-9]+", "-", value).strip("-").lower()
    return text[:limit] or "case"


def source_digest(text: str) -> str:
    """A content hash that ignores trailing space and the final newline.

    Two harvests that differ only in whitespace are the same program: keeping
    both wastes a file read on every later run and gives the mutator the same
    starting point twice.
    """
    normalized = "\n".join(line.rstrip() for line in text.strip().splitlines())
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:16]


def semantic_fingerprint(text: str) -> str:
    """A fingerprint that ignores comments and normalises whitespace.

    Two programs that differ only in comments, blank lines or spacing are the
    same program for corpus purposes: keeping both wastes a file read on every
    later run and gives the mutator the same starting point twice.

    Spacing *inside* a literal is not spacing: `"a  b"` and `"a b"` are two
    different programs, and so are `'\n'` and `' n'`. The normalisation
    therefore stops at the quote, which is why it is a second scan over the
    stripped text instead of `" ".join(text.split())`.
    """
    if not isinstance(text, str):
        text = str(text)
    # Strip comments (line and nested block) while preserving string and char
    # literals, then normalise all whitespace.
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'":
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = text[i]
                out.append(c)
                if c == "\\" and i + 1 < n:
                    out.append(text[i + 1])
                    i += 2
                    continue
                i += 1
                if c == quote:
                    break
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            depth = 1
            while i < n and depth > 0:
                if text[i] == "/" and i + 1 < n and text[i + 1] == "*":
                    depth += 1
                    i += 2
                elif text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    depth -= 1
                    i += 2
                else:
                    i += 1
            continue
        out.append(ch)
        i += 1
    normalized = _collapse_outside_literals("".join(out))
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:16]


def _collapse_outside_literals(text: str) -> str:
    """Collapse runs of whitespace to one space, except inside a literal.

    Inverts the literal rule of `semantic_fingerprint` on purpose: that pass
    keeps literals whole so this one can see where they end.
    """
    pieces: list[str] = []
    index = 0
    pending_space = False
    length = len(text)
    while index < length:
        character = text[index]
        if character in {'"', "'"}:
            if pending_space and pieces:
                pieces.append(" ")
            pending_space = False
            quote = character
            start = index
            index += 1
            while index < length:
                if text[index] == "\\" and index + 1 < length:
                    index += 2
                    continue
                closing = text[index]
                index += 1
                if closing == quote:
                    break
            pieces.append(text[start:index])
            continue
        if character.isspace():
            pending_space = True
            index += 1
            continue
        if pending_space and pieces:
            pieces.append(" ")
        pending_space = False
        pieces.append(character)
        index += 1
    return "".join(pieces)


def _directory_size(directory: Path) -> int:
    total = 0
    for path in directory.rglob("*"):
        if path.is_file():
            try:
                total += path.stat().st_size
            except OSError:
                pass
    return total


def cleanup_artifacts(
    directory: Path,
    *,
    max_bytes: int = ARTIFACT_MAX_BYTES,
    max_cases: int | None = None,
    max_age_days: float | None = None,
) -> int:
    """Remove old or oversized case directories. Return how many were removed."""
    if not directory.is_dir():
        return 0
    now = time.time()
    cases = sorted(
        (path for path in directory.iterdir() if path.is_dir()),
        key=lambda path: path.stat().st_mtime,
    )
    removed = 0
    if max_age_days is not None:
        cutoff = now - max_age_days * 86400
        for path in list(cases):
            try:
                if path.stat().st_mtime < cutoff:
                    shutil.rmtree(path, ignore_errors=True)
                    cases.remove(path)
                    removed += 1
            except OSError:
                pass
    if max_cases is not None:
        while len(cases) > max_cases:
            shutil.rmtree(cases.pop(0), ignore_errors=True)
            removed += 1
    while cases and _directory_size(directory) > max_bytes:
        shutil.rmtree(cases.pop(0), ignore_errors=True)
        removed += 1
    return removed


def prune_artifacts(*args: Any, **kwargs: Any) -> int:
    return cleanup_artifacts(*args, **kwargs)


def trim_artifacts(*args: Any, **kwargs: Any) -> int:
    return cleanup_artifacts(*args, **kwargs)


def cleanup(*args: Any, **kwargs: Any) -> int:
    return cleanup_artifacts(*args, **kwargs)


def prune_duplicates(directory: Path, *, keep: Path | None = None) -> int:
    """Delete byte-identical seeds, keeping the oldest. Returns how many went.

    *keep* survives even when it duplicates an older file, and the older copy is
    removed instead. Without it, a caller that just wrote a seed could have the
    seed deleted under it by the prune, and then read a path that no longer
    exists.
    """
    if not directory.is_dir():
        return 0
    seen: dict[str, Path] = {}
    removed = 0
    for path in sorted(directory.glob("*.poly")):
        try:
            digest = semantic_fingerprint(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        if digest in seen:
            if keep is not None and path == keep:
                seen[digest].unlink(missing_ok=True)
                seen[digest] = path
            else:
                path.unlink(missing_ok=True)
                removed += 1
        else:
            seen[digest] = path
    return removed


def corpus_report(directory: Path) -> dict[str, int]:
    """How healthy the harvested corpus is, as counts a report can print."""
    if not directory.is_dir():
        return {"seeds": 0, "distinct": 0, "duplicates": 0}
    digests: set[str] = set()
    total = 0
    for path in sorted(directory.glob("*.poly")):
        try:
            digests.add(source_digest(path.read_text(encoding="utf-8")))
        except OSError:
            continue
        total += 1
    return {
        "seeds": total,
        "distinct": len(digests),
        "duplicates": total - len(digests),
    }


__all__ = [
    "ARTIFACT_MAX_BYTES",
    "MAX_ARTIFACT_BYTES",
    "MAX_OUTPUT_BYTES",
    "OUTPUT_CAP",
    "Case",
    "cap_output",
    "cap_text",
    "cleanup",
    "cleanup_artifacts",
    "corpus_report",
    "minimize",
    "prune_artifacts",
    "prune_duplicates",
    "redact",
    "redact_text",
    "semantic_fingerprint",
    "slug",
    "source_digest",
    "trim_artifacts",
    "write_case",
]
