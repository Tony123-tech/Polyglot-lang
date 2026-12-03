"""Fail when pytest skips a test that is not on the reviewed allowlist.

The baseline in README/SPEC records only the number of skipped tests, so a
feature regression could be hidden by adding ``pytest.skip`` and adjusting the
number. This gate runs the default suite through a tiny pytest plugin, records
every skipped node id and reason, and compares them with
``tools/expected-skips.json``. Platform-only suites are excluded by marker
(``jit``/``integration``), so the default allowlist is intentionally empty on
every host.

Usage:
    python tools/check_skips.py
    python tools/check_skips.py --update   # after reviewing a deliberate skip
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

ALLOWLIST = Path(__file__).with_name("expected-skips.json")


@dataclass(frozen=True, order=True)
class SkipRecord:
    nodeid: str
    reason: str

    def as_json(self) -> dict[str, str]:
        return {"nodeid": self.nodeid, "reason": self.reason}


def _skip_reason(report: pytest.TestReport) -> str:
    longrepr = report.longrepr
    if isinstance(longrepr, tuple) and len(longrepr) >= 3:
        return str(longrepr[2]).strip()
    return str(longrepr).strip()


class _SkipRecorder:
    def __init__(self) -> None:
        self.records: list[SkipRecord] = []

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.skipped:
            self.records.append(SkipRecord(report.nodeid, _skip_reason(report)))


def normalize(records: list[SkipRecord]) -> list[SkipRecord]:
    return sorted(set(records))


def compare_skips(
    actual: list[SkipRecord], expected: list[SkipRecord]
) -> tuple[list[SkipRecord], list[SkipRecord]]:
    actual_set = set(actual)
    expected_set = set(expected)
    return sorted(actual_set - expected_set), sorted(expected_set - actual_set)


def load_allowlist(path: Path = ALLOWLIST) -> list[SkipRecord]:
    if not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    return normalize(
        [SkipRecord(str(item["nodeid"]), str(item["reason"])) for item in raw]
    )


def write_allowlist(records: list[SkipRecord], path: Path = ALLOWLIST) -> None:
    payload = [record.as_json() for record in normalize(records)]
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _github_note(message: str, *, error: bool = False) -> None:
    """Mirror a gate failure into a public Actions annotation and summary."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    print(f"::{'error' if error else 'notice'}::{message}", file=sys.stderr)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary and error:
        from pathlib import Path

        with Path(summary).open("a", encoding="utf-8") as handle:
            handle.write(f"\n**Skip gate:** {message}\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--update",
        action="store_true",
        help="write the observed skips to the allowlist instead of enforcing it",
    )
    args = parser.parse_args(argv)

    recorder = _SkipRecorder()
    pytest_status = pytest.main(["-q", "--tb=short"], plugins=[recorder])
    actual = normalize(recorder.records)

    if args.update:
        write_allowlist(actual)
        print(f"skip gate: wrote {len(actual)} reviewed skip(s) to {ALLOWLIST}")
        return int(pytest_status)

    expected = load_allowlist()
    unexpected, stale = compare_skips(actual, expected)
    if unexpected:
        print("skip gate: unexpected skipped test(s):", file=sys.stderr)
        for record in unexpected:
            print(f"  {record.nodeid}: {record.reason}", file=sys.stderr)
            _github_note(
                f"unexpected skip: {record.nodeid}: {record.reason}", error=True
            )
    if stale:
        print("skip gate: allowlist entries that no longer skip:", file=sys.stderr)
        for record in stale:
            print(f"  {record.nodeid}: {record.reason}", file=sys.stderr)
    if unexpected or stale:
        print(
            "skip gate: review the change, then run "
            "`python tools/check_skips.py --update`",
            file=sys.stderr,
        )
        return 1
    print(f"skip gate: {len(actual)} reviewed skip(s)")
    return int(pytest_status)


if __name__ == "__main__":
    raise SystemExit(main())
