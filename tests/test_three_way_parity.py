"""Deterministic Python/Rust-PyO3/WASM differential parity suite."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from backends.wasm import (
    WasmTrapReport,
    wasm_guard_trap_and_oom_paths,
    wasm_layout_linear_memory_and_stack,
)
from tools import three_way_parity as twp

requires_wasmtime = pytest.mark.skipif(
    not twp._wasmtime_available(), reason="wasmtime is not installed"
)


def test_case_generation_is_seed_reproducible() -> None:
    first = list(twp.iter_three_way_cases(2026))
    second = list(twp.iter_three_way_cases(2026))
    assert first == second
    assert [case.case_id for case in first] == [case.case_id for case in second]
    assert {case.category for case in first} == {
        "scalar",
        "recursive_generics",
        "traits_bounds",
        "diagnostics",
    }
    assert {case.expected_code for case in first if case.expected_code} == {
        "E001",
        "E002",
        "E003",
        "E008",
    }
    assert next(twp.iter_three_way_cases(2027)).source != first[0].source


def _describe_mismatches(report: twp.ThreeWayReport) -> str:
    return twp.describe_mismatches(report)


@requires_wasmtime
def test_scalar_add_expected_result_is_pinned(tmp_path: Path) -> None:
    """The first case is simple enough to assert against a number.

    Letting the two backends only check each other means agreement on a wrong
    value passes. `scalar-add` at seed 2026 is `a + b * 2 + 6` with a=2, b=3,
    so 14 is the answer arithmetic gives.
    """
    case = next(
        case for case in twp.iter_three_way_cases(2026) if case.case_id == "scalar-add"
    )
    report = twp.run_three_way_parity(
        2026,
        cases=[case],
        cache_root=tmp_path / "cache",
        artifacts_dir=tmp_path / "artifacts",
        backends=("python", "wasm"),
    )
    assert report.outcomes["scalar-add"]["python"]["result"] == 14
    assert report.outcomes["scalar-add"]["wasm"]["result"] == 14, _describe_mismatches(
        report
    )


@requires_wasmtime
def test_python_and_wasm_parity_with_isolated_cache(tmp_path: Path) -> None:
    report = twp.run_three_way_parity(
        2026,
        cache_root=tmp_path / "cache",
        artifacts_dir=tmp_path / "artifacts",
        backends=("python", "wasm"),
    )
    assert report.passed, _describe_mismatches(report)
    assert report.cases == 12
    assert (
        report.outcomes["scalar-add"]["python"]["result"]
        == report.outcomes["scalar-add"]["wasm"]["result"]
    )
    assert report.skipped == {case_id: {} for case_id in report.outcomes}
    for case_id in ("recursive-struct", "trait-bounded-impl", "diagnostic-e008"):
        assert report.outcomes[case_id]["python"] == report.outcomes[case_id]["wasm"]
    assert (
        report.outcomes["diagnostic-e003-syntax"]["python"]["error"]["code"] == "E003"
    )
    assert report.outcomes["diagnostic-e003-syntax"]["wasm"]["error"]["code"] == "E003"
    assert report.artifacts == []
    assert not (tmp_path / "artifacts").exists()


def test_a_requested_backend_that_cannot_run_is_named_before_any_case(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue #5: CI ran the WASM leg without wasmtime and called it divergence.

    A backend the caller asked for and this host cannot run is a broken gate, so
    it is named up front — the run never starts and never reports a mismatch
    between an integer and a missing dependency.
    """
    monkeypatch.setattr(twp, "_wasmtime_available", lambda: False)

    def _never(*args: object, **kwargs: object) -> None:
        raise AssertionError("a case ran before the requirement was checked")

    monkeypatch.setattr(twp, "_execute", _never)
    with pytest.raises(twp.ParityRequirementError) as failure:
        twp.run_three_way_parity(2026, backends=("python", "wasm"))
    assert "polyglot-lang[wasm]" in str(failure.value)


def test_the_cli_names_the_requirement_and_exits_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(twp, "_wasmtime_available", lambda: False)
    assert twp.main(["--seed", "2026"]) == 2
    printed = capsys.readouterr().err
    assert "polyglot-lang[wasm]" in printed
    assert "wasmtime" in printed


def test_the_python_backend_requires_no_runtime() -> None:
    # The hint is about the backend that was named, not about every backend.
    assert twp.missing_requirement(["python"]) is None


@requires_wasmtime
def test_syntax_diagnostic_parity_is_consistent(tmp_path: Path) -> None:
    cases = [
        case
        for case in twp.iter_three_way_cases(2026)
        if case.case_id == "diagnostic-e003-syntax"
    ]
    report = twp.run_three_way_parity(
        2026,
        cases=cases,
        cache_root=tmp_path / "cache",
        include_native=False,
    )
    assert report.passed
    assert set(report.outcomes[cases[0].case_id]) == {"python", "wasm"}


@requires_wasmtime
def test_divergence_writes_minimal_artifacts_only(
    monkeypatch: Any, tmp_path: Path
) -> None:
    def wrong_wasm(case: twp.ParityCase, root: Path | None) -> dict[str, Any]:
        return {"result": -999, "stdout": "", "error": None}

    monkeypatch.setitem(twp._RUNNERS, "wasm", wrong_wasm)
    cases = [
        case for case in twp.iter_three_way_cases(2026) if case.category == "scalar"
    ]
    artifacts = tmp_path / "artifacts"
    report = twp.run_three_way_parity(
        2026,
        cases=cases,
        cache_root=tmp_path / "cache",
        artifacts_dir=artifacts,
        backends=("python", "wasm"),
    )
    assert not report.passed
    assert report.mismatches
    assert len(report.artifacts) == len(cases)
    assert all(Path(path).exists() for path in report.artifacts)
    assert sorted(path.name for path in artifacts.iterdir()) == [
        "2026-scalar-add.json",
        "2026-scalar-add.poly",
        "2026-scalar-loop.json",
        "2026-scalar-loop.poly",
    ]


def test_cli_reports_pass_and_fail(
    monkeypatch: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    report = twp.ThreeWayReport(seed=2026, cases=12)
    monkeypatch.setattr(twp, "run_three_way_parity", lambda *args, **kwargs: report)
    assert twp.main(["--seed", "2026", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True
    assert payload["cases"] == 12

    report.mismatches.append(
        {
            "case": "scalar-add",
            "backends": ["python", "wasm"],
            "kind": "outcome-divergence",
            "left": {"result": 14, "error": None},
            "right": {"result": -999, "error": None},
        }
    )
    assert twp.main(["--seed", "2026"]) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out
    assert "scalar-add: python=14 error=None vs wasm=-999 error=None" in out


def test_describe_mismatches_spells_out_expected_code_failures(
    monkeypatch: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    report = twp.ThreeWayReport(seed=2026, cases=1)
    report.mismatches.append(
        {
            "case": "diagnostic-e003-syntax",
            "backend": "wasm",
            "kind": "expected-code",
            "expected": "E003",
            "observed": {"code": "E001"},
        }
    )
    monkeypatch.setattr(twp, "run_three_way_parity", lambda *args, **kwargs: report)
    assert twp.main(["--seed", "2026"]) == 1
    out = capsys.readouterr().out
    assert "diagnostic-e003-syntax [wasm]: expected E003, got {'code': 'E001'}" in out


def test_cli_prints_mismatch_lines_only_on_failure(
    monkeypatch: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    report = twp.ThreeWayReport(seed=2026, cases=1)
    monkeypatch.setattr(twp, "run_three_way_parity", lambda *args, **kwargs: report)
    assert twp.main(["--seed", "2026"]) == 0
    assert "(no mismatches recorded)" not in capsys.readouterr().out


def test_wasm_trap_path_is_structured_e008() -> None:
    layout = wasm_layout_linear_memory_and_stack([], stack_slots=[16])
    report: WasmTrapReport = wasm_guard_trap_and_oom_paths(
        layout,
        accesses=[(0, layout.stack_top + 1)],
        span=(1, 4),
    )
    assert not report.ok and report.kind == "out_of_bounds"
    with pytest.raises(Exception) as raised:
        wasm_guard_trap_and_oom_paths(
            layout, accesses=[(0, layout.stack_top + 1)], strict=True, span=(1, 4)
        )
    assert getattr(raised.value, "code", None) == "E008"
    assert getattr(raised.value, "span", None) == (1, 4)


@pytest.mark.slow
@requires_wasmtime
def test_all_three_backends_parity(tmp_path: Path) -> None:
    if shutil_missing_cargo():
        pytest.skip("cargo is not available on PATH")
    report = twp.run_three_way_parity(
        2026,
        cache_root=tmp_path / "isolated-cache",
        artifacts_dir=tmp_path / "artifacts",
        include_native=True,
    )
    assert report.passed, _describe_mismatches(report)
    assert "native" not in report.skipped.get("scalar-add", {})
    assert report.outcomes["scalar-add"]["native"]["result"] == 14
    assert "wasm" not in report.skipped.get("recursive-struct", {})
    assert (
        report.outcomes["recursive-struct"]["native"]["result"]
        == report.outcomes["recursive-struct"]["wasm"]["result"]
    )
    assert report.artifacts == []


@requires_wasmtime
def test_unsupported_wasm_construct_is_an_explicit_boundary_skip(
    tmp_path: Path,
) -> None:
    case = twp.ParityCase(
        "dynamic-aggregate-abi",
        "boundary",
        "struct Point { x: i64 }\nfn get(p: Point) -> i64 { p.x }",
        function="get",
        args=(),
        wasm_supported=False,
    )
    report = twp.run_three_way_parity(
        2026,
        cases=[case],
        cache_root=tmp_path / "cache",
        backends=("python", "wasm"),
    )
    assert report.passed
    assert report.skipped[case.case_id]["wasm"].startswith("WASM backend")
    assert "wasm" not in report.outcomes[case.case_id]
    assert report.artifacts == []


def shutil_missing_cargo() -> bool:
    import shutil

    return shutil.which("cargo") is None
