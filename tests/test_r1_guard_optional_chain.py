"""R1-1: `guard` and optional chaining `?.` / `?[` on the python lane."""

from __future__ import annotations

import contextlib
import io

import pytest

from backends.errors import GuardError
from backends.registry import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse


def run(source: str) -> list[str]:
    """Compile on the python lane, call `main`, and return printed lines."""
    ns = get_backend("python", trusted=True).compile(parse(lex(source)))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        ns["main"]()
    return [line for line in out.getvalue().splitlines() if line.strip()]


STRUCTS = """
struct Inner { x: i64 }
struct Outer { inner: Inner }
"""


def test_guard_let_binds_the_unwrapped_value() -> None:
    assert run(
        STRUCTS
        + """
fn first(xs: Vec<i64>) -> i64 {
    guard let v = xs.first() else { return -1 };
    v
}

fn main() {
    println!("{}", first([7, 8]));
    let empty: Vec<i64> = [];
    println!("{}", first(empty));
}
"""
    ) == ["7", "-1"]


def test_guard_let_also_accepts_a_some_pattern() -> None:
    assert run(
        """
fn twice(o: Option<i64>) -> i64 {
    guard let Some(v) = o else { return 0 };
    v * 2
}

fn main() {
    println!("{}", twice(Option::Some(4)));
    println!("{}", twice(Option::None));
}
"""
    ) == ["8", "0"]


def test_guard_condition_returns_early() -> None:
    assert run(
        """
fn clamp(n: i64) -> i64 {
    guard n > 0 else { return 0 };
    n
}

fn main() {
    println!("{}", clamp(5));
    println!("{}", clamp(-3));
}
"""
    ) == ["5", "0"]


def test_guard_else_must_leave_the_scope() -> None:
    with pytest.raises(GuardError) as raised:
        get_backend("python", trusted=True).compile(
            parse(
                lex(
                    """
fn pick(o: Option<i64>) -> i64 {
    guard let v = o else { println!("missing"); };
    v
}

fn main() { println!("{}", pick(Option::Some(1))); }
"""
                )
            )
        )
    assert raised.value.code == "E014"
    assert "must return, break, continue or panic!" in str(raised.value)


def test_optional_chain_walks_fields_and_stops_at_none() -> None:
    assert run(
        STRUCTS
        + """
fn depth(w: Option<Outer>) -> Option<i64> {
    w?.inner?.x
}

fn main() {
    println!("{:?}", depth(Option::Some(Outer { inner: Inner { x: 7 } })));
    println!("{:?}", depth(Option::None));
}
"""
    ) == ["Option::Some(7)".replace("Option::Some(7)", "Some(7)"), "None"]


def test_optional_index_is_none_when_out_of_range() -> None:
    assert run(
        """
fn head(xs: Option<Vec<i64>>) -> Option<i64> {
    xs?[0]
}

fn main() {
    println!("{:?}", head(Option::Some([3, 4])));
    let empty: Option<Vec<i64>> = Option::Some([]);
    println!("{:?}", head(empty));
}
"""
    ) == ["Some(3)", "None"]
