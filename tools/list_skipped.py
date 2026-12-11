"""List every test this host skips, with the reason and the owning lane.

`tools/check_skips.py` answers "did a new skip appear?"; this answers "which
skips are standing right now, and which of them are honest toolchain gaps
rather than unimplemented capability?" The two questions need separate tools
because the gate must stay strict about new skips while a reviewer wants the
full inventory, including the ones the gate tolerates.

Usage:
    python tools/list_skipped.py                    # default lane
    python tools/list_skipped.py --lane slow
    python tools/list_skipped.py --lane all --json build/skips.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_skips import (  # pylint: disable=import-error
    SkipRecord,
    _SkipRecorder,
    split_toolchain_skips,
)

LANES: dict[str, list[str]] = {
    # The default lane excludes the platform-only suites, matching `make test`.
    "default": ["not slow", "not jit", "not integration"],
    "slow": ["slow", "not jit", "not integration"],
    "all": [],
}


def _group(records: list[SkipRecord]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = defaultdict(list)
    for record in records:
        grouped[record.reason or "(no reason given)"].append(record.nodeid)
    return dict(sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0])))


def _print_group(title: str, records: list[SkipRecord]) -> None:
    grouped = _group(records)
    print(f"\n{title}: {len(records)} skip(s)")
    for reason, nodes in grouped.items():
        print(f"  [{len(nodes)}] {reason}")
        for node in nodes:
            print(f"      {node}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lane", choices=sorted(LANES), default="default")
    parser.add_argument("--json", metavar="PATH", help="write the inventory as JSON")
    args = parser.parse_args(argv)

    expression = " and ".join(LANES[args.lane])
    argv_with_markers = ["-q", "--tb=no", "-p", "no:cacheprovider"]
    if expression:
        argv_with_markers += ["-m", expression]
    # A private basetemp: a pytest killed mid-run leaves a FUSE tree under the
    # default location and the next run then fails on FileExistsError.
    argv_with_markers += ["--basetemp", "build/skip-list-tmp"]

    recorder = _SkipRecorder()
    status = pytest.main(argv_with_markers, plugins=[recorder])
    records = sorted(set(recorder.records))

    toolchain, review = split_toolchain_skips(records, recorder.markers)
    _print_group("toolchain gaps (expected on this host)", toolchain)
    _print_group("needs review (capability, not environment)", review)

    by_file = Counter(node.split("::", 1)[0] for node in (r.nodeid for r in records))
    print("\nby file:")
    for path, count in by_file.most_common():
        print(f"  {count:3}  {path}")

    if args.json:
        payload = {
            "lane": args.lane,
            "total": len(records),
            "toolchain": [r.as_json() for r in toolchain],
            "review": [r.as_json() for r in review],
        }
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        print(f"\nlist-skipped: wrote {out}")

    return int(status)


if __name__ == "__main__":
    raise SystemExit(main())
