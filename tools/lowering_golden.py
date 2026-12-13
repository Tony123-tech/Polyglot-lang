"""Golden snapshots for the three-way report.

A snapshot is the report's `--json` payload for one canonical case, stored at
`tests/lowering_canon/<stem>.json`. Two uses:

    python tools/lowering_golden.py            # check every snapshot
    python tools/lowering_golden.py --update   # rewrite them from today's code

`--check` fails on any byte of difference, so a seam that moves shows up as a
reviewable diff rather than as a report nobody re-runs. The files carry no
timestamps and sorted keys, because a snapshot that changes when nothing moved
is noise.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import lowering_diff

ROOT = Path(__file__).resolve().parent.parent
CANON = ROOT / "tests" / "lowering_canon"
CASES = ROOT / "tests" / "cases" / "lowering"


def snapshot(case: Path) -> str:
    """The report for one case, serialized the one way the files are written."""
    report = lowering_diff.diff(str(case))
    return (
        json.dumps(
            {
                "case": case.name,
                "rows": [row.as_dict() for row in report.rows],
                "drift": len(report.drifts),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def cases() -> list[Path]:
    return sorted(CASES.glob("*.poly"))


def main(argv: list[str]) -> int:
    update = "--update" in argv
    CANON.mkdir(parents=True, exist_ok=True)
    stale: list[str] = []
    for case in cases():
        target = CANON / f"{case.stem}.json"
        wanted = snapshot(case)
        if update:
            target.write_text(wanted, encoding="utf-8")
            continue
        if not target.exists():
            stale.append(f"{target.name}: no snapshot")
            continue
        if target.read_text(encoding="utf-8") != wanted:
            stale.append(f"{target.name}: differs from today's report")
    if update:
        print(f"lowering-golden: wrote {len(cases())} snapshot(s)")
        return 0
    if stale:
        for line in stale:
            print(f"lowering-golden: {line}")
        print("lowering-golden: run with --update and read the diff")
        return 1
    print(f"lowering-golden: {len(cases())} snapshot(s) match")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
