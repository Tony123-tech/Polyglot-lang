"""Batch 6: plan validation, compile check, audit report, docs example."""

from __future__ import annotations

import pytest

from backends.rust import gil
from compiler.frontend.errors import PolyglotError


def _plan() -> dict:
    return gil.rsg_gil_plan(
        "compute(value)", borrowed=("value",), result_type="i64", reentrant=False
    )


def test_gil_plan_validate_accepts_a_generated_plan() -> None:
    result = gil.rsg_gil_plan_validate(_plan())
    assert result["valid"] is True
    assert result["result_type"] == "i64"
    assert result["count"] == 1
    assert result["drops"] == ("drop(__gil_owned_value);",)


def test_gil_plan_validate_rejects_a_mismatched_drop() -> None:
    plan = _plan()
    plan["snapshots"] = (
        {**plan["snapshots"][0], "drop_line": "drop(__gil_owned_other);"},
    )
    with pytest.raises(PolyglotError) as error:
        gil.rsg_gil_plan_validate(plan)
    assert error.value.code == "E003"


def test_gil_plan_validate_rejects_a_borrowed_reference_in_release() -> None:
    plan = _plan()
    plan["code"] = "py.allow_threads(|| {\n    let v: Bound<'_ , PyAny> = x;\n});"
    with pytest.raises(PolyglotError) as error:
        gil.rsg_gil_plan_validate(plan)
    assert error.value.code == "E007"


def test_gil_plan_compile_check_reports_method_and_lines() -> None:
    result = gil.rsg_gil_plan_compile_check(_plan())
    assert result["checked"] is True
    assert result["method"] in {"cargo", "regex"}
    assert result["line_count"] >= 1


def test_gil_plan_compile_check_reports_errors() -> None:
    plan = _plan()
    plan["code"] = "py.allow_threads(|| {"
    with pytest.raises(PolyglotError):
        gil.rsg_gil_plan_compile_check(plan)


def test_gil_plan_compile_check_rejects_unbalanced_drop() -> None:
    plan = _plan()
    plan["snapshots"] = ({**plan["snapshots"][0], "drop_line": "drop(x;"},)
    with pytest.raises(PolyglotError) as error:
        gil.rsg_gil_plan_compile_check(plan)
    assert error.value.code == "E003"


def test_audit_report_finds_borrowed_reference_with_line_number() -> None:
    code = "py.allow_threads(|| {\n    let v: Bound<'_, PyAny> = value;\n});"
    report = gil.rsg_gil_audit_report(code)
    assert report["ok"] is False
    assert report["findings"][0]["line"] == 2
    assert "Py<T>" in report["findings"][0]["suggestion"]


def test_audit_report_accepts_clean_code() -> None:
    report = gil.rsg_gil_audit_report("py.allow_threads(|| {\n    work();\n});")
    assert report["ok"] is True
    assert report["findings"] == ()


def test_audit_report_uses_a_fallback_suggestion() -> None:
    report = gil.rsg_gil_audit_report(
        "py.allow_threads(|| {\n    let v: PyRef<'_, T> = x;\n});"
    )
    assert "PyRef" in report["findings"][0]["suggestion"]


def test_docs_example_builds_a_complete_function() -> None:
    result = gil.rsg_gil_docs_example()
    assert result["code"].startswith("/// Compute")
    assert "fn compute" in result["code"]
    assert "__gil_owned_value" in result["code"]
    assert result["plan"]["releases_gil"] is True


def test_docs_example_is_deterministic() -> None:
    assert gil.rsg_gil_docs_example()["code"] == gil.rsg_gil_docs_example()["code"]
