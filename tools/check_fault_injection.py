"""Run deterministic allocator-OOM and I/O fault checks over stdlib modules.

Covers ``std:collections``, ``std:algo``, ``std:yaml`` and ``std:io`` on the
reference lane.  All temporary files stay inside a per-run temporary directory
and subprocesses use isolated caches, so the working tree stays clean.

Usage:
    python tools/check_fault_injection.py --smoke
    python tools/check_fault_injection.py
    python tools/check_fault_injection.py --smoke --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.fault_injection.stdlib_faults import render_text, run_fault_suite


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="run the small fixed schedule set suitable for local/CI smoke runs",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = run_fault_suite(smoke=args.smoke)
    if args.json:
        print(json.dumps(report, sort_keys=True, indent=2))
    else:
        print(render_text(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
