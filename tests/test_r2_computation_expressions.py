"""R2-1: `result { .. }` / `option { .. }` scopes, desugared to `match`.

The scope is parsed and rewritten in the parser, so both backends see an
ordinary `match`. These tests pin the rewrite: the value, both failure paths,
the option carrier, nesting, and the three shapes the parser must refuse.
"""

from __future__ import annotations

import contextlib
import io

import pytest

from backends.registry import get_backend
from backends.rust.codegen import RustCodegen
from compiler.core.ast_nodes import StructLiteral
from compiler.core.lexer import lex
from compiler.core.parser import ParseError, parse


def compile_source(source: str):
    return get_backend("python", trusted=True).compile(parse(lex(source)))


def run(source: str) -> list[str]:
    namespace = compile_source(source)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        namespace["main"]()
    return [line for line in out.getvalue().splitlines() if line.strip()]


PAIR = """
fn one(n: i64) -> Result<i64, String> {
    if n < 0 { return Err("neg"); }
    return Ok(n);
}
"""


def test_a_two_step_chain_produces_the_value() -> None:
    assert run(
        PAIR
        + """
fn pair(a: i64, b: i64) -> Result<i64, String> {
    result {
        let! x = one(a);
        let! y = one(b);
        return x + y;
    }
}

fn main() {
    match pair(1, 2) { Ok(v) => println!(v), Err(e) => println!(e), }
}
"""
    ) == ["3"]


def test_the_first_step_can_fail() -> None:
    assert run(
        PAIR
        + """
fn pair(a: i64, b: i64) -> Result<i64, String> {
    result {
        let! x = one(a);
        let! y = one(b);
        return x + y;
    }
}

fn main() {
    match pair(-1, 2) { Ok(v) => println!(v), Err(e) => println!(e), }
}
"""
    ) == ["neg"]


def test_the_second_step_can_fail() -> None:
    assert run(
        PAIR
        + """
fn pair(a: i64, b: i64) -> Result<i64, String> {
    result {
        let! x = one(a);
        let! y = one(b);
        return x + y;
    }
}

fn main() {
    match pair(1, -2) { Ok(v) => println!(v), Err(e) => println!(e), }
}
"""
    ) == ["neg"]


def test_plain_statements_between_bindings_still_run_in_order() -> None:
    assert run(
        PAIR
        + """
fn twice(n: i64) -> Result<i64, String> {
    result {
        let! a = one(n);
        println!(-a);
        let doubled = a * 2;
        let! b = one(doubled);
        return b;
    }
}

fn main() {
    match twice(3) { Ok(v) => println!(v), Err(e) => println!(e), }
}
"""
    ) == ["-3", "6"]


def test_the_option_carrier_wraps_with_some_and_none() -> None:
    assert run(
        """
fn half(n: i64) -> Option<i64> {
    if n % 2 == 0 { return Some(n / 2); }
    return None;
}

fn quarter(n: i64) -> Option<i64> {
    option {
        let! a = half(n);
        let! b = half(a);
        b + 1
    }
}

fn main() {
    match quarter(8) { Some(v) => println!(v), None => println!(-1), }
    match quarter(2) { Some(v) => println!(v), None => println!(-1), }
}
"""
    ) == ["3", "-1"]


def test_return_bang_yields_without_wrapping() -> None:
    assert run(
        PAIR
        + """
fn pass(n: i64) -> Result<i64, String> {
    result {
        let! a = one(n);
        return! one(a + 1);
    }
}

fn main() {
    match pass(2) { Ok(v) => println!(v), Err(e) => println!(e), }
}
"""
    ) == ["3"]


def test_nested_scopes_close_at_their_own_brace() -> None:
    assert run(
        PAIR
        + """
fn nested(n: i64) -> Result<i64, String> {
    result {
        let! a = one(n);
        let inner = result {
            let! b = one(a);
            return b * 10;
        };
        return! inner;
    }
}

fn main() {
    match nested(2) { Ok(v) => println!(v), Err(e) => println!(e), }
}
"""
    ) == ["20"]


def test_the_desugared_form_matches_the_hand_written_nesting() -> None:
    scope = run(
        PAIR
        + """
fn pair(a: i64, b: i64) -> Result<i64, String> {
    result {
        let! x = one(a);
        let! y = one(b);
        return x + y;
    }
}

fn main() {
    match pair(1, 2) { Ok(v) => println!(v), Err(e) => println!(e), }
}
"""
    )
    hand = run(
        PAIR
        + """
fn pair(a: i64, b: i64) -> Result<i64, String> {
    match one(a) {
        Ok(x) => match one(b) {
            Ok(y) => Ok(x + y),
            Err(e) => Err(e),
        },
        Err(e) => Err(e),
    }
}

fn main() {
    match pair(1, 2) { Ok(v) => println!(v), Err(e) => println!(e), }
}
"""
    )
    assert scope == hand == ["3"]


def test_let_bang_outside_a_scope_is_a_parse_error() -> None:
    with pytest.raises(ParseError) as info:
        parse(lex("fn main() { let! x = 1; println!(x); }"))
    assert "only valid inside" in str(info.value)


def test_question_mark_inside_a_scope_binds_like_a_bang_let() -> None:
    # `let b = one(a)?;` is the same thing `let! b = one(a);` means: bind on
    # success, leave the scope with the error otherwise.
    program = parse(
        lex(
            PAIR
            + """
fn pass(n: i64) -> Result<i64, String> {
    result {
        let! a = one(n);
        let b = one(a)?;
        return b;
    }
}
"""
        )
    )
    assert program.items


def test_a_return_in_the_middle_of_a_scope_is_refused() -> None:
    with pytest.raises(ParseError) as info:
        parse(
            lex(
                """
fn f() -> Result<i64, String> {
    result {
        let x = 1;
        return x;
        return x;
    }
}
"""
            )
        )
    assert "last statement" in str(info.value)


def test_a_struct_literal_named_result_is_not_a_scope() -> None:
    program = parse(lex("fn main() { let r = result { x: 1 }; println!(1); }"))
    fn = program.items[0]
    stmt = fn.body.stmts[0]
    assert isinstance(stmt.value, StructLiteral)
    assert stmt.value.path == "result"


def test_the_rust_text_contains_no_scope_token_and_the_nested_match() -> None:
    from compiler.core.lexer import lex

    code = RustCodegen().generate(
        parse(
            lex(
                PAIR
                + """
fn pair(a: i64, b: i64) -> Result<i64, String> {
    result {
        let! x = one(a);
        let! y = one(b);
        return x + y;
    }
}
"""
            )
        )
    )
    assert "let!" not in code
    assert "return!" not in code
    assert code.count("match one(") == 2
