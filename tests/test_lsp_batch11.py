"""Batch 11 LSP: full-document formatting, rename, import folding."""

from __future__ import annotations

from api.lsp import ServerState, handle_request


def _open(text: str) -> ServerState:
    state = ServerState()
    handle_request(
        state,
        "textDocument/didOpen",
        {"textDocument": {"uri": "file:///a.poly", "text": text}},
    )
    return state


def test_document_formatting_normalises_indentation() -> None:
    text = "fn main() -> i64 {\n   let x: i64 = 1;\n  x\n}\n"
    edits = handle_request(
        _open(text),
        "textDocument/formatting",
        {"textDocument": {"uri": "file:///a.poly"}},
    )
    assert [edit["newText"] for edit in edits] == ["    let x: i64 = 1;", "    x"]


def test_document_formatting_is_a_no_op_on_formatted_text() -> None:
    text = "fn main() -> i64 {\n    let x: i64 = 1;\n    x\n}\n"
    edits = handle_request(
        _open(text),
        "textDocument/formatting",
        {"textDocument": {"uri": "file:///a.poly"}},
    )
    assert [edit["newText"] for edit in edits if edit["newText"]] == []


RENAME_SOURCE = """\
fn add(a: i64, b: i64) -> i64 { a + b }
fn main() -> i64 { add(1, 2) }
"""


def test_rename_rewrites_the_declaration_and_every_callsite() -> None:
    result = handle_request(
        _open(RENAME_SOURCE),
        "textDocument/rename",
        {
            "textDocument": {"uri": "file:///a.poly"},
            "position": {"line": 0, "character": 4},
            "newName": "sum",
        },
    )
    edits = result["changes"]["file:///a.poly"]
    assert len(edits) == 2
    assert all(edit["newText"] == "sum" for edit in edits)
    assert edits[0]["range"]["start"] == {"line": 0, "character": 3}
    assert edits[1]["range"]["start"] == {"line": 1, "character": 19}


def test_rename_rejects_a_name_that_is_not_an_identifier() -> None:
    result = handle_request(
        _open(RENAME_SOURCE),
        "textDocument/rename",
        {
            "textDocument": {"uri": "file:///a.poly"},
            "position": {"line": 0, "character": 4},
            "newName": "1nope",
        },
    )
    assert result is None


def test_rename_does_not_touch_names_inside_strings_or_comments() -> None:
    text = (
        "// add is mentioned here\nfn add() -> i64 { 1 }\nfn main() -> i64 { add() }\n"
    )
    result = handle_request(
        _open(text),
        "textDocument/rename",
        {
            "textDocument": {"uri": "file:///a.poly"},
            "position": {"line": 1, "character": 4},
            "newName": "plus",
        },
    )
    edits = result["changes"]["file:///a.poly"]
    assert len(edits) == 2


def test_folding_groups_a_run_of_imports() -> None:
    text = "import a;\nimport b;\nuse b::c;\n\nfn main() -> i64 { 0 }\n"
    ranges = handle_request(
        _open(text),
        "textDocument/foldingRange",
        {"textDocument": {"uri": "file:///a.poly"}},
    )
    assert {"startLine": 0, "endLine": 2, "kind": "imports"} in ranges


def test_initialize_advertises_formatting_and_rename() -> None:
    caps = handle_request(ServerState(), "initialize", {})["capabilities"]
    assert caps["documentFormattingProvider"] is True
    assert caps["renameProvider"] == {"prepareProvider": True}


def test_hover_reports_the_declared_signature() -> None:
    text = "fn add(a: i64, b: i64) -> i64 { a + b }\nfn main() -> i64 { add(1, 2) }\n"
    hover = handle_request(
        _open(text),
        "textDocument/hover",
        {
            "textDocument": {"uri": "file:///a.poly"},
            "position": {"line": 1, "character": 20},
        },
    )
    value = hover["contents"]["value"]
    assert "fn add(a: i64, b: i64) -> i64" in value
