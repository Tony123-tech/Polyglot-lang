"""Run the three-way lowering report over every canonical case.

Usage:
    python tools/lowering_report.py                 # tests/cases/lowering/*.poly
    python tools/lowering_report.py path.poly ...   # named files
    python tools/lowering_report.py --json

Exit code 1 means at least one feature drifted on at least one lane, so the
target can be a gate; the per-feature table stays on stdout either way.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import lowering_diff

CASES = Path(__file__).resolve().parent.parent / "tests" / "cases" / "lowering"
ALLOWLIST = Path(__file__).resolve().parent.parent / "lowering_allowlist.toml"


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    paths = [arg for arg in argv if not arg.startswith("--")]
    if not paths:
        paths = sorted(str(path) for path in CASES.glob("*.poly"))
    if not paths:
        print("error: no lowering cases to report on", file=sys.stderr)
        return 2

    reports = [lowering_diff.diff(path, allowlist=ALLOWLIST) for path in paths]
    if as_json:
        print(
            json.dumps(
                {
                    "reports": [
                        {
                            "path": report.path,
                            "rows": [row.as_dict() for row in report.rows],
                            "drift": len(report.drifts),
                        }
                        for report in reports
                    ],
                    "drift": sum(len(report.drifts) for report in reports),
                },
                indent=2,
            )
        )
    else:
        for report in reports:
            print(f"{report.path}")
            for line in lowering_diff.format_report(report):
                print(f"  {line}")
            print()
    return 1 if any(report.drifts for report in reports) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
