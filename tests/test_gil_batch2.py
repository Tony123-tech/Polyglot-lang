"""Batch 2: borrow and ownership robustness."""

from __future__ import annotations

import pytest

from backends.rust import gil
from compiler.frontend.errors import PolyglotError


def test_borrow_snapshot_batch_clones_each_name() -> None:
    result = gil.rsg_borrow_snapshot_batch(["a", "b"])
    assert result["mapping"] == {
        "a": "__gil_owned_a",
        "b": "__gil_owned_b",
    }
    assert result["code"].count(".clone().unbind()") == 2


def test_borrow_snapshot_batch_preserves_order() -> None:
    result = gil.rsg_borrow_snapshot_batch(["b", "a"])
    assert result["names"] == ("b", "a")
    assert result["code"].splitlines()[0].endswith("b.clone().unbind();")


def test_borrow_snapshot_batch_rejects_duplicates() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_borrow_snapshot_batch(["a", "a"])
    assert error.value.code == "E003"


def test_owned_handle_batch_emits_clone_ref() -> None:
    result = gil.rsg_owned_handle_batch(["h"], {"h": "Py<PyAny>"})
    assert result["mapping"] == {"h": "__gil_move_h"}
    assert result["code"] == "let __gil_move_h = h.clone_ref(py);"


def test_owned_handle_batch_requires_a_declared_type() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_owned_handle_batch(["h"], {})
    assert error.value.code == "E003"


def test_owned_handle_batch_rejects_non_py_type() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_owned_handle_batch(["h"], {"h": "String"})
    assert error.value.code == "E001"


def test_borrow_to_owned_handles_shared_reference() -> None:
    result = gil.rsg_borrow_to_owned("x", "&String")
    assert result["mode"] == "shared_reference"
    assert result["code"] == "let __gil_owned_x = x.clone();"
    assert result["owned_type"] == "String"


def test_borrow_to_owned_handles_mutable_reference() -> None:
    result = gil.rsg_borrow_to_owned("x", "&mut Vec<i64>")
    assert result["mode"] == "mutable_reference"
    assert result["owned_type"] == "Vec<i64>"


def test_borrow_to_owned_handles_bound_handle() -> None:
    result = gil.rsg_borrow_to_owned("x", "Bound<'py, PyAny>")
    assert result["mode"] == "bound"
    assert result["owned_type"] == "Py<PyAny>"
    assert result["crosses_gil_release"] is True


def test_ref_count_audit_counts_clones_and_drops() -> None:
    result = gil.rsg_ref_count_audit(
        "let a = x.clone_ref(py);\nlet b = y.clone_ref(py);\ndrop(a);"
    )
    assert result["clone_refs"] == 2
    assert result["drops"] == 1
    assert result["net_delta"] == 1


def test_ref_count_audit_reports_line_numbers() -> None:
    result = gil.rsg_ref_count_audit("// header\nlet a = x.clone_ref(py);")
    assert result["events"][0]["line"] == 2
    assert result["events"][0]["target"] == "x"


def test_ref_count_audit_balances_equal_clones_and_drops() -> None:
    result = gil.rsg_ref_count_audit("let a = x.clone_ref(py);\ndrop(a);")
    assert result["balanced"] is True
    assert result["net_delta"] == 0
