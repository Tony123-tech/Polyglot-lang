"""Batch 6: associated types, diagnostic tags, range and on-type formatting."""

from __future__ import annotations

from api.formatting import format_lines, format_on_type, format_range
from api.lsp import ServerState, handle_request
from compiler.core.ast_nodes import ImplBlock, TraitDecl
from compiler.core.lexer import lex
from compiler.core.parser import parse
from compiler.types.traits import trait_check_impl_completeness

ASSOC = """\
trait Container {
    type Item;
    fn first(&self) -> Self::Item;
}
struct Holder { v: i64 }
impl Container for Holder {
    type Item = i64;
    fn first(&self) -> i64 { self.v }
}
"""

MISSING_ASSOC = """\
trait Container {
    type Item;
    fn first(&self) -> Self::Item;
}
struct Holder { v: i64 }
impl Container for Holder {
    fn first(&self) -> i64 { self.v }
}
"""

DEAD = """\
fn main() -> i64 {
    let unused = 3;
    0
}
"""


def _open(text: str) -> ServerState:
    state = ServerState()
    state.documents["file:///t.poly"] = text
    return state


def test_trait_keeps_the_associated_type_name() -> None:
    program = parse(lex(ASSOC))
    trait = next(item for item in program.items if isinstance(item, TraitDecl))
    names = [item.name for item in trait.items if item.fn is None]
    assert names == ["Item"]


def test_associated_type_resolves_through_self_in_a_signature() -> None:
    program = parse(lex(ASSOC))
    trait = next(item for item in program.items if isinstance(item, TraitDecl))
    first = next(item for item in trait.items if item.fn is not None).fn
    assert first.ret is not None
    assert getattr(first.ret, "name", "") == "Self::Item"


def test_impl_supplying_the_associated_type_is_complete() -> None:
    program = parse(lex(ASSOC))
    trait = next(item for item in program.items if isinstance(item, TraitDecl))
    impls = [item for item in program.items if isinstance(item, ImplBlock)]
    result = trait_check_impl_completeness(trait, impls)
    assert result["complete"] is True
    assert result["impls"][0]["missing_associated"] == []


def test_impl_omitting_the_associated_type_is_e006() -> None:
    program = parse(lex(MISSING_ASSOC))
    trait = next(item for item in program.items if isinstance(item, TraitDecl))
    impls = [item for item in program.items if isinstance(item, ImplBlock)]
    result = trait_check_impl_completeness(trait, impls)
    assert result["complete"] is False
    assert result["code"] == "E006"
    assert result["impls"][0]["missing_associated"] == ["Item"]


def test_dead_binding_is_published_as_unnecessary() -> None:
    state = _open(DEAD)
    handle_request(
        state,
        "textDocument/didOpen",
        {"textDocument": {"uri": "file:///t.poly", "text": DEAD}},
    )
    found = [
        diagnostic
        for notification in state.notifications
        if notification["method"] == "textDocument/publishDiagnostics"
        for diagnostic in notification["params"]["diagnostics"]
        if diagnostic.get("tags") == [1]
    ]
    assert found
    assert found[0]["code"] == "lint/dead-code"
    assert found[0]["severity"] == 4
    assert found[0]["range"]["start"]["line"] == 1


def test_range_formatting_only_touches_the_requested_lines() -> None:
    text = "fn main() -> i64 {\n  zero\n     return 0;\n}\n"
    edits = format_range(text, 1, 2)
    assert [edit["range"]["start"]["line"] for edit in edits] == [1, 2]
    assert edits[0]["newText"] == "    zero"
    assert edits[1]["newText"] == "    return 0;"


def test_formatting_ignores_braces_in_strings_and_comments() -> None:
    text = 'fn main() -> i64 {\nlet s = "}";\nreturn 0;\n}\n'
    assert (
        format_lines(text, 0, 3)
        == 'fn main() -> i64 {\n    let s = "}";\n    return 0;\n}\n'
    )


def test_closing_brace_dedents_to_the_opening_level() -> None:
    text = "fn main() -> i64 {\nreturn 0;\n}\n"
    assert format_lines(text, 1, 2) == "fn main() -> i64 {\n    return 0;\n}\n"


def test_on_type_formats_only_for_the_trigger_characters() -> None:
    text = "fn main() -> i64 {\nreturn 0;\n}\n"
    assert format_on_type(text, 1, "\n") == format_range(text, 1, 1)
    assert format_on_type(text, 1, "]") == []


def test_initialize_advertises_both_formatting_kinds() -> None:
    capabilities = handle_request(ServerState(), "initialize", {})["capabilities"]
    assert capabilities["documentRangeFormattingProvider"] is True
    assert (
        capabilities["documentOnTypeFormattingProvider"]["firstTriggerCharacter"] == "}"
    )


def test_lifetime_annotations_parse_and_are_erased() -> None:
    program = parse(lex("fn pick<'a>(x: &'a i64) -> &'a i64 { x }\n"))
    fn = program.items[0]
    assert fn.generics == []  # 'a is a lifetime, not a type parameter
    params = fn.params
    assert len(params) == 1
    from compiler.core.ast_nodes import TypeRef

    assert isinstance(params[0].ty, TypeRef)
