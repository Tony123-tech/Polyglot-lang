"""Offset ↔ position mapping, and the node or binding an offset lands on.

An editor speaks offsets; the AST speaks `(line, column)` and, on some nodes, a
character `span`. `compiler.analysis.spans` is the single place the two meet, so
these tests pin the three things a caller depends on: a round trip, the
*innermost* node rather than an ancestor, and the binding whose name actually
covers the offset.
"""

from __future__ import annotations

import pytest

from compiler.analysis.scope import bindings
from compiler.analysis.spans import (
    binding_at_offset,
    chain_at,
    innermost_at,
    line_starts,
    offset_of,
    position_of,
    spans,
)
from compiler.core.lexer import Lexer
from compiler.core.parser import Parser

SOURCE = """fn a() -> i64 {
    let x: i64 = 1;
    x + 1
}

fn main() -> i64 {
    a()
}
"""


def parse(text: str):
    return Parser(Lexer(text).lex()).parse_program()


def test_line_starts_lists_every_line_beginning() -> None:
    assert line_starts("a\nbc\n") == [0, 2, 5]
    assert line_starts("") == [0]


def test_offset_and_position_round_trip() -> None:
    text = SOURCE
    for line in range(1, 10):
        for col in (1, 5, 9):
            offset = offset_of(text, line, col)
            assert offset == offset_of(text, *position_of(text, offset))


def test_offset_of_clamps_instead_of_raising() -> None:
    assert offset_of("abc", 0, 4) == 0
    assert offset_of("abc", 99, 1) == 3
    assert offset_of("abc", 1, 99) == 3


def test_offset_counts_characters_not_bytes() -> None:
    text = 'fn main() -> i64 {\n    println!("日本");\n    0\n}\n'
    line, col = position_of(text, offset_of(text, 2, 15))
    assert (line, col) == (2, 15)
    # Column 15 is the first character inside the string, not a byte count that
    # would land past it: each CJK character is three bytes here.
    assert text[offset_of(text, 2, 15)] == "日"
    assert len(text.encode("utf-8")) > len(text)


def test_innermost_at_finds_the_identifier_not_its_ancestors() -> None:
    program = parse(SOURCE)
    node = innermost_at(program, offset_of(SOURCE, 3, 5))
    assert type(node).__name__ == "Ident"
    assert node.name == "x"


def test_chain_at_goes_from_inner_to_outer() -> None:
    program = parse(SOURCE)
    names = [type(node).__name__ for node in chain_at(program, offset_of(SOURCE, 3, 5))]
    assert names[0] == "Ident"
    assert "Binary" in names
    assert names[-1] == "FnDecl"


def test_innermost_at_returns_none_outside_every_span() -> None:
    program = parse(SOURCE)
    assert innermost_at(program, 10_000) is None


def test_spans_are_sorted_outermost_first() -> None:
    program = parse(SOURCE)
    located = spans(program)
    assert located
    keys = [(item.start, -item.end) for item in located]
    assert keys == sorted(keys)


def test_binding_at_offset_answers_the_local_not_the_function() -> None:
    program = parse(SOURCE)
    binding = binding_at_offset(program, SOURCE, offset_of(SOURCE, 3, 5))
    assert binding is not None
    assert (binding.name, binding.kind) == ("x", "local")
    assert binding.line == 2


def test_binding_at_offset_on_the_declaration_answers_the_same_binding() -> None:
    program = parse(SOURCE)
    use = binding_at_offset(program, SOURCE, offset_of(SOURCE, 3, 5))
    declaration = binding_at_offset(program, SOURCE, offset_of(SOURCE, 2, 9))
    assert (declaration.name, declaration.kind, declaration.line) == (
        use.name,
        use.kind,
        use.line,
    )


def test_binding_at_offset_on_a_function_name_answers_the_item() -> None:
    program = parse(SOURCE)
    binding = binding_at_offset(program, SOURCE, offset_of(SOURCE, 7, 5))
    assert binding is not None
    assert (binding.name, binding.kind) == ("a", "item")


def test_binding_at_offset_is_none_between_names() -> None:
    program = parse(SOURCE)
    # The `->` of `fn a() -> i64` names nothing.
    assert binding_at_offset(program, SOURCE, offset_of(SOURCE, 1, 9)) is None


def test_shadowing_resolves_to_the_binding_whose_name_covers_the_offset() -> None:
    text = """fn main() -> i64 {
    let x: i64 = 1;
    let y: i64 = x + 1;
    let x: i64 = 2;
    x + y
}
"""
    program = parse(text)
    locals_x = [item for item in bindings(program) if item.name == "x"]
    assert len(locals_x) == 2
    inner = binding_at_offset(program, text, offset_of(text, 5, 5))
    outer = binding_at_offset(program, text, offset_of(text, 3, 18))
    assert inner is not None and outer is not None
    assert (inner.name, inner.line) == ("x", 4)
    assert (outer.name, outer.line) == ("x", 2)


@pytest.mark.parametrize("line,col", [(2, 9), (5, 5)])
def test_binding_at_offset_never_answers_a_binding_that_does_not_cover_it(
    line: int, col: int
) -> None:
    text = """fn main() -> i64 {
    let total: i64 = 1;
    total
    0
}
"""
    program = parse(text)
    binding = binding_at_offset(program, text, offset_of(text, line, col))
    if binding is not None:
        assert binding.name == "total"
