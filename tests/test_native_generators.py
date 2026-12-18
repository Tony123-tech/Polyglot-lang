"""`yield` generators across the four lanes.

The suspend-frame planner (item 244) landed first. This file pins the emission
that sits on top of it: C99 uses a `ucontext` stackful coroutine, Zig uses a
thread handshake, the python lane uses native generators, and the wasm lane
uses eager i64 storage because the compute subset has no stack switching.
"""

from __future__ import annotations

import shutil

import pytest

from backends import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse

GENERATOR = """
fn numbers(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n {
        yield i;
        i = i + 1;
    }
}

fn main() -> i64 {
    let mut total: i64 = 0;
    for value in numbers(3) {
        total = total + value;
    }
    total
}
"""

YIELD_FROM = """
fn inner(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n {
        yield i * 10;
        i = i + 1;
    }
}

fn outer(n: i64) -> Iterator<i64> {
    yield 100;
    yield from inner(n);
    yield 200;
}

fn main() -> i64 {
    let mut total: i64 = 0;
    for x in outer(3) {
        total = total + x;
    }
    total
}
"""

SEND_AND_RESUME = """
fn ask() -> Iterator<i64> {
    let a: i64 = yield 10;
    yield a + 15;
}

fn main() -> i64 {
    let g: Iterator<i64> = ask();
    let first: Option<i64> = g.resume();
    let a: i64 = match first { Some(v) => v, None => 0 };
    let second: Option<i64> = g.send(5);
    let b: i64 = match second { Some(v) => v, None => 0 };
    a + b
}
"""


def _run(lane: str, source: str) -> int:
    namespace = get_backend(lane, trusted=True).compile(parse(lex(source)))
    return namespace["main"]()


def test_python_generator_runs() -> None:
    assert _run("python", GENERATOR) == 3


def test_python_yield_from_runs() -> None:
    assert _run("python", YIELD_FROM) == 330


def test_python_resume_and_send_run() -> None:
    assert _run("python", SEND_AND_RESUME) == 30


def test_c99_generator_runs() -> None:
    assert _run("c99", GENERATOR) == 3


def test_c99_yield_from_runs() -> None:
    assert _run("c99", YIELD_FROM) == 330


def test_c99_resume_and_send_run() -> None:
    assert _run("c99", SEND_AND_RESUME) == 30


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_generator_runs() -> None:
    assert _run("zig", GENERATOR) == 3


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_yield_from_runs() -> None:
    assert _run("zig", YIELD_FROM) == 330


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_resume_and_send_run() -> None:
    assert _run("zig", SEND_AND_RESUME) == 30


def test_wasm_eager_generator_and_for_runs() -> None:
    pytest.importorskip("wasmtime")
    assert _run("wasm", GENERATOR) == 3


def test_wasm_yield_from_runs() -> None:
    pytest.importorskip("wasmtime")
    assert _run("wasm", YIELD_FROM) == 330


def test_non_i64_generator_element_is_refused_on_c99() -> None:
    source = """
fn words() -> Iterator<String> {
    yield "a";
}
"""
    with pytest.raises(Exception, match="i64"):
        get_backend("c99", trusted=True).compile(parse(lex(source)))


def test_python_async_generator_runs() -> None:
    import asyncio

    source = """
async fn count(limit: i64) -> AsyncIterator<i64> {
    let mut i: i64 = 0;
    while i < limit {
        yield i;
        i = i + 1;
    }
}
"""
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))

    async def collect() -> list[int]:
        return [value async for value in namespace["count"](3)]

    assert asyncio.run(collect()) == [0, 1, 2]
