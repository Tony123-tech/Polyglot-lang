"""The clock a lane gets, and what a timeout is allowed to be called.

A wall-clock budget is a fact about the host as much as about the program, so
these pin the three things that keep it from inventing bugs: the lanes do not
share a floor, the budget follows what the lane has actually measured, and a
timeout carries a name that says which phase of it ran out.
"""

from __future__ import annotations

import json

import pytest

from tools import fuzz_timeouts


def test_a_compile_and_a_run_do_not_share_a_floor() -> None:
    """`cc` on a cold cache is a second; the binary it makes is milliseconds."""
    compile_floor = fuzz_timeouts.lane("c99_compile").floor
    run_floor = fuzz_timeouts.lane("c99_run").floor
    assert compile_floor > run_floor * 5, (compile_floor, run_floor)
    assert (
        fuzz_timeouts.lane("zig_compile").ceiling
        >= fuzz_timeouts.lane("c99_compile").ceiling
    )


def test_an_unmeasured_lane_falls_back_to_its_floor() -> None:
    assert fuzz_timeouts.budget("c99_run") == fuzz_timeouts.lane("c99_run").floor
    assert fuzz_timeouts.budget("python", observed=None, baseline=None) == 0.25


def test_the_budget_follows_this_case_then_the_host() -> None:
    """The measurement wins, the moving average is the fallback, the cap ends it."""
    assert fuzz_timeouts.budget("c99_run", observed=0.5) == 10.0
    assert fuzz_timeouts.budget("c99_run", baseline=0.1) == 2.0
    assert fuzz_timeouts.budget("c99_run", observed=0.5, baseline=0.1) == 10.0
    # 100 s of measured baseline cannot buy a 2000 s run: the ceiling is a policy.
    assert fuzz_timeouts.budget("c99_run", observed=100.0) == 30.0


def test_a_timeout_is_named_for_the_phase_that_ran_out() -> None:
    assert fuzz_timeouts.confirmed_kind("c99_compile") == "timeout_compile"
    assert fuzz_timeouts.confirmed_kind("zig_compile") == "timeout_compile"
    assert fuzz_timeouts.confirmed_kind("c99_run") == "true_infinite_loop"
    assert fuzz_timeouts.confirmed_kind("python") == "lane_hang"


def test_an_unknown_lane_is_a_programming_error_not_a_default() -> None:
    with pytest.raises(ValueError):
        fuzz_timeouts.lane("c103")


def test_samples_fold_into_a_per_lane_moving_average(tmp_path) -> None:
    """One slow compile must not inflate the clock the Python lane gets."""
    fuzz_timeouts.record_sample(tmp_path, "c99_run", 0.4)
    fuzz_timeouts.record_sample(tmp_path, "c99_run", 0.6)
    fuzz_timeouts.record_sample(tmp_path, "c99_compile", 5.0)
    known = fuzz_timeouts.fold_samples(tmp_path, alpha=0.5)
    assert known["c99_run"] == pytest.approx(0.5)
    assert known["c99_compile"] == pytest.approx(5.0)
    assert not fuzz_timeouts.samples_path(tmp_path).exists()
    # The next fold blends, it does not restart from zero.
    fuzz_timeouts.record_sample(tmp_path, "c99_run", 1.0)
    blended = fuzz_timeouts.fold_samples(tmp_path, alpha=0.5)
    assert blended["c99_run"] == pytest.approx(0.75)


def test_a_corrupt_timings_file_is_an_empty_baseline(tmp_path) -> None:
    fuzz_timeouts.timings_path(tmp_path).write_text("{not json", encoding="utf-8")
    assert fuzz_timeouts.baselines(tmp_path) == {}
    fuzz_timeouts.timings_path(tmp_path).write_text(
        json.dumps({"c99_run": 8.0, "nonsense": 1}), encoding="utf-8"
    )
    # An unknown lane is dropped, a known one is kept: the file is hand-editable.
    assert fuzz_timeouts.baselines(tmp_path) == {"c99_run": 8.0}
    fuzz_timeouts.timings_path(tmp_path).write_text(
        json.dumps({"c99_run": "8"}), encoding="utf-8"
    )
    assert fuzz_timeouts.baselines(tmp_path) == {}


def test_an_idle_host_is_not_paging(monkeypatch) -> None:
    monkeypatch.setattr(fuzz_timeouts, "swap_fraction", lambda: 0.0)
    assert fuzz_timeouts.swap_in_use() is False
    monkeypatch.setattr(fuzz_timeouts, "swap_fraction", lambda: 0.85)
    assert fuzz_timeouts.swap_in_use() is True
