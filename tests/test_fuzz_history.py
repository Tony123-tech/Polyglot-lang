"""The campaign page accumulates, and a run continues where the last one stopped."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools import fuzz_history, fuzz_resume

ROOT = Path(__file__).resolve().parent.parent


def _history() -> fuzz_history.History:
    return fuzz_history.History(compiler_version="0.5.0")


def _batch(cases: int = 100) -> dict[str, object]:
    return {"mode": "fast", "status": "completed", "cases": cases, "seconds": 1.5}


def test_a_first_batch_starts_the_page(tmp_path: Path) -> None:
    history = _history()
    new = fuzz_history.record(
        history,
        _batch(),
        labels={"a": "covered", "b": "uncovered"},
        bugs=[{"fingerprint": "abc", "kind": "lane_refuses", "feature": "loops"}],
        seeds=3,
    )
    assert history.cases == 100
    assert history.seeds == 3
    assert "label a" in new and "label b" in new
    assert "bug abc" in new
    assert fuzz_history.summary_line(history, history.batches[-1]).startswith(
        "report started"
    )
    assert history.coverage() == 0.5


def test_two_batches_add_their_cases_and_keep_one_row_per_bug() -> None:
    history = _history()
    fuzz_history.record(
        history,
        _batch(50000),
        labels={"a": "covered"},
        bugs=[{"fingerprint": "abc", "kind": "lane_refuses", "feature": "loops"}],
        seeds=1,
    )
    fuzz_history.record(
        history,
        _batch(50000),
        labels={"a": "uncovered", "b": "uncovered"},
        bugs=[{"fingerprint": "abc", "kind": "lane_refuses", "feature": "loops"}],
        seeds=2,
    )
    assert history.cases == 100000
    assert len(history.batches) == 2
    assert history.bugs["abc"]["hits"] == 2
    # A label once covered stays covered, even when a later batch missed it.
    assert history.labels["a"] == "covered"
    assert history.coverage() == 0.5


def test_the_page_carries_the_totals_and_the_batch_list() -> None:
    history = _history()
    fuzz_history.record(history, _batch(), labels={"a": "covered"}, bugs=[], seeds=0)
    page = fuzz_history.render(history)
    assert "cases: **100**" in page
    assert "## Batches" in page
    assert "| 1 | completed | fast | 100 | 100 | 1 | 0 |" in page
    assert "## Labels (1)" in page
    assert "# Fuzz campaign" in page


def test_the_page_is_written_atomically_and_backed_up(tmp_path: Path) -> None:
    path = tmp_path / "history.json"
    history = _history()
    fuzz_history.record(history, _batch(), labels={"a": "covered"}, bugs=[], seeds=0)
    page = fuzz_history.save(path, history)
    assert page.is_file()
    first = page.read_text()

    fuzz_history.record(history, _batch(), labels={}, bugs=[], seeds=0)
    fuzz_history.save(path, history)
    assert (tmp_path / "reports.md.bak").read_text() == first
    assert not list(tmp_path.glob("*.tmp"))
    assert fuzz_history.load(path)[0].cases == 200


def test_a_missing_history_is_the_first_batch(tmp_path: Path) -> None:
    history, problem = fuzz_history.load(tmp_path / "none.json")
    assert history is None
    assert problem is None


def test_a_corrupt_or_old_history_is_reported_not_crashed(
    tmp_path: Path,
) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    history, problem = fuzz_history.load(broken)
    assert history is None and "unreadable" in (problem or "")

    old = tmp_path / "old.json"
    old.write_text(json.dumps({"schema": 1, "cases": 5}), encoding="utf-8")
    history, problem = fuzz_history.load(old)
    assert history is None and "schema 1" in (problem or "")


def test_a_batch_with_no_new_findings_says_so() -> None:
    history = _history()
    fuzz_history.record(history, _batch(), labels={"a": "covered"}, bugs=[], seeds=0)
    fuzz_history.record(history, _batch(), labels={"a": "covered"}, bugs=[], seeds=0)
    line = fuzz_history.summary_line(history, history.batches[-1])
    assert "total cases: 200" in line
    assert line.startswith("report appended")
    assert "no new discoveries this batch" in line


def test_the_version_comes_from_pyproject() -> None:
    assert fuzz_history.compiler_version(ROOT) not in {"", "unknown"}


def test_a_resume_state_knows_what_is_left() -> None:
    state = fuzz_resume.ResumeState(
        compiler_version="0.5.0",
        mode="fast",
        cases_target=50000,
        seconds_target=600.0,
        cases_done=30000,
        seconds_done=120.0,
    )
    assert state.remaining_cases() == 20000
    assert state.remaining_seconds() == 480.0
    assert not state.done()


def test_a_spent_budget_is_not_resumed(tmp_path: Path) -> None:
    path = tmp_path / "resume.json"
    fuzz_resume.save(
        path,
        fuzz_resume.ResumeState(cases_target=100, cases_done=100, seconds_target=60.0),
    )
    state, problem = fuzz_resume.load(path)
    assert state is None and "spent" in (problem or "")


def test_a_mode_or_version_change_refuses_the_resume() -> None:
    state = fuzz_resume.ResumeState(
        compiler_version="0.5.0", mode="fast", cases_target=100, seconds_target=60.0
    )
    assert fuzz_resume.incompatible(state, mode="fast", version="0.5.0") is None
    assert "`fast` campaign, not `explore`" in (
        fuzz_resume.incompatible(state, mode="explore", version="0.5.0") or ""
    )
    assert "compiler 0.5.0" in (
        fuzz_resume.incompatible(state, mode="fast", version="0.6.0") or ""
    )


def test_clearing_a_state_answers_whether_there_was_one(tmp_path: Path) -> None:
    path = tmp_path / "resume.json"
    assert fuzz_resume.clear(path) is False
    fuzz_resume.save(path, fuzz_resume.ResumeState(cases_target=10, seconds_target=1.0))
    assert fuzz_resume.clear(path) is True
    assert not path.exists()


def _fuzz(artifacts: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "tools/fuzz.py",
            "--fast",
            "--cases",
            "12",
            "--seconds",
            "60",
            "--workers",
            "1",
            "--artifacts",
            str(artifacts),
            "--state",
            str(artifacts / "state.json"),
            *extra,
        ],
        cwd=str(ROOT),
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )


def test_two_runs_accumulate_on_one_page(tmp_path: Path) -> None:
    first = _fuzz(tmp_path)
    assert first.returncode == 0, first.stderr
    assert "total cases: 12" in first.stdout
    second = _fuzz(tmp_path)
    assert second.returncode == 0, second.stderr
    assert "total cases: 24" in second.stdout
    page = (tmp_path / "reports.md").read_text()
    assert "batches: 2" in page
    assert "cases: **24**" in page


def test_report_reset_keeps_the_corpus_and_the_store(tmp_path: Path) -> None:
    _fuzz(tmp_path)
    reset = subprocess.run(
        [
            sys.executable,
            "tools/fuzz.py",
            "--artifacts",
            str(tmp_path),
            "--report-reset",
        ],
        cwd=str(ROOT),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert reset.returncode == 0
    assert not (tmp_path / "reports.md").exists()
    assert not (tmp_path / "history.json").exists()
    assert (tmp_path / "state.json").exists()


def test_report_summary_prints_without_running(tmp_path: Path) -> None:
    _fuzz(tmp_path)
    summary = subprocess.run(
        [
            sys.executable,
            "tools/fuzz.py",
            "--artifacts",
            str(tmp_path),
            "--report-summary",
        ],
        cwd=str(ROOT),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert summary.returncode == 0
    assert "# Fuzz campaign" in summary.stdout


def test_a_saved_budget_is_resumed_and_then_cleared(tmp_path: Path) -> None:
    fuzz_resume.save(
        tmp_path / "resume.json",
        fuzz_resume.ResumeState(
            compiler_version=fuzz_history.compiler_version(ROOT),
            mode="fast",
            cases_target=12,
            seconds_target=60.0,
            cases_done=4,
            seconds_done=1.0,
        ),
    )
    resumed = _fuzz(tmp_path)
    assert resumed.returncode == 0, resumed.stderr
    assert "resuming a `fast` campaign: 4 of 12 cases done, 8 cases" in resumed.stdout
    # The budget was spent by this run, so there is nothing left to resume.
    assert not (tmp_path / "resume.json").exists()


def test_a_mode_change_is_refused_and_never_forced(tmp_path: Path) -> None:
    fuzz_resume.save(
        tmp_path / "resume.json",
        fuzz_resume.ResumeState(
            compiler_version=fuzz_history.compiler_version(ROOT),
            mode="explore",
            cases_target=100,
            seconds_target=60.0,
        ),
    )
    refused = _fuzz(tmp_path, "--force-append")
    assert "resume refused" in refused.stderr
    assert "`explore` campaign" in refused.stderr
    assert "resuming" not in refused.stdout


def test_a_version_change_is_refused_until_forced(tmp_path: Path) -> None:
    state = fuzz_resume.ResumeState(
        compiler_version="0.0.1-old",
        mode="fast",
        cases_target=12,
        seconds_target=60.0,
        cases_done=4,
        seconds_done=1.0,
    )
    fuzz_resume.save(tmp_path / "resume.json", state)
    refused = _fuzz(tmp_path)
    assert "compiler 0.0.1-old" in refused.stderr
    assert "resuming" not in refused.stdout

    fuzz_resume.save(tmp_path / "resume.json", state)
    forced = _fuzz(tmp_path, "--force-append")
    assert "resuming a `fast` campaign: 4 of 12 cases done" in forced.stdout


def test_clear_resume_state_leaves_the_corpus_alone(tmp_path: Path) -> None:
    fuzz_resume.save(
        tmp_path / "resume.json",
        fuzz_resume.ResumeState(cases_target=100, seconds_target=60.0, cases_done=10),
    )
    cleared = subprocess.run(
        [
            sys.executable,
            "tools/fuzz.py",
            "--artifacts",
            str(tmp_path),
            "--clear-resume-state",
        ],
        cwd=str(ROOT),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert cleared.returncode == 0
    assert "resume state cleared" in cleared.stdout
    assert not (tmp_path / "resume.json").exists()


@pytest.mark.parametrize("flag", ["--report-overwrite", "--no-resume"])
def test_a_fresh_budget_can_be_asked_for(tmp_path: Path, flag: str) -> None:
    fuzz_resume.save(
        tmp_path / "resume.json",
        fuzz_resume.ResumeState(
            compiler_version=fuzz_history.compiler_version(ROOT),
            mode="fast",
            cases_target=1000,
            seconds_target=600.0,
            cases_done=400,
        ),
    )
    fresh = _fuzz(tmp_path, flag)
    assert fresh.returncode == 0, fresh.stderr
    assert "resuming" not in fresh.stdout
