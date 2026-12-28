"""A `struct`/`enum` declared inside a block resolves like a top-level one.

`translate_item` emits the class where the declaration stands, but every
registry the expression pass consults (`struct_names`, `enum_names`,
`enum_variants`, the payload field types) used to be filled from the program's
top level only. A block-scoped type was therefore emitted and unreachable:
`E::A(-18)` decayed to a bare `A(...)` and `S { x: 1 }` decayed to a dict, so
the reference answered `NameError` / a dict where the fuzzer's other lanes
answered a variant / a struct. These are the cases that reached it.
"""

from __future__ import annotations

import contextlib
import io

from backends.python.translator import Translator
from backends.registry import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse


def run(source: str) -> list[str]:
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        namespace["main"]()
    return [line for line in out.getvalue().splitlines() if line.strip()]


def test_block_scoped_enum_payload_constructs_a_variant() -> None:
    assert run(
        """
fn main() {
    enum E { A(i64), B }
    let e: E = E::A(-18);
    match e {
        E::A(n) => println!(n),
        E::B => println!(0),
    }
}
"""
    ) == ["-18"]


def test_block_scoped_enum_unit_variant_is_reachable() -> None:
    assert run(
        """
fn main() {
    enum E { A(i64), B }
    let e: E = E::B;
    match e {
        E::A(_) => println!("a"),
        E::B => println!("b"),
    }
}
"""
    ) == ["b"]


def test_block_scoped_struct_literal_is_a_struct_not_a_dict() -> None:
    assert run(
        """
fn main() {
    struct S { x: i64 }
    let s: S = S { x: 7 };
    println!(s.x);
}
"""
    ) == ["7"]


def test_block_scoped_types_do_not_leak_past_their_block() -> None:
    # The registries are snapshotted per block: a `NameError` for a use outside
    # the block is the front end's business, not a translation-time name that
    # silently resolves.
    translator = Translator()
    translator.translate_program(
        parse(
            lex(
                """
fn main() {
    enum E { A(i64), B }
    struct S { x: i64 }
    let e: E = E::A(1);
    0
}
"""
            )
        )
    )
    assert "E" not in translator.enum_names
    assert "S" not in translator.struct_names
    assert "E" not in translator.enum_variants
