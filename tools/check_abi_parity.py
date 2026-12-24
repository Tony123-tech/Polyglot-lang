"""Check struct/enum/FFI layout parity across Rust/PyO3, C99, Zig and Python.

Each lane emits a probe for the same declarations.  The C99 probe is compiled
and executed when a C compiler is present; Rust and Zig probes use their
compiler when present and fall back to parsing the generated lane source
otherwise.  Every intentional divergence is listed in the versioned
``tools/abi_parity/suppressions.json`` file, and a stale suppression is a
failure too so a fixed mismatch cannot hide.

All subprocesses run with isolated ``CARGO_TARGET_DIR``, ``ZIG_LOCAL_CACHE_DIR``,
``ZIG_GLOBAL_CACHE_DIR`` and a per-run temporary directory so the working tree
stays clean.

Usage:
    python tools/check_abi_parity.py
    python tools/check_abi_parity.py --smoke
    python tools/check_abi_parity.py --json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.abi_parity.lanes import (
    LaneError,
    c99_lane,
    python_lane,
    rust_lane,
    zig_lane,
)
from tools.abi_parity.layout import (
    Diff,
    apply_suppressions,
    diff_snapshots,
    load_suppressions,
)
from tools.abi_parity.spec import canonical_snapshot

SUPPRESSIONS = Path(__file__).with_name("abi_parity") / "suppressions.json"


def isolate_env(temp_root: Path) -> dict[str, str]:
    """Return a subprocess environment with every build cache redirected."""
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(temp_root / "cargo-target")
    env["ZIG_LOCAL_CACHE_DIR"] = str(temp_root / "zig-local-cache")
    env["ZIG_GLOBAL_CACHE_DIR"] = str(temp_root / "zig-global-cache")
    env["POLYGLOT_CACHE_DIR"] = str(temp_root / "polyglot-cache")
    env["TMPDIR"] = str(temp_root / "tmp")
    env["XDG_CACHE_HOME"] = str(temp_root / "xdg-cache")
    return env


def _suppressed_structs(backend: str, suppressions) -> tuple[str, ...]:
    names = []
    for entry in suppressions:
        if entry.backend != backend:
            continue
        if entry.check.startswith("struct.") and "*" not in entry.check:
            name = entry.check.split(".")[1]
            if "." not in entry.check[len("struct.") + len(name) :]:
                names.append(name)
    return tuple(sorted(names))


def run_check(
    *, smoke: bool = True, compile_probes: bool | None = None
) -> dict[str, Any]:
    if compile_probes is None:
        compile_probes = not smoke
    suppressions = load_suppressions(SUPPRESSIONS)
    expected = canonical_snapshot()
    diffs: list[Diff] = []
    lane_reports: dict[str, Any] = {}
    errors: list[str] = []

    with tempfile.TemporaryDirectory(prefix="polyglot-abi-parity-") as temp_dir:
        temp_root = Path(temp_dir)
        env = isolate_env(temp_root)
        (temp_root / "tmp").mkdir(parents=True, exist_ok=True)

        def record_lane(name: str, result) -> None:
            snapshot = result.snapshot
            lane_diffs = diff_snapshots(expected, snapshot)
            for skipped in snapshot.skipped:
                lane_diffs.append(
                    Diff(
                        snapshot.backend,
                        f"struct.{skipped}",
                        "present",
                        "skipped",
                        f"{snapshot.backend}: {skipped} probe skipped by suppression",
                    )
                )
            diffs.extend(lane_diffs)
            lane_reports[name] = {
                "mode": snapshot.mode,
                "details": list(result.details),
                "notes": list(snapshot.notes),
                "diff_count": len(lane_diffs),
            }

        try:
            record_lane("python", python_lane())
        except LaneError as error:
            errors.append(str(error))
        for name, lane in (
            ("c99", c99_lane),
            ("rust", rust_lane),
            ("zig", zig_lane),
        ):
            skip = _suppressed_structs(name, suppressions)
            try:
                result = lane(
                    workdir=temp_root / name,
                    env=env,
                    skip_structs=skip,
                    compile_probe=compile_probes,
                )
                result.snapshot.skipped.extend(skip)
                record_lane(name, result)
            except LaneError as error:
                errors.append(f"{name}: {error}")

    active, suppressed, stale = apply_suppressions(diffs, suppressions)
    ok = not active and not stale and not errors
    return {
        "ok": ok,
        "smoke": smoke,
        "compile_probes": compile_probes,
        "contract_fingerprint": expected.backend,
        "lanes": lane_reports,
        "errors": errors,
        "active_diffs": [diff.to_dict() for diff in active],
        "suppressed_diffs": [diff.to_dict() for diff in suppressed],
        "stale_suppressions": [entry.to_dict() for entry in stale],
    }


def render_text(report: dict[str, Any]) -> str:
    lines = [
        "ABI layout parity report",
        "=" * 50,
        f"mode: {'smoke' if report['smoke'] else 'full'} "
        f"(probe compilation {'on' if report['compile_probes'] else 'off'})",
    ]
    for name, lane in sorted(report["lanes"].items()):
        lines.append(f"lane {name}: {lane['mode']} - " + "; ".join(lane["details"]))
        for note in lane["notes"]:
            lines.append(f"  note: {note}")
    for error in report["errors"]:
        lines.append(f"ERROR: {error}")
    for diff in report["active_diffs"]:
        lines.append(
            f"MISMATCH [{diff['backend']}] {diff['check']}: "
            f"expected {diff['expected']!r}, got {diff['actual']!r} ({diff['detail']})"
        )
    for entry in report["stale_suppressions"]:
        lines.append(
            f"STALE SUPPRESSION {entry['id']} ({entry['backend']} {entry['check']}) "
            f"matched no mismatch; update {SUPPRESSIONS.relative_to(ROOT)}"
        )
    lines.append(
        f"suppressed: {len(report['suppressed_diffs'])}, "
        f"active mismatches: {len(report['active_diffs'])}, "
        f"stale suppressions: {len(report['stale_suppressions'])}"
    )
    lines.append("RESULT: " + ("CLEAN" if report["ok"] else "FAILED"))
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="skip native probe compilation; use static extraction and the C99 probe only when compiled",
    )
    parser.add_argument(
        "--json", action="store_true", help="emit a machine-readable JSON report"
    )
    parser.add_argument(
        "--compile-probes",
        action="store_true",
        help="force native probe compilation (default unless --smoke)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = run_check(
        smoke=args.smoke,
        compile_probes=True if args.compile_probes else (False if args.smoke else None),
    )
    if args.json:
        print(json.dumps(report, sort_keys=True, indent=2))
    else:
        print(render_text(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
