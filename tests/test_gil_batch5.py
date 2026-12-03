"""Batch 5: GIL contention and cost modeling."""

from __future__ import annotations

import pytest

from backends.rust import gil
from compiler.frontend.errors import PolyglotError


def test_contention_simulate_computes_handoffs_and_throughput() -> None:
    result = gil.rsg_gil_contention_simulate(4, 1, 10)
    assert result["handoffs"] == 3
    assert result["total_work"] == 40
    assert result["throughput"] == 0.930233


def test_contention_simulate_scales_wait_with_releases() -> None:
    one = gil.rsg_gil_contention_simulate(4, 1, 10)
    many = gil.rsg_gil_contention_simulate(4, 3, 10)
    assert many["per_thread_wait"] > one["per_thread_wait"]
    assert many["fairness"] < one["fairness"]


def test_contention_simulate_rejects_zero_work() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_gil_contention_simulate(2, 0, 0)
    assert error.value.code == "E003"


def test_release_cost_counts_allow_threads_and_clones() -> None:
    code = """let a = py.allow_threads(|| work());
let b = handle.clone_ref(py);
let c = handle.clone_ref(py);"""
    result = gil.rsg_gil_release_cost_model(code)
    assert result["counts"]["allow_threads"] == 1
    assert result["counts"]["clone_ref"] == 2
    assert result["total_cost"] == 56


def test_release_cost_reports_zero_for_plain_code() -> None:
    result = gil.rsg_gil_release_cost_model("let x = 1;")
    assert result["total_cost"] == 0
    assert result["releases"] == 0


def test_release_cost_rejects_empty_code() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_gil_release_cost_model("")
    assert error.value.code == "E003"


def test_hold_time_counts_python_api_calls() -> None:
    code = """let obj = py.getattr("obj")?;
let r = py.allow_threads(|| {
    work();
});"""
    result = gil.rsg_gil_hold_time_estimate(code)
    assert result["api_calls"] == 1
    assert result["hold_ticks"] == 3


def test_hold_time_excludes_released_lines() -> None:
    result = gil.rsg_gil_hold_time_estimate(
        "let r = py.allow_threads(|| {\n    py.call();\n});"
    )
    assert result["api_calls"] == 0
    assert 2 in result["released_lines"]


def test_hold_time_rejects_empty_code() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_gil_hold_time_estimate("   ")
    assert error.value.code == "E003"
