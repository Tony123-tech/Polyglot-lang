"""Batch 4: async and Send/Sync checks."""

from __future__ import annotations

import pytest

from backends.rust import gil
from compiler.frontend.errors import PolyglotError


def test_async_send_check_extended_accepts_owned_captures() -> None:
    result = gil.rsg_async_send_check_extended(
        "let value = 1;", captures={"value": "owned"}
    )
    assert result["send"] is True
    assert result["extended"] is True
    assert result["violations"] == ()


def test_async_send_check_extended_rejects_rc() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_async_send_check_extended("let x: Rc<u8> = Rc::new(1);")
    assert error.value.code == "E007"


def test_async_send_check_extended_rejects_caller_forbidden_type() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_async_send_check_extended(
            "let token = TokioHandle::new();", forbidden_types=["TokioHandle"]
        )
    assert error.value.code == "E007"


def test_async_send_check_extended_rejects_raw_pointer() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_async_send_check_extended("let p: *const u8 = ptr;")
    assert error.value.code == "E007"


def test_async_lifetime_check_accepts_static() -> None:
    result = gil.rsg_async_lifetime_check("fn f(x: &'static str) {}")
    assert result["static"] is True
    assert result["count"] == 1


def test_async_lifetime_check_rejects_named_lifetime() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_async_lifetime_check("async fn f(x: &'a str) {}")
    assert error.value.code == "E007"


def test_async_lifetime_check_detects_mutable_reference() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_async_lifetime_check("let r: &mut 'a Vec<u8> = value;")
    assert error.value.code == "E007"


def test_async_capture_plan_builds_value_clone_reference() -> None:
    result = gil.rsg_async_capture_plan(
        {"counter": "clone", "name": "value", "view": "ref"}
    )
    assert result["count"] == 3
    assert "let __async_name = name;" in result["code"]
    assert "let __async_counter = counter.clone();" in result["code"]
    assert "let __async_view = &view;" in result["code"]


def test_async_capture_plan_marks_references_as_non_send() -> None:
    result = gil.rsg_async_capture_plan({"view": "ref"})
    assert result["all_send"] is False
    assert result["plan"][0]["requires_static"] is True


def test_async_capture_plan_rejects_unknown_mode() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_async_capture_plan({"x": "move"})
    assert error.value.code == "E003"
