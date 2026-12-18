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
