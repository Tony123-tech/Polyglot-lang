"""Frontend contract for `yield`: the return type must be an iterator type.

Emission across lanes is pinned by `test_native_generators.py`; this file keeps
the type-checker half: a generator must declare `Iterator<T>`, and an async
generator must declare `AsyncIterator<T>`/`AsyncGenerator<T>`.
"""

from __future__ import annotations

from compiler.core.lexer import lex
from compiler.core.parser import parse
from compiler.types.framework import typecheck_infer_expressions


def test_generator_needs_iterator_return_type() -> None:
    source = """
fn numbers() -> i64 {
    yield 1;
    0
}
"""
    result = typecheck_infer_expressions(parse(lex(source)))
    assert any("Iterator<T>" in item.message for item in result.diagnostics)


def test_async_generator_accepts_async_iterator() -> None:
    source = """
async fn count(limit: i64) -> AsyncIterator<i64> {
    let mut i: i64 = 0;
    while i < limit {
        yield i;
        i = i + 1;
    }
}
"""
    result = typecheck_infer_expressions(parse(lex(source)))
    assert not [item for item in result.diagnostics if "generator" in item.message]


def test_yield_value_must_match_the_iterator_element() -> None:
    source = """
fn bad() -> Iterator<i64> {
    yield 1.5;
}
"""
    result = typecheck_infer_expressions(parse(lex(source)))
    assert any("expected i64, found f64" in item.message for item in result.diagnostics)


def test_send_argument_must_match_the_iterator_element() -> None:
    source = """
fn numbers() -> Iterator<i64> { yield 1; }

fn main() -> i64 {
    let g: Iterator<i64> = numbers();
    g.resume();
    g.send(true);
    0
}
"""
    result = typecheck_infer_expressions(parse(lex(source)))
    assert any(
        "expected i64, found bool" in item.message for item in result.diagnostics
    )


def test_send_argument_accepts_the_iterator_element() -> None:
    source = """
fn numbers() -> Iterator<i64> { yield 1; }

fn main() -> i64 {
    let g: Iterator<i64> = numbers();
    g.resume();
    g.send(2);
    0
}
"""
    result = typecheck_infer_expressions(parse(lex(source)))
    assert not [item for item in result.diagnostics if "type mismatch" in item.message]


def test_send_before_resume_is_diagnosed() -> None:
    source = """
fn numbers() -> Iterator<i64> { yield 1; }

fn main() -> i64 {
    let g: Iterator<i64> = numbers();
    g.send(5);
    0
}
"""
    result = typecheck_infer_expressions(parse(lex(source)))
    assert any(
        "`send`" in item.message and "before the first `resume`" in item.message
        for item in result.diagnostics
    )


def test_send_after_resume_is_accepted() -> None:
    source = """
fn numbers() -> Iterator<i64> { yield 1; }

fn main() -> i64 {
    let g: Iterator<i64> = numbers();
    g.resume();
    g.send(5);
    0
}
"""
    result = typecheck_infer_expressions(parse(lex(source)))
    assert not [
        item
        for item in result.diagnostics
        if "before the first `resume`" in item.message
    ]
