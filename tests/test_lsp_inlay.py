"""Inlay-hint tests: inferred `let` types appear only when reconstructed."""

from __future__ import annotations

from api.lsp import ServerState, handle_request

SOURCE = """\
fn helper(a: i64) -> i64 { a }
fn main() -> i64 {
    let x = 1;
    let s: String = "a";
    let v = vec![1, 2];
    let call = helper(3);
    x
}
"""


def _hints(text: str = SOURCE) -> list[dict]:
    state = ServerState()
    handle_request(
        state,
        "textDocument/didOpen",
        {"textDocument": {"uri": "file:///a.poly", "text": text}},
    )
    return handle_request(
        state,
        "textDocument/inlayHint",
        {"textDocument": {"uri": "file:///a.poly"}},
    )


def test_hint_marks_an_unannotated_literal() -> None:
    hints = _hints()
    first = hints[0]
    assert first["label"] == ": i64"
    assert first["position"] == {"line": 2, "character": 9}
    assert "literal `1` defaults to `i64`" in first["tooltip"]


def test_annotated_binding_gets_no_hint() -> None:
    labels = {(hint["position"]["line"], hint["label"]) for hint in _hints()}
    assert (3, ": String") not in labels


def test_hint_reports_the_vec_element_type() -> None:
    hints = _hints()
    assert any(hint["label"] == ": Vec<i64>" for hint in hints)


def test_call_result_hint_uses_the_declared_return_type() -> None:
    hints = _hints()
    call = next(hint for hint in hints if hint["position"]["line"] == 5)
    assert call["label"] == ": i64"


def test_unreconstructed_binding_gets_no_hint() -> None:
    text = """\
struct P { x: i64 }
fn main() -> i64 {
    let p = P { x: 1 };
    let q = p.unknown;
    0
}
"""
    hints = _hints(text)
    struct_hint = next(hint for hint in hints if hint["position"]["line"] == 2)
    assert struct_hint["label"] == ": P"
    assert [hint for hint in hints if hint["position"]["line"] == 3] == []
