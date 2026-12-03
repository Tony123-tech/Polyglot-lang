"""Batch 3: RAII and drop order."""

from __future__ import annotations

import pytest

from backends.rust import gil
from compiler.frontend.errors import PolyglotError


def test_raii_guard_from_map_builds_each_guard() -> None:
    result = gil.rsg_raii_guard_from_map(
        {
            "lock1": {"kind": "lock", "acquire": "lock1.lock()"},
            "buf": {"kind": "buffer", "acquire": "buf.alloc()"},
        }
    )
    assert result["count"] == 2
    assert "__raii_buf" in result["code"]
    assert "__raii_lock1" in result["code"]


def test_raii_guard_from_map_releases_in_reverse_order() -> None:
    result = gil.rsg_raii_guard_from_map(
        {"a": {"kind": "lock"}, "b": {"kind": "handle"}}
    )
    assert result["release_order"] == ("b", "a")
    assert result["drop_code"].splitlines() == [
        "drop(__raii_b);",
        "drop(__raii_a);",
    ]


def test_raii_guard_from_map_rejects_unknown_kind() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_raii_guard_from_map({"a": {"kind": "socket"}})
    assert error.value.code == "E001"


def test_drop_order_multi_drops_inner_scope_first() -> None:
    result = gil.rsg_drop_order_multi([["outer"], ["inner"]])
    assert result["code"].splitlines() == ["drop(inner);", "drop(outer);"]


def test_drop_order_multi_reverses_within_each_scope() -> None:
    result = gil.rsg_drop_order_multi([["a", "b"], ["c", "d"]])
    assert result["code"].splitlines() == [
        "drop(d);",
        "drop(c);",
        "drop(b);",
        "drop(a);",
    ]


def test_drop_order_multi_rejects_empty_scope() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_drop_order_multi([["a"], []])
    assert error.value.code == "E003"


def test_resource_cleanup_plan_orders_resources_in_reverse() -> None:
    result = gil.rsg_resource_cleanup_plan(
        {"a": {"kind": "lock"}, "b": {"kind": "buffer"}}
    )
    assert result["cleanup_order"] == ("b", "a")
    assert result["drop_impl"].index("self.b") < result["drop_impl"].index("self.a")


def test_resource_cleanup_plan_marks_the_drop_impl_as_a_skeleton() -> None:
    result = gil.rsg_resource_cleanup_plan({"h": {"kind": "py_handle"}})
    assert result["drop_impl"].startswith("impl Drop for __PolyglotCleanup")
    assert result["skeleton_only"] is True


def test_resource_cleanup_plan_validates_resource_metadata() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_resource_cleanup_plan({"h": "Py<PyAny>"})
    assert error.value.code == "E003"
