"""Function calls: omitted trailing defaults and named arguments."""

from __future__ import annotations

import contextlib
import io

import pytest

from backends.errors import TranslateError
from backends.registry import get_backend
from backends.rust.codegen import RustCodegen
from compiler.core.lexer import lex
from compiler.core.parser import ParseError, parse


def run(source: str) -> list[str]:
    ns = get_backend("python", trusted=True).compile(parse(lex(source)))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        ns["main"]()
    return [line for line in out.getvalue().splitlines() if line.strip()]


def compile_only(source: str) -> None:
    get_backend("python", trusted=True).compile(parse(lex(source)))


def test_a_trailing_default_may_be_omitted() -> None:
    assert run(
        """
fn add(a: i64, b: i64 = 2, c: i64 = 3) -> i64 { a + b + c }

fn main() {
    println!("{}", add(1));
    println!("{}", add(1, 10));
}
"""
    ) == ["6", "14"]


def test_a_named_argument_reorders_the_call() -> None:
    assert run(
        """
fn between(low: i64, high: i64 = 10, step: i64 = 1) -> i64 {
    low + high + step
}

fn main() {
    println!("{}", between(step = 5, low = 1));
    println!("{}", between(1, step = 9));
}
"""
    ) == ["16", "20"]


def test_a_non_trailing_default_is_refused_at_parse_time() -> None:
    with pytest.raises(ParseError) as raised:
        parse(
            lex(
                """
fn f(a: i64 = 1, b: i64) -> i64 { a + b }
fn main() { }
"""
            )
        )
    assert "needs its own default" in str(raised.value)


def test_a_dynamic_default_is_refused_at_parse_time() -> None:
    with pytest.raises(ParseError) as raised:
        parse(
            lex(
                """
fn f(a: i64, b: i64 = a) -> i64 { b }
fn main() { }
"""
            )
        )
    assert "must be a literal" in str(raised.value)


def test_an_unknown_named_parameter_offers_a_hint() -> None:
    with pytest.raises(TranslateError) as raised:
        compile_only(
            """
fn between(low: i64, high: i64 = 10) -> i64 { low + high }
fn main() { println!("{}", between(1, heigh = 5)); }
"""
        )
    assert raised.value.suggestions == ["high"]


def test_a_missing_required_parameter_is_refused() -> None:
    with pytest.raises(TranslateError) as raised:
        compile_only(
            """
fn between(low: i64, high: i64 = 10) -> i64 { low + high }
fn main() { println!("{}", between(high = 5)); }
"""
        )
    assert "missing argument `low`" in str(raised.value)


def test_a_positional_argument_cannot_follow_a_named_one() -> None:
    with pytest.raises(ParseError) as raised:
        parse(
            lex(
                """
fn between(low: i64, high: i64) -> i64 { low + high }
fn main() { println!("{}", between(high = 5, 1)); }
"""
            )
        )
    assert "cannot follow a named one" in str(raised.value)


def test_a_parameter_cannot_be_both_positional_and_named() -> None:
    with pytest.raises(TranslateError) as raised:
        compile_only(
            """
fn between(low: i64, high: i64) -> i64 { low + high }
fn main() { println!("{}", between(1, low = 2)); }
"""
        )
    assert "both positional and named" in str(raised.value)


def test_a_method_default_is_filled_on_both_lanes() -> None:
    source = """
struct P { x: i64 }
impl P {
    fn add(self, n: i64 = 1, m: i64 = 2) -> i64 { self.x + n + m }
}

fn main() {
    let p = P { x: 1 };
    println!("{}", p.add());
    println!("{}", p.add(5));
}
"""
    assert run(source) == ["4", "8"]
    rust = RustCodegen().generate(parse(lex(source)))
    assert "p.add(1, 2)" in rust
    assert "p.add(5, 2)" in rust


def test_the_native_lane_expands_omitted_and_named_arguments() -> None:
    rust = RustCodegen().generate(
        parse(
            lex(
                """
fn add(a: i64, b: i64 = 2, c: i64 = 3) -> i64 { a + b + c }
fn main() { println!("{}", add(c = 9, a = 1)); }
"""
            )
        )
    )
    assert "add(1, 2, 9)" in rust


def test_two_functions_with_one_name_are_refused() -> None:
    with pytest.raises(ParseError) as raised:
        parse(
            lex(
                """
fn f(a: i64) -> i64 { a }
fn f(a: String) -> String { a }
fn main() { }
"""
            )
        )
    assert "overloading" in str(raised.value)


def test_a_repeated_signature_says_which_line_defined_it_first() -> None:
    with pytest.raises(ParseError) as raised:
        parse(
            lex(
                """
fn twice(a: i64) -> i64 { a }
fn twice(a: i64) -> i64 { a + 1 }
"""
            )
        )
    message = raised.value.msg
    assert "same signature" in message
    assert "line 2" in message


def test_two_different_signatures_are_reported_as_overloading() -> None:
    with pytest.raises(ParseError) as raised:
        parse(
            lex(
                """
fn twice(a: i64) -> i64 { a }
fn twice(a: f64) -> f64 { a }
"""
            )
        )
    message = raised.value.msg
    assert "overloading" in message
    assert "line 2" in message


def test_a_closure_that_assigns_is_refused_rather_than_silently_dropped() -> None:
    # It used to become `lambda: None`, so the write vanished and the variable
    # kept its old value. A refusal is wrong-code-free.
    with pytest.raises(TranslateError) as raised:
        compile_only(
            """
fn main() {
    let mut total = 0;
    let bump = || { total = total + 1; };
    bump();
}
"""
        )
    assert "name the body as a function" in str(raised.value)


def test_a_closure_that_calls_is_refused_for_the_same_reason() -> None:
    with pytest.raises(TranslateError):
        compile_only(
            """
fn main() {
    let note = || { println!("hi"); };
    note();
}
"""
        )


def test_a_dead_expression_body_is_still_carried() -> None:
    assert run(
        """
fn main() {
    let f = || { 1 + 1; };
    f();
    println!("ok");
}
"""
    ) == ["ok"]


def test_an_expression_body_still_closes_over_a_local() -> None:
    assert run(
        """
fn main() {
    let n = 4;
    let f = |x: i64| x + n;
    println!("{}", f(1));
}
"""
    ) == ["5"]
