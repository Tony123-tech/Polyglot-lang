"""The skip allowlist gate keeps disappeared coverage visible."""

from __future__ import annotations

from tools.check_skips import SkipRecord, compare_skips, normalize


def test_matching_allowlist_passes() -> None:
    record = SkipRecord("tests/test_x.py::test_y", "reviewed reason")
    assert compare_skips([record], [record]) == ([], [])


def test_new_skip_is_unexpected() -> None:
    unexpected, stale = compare_skips(
        [SkipRecord("tests/test_x.py::test_y", "new reason")], []
    )
    assert unexpected
    assert stale == []


def test_stale_allowlist_entry_is_reported() -> None:
    expected = SkipRecord("tests/test_x.py::test_y", "old reason")
    unexpected, stale = compare_skips([], [expected])
    assert unexpected == []
    assert stale == [expected]


def test_normalize_deduplicates_parameterized_skips() -> None:
    record = SkipRecord("tests/test_x.py::test_y[0]", "same reason")
    assert normalize([record, record]) == [record]
