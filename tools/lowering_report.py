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
    emit_records = "--emit-records" in argv
    out = _option(argv, "--out")
    paths = [
        arg
        for index, arg in enumerate(argv)
        if not arg.startswith("--") and (index == 0 or argv[index - 1] not in {"--out"})
    ]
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
    drifting = [report for report in reports if report.drifts]
    if emit_records:
        blocks = "\n".join(lowering_diff.bug_record_text(item) for item in drifting)
        if out:
            target = Path(out)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(blocks, encoding="utf-8")
            print(f"lowering-report: wrote {len(drifting)} record(s) to {out}")
        elif blocks:
            print(blocks)
    return 1 if drifting else 0


def _option(argv: list[str], name: str) -> str | None:
    """The value of `--name value` or `--name=value`, or None."""
    for index, arg in enumerate(argv):
        if arg == name and index + 1 < len(argv):
            return argv[index + 1]
        if arg.startswith(f"{name}="):
            return arg.split("=", 1)[1]
    return None


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
