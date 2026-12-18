"""`yield` generators across the four lanes.

The suspend-frame planner (item 244) landed first. This file pins the emission
that sits on top of it: C99 uses a `ucontext` stackful coroutine, Zig uses a
thread handshake, the python lane uses native generators, and the wasm lane
lowers each generator to a suspended frame with a pc dispatch loop, so a
`for` loop advances one `yield` at a time and an infinite generator is
observable through `break`.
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


FORWARD_SEND = """
fn inner(a: i64) -> Iterator<i64> {
    yield 1;
    let x = yield a + 10;
    yield x;
}

fn outer() -> Iterator<i64> {
    yield from inner(5);
}

fn main() -> i64 {
    let g: Iterator<i64> = outer();
    let first: Option<i64> = g.resume();
    let a: i64 = match first { Some(v) => v, None => 0 };
    let second: Option<i64> = g.send(5);
    let b: i64 = match second { Some(v) => v, None => 0 };
    a + b
}
"""

INFINITE = """
fn naturals() -> Iterator<i64> {
    let mut i = 0;
    while true {
        yield i;
        i = i + 1;
    }
}

fn main() -> i64 {
    let mut s = 0;
    for x in naturals() {
        if x > 3 { break; }
        s = s + x;
    }
    s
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


def test_wasm_generator_and_for_runs() -> None:
    pytest.importorskip("wasmtime")
    assert _run("wasm", GENERATOR) == 3


def test_wasm_yield_from_runs() -> None:
    pytest.importorskip("wasmtime")
    assert _run("wasm", YIELD_FROM) == 330


def test_c99_yield_from_forwards_send() -> None:
    assert _run("c99", FORWARD_SEND) == 16


def test_python_yield_from_forwards_send() -> None:
    assert _run("python", FORWARD_SEND) == 16


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_yield_from_forwards_send() -> None:
    assert _run("zig", FORWARD_SEND) == 16


def test_wasm_resume_and_send_run() -> None:
    pytest.importorskip("wasmtime")
    assert _run("wasm", SEND_AND_RESUME) == 30


def test_wasm_yield_from_forwards_send() -> None:
    pytest.importorskip("wasmtime")
    assert _run("wasm", FORWARD_SEND) == 16


def test_wasm_generator_can_consume_another_generator() -> None:
    pytest.importorskip("wasmtime")
    source = """
fn naturals() -> Iterator<i64> {
    let mut i = 0;
    while true { yield i; i = i + 1; }
}

fn pick() -> Iterator<i64> {
    for x in naturals() {
        if x > 2 { break; }
        if x == 1 { continue; }
        yield x;
    }
}

fn main() -> i64 {
    let mut s = 0;
    for y in pick() { s = s + y; }
    s
}
"""
    assert _run("wasm", source) == 2


def test_wasm_generator_is_lazy() -> None:
    pytest.importorskip("wasmtime")
    assert _run("wasm", INFINITE) == 6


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
