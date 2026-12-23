"""One binding per binder: the shape a scope-aware definition and rename need.

`unresolved()` says a use has no answer. `bindings()` says *which* answer it has,
which is the question an editor asks when two functions each declare `x` and only
one of them should be renamed. These cases pin the binding identity, its kind, and
the position lookup `binding_at()` exposes.

What this deliberately does not answer: an item's uses are the `Ident` nodes the
walk visits, so a `Path` segment (`mod::name`) is not among them — the test below
states that limit instead of pretending otherwise.
"""

from __future__ import annotations

from compiler.analysis.scope import Binding, binding_at, bindings
from compiler.core.lexer import Lexer
from compiler.core.parser import Parser


def _program(source: str):
    return Parser(Lexer(source).lex()).parse_program()


def _named(source: str, name: str) -> list[Binding]:
    return [binding for binding in bindings(_program(source)) if binding.name == name]


TWO_FUNCTIONS = """
fn a() -> i64 {
    let x: i64 = 1;
    x + 1
}
fn b() -> i64 {
    let x: i64 = 2;
    x * 2
}
"""


def test_two_functions_each_get_their_own_binding():
    found = _named(TWO_FUNCTIONS, "x")
    assert len(found) == 2
    assert [binding.kind for binding in found] == ["local", "local"]
    assert [[use.line for use in binding.uses] for binding in found] == [[4], [8]]


def test_a_parameter_is_a_binding_a_body_can_use():
    source = """
fn echo(value: i64) -> i64 { value + value }
"""
    found = _named(source, "value")
    assert len(found) == 1
    assert found[0].kind == "param"
    assert len(found[0].uses) == 2


def test_a_for_pattern_binds_inside_the_body_only():
    source = """
fn main() -> i64 {
    let mut total: i64 = 0;
    for n in vec![1, 2] {
        total = total + n;
    }
    total
}
"""
    found = _named(source, "n")
    assert len(found) == 1
    assert found[0].kind == "local"
    assert [use.line for use in found[0].uses] == [5]


def test_a_closure_parameter_is_its_own_binding():
    source = """
fn main() -> i64 {
    let f = |v: i64| v + 1;
    let g = |v: i64| v * 2;
    f(g(1))
}
"""
    found = _named(source, "v")
    assert len(found) == 2
    assert all(binding.kind == "param" for binding in found)


def test_a_guard_let_binds_after_the_guard_in_the_same_scope():
    source = """
fn main() -> i64 {
    let maybe: Option<i64> = Some(3);
    guard let Some(v) = maybe else { return 0 };
    v + 1
}
"""
    found = _named(source, "v")
    assert len(found) == 1
    assert [use.line for use in found[0].uses] == [5]


def test_shadowing_keeps_both_bindings_and_splits_the_uses():
    source = """
fn main() -> i64 {
    let x: i64 = 1;
    let y = x;
    let x: i64 = x + 1;
    x + y
}
"""
    found = _named(source, "x")
    assert len(found) == 2
    # The first `x` answers both `let y = x;` and the `x + 1` on the next line;
    # the second answers only the final `x + y`.
    assert [len(binding.uses) for binding in found] == [2, 1]
    assert [use.line for use in found[0].uses] == [4, 5]
    assert [use.line for use in found[1].uses] == [6]


def test_a_match_arm_pattern_is_scoped_to_the_arm():
    source = """
fn main() -> i64 {
    let pair = (1, 2);
    match pair {
        (a, b) => a + b,
    }
}
"""
    assert len(_named(source, "a")) == 1
    assert len(_named(source, "b")) == 1


def test_a_catch_handler_name_is_a_binding():
    source = """
fn main() -> i64 {
    catch {
        let n = 0;
    } handle e: Bad {
        println!("{}", e);
    }
    0
}
"""
    found = _named(source, "e")
    assert len(found) == 1
    assert found[0].kind == "catch"


def test_a_module_declaration_is_an_item_binding():
    source = """
fn helper() -> i64 { 1 }
fn main() -> i64 { helper() }
"""
    found = _named(source, "helper")
    assert [binding.kind for binding in found] == ["item"]
    assert [use.line for use in found[0].uses] == [3]


def test_binding_at_finds_the_use_and_the_declaration():
    program = _program(TWO_FUNCTIONS)
    # `x` in `x + 1` on line 4, column 5.
    used = binding_at(program, 4, 5)
    assert used is not None
    assert used.node.line == 3 and used.node.name == "x"
    assert [use.line for use in used.uses] == [4]
    # A column inside the declaration's own name finds the same binding; the
    # second walk builds fresh objects, so positions are compared, not identity.
    declared = binding_at(program, 3, 9)
    assert declared is not None
    assert (declared.kind, declared.node.line, declared.node.col) == (
        used.kind,
        used.node.line,
        used.node.col,
    )


def test_binding_at_a_column_outside_the_name_does_not_answer():
    program = _program(TWO_FUNCTIONS)
    # Line 4 is `    x + 1`, so column 6 is the `+`, not the `x`.
    assert binding_at(program, 4, 7) is None


def test_binding_at_returns_none_for_a_name_no_scope_introduces():
    program = _program('fn main() -> i64 { println!("{}", 1); 0 }')
    assert binding_at(program, 1, 22) is None


def test_a_module_member_is_not_a_binding_of_this_walk():
    # A `mod` member is reachable only as a `Path` segment, and this walk treats
    # `Path` as opaque because the namespacing pass owns that resolution. So a
    # member creates no binding here, and editing one cannot rely on the use list
    # alone — which is why the LSP keeps the lexical rename for items.
    source = """
mod pkg {
    fn helper() -> i64 { 1 }
}
fn main() -> i64 { pkg::helper() }
"""
    assert _named(source, "helper") == []
    # The module itself is a binding: it is what `pkg::` starts from.
    assert [binding.kind for binding in _named(source, "pkg")] == ["item"]
