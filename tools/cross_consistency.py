"""Run the same source through both backends and compare the diagnostic.

A backend that reports a different code, line or column for the same mistake
teaches users to distrust both. This runner does not need a Rust toolchain:
every case here is expected to fail during checking, before cargo runs, so the
native lane answers with the diagnostic it computed. A case that reaches cargo
is reported as unavailable instead of pretending to agree.

Usage:
    python tools/cross_consistency.py
    python tools/cross_consistency.py --verbose
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "tests" / "consistency-cases.json"


def _outcome(backend: str, source: str) -> dict[str, object]:
    """Compile the source and return either its diagnostic or "ok"."""
    sys.path.insert(0, str(ROOT))
    from backends import get_backend
    from compiler.core.lexer import lex
    from compiler.core.parser import parse

    try:
        get_backend(backend, trusted=True).compile(parse(lex(source)))
    except Exception as error:
        text = str(error)
        if "cargo" in text.lower() or isinstance(error, FileNotFoundError):
            return {"status": "unavailable", "detail": type(error).__name__}
        line = getattr(error, "line", None)
        col = getattr(error, "col", None)
        if line is None:
            line = getattr(error, "source_line", None)
        if col is None:
            col = getattr(error, "source_col", None)
        return {
            "status": "error",
            "code": getattr(error, "code", None),
            "line": line,
            "col": col,
            "type": type(error).__name__,
        }
    return {"status": "ok"}


def _compare(python: dict[str, object], native: dict[str, object]) -> str | None:
    if native["status"] == "unavailable":
        return None
    if python["status"] != native["status"]:
        return f"python {python['status']} vs native {native['status']}"
    if python["status"] == "ok":
        return None
    for field in ("code", "line", "col"):
        if python[field] != native[field]:
            return f"{field}: python {python[field]!r} vs native {native[field]!r}"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    # A private cache per run: the runner only needs diagnostics computed during
    # checking, and a shared directory lets a stale manifest from a previous
    # build answer for a case whose source has changed.
    cache_root = tempfile.mkdtemp(prefix="polyglot-cross-")
    os.environ["POLYGLOT_CACHE_DIR"] = cache_root
    try:
        return _run(cases_path=CASES, verbose=args.verbose)
    finally:
        shutil.rmtree(cache_root, ignore_errors=True)


def _run(*, cases_path: Path, verbose: bool) -> int:
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    agreed, unavailable = 0, 0
    mismatches: list[tuple[str, str]] = []
    for case in cases:
        name, source = case["name"], case["source"]
        python = _outcome("python", source)
        native = _outcome("native", source)
        difference = _compare(python, native)
        if case.get("divergence"):
            # A documented capability gap: the case must keep diverging, so a
            # silent "both agree" means a backend changed and the doc did not.
            if difference is None:
                mismatches.append((name, "documented divergence now agrees"))
            else:
                agreed += 1
            continue
        if difference is not None:
            mismatches.append((name, difference))
        elif native["status"] == "unavailable":
            unavailable += 1
        else:
            agreed += 1
        if verbose:
            print(f"  {name:38} python={python} native={native}")

    for name, difference in mismatches:
        print(f"cross-consistency: {name}: {difference}", file=sys.stderr)
    summary = f"cross-consistency: {agreed} of {len(cases)} case(s) agree"
    if unavailable:
        summary += f", {unavailable} unavailable without a Rust toolchain"
    print(summary)
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
