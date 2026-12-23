"""Language server tests for navigation and JSON-RPC framing."""

from __future__ import annotations

import io
import json
from typing import Any

from api.lsp import (
    ServerState,
    _lsp_diagnostic,
    _position_to_offset,
    drain_notifications,
    handle_request,
    read_message,
    serve,
    write_message,
)

SOURCE = """\
fn add(a: i64, b: i64) -> i64 { a + b }
fn main() -> i64 { add(1, 2) }
"""

FOLD_SOURCE = """\
// first comment
// second comment
fn main() -> i64 {
    let x: i64 = 1;
    x
}
"""

E001_SOURCE = """\
fn main() -> i64 {
    let x: i64 = 1 as usize;
    x
}
"""


def _open(text: str = SOURCE) -> ServerState:
    state = ServerState()
    handle_request(
        state,
        "textDocument/didOpen",
        {"textDocument": {"uri": "file:///main.poly", "text": text}},
    )
    return state


def test_definition_finds_function() -> None:
    state = _open()
    result = handle_request(
        state,
        "textDocument/definition",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 1, "character": 20},
        },
    )

    assert result == {
        "uri": "file:///main.poly",
        "range": {
            "start": {"line": 0, "character": 0},
            "end": {"line": 0, "character": 3},
        },
    }


def test_definition_handles_broken_neighbour() -> None:
    text = """\
fn broken( { }
fn target() -> i64 { 1 }
fn main() -> i64 { target() }
"""
    state = _open(text)
    result = handle_request(
        state,
        "textDocument/definition",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 2, "character": 20},
        },
    )

    assert result is not None
    assert result["range"]["start"] == {"line": 1, "character": 0}


def test_completion_lists_top_level_symbols() -> None:
    text = """\
struct Point { x: i64 }
enum Color { Red, Green }
const LIMIT: i64 = 4;
fn add(a: i64, b: i64) -> i64 { a + b }
"""
    state = _open(text)
    result = handle_request(
        state,
        "textDocument/completion",
        {"textDocument": {"uri": "file:///main.poly"}},
    )

    labels = {item["label"] for item in result}
    assert {"Point", "Color", "LIMIT", "add"} <= labels


def test_full_document_change_replaces_text() -> None:
    state = _open("fn old() -> i64 { 1 }\nfn use_old() -> i64 { old() }\n")
    handle_request(
        state,
        "textDocument/didChange",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "contentChanges": [{"text": "fn fresh() -> i64 { 2 }\n"}],
        },
    )
    result = handle_request(
        state,
        "textDocument/completion",
        {"textDocument": {"uri": "file:///main.poly"}},
    )

    assert [item["label"] for item in result] == ["fresh"]


def test_incremental_change_replaces_range() -> None:
    state = _open("fn old() -> i64 { 1 }\n")
    handle_request(
        state,
        "textDocument/didChange",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "contentChanges": [
                {
                    "range": {
                        "start": {"line": 0, "character": 3},
                        "end": {"line": 0, "character": 6},
                    },
                    "text": "fresh",
                }
            ],
        },
    )
    result = handle_request(
        state,
        "textDocument/completion",
        {"textDocument": {"uri": "file:///main.poly"}},
    )

    assert [item["label"] for item in result] == ["fresh"]


def test_json_rpc_round_trip() -> None:
    stdin = io.BytesIO()
    write_message(
        stdin, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    )
    write_message(
        stdin, {"jsonrpc": "2.0", "id": 2, "method": "shutdown", "params": {}}
    )
    write_message(stdin, {"jsonrpc": "2.0", "method": "exit", "params": {}})
    stdin.seek(0)
    stdout = io.BytesIO()

    serve(stdin, stdout)

    stdout.seek(0)
    first = read_message(stdout)
    second = read_message(stdout)
    assert first is not None and first["id"] == 1
    assert first["result"]["capabilities"]["definitionProvider"] is True
    assert second == {"jsonrpc": "2.0", "id": 2, "result": None}


def test_unknown_request_returns_error() -> None:
    stdin = io.BytesIO()
    write_message(
        stdin,
        {"jsonrpc": "2.0", "id": 9, "method": "workspace/unknown", "params": {}},
    )
    write_message(stdin, {"jsonrpc": "2.0", "method": "exit", "params": {}})
    stdin.seek(0)
    stdout = io.BytesIO()

    serve(stdin, stdout)

    stdout.seek(0)
    response = read_message(stdout)
    assert response is not None
    assert response["error"]["code"] == -32601


def test_cli_exposes_lsp_command() -> None:
    from api.cli import build_parser, cmd_lsp

    args = build_parser().parse_args(["lsp"])
    assert args.func is cmd_lsp


def test_write_message_sets_content_length() -> None:
    stream = io.BytesIO()
    write_message(stream, {"jsonrpc": "2.0", "id": 1, "result": "ok"})
    payload = stream.getvalue()
    header, _, body = payload.partition(b"\r\n\r\n")
    assert header == f"Content-Length: {len(body)}".encode()
    assert json.loads(body)["result"] == "ok"


# ---------------------------------------------------------------------------
# Diagnostics publication
# ---------------------------------------------------------------------------


def _one_notification(state: ServerState) -> dict[str, Any]:
    pending = drain_notifications(state)
    assert len(pending) == 1
    return pending[0]


def test_initialize_does_not_advertise_publish_diagnostics_provider() -> None:
    result = handle_request(ServerState(), "initialize", {})
    capabilities = result["capabilities"]

    # LSP 3.17 has no publishDiagnosticsProvider capability; diagnostics are
    # unsolicited notifications sent on didOpen/didChange/didSave.
    assert "publishDiagnosticsProvider" not in capabilities
    assert capabilities["textDocumentSync"] == 1
    assert capabilities["definitionProvider"] is True


def test_did_open_publishes_exact_span_range_and_fix_data() -> None:
    state = ServerState()
    handle_request(
        state,
        "textDocument/didOpen",
        {"textDocument": {"uri": "file:///main.poly", "text": E001_SOURCE}},
    )
    notification = _one_notification(state)

    assert notification["jsonrpc"] == "2.0"
    assert notification["method"] == "textDocument/publishDiagnostics"
    assert notification["params"]["uri"] == "file:///main.poly"
    items = notification["params"]["diagnostics"]
    assert len(items) == 1
    item = items[0]

    token = "1 as usize"
    offset = E001_SOURCE.index(token)
    assert item["range"] == {
        "start": {"line": 1, "character": offset - 19},
        "end": {"line": 1, "character": offset - 19 + len(token)},
    }
    assert item["range"]["start"] == {"line": 1, "character": 17}
    assert item["range"]["end"] == {"line": 1, "character": 27}
    assert item["severity"] == 1
    assert item["source"] == "polyglot"
    assert item["code"] == "E001"
    assert item["data"]["code"] == "E001"
    fix = item["data"]["fix"]
    assert "as i64" in fix["message"]
    assert fix["edits"] == [
        {
            "range": {
                "start": {"line": 1, "character": 27},
                "end": {"line": 1, "character": 27},
            },
            "newText": " as i64",
        }
    ]


def test_did_change_publishes_diagnostics_for_new_text() -> None:
    state = _open()
    assert _one_notification(state)["params"]["diagnostics"] == []

    handle_request(
        state,
        "textDocument/didChange",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "contentChanges": [{"text": E001_SOURCE}],
        },
    )
    notification = _one_notification(state)
    assert [item["code"] for item in notification["params"]["diagnostics"]] == ["E001"]


def test_did_save_publishes_diagnostics() -> None:
    state = _open()
    drain_notifications(state)

    handle_request(
        state,
        "textDocument/didSave",
        {"textDocument": {"uri": "file:///main.poly"}},
    )
    assert _one_notification(state)["params"]["diagnostics"] == []

    handle_request(
        state,
        "textDocument/didChange",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "contentChanges": [{"text": E001_SOURCE}],
        },
    )
    drain_notifications(state)

    handle_request(
        state,
        "textDocument/didSave",
        {"textDocument": {"uri": "file:///main.poly"}},
    )
    items = _one_notification(state)["params"]["diagnostics"]
    assert [item["code"] for item in items] == ["E001"]


def test_clean_document_publishes_empty_diagnostics() -> None:
    state = ServerState()
    handle_request(
        state,
        "textDocument/didOpen",
        {"textDocument": {"uri": "file:///clean.poly", "text": SOURCE}},
    )
    assert _one_notification(state)["params"]["diagnostics"] == []


def test_unknown_macro_publishes_supported_alternative_hint() -> None:
    state = ServerState()
    text = "fn main() { unknown_macro!(x); }\n"
    handle_request(
        state,
        "textDocument/didOpen",
        {"textDocument": {"uri": "file:///macro.poly", "text": text}},
    )
    item = _one_notification(state)["params"]["diagnostics"][0]
    assert item["code"] == "E003"
    fix = item["data"]["fix"]
    assert "println!" in fix["message"]
    assert fix["edits"] == []


def test_lsp_diagnostic_converts_multiline_span_and_line_col_fallback() -> None:
    text = "abc\ndef\nghi\n"
    item = _lsp_diagnostic(
        text,
        {
            "code": "E003",
            "message": "boom",
            "span": [2, 9],
            "line": 1,
            "col": 3,
            "fix": None,
        },
    )
    assert item["range"] == {
        "start": {"line": 0, "character": 2},
        "end": {"line": 2, "character": 1},
    }

    fallback = _lsp_diagnostic(
        text,
        {"code": "E001", "message": "boom", "span": None, "line": 2, "col": 4},
    )
    assert fallback["range"] == {
        "start": {"line": 1, "character": 3},
        "end": {"line": 1, "character": 4},
    }


def test_lsp_positions_and_incoming_offsets_are_utf16() -> None:
    text = "🙂 abcdef"
    item = _lsp_diagnostic(
        text,
        {"code": "E003", "message": "boom", "span": [2, 5], "line": 1, "col": 3},
    )

    # The emoji occupies two UTF-16 code units but one Python character.
    assert item["range"] == {
        "start": {"line": 0, "character": 3},
        "end": {"line": 0, "character": 6},
    }
    assert _position_to_offset(text, {"line": 0, "character": 3}) == 2


def test_did_open_publishes_every_recovered_syntax_error() -> None:
    state = ServerState()
    text = "fn a() { let = 1; }\nfn b() { let = 2; }\n"
    handle_request(
        state,
        "textDocument/didOpen",
        {"textDocument": {"uri": "file:///many.poly", "text": text}},
    )

    items = _one_notification(state)["params"]["diagnostics"]
    assert len(items) == 2
    assert [item["code"] for item in items] == ["SYNTAX", "SYNTAX"]
    assert [item["range"]["start"]["line"] for item in items] == [0, 1]


def test_serve_flushes_publish_diagnostics_notification() -> None:
    stdin = io.BytesIO()
    write_message(
        stdin,
        {
            "jsonrpc": "2.0",
            "method": "textDocument/didOpen",
            "params": {"textDocument": {"uri": "file:///main.poly", "text": SOURCE}},
        },
    )
    write_message(stdin, {"jsonrpc": "2.0", "method": "exit", "params": {}})
    stdin.seek(0)
    stdout = io.BytesIO()

    serve(stdin, stdout)

    stdout.seek(0)
    first = read_message(stdout)
    assert first is not None
    assert first["method"] == "textDocument/publishDiagnostics"
    assert first["params"]["diagnostics"] == []


def _apply_workspace_edit(text: str, edits: list[dict[str, Any]]) -> str:
    from api.visualizer import lsp_position_to_offset

    def key(edit: dict[str, Any]) -> int:
        return lsp_position_to_offset(text, edit["range"]["start"])

    result = text
    for edit in sorted(edits, key=key, reverse=True):
        start = lsp_position_to_offset(result, edit["range"]["start"])
        end = lsp_position_to_offset(result, edit["range"]["end"])
        result = result[:start] + str(edit["newText"]) + result[end:]
    return result


def _lsp_diagnostics(text: str) -> list[dict[str, Any]]:
    state = _open(text)
    return drain_notifications(state)[0]["params"]["diagnostics"]


def _code_actions(
    text: str, range_: dict[str, Any], **extra: Any
) -> list[dict[str, Any]]:
    state = _open(text)
    return handle_request(
        state,
        "textDocument/codeAction",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "range": range_,
            **extra,
        },
    )


def test_initialize_advertises_quickfix_and_extract() -> None:
    capabilities = handle_request(ServerState(), "initialize", {})["capabilities"]
    assert capabilities["codeActionProvider"]["codeActionKinds"] == [
        "quickfix",
        "refactor.extract",
    ]


def test_e001_quickfix_is_the_published_edit() -> None:
    actions = _code_actions(
        E001_SOURCE,
        {
            "start": {"line": 1, "character": 17},
            "end": {"line": 1, "character": 27},
        },
    )
    quickfixes = [action for action in actions if action["kind"] == "quickfix"]
    assert len(quickfixes) == 1
    action = quickfixes[0]
    assert action["diagnostics"][0]["code"] == "E001"
    edits = action["edit"]["changes"]["file:///main.poly"]
    assert _apply_workspace_edit(E001_SOURCE, edits) == E001_SOURCE.replace(
        "1 as usize", "1 as usize as i64"
    )


def test_e009_quickfix_inserts_the_clone() -> None:
    source = """\
fn take(s: String) -> i64 { s.len() as i64 }
fn main() -> i64 {
    let text = String::from("hi");
    take(text);
    println!("{}", text);
    0
}
"""
    actions = _code_actions(
        source,
        {
            "start": {"line": 4, "character": 19},
            "end": {"line": 4, "character": 23},
        },
    )
    quickfixes = [action for action in actions if action["kind"] == "quickfix"]
    assert quickfixes, actions
    edits = quickfixes[0]["edit"]["changes"]["file:///main.poly"]
    assert _apply_workspace_edit(source, edits).count("take(text.clone());") == 1


def test_quickfix_is_not_offered_away_from_the_diagnostic() -> None:
    actions = _code_actions(
        E001_SOURCE,
        {"start": {"line": 3, "character": 0}, "end": {"line": 3, "character": 0}},
    )
    assert [action for action in actions if action["kind"] == "quickfix"] == []


def test_extract_selection_into_a_function() -> None:
    source = """\
fn main() -> i64 {
    let a = 1;
    println!("{}", a);
    0
}
"""
    actions = _code_actions(
        source,
        {"start": {"line": 1, "character": 0}, "end": {"line": 2, "character": 22}},
    )
    extracts = [action for action in actions if action["kind"] == "refactor.extract"]
    assert len(extracts) == 1
    edited = _apply_workspace_edit(
        source, extracts[0]["edit"]["changes"]["file:///main.poly"]
    )
    assert "    extracted();" in edited
    assert "fn extracted() {" in edited
    assert edited.endswith("}\n")
    assert _lsp_diagnostics(edited) == []


def test_extract_refuses_a_block_that_uses_an_outer_binding() -> None:
    source = """\
fn main() -> i64 {
    let a = 1;
    let b = a + 1;
    0
}
"""
    actions = _code_actions(
        source,
        {"start": {"line": 2, "character": 0}, "end": {"line": 2, "character": 18}},
    )
    assert [action for action in actions if action["kind"] == "refactor.extract"] == []


def test_extract_refuses_a_selection_that_returns() -> None:
    source = """\
fn main() -> i64 {
    if true {
        return 1;
    }
    0
}
"""
    actions = _code_actions(
        source,
        {"start": {"line": 2, "character": 0}, "end": {"line": 2, "character": 13}},
    )
    assert [action for action in actions if action["kind"] == "refactor.extract"] == []


def test_code_action_kind_filter_is_honoured() -> None:
    actions = _code_actions(
        E001_SOURCE,
        {"start": {"line": 1, "character": 17}, "end": {"line": 1, "character": 27}},
        context={"only": ["refactor"]},
    )
    assert actions == []


def test_folding_ranges_group_blocks_and_comment_runs() -> None:
    state = _open(FOLD_SOURCE)
    result = handle_request(
        state,
        "textDocument/foldingRange",
        {"textDocument": {"uri": "file:///main.poly"}},
    )
    assert {"startLine": 2, "endLine": 5, "kind": "region"} in result
    assert {"startLine": 0, "endLine": 1, "kind": "comment"} in result


VARIANT_SOURCE = """\
enum Color { Red, Green, Rgb(i32, i32, i32) }
fn main() -> i64 {
    let c: Color = Color::Re
    let d: Color = Color::Blue
    0
}
"""

SIGNATURE_SOURCE = """\
struct Counter { total: i64 }
impl Counter {
    fn add(self, delta: i64) -> i64 { self.total + delta }
}
fn pair(a: i64, b: i64) -> i64 { a + b }
fn main() -> i64 {
    let c: Counter = Counter { total: 0 };
    let x: i64 = c.add(1, );
    let y: i64 = pair(1, 2);
    x + y
}
"""


def _completion(text: str, line: int, character: int) -> list[dict[str, Any]]:
    state = _open(text)
    return handle_request(
        state,
        "textDocument/completion",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": line, "character": character},
        },
    )


def _signature(text: str, line: int, character: int) -> dict[str, Any] | None:
    state = _open(text)
    return handle_request(
        state,
        "textDocument/signatureHelp",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": line, "character": character},
        },
    )


def test_completion_expands_enum_variants_after_path() -> None:
    items = _completion(VARIANT_SOURCE, 2, 28)
    variants = [item for item in items if item["kind"] == 20]
    assert [item["label"] for item in variants] == ["Red"]
    assert variants[0]["detail"] == "Color::Red"


def test_completion_lists_every_variant_for_unknown_prefix() -> None:
    items = _completion(VARIANT_SOURCE, 3, 26)
    variants = [item["label"] for item in items if item["kind"] == 20]
    assert variants == ["Red", "Green", "Rgb"]
    payload = next(item for item in items if item["label"] == "Rgb")
    assert payload["detail"] == "Color::Rgb(i32, i32, i32)"


UNKNOWN_SOURCE = """\
fn main() -> i64 {
    let c: Color = Color::Re
    0
}
"""


def test_completion_does_not_invent_variants_for_unknown_path() -> None:
    items = _completion(UNKNOWN_SOURCE, 1, 18)
    assert [item for item in items if item["kind"] == 20] == []


def test_signature_help_tracks_the_active_argument() -> None:
    first = _signature(SIGNATURE_SOURCE, 7, 23)
    assert first is not None
    assert first["signatures"][0]["label"] == "add(self, delta: i64) -> i64"
    assert first["signatures"][0]["activeParameter"] == 0
    second = _signature(SIGNATURE_SOURCE, 7, 25)
    assert second is not None
    assert second["signatures"][0]["activeParameter"] == 1


def test_signature_help_for_free_function_clamps_to_last_param() -> None:
    result = _signature(SIGNATURE_SOURCE, 8, 25)
    assert result is not None
    assert result["signatures"][0]["label"] == "pair(a: i64, b: i64) -> i64"
    assert result["signatures"][0]["activeParameter"] == 1


def test_signature_help_is_none_outside_a_call() -> None:
    assert _signature(SIGNATURE_SOURCE, 7, 27) is None


def test_initialize_advertises_signature_help() -> None:
    state = ServerState()
    result = handle_request(state, "initialize", {})
    assert result["capabilities"]["signatureHelpProvider"]["triggerCharacters"] == [
        "(",
        ",",
    ]


HIGHLIGHT_SOURCE = """\
fn add(a: i64) -> i64 { a + a }
fn main() -> i64 { add(1, 1) }
"""


def test_document_highlight_returns_every_occurrence() -> None:
    state = _open(HIGHLIGHT_SOURCE)
    result = handle_request(
        state,
        "textDocument/documentHighlight",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 0, "character": 3},
        },
    )
    starts = [
        (item["range"]["start"]["line"], item["range"]["start"]["character"])
        for item in result
    ]
    assert starts == [(0, 3), (1, 19)]
    assert all(item["kind"] == 1 for item in result)


def test_document_highlight_is_empty_off_an_identifier() -> None:
    state = _open(HIGHLIGHT_SOURCE)
    result = handle_request(
        state,
        "textDocument/documentHighlight",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 0, "character": 2},
        },
    )
    assert result == []


def test_selection_range_nests_word_line_document() -> None:
    state = _open(HIGHLIGHT_SOURCE)
    result = handle_request(
        state,
        "textDocument/selectionRange",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "positions": [{"line": 0, "character": 3}],
        },
    )
    word = result[0]["range"]
    line = result[0]["parent"]["range"]
    document = result[0]["parent"]["parent"]["range"]
    assert (word["start"]["character"], word["end"]["character"]) == (3, 6)
    assert line["start"]["character"] == 0
    assert document["start"] == {"line": 0, "character": 0}


HIERARCHY_SOURCE = """\
trait Shape { fn area(self) -> i64; }
struct Square { side: i64 }
impl Shape for Square {
    fn area(self) -> i64 { self.side }
}
fn helper(x: i64) -> i64 { x + 1 }
fn main() -> i64 { helper(1) }
"""


def test_workspace_symbol_filters_by_query() -> None:
    state = _open(HIERARCHY_SOURCE)
    result = handle_request(state, "workspace/symbol", {"query": "Square"})
    assert [item["name"] for item in result] == ["Square"]
    assert result[0]["kind"] == 23
    assert handle_request(state, "workspace/symbol", {"query": "nothing"}) == []


def test_call_hierarchy_lists_callers_and_callees() -> None:
    state = _open(HIERARCHY_SOURCE)
    prep = handle_request(
        state,
        "textDocument/prepareCallHierarchy",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 5, "character": 4},
        },
    )
    assert [item["name"] for item in prep] == ["helper"]
    incoming = handle_request(state, "callHierarchy/incomingCalls", {"item": prep[0]})
    assert [item["name"] for item in incoming] == ["main"]
    assert incoming[0]["fromRanges"]
    main = handle_request(
        state,
        "textDocument/prepareCallHierarchy",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 6, "character": 4},
        },
    )
    outgoing = handle_request(state, "callHierarchy/outgoingCalls", {"item": main[0]})
    assert [item["name"] for item in outgoing] == ["helper"]


def test_type_hierarchy_links_impl_and_trait() -> None:
    state = _open(HIERARCHY_SOURCE)
    prep = handle_request(
        state,
        "textDocument/prepareTypeHierarchy",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 1, "character": 9},
        },
    )
    assert [item["name"] for item in prep] == ["Square"]
    supertypes = handle_request(state, "typeHierarchy/supertypes", {"item": prep[0]})
    assert [item["name"] for item in supertypes] == ["Shape"]
    subtypes = handle_request(
        state,
        "typeHierarchy/subtypes",
        {"item": {"name": "Shape", "data": {"name": "Shape"}}},
    )
    assert [item["name"] for item in subtypes] == ["Square"]


def test_initialize_advertises_hierarchy_and_symbol_providers() -> None:
    state = ServerState()
    caps = handle_request(state, "initialize", {})["capabilities"]
    assert caps["workspaceSymbolProvider"] is True
    assert caps["callHierarchyProvider"] is True
    assert caps["typeHierarchyProvider"] is True


def test_document_color_reports_standard_library_calls() -> None:
    source = """\
include!("std:gui");

fn main() -> i64 {
    let a = Color::hex(0x2f7cf6);
    let b = Color::rgb(255, 0, 128);
    let c = Color::rgba(0, 0, 0, 128);
    0
}
"""
    state = _open(source)
    colors = handle_request(
        state,
        "textDocument/documentColor",
        {"textDocument": {"uri": "file:///main.poly"}},
    )
    assert len(colors) == 3
    assert [
        round(colors[0]["color"][key] * 255) for key in ("red", "green", "blue")
    ] == [
        47,
        124,
        246,
    ]
    assert round(colors[1]["color"]["blue"] * 255) == 128
    assert round(colors[2]["color"]["alpha"] * 255) == 128
    assert colors[0]["range"] == {
        "start": {"line": 3, "character": 12},
        "end": {"line": 3, "character": 32},
    }


def test_initialize_advertises_document_color() -> None:
    capabilities = handle_request(ServerState(), "initialize", {})["capabilities"]
    assert capabilities["colorProvider"] is True


TWO_LOCALS = """\
fn a() -> i64 {
    let x: i64 = 1;
    x + 1
}
fn b() -> i64 {
    let x: i64 = 2;
    x * 2
}
fn main() -> i64 { a() + b() }
"""


def test_definition_on_a_local_variable_finds_its_let() -> None:
    state = _open(TWO_LOCALS)
    result = handle_request(
        state,
        "textDocument/definition",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 6, "character": 4},
        },
    )

    assert result == {
        "uri": "file:///main.poly",
        "range": {
            "start": {"line": 5, "character": 8},
            "end": {"line": 5, "character": 9},
        },
    }


def test_references_lists_the_binding_this_use_means() -> None:
    state = _open(TWO_LOCALS)
    result = handle_request(
        state,
        "textDocument/references",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 6, "character": 4},
            "context": {"includeDeclaration": True},
        },
    )

    lines = [
        (item["range"]["start"]["line"], item["range"]["start"]["character"])
        for item in result
    ]
    assert lines == [(5, 8), (6, 4)]


def test_rename_rewrites_only_the_binding_under_the_cursor() -> None:
    state = _open(TWO_LOCALS)
    result = handle_request(
        state,
        "textDocument/rename",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 6, "character": 4},
            "newName": "y",
        },
    )

    spans = result["changes"]["file:///main.poly"]
    assert spans == [
        {
            "range": {
                "start": {"line": 5, "character": 8},
                "end": {"line": 5, "character": 9},
            },
            "newText": "y",
        },
        {
            "range": {
                "start": {"line": 6, "character": 4},
                "end": {"line": 6, "character": 5},
            },
            "newText": "y",
        },
    ]


def test_rename_of_a_function_stays_program_wide() -> None:
    state = _open()
    result = handle_request(
        state,
        "textDocument/rename",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 0, "character": 4},
            "newName": "sum",
        },
    )

    spans = result["changes"]["file:///main.poly"]
    assert [span["range"]["start"]["line"] for span in spans] == [0, 1]


def test_references_on_a_name_no_scope_binds_is_empty() -> None:
    state = _open('fn main() -> i64 { println!("hi"); 0 }\n')
    result = handle_request(
        state,
        "textDocument/references",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 0, "character": 20},
            "context": {"includeDeclaration": True},
        },
    )

    assert result == []


def test_references_on_a_function_lists_declaration_and_calls() -> None:
    state = _open()
    result = handle_request(
        state,
        "textDocument/references",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 1, "character": 20},
            "context": {"includeDeclaration": True},
        },
    )

    lines = [item["range"]["start"]["line"] for item in result]
    assert lines == [0, 1]


def test_initialize_advertises_references() -> None:
    state = ServerState()
    result = handle_request(state, "initialize", {"capabilities": {}})
    assert result["capabilities"]["referencesProvider"] is True


TYPED_LOCALS = """fn main() -> i64 {
    let total: i64 = 1;
    let plain = 2;
    total + plain
}
"""


def test_hover_on_a_local_states_its_declared_type_and_where_it_came_from() -> None:
    state = _open(TYPED_LOCALS)
    result = handle_request(
        state,
        "textDocument/hover",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 3, "character": 5},
        },
    )

    value = result["contents"]["value"]
    assert "let total: i64" in value
    assert "(local)" in value
    assert "in `main`" in value
    assert "declared at line 2" in value


def test_hover_on_an_unannotated_local_says_so_instead_of_guessing() -> None:
    state = _open(TYPED_LOCALS)
    result = handle_request(
        state,
        "textDocument/hover",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 3, "character": 12},
        },
    )

    value = result["contents"]["value"]
    assert "let plain" in value
    assert "no type annotation" in value


def test_hover_on_a_function_still_uses_the_symbol_card() -> None:
    state = _open(TYPED_LOCALS)
    result = handle_request(
        state,
        "textDocument/hover",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 0, "character": 4},
        },
    )

    assert "main" in result["contents"]["value"]
    assert "(local)" not in result["contents"]["value"]


def test_completion_offers_the_visible_local_with_its_type() -> None:
    state = _open(TYPED_LOCALS)
    result = handle_request(
        state,
        "textDocument/completion",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 3, "character": 5},
        },
    )

    labels = {item["label"]: item for item in result}
    assert "total" in labels
    assert labels["total"]["kind"] == 6
    assert labels["total"]["detail"] == "local: i64"


def test_completion_does_not_offer_another_functions_local() -> None:
    text = """fn a() -> i64 {
    let hidden: i64 = 1;
    hidden
}

fn b() -> i64 {
    0
}
"""
    state = _open(text)
    result = handle_request(
        state,
        "textDocument/completion",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 6, "character": 4},
        },
    )

    assert "hidden" not in {item["label"] for item in result}


def test_completion_does_not_offer_a_name_declared_later() -> None:
    text = """fn main() -> i64 {
    later
    let later: i64 = 1;
    later
}
"""
    state = _open(text)
    result = handle_request(
        state,
        "textDocument/completion",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 1, "character": 4},
        },
    )

    assert "later" not in {item["label"] for item in result}


def test_completion_offers_a_parameter_as_a_parameter() -> None:
    text = """fn add(left: i64, right: i64) -> i64 {
    left
}
"""
    state = _open(text)
    result = handle_request(
        state,
        "textDocument/completion",
        {
            "textDocument": {"uri": "file:///main.poly"},
            "position": {"line": 1, "character": 4},
        },
    )

    labels = {item["label"]: item for item in result}
    assert labels["left"]["detail"] == "parameter: i64"
