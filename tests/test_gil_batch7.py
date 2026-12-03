"""Batch 7: integration across the GIL extension helpers."""

from __future__ import annotations

import inspect

from backends.rust import gil

EXTENSIONS = (
    "rsg_gil_state_detach_attach",
    "rsg_gil_transition_graph",
    "rsg_gil_nesting_check",
    "rsg_borrow_snapshot_batch",
    "rsg_owned_handle_batch",
    "rsg_borrow_to_owned",
    "rsg_ref_count_audit",
    "rsg_raii_guard_from_map",
    "rsg_drop_order_multi",
    "rsg_resource_cleanup_plan",
    "rsg_async_send_check_extended",
    "rsg_async_lifetime_check",
    "rsg_async_capture_plan",
    "rsg_gil_contention_simulate",
    "rsg_gil_release_cost_model",
    "rsg_gil_hold_time_estimate",
    "rsg_gil_plan_validate",
    "rsg_gil_plan_compile_check",
    "rsg_gil_audit_report",
    "rsg_gil_docs_example",
)


def test_every_extension_is_documented_and_outside_all() -> None:
    for name in EXTENSIONS:
        function = getattr(gil, name)
        assert function.__doc__
        assert name not in gil.__all__


def test_every_extension_is_deterministic_on_smoke_inputs() -> None:
    plan = gil.rsg_gil_plan(
        "compute(value)", borrowed=("value",), result_type="i64", reentrant=False
    )
    calls = {
        "rsg_gil_transition_graph": lambda: gil.rsg_gil_transition_graph(),
        "rsg_gil_nesting_check": lambda: gil.rsg_gil_nesting_check(
            "py.allow_threads(|| { work(); });"
        ),
        "rsg_borrow_snapshot_batch": lambda: gil.rsg_borrow_snapshot_batch(["a"]),
        "rsg_drop_order_multi": lambda: gil.rsg_drop_order_multi([["a"]]),
        "rsg_async_capture_plan": lambda: gil.rsg_async_capture_plan({"x": "value"}),
        "rsg_gil_plan_validate": lambda: gil.rsg_gil_plan_validate(plan),
        "rsg_gil_plan_compile_check": lambda: gil.rsg_gil_plan_compile_check(plan),
        "rsg_gil_docs_example": lambda: gil.rsg_gil_docs_example(),
    }
    for name, call in calls.items():
        assert call() == call(), name


def test_docs_example_plan_validates_and_audits_cleanly() -> None:
    example = gil.rsg_gil_docs_example()
    validated = gil.rsg_gil_plan_validate(example["plan"])
    report = gil.rsg_gil_audit_report(example["plan"]["code"])
    assert validated["valid"] is True
    assert report["ok"] is True


def test_plan_compile_check_uses_regex_and_reports_cargo_presence() -> None:
    plan = gil.rsg_gil_plan(
        "compute(value)", borrowed=("value",), result_type="i64", reentrant=False
    )
    result = gil.rsg_gil_plan_compile_check(plan)
    assert result["method"] == "regex"
    assert isinstance(result["cargo_available"], bool)


def test_all_gil_extension_signatures_are_stable() -> None:
    assert list(inspect.signature(gil.rsg_gil_state_detach_attach).parameters) == [
        "events"
    ]
    assert list(inspect.signature(gil.rsg_gil_plan_validate).parameters) == ["plan"]
    assert list(inspect.signature(gil.rsg_async_send_check_extended).parameters) == [
        "body",
        "captures",
        "forbidden_types",
    ]


def test_gil_plan_keeps_the_public_twenty_function_inventory() -> None:
    assert len(gil.__all__) == 20
    assert all(hasattr(gil, name) for name in gil.__all__)


def test_docs_example_contains_a_matching_drop_for_every_snapshot() -> None:
    example = gil.rsg_gil_docs_example()
    for snapshot in example["plan"]["snapshots"]:
        assert snapshot["drop_line"] in example["code"]
