"""Hover, definition, document symbols, and semantic tokens share one index."""

from __future__ import annotations

from typing import Any

from api.lsp import ServerState, handle_request

URI = "file:///symbols.poly"

SOURCE = """\
struct Point { x: i64, y: i64 }

impl Point {
    fn norm(self) -> i64 {
        self.x + self.y
    }
}

fn distance(p: Point) -> i64 {
    let total: i64 = p.x;
    total
}

fn main() -> i64 {
    let p = Point { x: 1, y: 2 };
    let n = distance(p);
    let n = n + 1;
    n  // tail
}
"""


def _open(text: str = SOURCE) -> ServerState:
    state = ServerState()
    handle_request(
        state,
        "textDocument/didOpen",
        {"textDocument": {"uri": URI, "text": text}},
    )
    return state


def _request(state: ServerState, method: str, line: int, character: int) -> Any:
    return handle_request(
        state,
        method,
        {
            "textDocument": {"uri": URI},
            "position": {"line": line, "character": character},
        },
    )


def test_initialize_advertises_hover_symbols_and_tokens():
    state = ServerState()
    answer = handle_request(state, "initialize", {"capabilities": {}})
    capabilities = answer["capabilities"]
    assert capabilities["hoverProvider"] is True
    assert capabilities["documentSymbolProvider"] is True
    provider = capabilities["semanticTokensProvider"]
    assert provider["full"] is True
    assert "keyword" in provider["legend"]["tokenTypes"]
    assert provider["legend"]["tokenModifiers"] == ["declaration"]


def test_hover_on_a_call_shows_the_signature_and_declaration():
    state = _open()
    hover = _request(state, "textDocument/hover", 15, 14)  # `distance` in the call
    assert hover is not None
    assert "fn distance(p: Point) -> i64" in hover["contents"]["value"]
    assert "declared at line 9" in hover["contents"]["value"]
    assert hover["range"] == {
        "start": {"line": 15, "character": 12},
        "end": {"line": 15, "character": 20},
    }


def test_hover_marks_a_generator_and_its_driving_protocol():
    text = """
fn counter(n: i64) -> Iterator<i64> {
    let mut i = 0;
    while i < n { yield i; i = i + 1; }
}

async fn ticks() -> AsyncIterator<i64> {
    yield 1;
}

fn main() -> i64 { counter(2) }
"""
    state = _open(text)
    hover = _request(state, "textDocument/hover", 1, 6)  # `counter` in `fn counter`
    assert hover is not None
    value = hover["contents"]["value"]
    assert "fn counter(n: i64) -> Iterator<i64>" in value
    assert "generator: drive with resume()/send()" in value
    async_hover = _request(state, "textDocument/hover", 6, 10)
    assert async_hover is not None
    assert "async generator" in async_hover["contents"]["value"]


def test_hover_on_a_parameter_and_a_binding():
    state = _open()
    parameter = _request(state, "textDocument/hover", 8, 13)
    assert parameter is not None
    assert "p: Point" in parameter["contents"]["value"]
    binding = _request(state, "textDocument/hover", 9, 11)
    assert binding is not None
    assert "let total: i64" in binding["contents"]["value"]
    untyped = _request(state, "textDocument/hover", 15, 9)
    assert untyped is not None
    assert "let n" in untyped["contents"]["value"]


def test_hover_on_a_method_inside_impl():
    state = _open()
    hover = _request(state, "textDocument/hover", 3, 9)
    assert hover is not None
    assert "fn norm(self) -> i64" in hover["contents"]["value"]
    assert "(method)" in hover["contents"]["value"]


def test_definition_resolves_functions_parameters_and_bindings():
    state = _open()
    function = _request(state, "textDocument/definition", 15, 14)
    assert function == {
        "uri": URI,
        "range": {
            "start": {"line": 8, "character": 0},
            "end": {"line": 8, "character": 8},
        },
    }
    parameter = _request(state, "textDocument/definition", 9, 21)
    assert parameter["range"]["start"] == {"line": 8, "character": 12}
    binding = _request(state, "textDocument/definition", 15, 9)
    assert binding["range"]["start"] == {"line": 15, "character": 8}


def test_a_shadowed_binding_resolves_to_the_nearest_declaration():
    state = _open()
    use = _request(state, "textDocument/definition", 16, 12)  # `n` in `n + 1`
    assert use["range"]["start"] == {"line": 15, "character": 8}
    tail = _request(state, "textDocument/definition", 17, 5)  # the tail `n`
    assert tail["range"]["start"] == {"line": 16, "character": 8}


def test_definition_of_an_unknown_word_is_null():
    state = _open()
    assert _request(state, "textDocument/definition", 17, 8) is None  # on `//`
    assert _request(state, "textDocument/hover", 17, 8) is None


def test_document_symbols_nest_fields_and_methods_under_the_struct():
    state = _open()
    symbols = handle_request(
        state, "textDocument/documentSymbol", {"textDocument": {"uri": URI}}
    )
    assert [symbol["name"] for symbol in symbols] == ["Point", "distance", "main"]
    point = symbols[0]
    assert point["detail"] == "struct Point (2 fields)"
    assert [child["name"] for child in point["children"]] == ["x", "y", "norm"]
    assert point["children"][2]["detail"] == "fn norm(self) -> i64"
    assert point["range"]["start"] == {"line": 0, "character": 0}
    assert symbols[1].get("children", []) == []


def test_semantic_tokens_use_five_integers_and_delta_positions():
    state = _open()
    answer = handle_request(
        state, "textDocument/semanticTokens/full", {"textDocument": {"uri": URI}}
    )
    data = answer["data"]
    assert data and len(data) % 5 == 0
    line = 0
    character = 0
    for index in range(0, len(data), 5):
        delta_line, delta_character, length, _type, _modifiers = data[index : index + 5]
        assert delta_line >= 0
        assert length > 0
        line += delta_line
        character = delta_character if delta_line else character + delta_character
        assert character >= 0
    first = data[0:5]
    assert first[0] == 0 and first[1] == 0
    assert first[3] == 0  # keyword: `struct`


def test_semantic_tokens_cover_keywords_comments_and_declarations():
    state = _open()
    answer = handle_request(
        state, "textDocument/semanticTokens/full", {"textDocument": {"uri": URI}}
    )
    data = answer["data"]
    legend_types = [
        "keyword",
        "function",
        "type",
        "variable",
        "property",
        "string",
        "number",
        "comment",
        "operator",
    ]
    seen = {legend_types[data[index + 3]] for index in range(0, len(data), 5)}
    assert {"keyword", "function", "type", "comment", "number"} <= seen
    modifiers = [data[index + 4] for index in range(0, len(data), 5)]
    assert 1 in modifiers  # at least one declaration
