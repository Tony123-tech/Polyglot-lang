"""Regression tests for bugs.md BUG-27 (async ``&mut self`` methods)."""

from __future__ import annotations

import asyncio
import gc

import pytest

from backends.rust.codegen import RustCodegen
from compiler.core.lexer import lex
from compiler.core.parser import parse

SOURCE = """
struct Counter { value: i64 }

impl Counter {
    fn new(value: i64) -> Counter { Counter { value } }
    fn value(&self) -> i64 { self.value }
    async fn bump(&mut self) -> i64 { self.value += 1; self.value }
}
"""


def _rust_source(source: str) -> str:
    return RustCodegen().generate(parse(lex(source)))


def test_async_mut_aliases_survive_into_the_async_move_body():
    generated = _rust_source(SOURCE)
    method = generated.split("impl Counter")[-1]
    # The clone must live in the function scope, not a block that ends before
    # `async move` captures it (that produced E0425).
    assert "let mut __self_mut_value = {" in method
    assert "__this.value.clone()" in method
    assert "async move {" in method
    assert "__self_mut_value += 1;" in method


def test_async_mut_writeback_never_panics_on_a_live_python_borrow():
    method = _rust_source(SOURCE).split("impl Counter")[-1]
    assert "let mut __this = slf.borrow_mut(py);" not in method
    assert "slf.try_borrow_mut(py)" in method
    assert "is already borrowed; async mutations were not applied" in method


@pytest.mark.native
def test_async_mut_method_native_roundtrip_and_borrow_guard():
    from backends.rust.compiler import NativeBackend

    namespace = NativeBackend().compile(
        parse(lex(SOURCE)),
        module_name="polyglot_bug27",
    )
    counter = namespace["Counter"](0)

    assert asyncio.run(counter.bump()) == 1
    assert counter.value() == 1

    pending = counter.bump()
    with pytest.raises(
        RuntimeError, match="already borrowed by an active async method"
    ):
        counter.bump()
    del pending
    gc.collect()
    assert asyncio.run(counter.bump()) == 2
    assert counter.value() == 2
