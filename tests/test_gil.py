"""Smoke tests for every public GIL model function.

The per-batch modules carry the detailed cases; this module guarantees that no
public entry point is exported without at least one executable test.
"""

from __future__ import annotations

from backends.rust import gil


def test_smoke_gil_state_detach_attach() -> None:
    assert gil.rsg_gil_state_detach_attach(["detach", "attach"])["state"] == "held"


def test_smoke_gil_transition_graph() -> None:
    assert len(gil.rsg_gil_transition_graph()["edges"]) == 2


def test_smoke_gil_nesting_check() -> None:
    assert (
        gil.rsg_gil_nesting_check("py.allow_threads(|| { work(); });")["safe"] is True
    )


def test_smoke_borrow_snapshot_batch() -> None:
    assert gil.rsg_borrow_snapshot_batch(["a"])["count"] == 1


def test_smoke_owned_handle_batch() -> None:
    assert gil.rsg_owned_handle_batch(["h"], {"h": "Py<PyAny>"})["count"] == 1


def test_smoke_borrow_to_owned() -> None:
    assert gil.rsg_borrow_to_owned("x", "&String")["owned_type"] == "String"


def test_smoke_ref_count_audit() -> None:
    assert gil.rsg_ref_count_audit("drop(b);")["drops"] == 1


def test_smoke_raii_guard_from_map() -> None:
    assert gil.rsg_raii_guard_from_map({"a": {"kind": "lock"}})["count"] == 1


def test_smoke_drop_order_multi() -> None:
    assert gil.rsg_drop_order_multi([["a"]])["total_drops"] == 1


def test_smoke_resource_cleanup_plan() -> None:
    assert gil.rsg_resource_cleanup_plan({"a": {"kind": "lock"}})["skeleton_only"]


def test_smoke_async_send_check_extended() -> None:
    assert gil.rsg_async_send_check_extended("let x = 1;")["send"]


def test_smoke_async_lifetime_check() -> None:
    assert gil.rsg_async_lifetime_check("fn f(x: &'static str) {}")["static"]


def test_smoke_async_capture_plan() -> None:
    assert gil.rsg_async_capture_plan({"x": "value"})["count"] == 1


def test_smoke_gil_contention_simulate() -> None:
    assert gil.rsg_gil_contention_simulate(2, 1, 5)["threads"] == 2


def test_smoke_gil_release_cost_model() -> None:
    assert gil.rsg_gil_release_cost_model("let x = 1;")["total_cost"] == 0


def test_smoke_gil_hold_time_estimate() -> None:
    assert gil.rsg_gil_hold_time_estimate("let x = 1;")["hold_ticks"] == 1


def test_smoke_gil_plan_validate() -> None:
    plan = gil.rsg_gil_plan("compute(value)", borrowed=("value",))
    assert gil.rsg_gil_plan_validate(plan)["valid"]


def test_smoke_gil_plan_compile_check() -> None:
    plan = gil.rsg_gil_plan("compute(value)", borrowed=("value",))
    assert gil.rsg_gil_plan_compile_check(plan)["checked"]


def test_smoke_gil_audit_report() -> None:
    assert gil.rsg_gil_audit_report("let x = 1;")["ok"]


def test_smoke_gil_docs_example() -> None:
    assert "fn compute" in gil.rsg_gil_docs_example()["code"]


def test_smoke_gil_docs_example_is_deterministic() -> None:
    assert gil.rsg_gil_docs_example()["code"] == gil.rsg_gil_docs_example()["code"]
