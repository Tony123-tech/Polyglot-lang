"""`report.md` is one page for the whole campaign, not the last run.

A run used to overwrite the page, so a 100,000-case campaign could only be read
one batch at a time. The page now merges: every run appends a section, the
totals cover all of them, and the run list says which batch added what. These
tests pin the merge, the deduplication of fingerprints, and the two escape
hatches (`--report-overwrite`, `--no-append-report`).
"""

from __future__ import annotations

import json
from pathlib import Path

from tools import fuzz_report, fuzz_state


def _cache(covered: int, known: int) -> fuzz_state.Cache:
    cache = fuzz_state.Cache()
    for index in range(known):
        target = fuzz_state.Target(key=f"label:{index}")
        if index < covered:
            target.state = fuzz_state.COVERED
        cache.targets[target.key] = target
    return cache


def _stats(cases: int, mode: str = "fast", bug: str = "") -> fuzz_report.RunStats:
    stats = fuzz_report.RunStats(mode=mode, cases=cases, seconds=10.0)
    stats.statuses["agree"] = cases
    if bug:
        stats.bugs.append(
            {
                "fingerprint": bug,
                "kind": "reference_divergence",
                "feature": "control_flow",
                "layer": 1,
                "detail": "reference raised TypeError; lane returned None",
                "name": "nested_blocks",
                "index": 16,
                "mutations": ["wrap_block"],
                "path": "build/fuzz/cases/repro",
            }
        )
    return stats


def test_two_runs_share_one_page(tmp_path: Path) -> None:
    cache = _cache(covered=3, known=10)
    fuzz_report.write(cache, _stats(100, "fast"), tmp_path)
    fuzz_report.write(cache, _stats(250, "explore"), tmp_path)
    page = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert page.startswith("# Fuzz reports")
    assert "## Run 1" in page and "## Run 2" in page
    assert "| 2 | 350 |" in page
    assert "`explore`" in page and "`fast`" in page
    # newest section first, and each keeps its own detail
    assert page.index("## Run 2") < page.index("## Run 1")
    assert page.count("## Statuses") == 2


def test_a_fingerprint_is_counted_once_across_runs(tmp_path: Path) -> None:
    cache = _cache(covered=1, known=4)
    fuzz_report.write(cache, _stats(10, bug="abcdef123456"), tmp_path)
    fuzz_report.write(cache, _stats(10, bug="abcdef123456"), tmp_path)
    page = (tmp_path / "report.md").read_text(encoding="utf-8")
    totals = page.split("## Totals", 1)[1].split("## Runs", 1)[0]
    assert "| 1 |" in totals  # one distinct bug, not two rows


def test_overwrite_starts_a_fresh_page_and_keeps_the_old_one(tmp_path: Path) -> None:
    cache = _cache(covered=2, known=5)
    fuzz_report.write(cache, _stats(10), tmp_path)
    fuzz_report.write(cache, _stats(20), tmp_path, append=False)
    page = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "## Run 1" in page and "## Run 2" not in page
    assert (tmp_path / "report.md.bak").is_file()


def test_a_page_without_a_run_list_is_kept_not_parsed(tmp_path: Path) -> None:
    """A page an older compiler wrote cannot be merged; it is set aside."""
    (tmp_path / "report.md").write_text(
        "# Fast fuzzer report\n\nold\n", encoding="utf-8"
    )
    fuzz_report.write(_cache(covered=0, known=1), _stats(1), tmp_path)
    page = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert page.startswith("# Fuzz reports")
    assert "could not be merged" in page
    assert (
        (tmp_path / "report.md.bak")
        .read_text(encoding="utf-8")
        .startswith("# Fast fuzzer report")
    )


def test_a_corrupt_run_list_starts_a_new_page(tmp_path: Path) -> None:
    (tmp_path / fuzz_report.RUNS_FILE).write_text("{not json", encoding="utf-8")
    fuzz_report.write(_cache(covered=0, known=1), _stats(5), tmp_path)
    page = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "## Run 1" in page
    assert "unreadable" in page


def test_no_page_still_writes_the_numbers_the_next_run_reads(tmp_path: Path) -> None:
    fuzz_report.write(_cache(covered=1, known=2), _stats(7), tmp_path, page=False)
    assert not (tmp_path / "report.md").exists()
    assert (tmp_path / "stats.json").is_file()
    assert (tmp_path / "walls.json").is_file()


def test_old_runs_keep_their_row_and_lose_only_their_prose(tmp_path: Path) -> None:
    cache = _cache(covered=1, known=3)
    for index in range(fuzz_report.DETAIL_RUNS + 2):
        fuzz_report.write(cache, _stats(10 + index), tmp_path)
    runs = json.loads((tmp_path / fuzz_report.RUNS_FILE).read_text(encoding="utf-8"))
    rows = runs["runs"]
    assert len(rows) == fuzz_report.DETAIL_RUNS + 2
    assert rows[0]["body"] == ""
    assert rows[-1]["body"]
    page = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "## Run 1 —" in page
    assert "its numbers stay in the tables above" in page


def test_an_emit_run_says_what_the_other_lane_answered(tmp_path: Path) -> None:
    """Emit-only coverage has to be visible, or the gap reads as zero work."""
    cache = _cache(covered=2, known=4)
    stats = _stats(20, "explore")
    stats.emit_cases = 10
    stats.emit_outcomes = {"c99: ok": 6, "c99: refused": 4}
    fuzz_report.write(cache, stats, tmp_path)
    page = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "10 cases asked another lane to lower the program" in page
    assert "c99: ok 6" in page and "c99: refused 4" in page
    assert "not as a comparison" in page


def test_a_run_without_emit_says_nothing_about_it(tmp_path: Path) -> None:
    cache = _cache(covered=2, known=4)
    fuzz_report.write(cache, _stats(5), tmp_path)
    page = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "asked another lane" not in page
