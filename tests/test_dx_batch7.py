"""Batch 7: async trait methods and the rename/watcher/moniker/token LSP items."""

from __future__ import annotations

from api.lsp import ServerState, handle_request
from compiler.core.ast_nodes import TraitDecl
from compiler.core.lexer import lex
from compiler.core.parser import parse

URI = "file:///t.poly"

ASYNC_TRAIT = """\
trait Fetch {
    async fn get(&self) -> i64;
}
struct Client { n: i64 }
impl Fetch for Client {
    async fn get(&self) -> i64 { self.n }
}
"""

SOURCE = """\
fn total(x: i64) -> i64 {
    x + total(x - 1)
}
"""


def _state(text: str) -> ServerState:
    state = ServerState()
    state.documents[URI] = text
    return state


def test_async_trait_method_is_parsed_and_marked() -> None:
    program = parse(lex(ASYNC_TRAIT))
    trait = next(item for item in program.items if isinstance(item, TraitDecl))
    method = next(item for item in trait.items if item.fn is not None).fn
    assert method.is_async is True
    assert method.body is None


def test_operator_tokens_are_emitted() -> None:
    data = handle_request(
        _state(SOURCE),
        "textDocument/semanticTokens/full",
        {"textDocument": {"uri": URI}},
    )["data"]
    from api.lsp import _TOKEN_TYPE_INDEX, _TOKEN_TYPES

    operator_index = _TOKEN_TYPE_INDEX["operator"]
    types = [data[index + 3] for index in range(0, len(data), 5)]
    assert _TOKEN_TYPES[operator_index] == "operator"
    assert operator_index in types


def test_prepare_rename_returns_the_first_range_and_the_name() -> None:
    result = handle_request(
        _state(SOURCE),
        "textDocument/prepareRename",
        {"textDocument": {"uri": URI}, "position": {"line": 1, "character": 9}},
    )
    assert result["placeholder"] == "total"
    assert result["range"]["start"] == {"line": 0, "character": 3}


def test_linked_editing_covers_every_occurrence() -> None:
    result = handle_request(
        _state(SOURCE),
        "textDocument/linkedEditingRange",
        {"textDocument": {"uri": URI}, "position": {"line": 1, "character": 9}},
    )
    assert len(result["ranges"]) == 2
    assert result["wordPattern"] == r"\btotal\b"


def test_moniker_is_document_local() -> None:
    result = handle_request(
        _state(SOURCE),
        "textDocument/moniker",
        {"position": {"line": 1, "character": 9}, "textDocument": {"uri": URI}},
    )
    assert result == [
        {
            "scheme": "polyglot",
            "identifier": f"{URI}#total",
            "unique": "document",
            "kind": "local",
        }
    ]


def test_watched_files_republish_diagnostics_for_open_documents() -> None:
    state = _state("fn main() -> i64 { 0 }\n")
    handle_request(state, "workspace/didChangeWatchedFiles", {"changes": []})
    assert state.notifications
    assert state.notifications[-1]["method"] == "textDocument/publishDiagnostics"


def test_initialize_advertises_the_new_capabilities() -> None:
    capabilities = handle_request(ServerState(), "initialize", {})["capabilities"]
    assert capabilities["linkedEditingRangeProvider"] is True
    assert capabilities["monikerProvider"] == {"scheme": "polyglot"}
