"""`yield` generators on the python lane.

Item 244 needs a suspended frame in every backend; only the python lane has one
today. The parser now accepts `yield`, the python backend lowers it to a real
Python `yield`, and the native lanes refuse the node with their own unsupported
diagnostic instead of generating invalid code.
"""

from __future__ import annotations

import pytest

from backends import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse
from compiler.types.framework import typecheck_infer_expressions

GENERATOR = """
fn numbers() -> Iterator<i64> {
    yield 1;
    yield 2;
    0
}

fn main() -> i64 {
    let mut total = 0;
    for value in numbers() {
        total = total + value;
    }
    total
}
"""


def test_yield_produces_values_and_main_consumes_them() -> None:
    ns = get_backend("python", trusted=True).compile(parse(lex(GENERATOR)))
    assert ns["main"]() == 3


def test_yield_without_a_value_still_suspends() -> None:
    source = """
fn marks() -> Iterator<()> {
    yield;
    yield;
    0
}

fn main() -> i64 {
    let mut n = 0;
    for _value in marks() {
        n = n + 1;
    }
    n
}
"""
    ns = get_backend("python", trusted=True).compile(parse(lex(source)))
    assert ns["main"]() == 2


def test_c99_refuses_yield_by_name() -> None:
    source = """
fn numbers() -> i64 {
    yield 1;
    0
}
"""
    with pytest.raises(Exception, match="Yield"):
        get_backend("c99", trusted=True).compile(parse(lex(source)))


def test_zig_refuses_yield_before_its_emitter() -> None:
    with pytest.raises(Exception, match="suspended frame"):
        get_backend("zig", trusted=True).compile(parse(lex(GENERATOR)))


def test_generator_needs_iterator_return_type() -> None:
    source = """
fn numbers() -> i64 {
    yield 1;
    0
}
"""
    result = typecheck_infer_expressions(parse(lex(source)))
    assert any("Iterator<T>" in item.message for item in result.diagnostics)


def test_async_generator_is_refused() -> None:
    source = """
async fn numbers() -> Iterator<i64> {
    yield 1;
}
"""
    result = typecheck_infer_expressions(parse(lex(source)))
    assert any("async generators" in item.message for item in result.diagnostics)
