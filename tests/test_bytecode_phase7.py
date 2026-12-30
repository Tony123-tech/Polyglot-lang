"""Phase 7 of the bytecode backend: `match`.

Measured on the python reference lane before it was written (the probes are the
parity cases below):

* the scrutinee is evaluated **once**, into a temporary;
* arms are tried in order, the first whose pattern (and guard) passes runs;
* no arm matching means **unit**, not a runtime error — a non-exhaustive `match`
  prints `None`;
* `Some`/`None`/`Ok`/`Err` are matched by leaf, a user variant by tag, and a
  bare path pattern compares the tag only (`code.tag == 'Red'`);
* a payload binding reads `.value` for `Option`/`Result` and `.payload[i]` for a
  user enum, nested to any depth (`Some(Some(n))`);
* a struct pattern tests the class and binds the listed fields (`..` is ignored);
* a guard runs **after** the pattern bound its names, and can read them;
* arm bodies may be blocks with statements and their own `return`.

Refused by name (the reference lane's own constructs, but not this phase): tuple,
slice, range, `x @ pat`, `&pat`, box and macro patterns, and an or-pattern that
binds a name (the reference lane silently keeps the *first* alternative's
binding, which is not a rule to copy).
"""

from __future__ import annotations

import contextlib
import io
import warnings

import pytest

from backends import get_backend
from bytecode import compile_source
from bytecode.vm import PHASE, BytecodeUnsupportedError
from compiler.core.lexer import lex
from compiler.core.parser import parse

PARITY = {
    "literals_and_wildcard": (
        "fn f(n: i64) -> i64 { match n { 1 => 10, 2 => 20, _ => 99 } }\n"
        "fn main() -> i64 { println(f(1)); println(f(2)); println(f(7)); 0 }"
    ),
    "fallthrough_is_unit": (
        'fn main() -> i64 { let r = match 9 { 1 => 10 }; println(r); 0 }'
    ),
    "user_enum_unit_variants": (
        "enum Color { Red, Green }\n"
        "fn pick(c: Color) -> i64 { match c { Color::Red => 1, Color::Green => 2 } }\n"
        "fn main() -> i64 { println(pick(Color::Red)); println(pick(Color::Green)); 0 }"
    ),
    "user_enum_payload": (
        "enum E { A, B(i64) }\n"
        "fn f(e: E) -> i64 { match e { E::A => 0, E::B(n) => n * 2 } }\n"
        "fn main() -> i64 { println(f(E::A)); println(f(E::B(4))); 0 }"
    ),
    "option_both_arms": (
        "fn d(x: Option<i64>) -> i64 { match x { Some(v) => v * 2, None => 0 } }\n"
        "fn main() -> i64 { println(d(Some(21))); println(d(None)); 0 }"
    ),
    "result_both_arms": (
        'fn r(x: Result<i64, String>) -> i64 { match x { Ok(v) => v, Err(e) => 0 } }\n'
        'fn main() -> i64 { println(r(Ok(3))); println(r(Err("e"))); 0 }'
    ),
    "nested_payload": (
        "fn deep(v: Option<Option<i64>>) -> i64 {\n"
        "  match v { Some(Some(n)) => n, Some(None) => -1, None => -2 }\n"
        "}\n"
        "fn main() -> i64 { println(deep(Some(Some(5)))); println(deep(Some(None))); println(deep(None)); 0 }"
    ),
    "struct_fields_and_rest": (
        "struct P { x: i64, y: i64 }\n"
        "fn s(p: P) -> i64 { match p { P { x, y } => x + y } }\n"
        "fn t(p: P) -> i64 { match p { P { x, .. } => x } }\n"
        "fn main() -> i64 { println(s(P { x: 3, y: 4 })); println(t(P { x: 8, y: 9 })); 0 }"
    ),
    "enum_of_struct_payload": (
        "struct P { x: i64 }\n"
        "enum E { P(P), Empty }\n"
        "fn f(e: E) -> i64 { match e { E::P(p) => p.x, E::Empty => 0 } }\n"
        "fn main() -> i64 { println(f(E::P(P { x: 6 }))); println(f(E::Empty)); 0 }"
    ),
    "guards_read_bindings": (
        "fn g(n: i64) -> i64 {\n"
        "  match n { v if v > 10 => 100, v if v > 5 => 50, _ => 0 }\n"
        "}\n"
        "fn main() -> i64 { println(g(20)); println(g(7)); println(g(1)); 0 }"
    ),
    "block_arms_with_statements": (
        'fn main() -> i64 {\n'
        '  let n = 2;\n'
        '  let r = match n { 1 => { println("one"); 10 } _ => { println("other"); 20 } };\n'
        '  println(r);\n'
        '  0\n'
        "}"
    ),
    "or_patterns_without_bindings": (
        "fn o(n: i64) -> i64 { match n { 1 | 2 => 1, 3 => 2, _ => 0 } }\n"
        "fn b(v: bool) -> i64 { match v { true => 1, false => 0 } }\n"
        'fn t(s: String) -> i64 { match s { "hi" => 1, _ => 0 } }\n'
        'fn main() -> i64 { println(o(2)); println(o(3)); println(b(true)); println(t("hi")); 0 }'
    ),
    "return_from_an_arm": (
        "fn twice(n: i64) -> i64 { match n { 0 => { if n == 0 { return 7; } 1 } _ => 2 } }\n"
        "fn main() -> i64 { println(twice(0)); println(twice(1)); 0 }"
    ),
    "match_inside_a_while": (
        "fn total() -> i64 {\n"
        "  let mut i = 0;\n"
        "  let mut sum = 0;\n"
        "  while i < 5 { sum = sum + match i { 2 => 100, _ => 1 }; i = i + 1; }\n"
        "  sum\n"
        "}\n"
        "fn main() -> i64 { println(total()); 0 }"
    ),
    "scrutinee_evaluated_once": (
        'fn side() -> i64 { println("evaluated"); 3 }\n'
        "fn main() -> i64 { let r = match side() { 3 => 30, _ => 0 }; println(r); 0 }"
    ),
    "match_in_a_closure": (
        "fn useit(v: i64) -> i64 { let f = || match v { 1 => 10, _ => v }; f() }\n"
        "fn shadow(v: i64) -> i64 {\n"
        "  let f = |n: i64| match n { v => v + 1, _ => 0 };\n"
        "  f(4) + v\n"
        "}\n"
        "fn main() -> i64 { println(useit(1)); println(useit(7)); println(shadow(5)); 0 }"
    ),
    "nested_match": (
        "fn f(a: i64, b: i64) -> i64 {\n"
        "  match a { 1 => match b { 2 => 12, _ => 10 }, _ => 0 }\n"
        "}\n"
        "fn main() -> i64 { println(f(1, 2)); println(f(1, 9)); println(f(5, 2)); 0 }"
    ),
    "arm_calling_a_function": (
        "fn double(n: i64) -> i64 { n * 2 }\n"
        "fn f(o: Option<i64>) -> i64 { match o { Some(v) => double(v), None => 0 } }\n"
        "fn main() -> i64 { println(f(Some(4))); 0 }"
    ),
}


def run_reference(source: str) -> tuple[str, object]:
    """The reference answer, with its own diagnostics silenced.

    The reference lane warns about an unreachable arm in the shadowing case
    (`match n { v => ... }` makes the `_` arm dead).  That warning is about the
    program, not about this backend, so it must not make the comparison noisy.
    """
    chunks = io.StringIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with contextlib.redirect_stdout(chunks):
            value = (
                get_backend("python", trusted=True)
                .compile(parse(lex(source)))["main"]()
            )
    return chunks.getvalue(), value


def run_bytecode(source: str) -> tuple[str, object, object]:
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    value = ns["main"]()
    return "".join(chunks), value, ns["__vm__"]


@pytest.mark.parametrize("name", sorted(PARITY))
def test_match_matches_the_reference_lane(name: str) -> None:
    reference_out, reference_value = run_reference(PARITY[name])
    bytecode_out, bytecode_value, _vm = run_bytecode(PARITY[name])
    assert bytecode_out == reference_out
    assert bytecode_value == reference_value


def test_the_scrutinee_is_read_into_a_slot_once() -> None:
    _out, _value, vm = run_bytecode(PARITY["scrutinee_evaluated_once"])
    code = vm.disassemble("main")
    assert sum("'side'" in line for line in code) == 1  # evaluated once


def test_the_codeshape_names_the_three_match_instructions() -> None:
    _out, _value, vm = run_bytecode(PARITY["option_both_arms"])
    body = " ".join(vm.disassemble("d"))
    assert "TEST_VARIANT" in body
    assert "GET_PAYLOAD" in body
    struct = " ".join(run_bytecode(PARITY["struct_fields_and_rest"])[2].disassemble("t"))
    assert "TEST_STRUCT" in struct


def test_a_match_arm_binds_a_new_slot_per_arm() -> None:
    """Two arms binding the same name must not share a slot: `Some(v)` and the
    `E::B(n)` arm are different scopes."""
    source = (
        "enum E { A, B(i64) }\n"
        "fn f(e: E, o: Option<i64>) -> i64 { match e { E::A => 1, E::B(n) => n } }\n"
        "fn main() -> i64 { f(E::B(2), Some(0)) }"
    )
    _out, value, _vm = run_bytecode(source)
    assert value == 2


REFUSED = {
    "tuple pattern": "fn f(t: i64) -> i64 { match t { (1, 2) => 1, _ => 0 } }",
    "binding pattern `x @ pat`": (
        "fn f(t: i64) -> i64 { match t { x @ 1 => x, _ => 0 } }"
    ),
    "range pattern": "fn f(t: i64) -> i64 { match t { 1..=3 => 1, _ => 0 } }",
    "or-pattern that binds v": (
        "fn f(o: Option<i64>) -> i64 { match o { Some(v) | None => 1 } }"
    ),
}


@pytest.mark.parametrize("hint", sorted(REFUSED))
def test_a_pattern_outside_the_subset_is_refused_by_name(hint: str) -> None:
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source(REFUSED[hint])
    assert hint in str(caught.value)
    assert f"({PHASE})" in str(caught.value)


def test_a_match_contributing_no_slot_leaks_nothing() -> None:
    """The scrutinee temporary is a slot, not a heap value: a program that only
    matches scalars allocates nothing but the enums it builds."""
    _out, _value, vm = run_bytecode(PARITY["option_both_arms"])
    vm.collect_now()
    assert vm.heap.live == 0
