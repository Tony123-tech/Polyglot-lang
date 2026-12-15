"""Reduce fuzz candidates after the run, without spending fuzz budget.

The driver only minimizes while it is still running, capped by ``--minimize-cap``
and charged against the same deadline. A long run therefore leaves some cases
with ``source.poly`` only. This tool walks a run's ``cases/`` tree, re-proves
the fingerprint, delta-debugs each program, and writes ``minimized.poly`` plus
the reduction result in ``manifest.json``.

Usage:
    python tools/fuzz_triage.py build/fuzz/c99_1m/artifacts
    python tools/fuzz_triage.py build/fuzz/c99_1m/artifacts --case <dir>
    python tools/fuzz_triage.py build/fuzz/c99_1m/artifacts --attempts 300 --json

The manifest records the per-case ``deep``/``sanitize`` flags written by the
driver, so the reduction keeps the exact oracle that produced the fingerprint.
An older manifest without those keys is treated as ``--deep --sanitize`` only
when the caller passes those flags.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import fast_fuzz, fuzz_oracles


def _candidate_dirs(root: Path) -> list[Path]:
    """One case directory, a run's ``cases/``, or ``artifacts/`` itself."""
    if (root / "manifest.json").is_file():
        return [root]
    cases = root / "cases"
    if cases.is_dir():
        return sorted(path for path in cases.iterdir() if path.is_dir())
    return sorted(path for path in root.glob("*/manifest.json") if path.is_file())


def _load(case_dir: Path) -> tuple[dict, Path]:
    manifest = json.loads((case_dir / "manifest.json").read_text(encoding="utf-8"))
    source = (case_dir / "source.poly").read_text(encoding="utf-8")
    return manifest, source


def triage(
    case_dir: Path, *, attempts: int, force_deep: bool, force_sanitize: bool
) -> dict:
    """Prove, reduce and record one candidate directory."""
    from tools.fuzz_driver import _minimize

    manifest, source = _load(case_dir)
    fingerprint = str(manifest["fingerprint"])
    feature = str(manifest.get("feature", ""))
    deep = force_deep or bool(manifest.get("deep", False))
    sanitize = force_sanitize or bool(manifest.get("sanitize", False))
    verdict = fuzz_oracles.evaluate(
        0,
        source,
        feature=feature,
        deep=deep,
        sanitize=sanitize,
    )
    if not verdict.fingerprint:
        return {
            "case": str(case_dir),
            "fingerprint": fingerprint,
            "status": "no-fingerprint",
            "detail": verdict.status,
        }
    if verdict.fingerprint != fingerprint:
        return {
            "case": str(case_dir),
            "fingerprint": fingerprint,
            "status": "stale",
            "detail": f"now {verdict.fingerprint} ({verdict.status})",
        }
    reduced = _minimize(
        source,
        fingerprint,
        deep=deep,
        attempts=attempts,
        feature=feature,
        sanitize=sanitize,
    )
    changed = reduced.strip() != source.strip()
    if changed:
        (case_dir / "minimized.poly").write_text(reduced, encoding="utf-8")
    manifest["minimized"] = changed
    manifest["minimized_fingerprint"] = fingerprint
    manifest["minimized_attempts"] = attempts
    (case_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return {
        "case": str(case_dir),
        "fingerprint": fingerprint,
        "status": "reduced" if changed else "unchanged",
        "before": len(source),
        "after": len(reduced),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="a case dir, a run, or artifacts/")
    parser.add_argument("--case", type=Path, help="reduce only this case directory")
    parser.add_argument("--attempts", type=int, default=200)
    parser.add_argument(
        "--deep",
        action="store_true",
        help="force the C99 lane even when the manifest predates the flags",
    )
    parser.add_argument(
        "--sanitize",
        action="store_true",
        help="force ASan/UBSan for the reduction oracle",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    fast_fuzz._init_worker(0)
    targets = [args.case] if args.case else _candidate_dirs(args.path)
    if not targets:
        print(f"no candidate directories under {args.path}", file=sys.stderr)
        return 1
    results = [
        triage(
            case,
            attempts=args.attempts,
            force_deep=args.deep,
            force_sanitize=args.sanitize,
        )
        for case in targets
    ]
    if args.json:
        print(json.dumps(results, indent=2, sort_keys=True))
    else:
        for row in results:
            print(
                f"{row['status']:<14} {row['fingerprint'][:20]:<20} "
                f"{row.get('before', 0):>5} -> {row.get('after', 0):>5}  {row['case']}"
            )
    return (
        1 if any(row["status"] in {"stale", "no-fingerprint"} for row in results) else 0
    )


if __name__ == "__main__":
    raise SystemExit(main())
