"""Generator red-priority contracts: nesting, completion, wasm tuple elements."""

from __future__ import annotations

import shutil

import pytest

from backends import get_backend
from compiler.core.include_expander import load_program

NESTED_SOURCE = """\
fn inner(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n { yield i; i = i + 1; }
}
fn mid() -> Iterator<i64> {
    for v in inner(3) { yield v * 2; }
}
fn outer() -> Iterator<i64> {
    for v in mid() { yield v + 1; }
}
fn twice() -> Iterator<i64> {
    yield from outer();
    yield from outer();
}
fn main() -> i64 {
    let mut a: i64 = 0;
    for v in outer() { a = a + v; }
    let mut b: i64 = 0;
    for v in twice() { b = b + v; }
    a * 100 + b
}
"""

DONE_SOURCE = """\
fn gen1() -> Iterator<i64> { yield 1; }
fn main() -> i64 {
    let it1: Iterator<i64> = gen1();
    let a: Option<i64> = it1.resume();
    let b: Option<i64> = it1.resume();
    let c: Option<i64> = it1.send(9);
    let x: i64 = match a { Some(v) => v, None => 0 };
    let y: i64 = match b { Some(v) => v, None => -1 };
    let z: i64 = match c { Some(v) => v, None => -1 };
    x * 100 + y * 10 + z
}
"""

TUPLE_SOURCE = """\
fn pairs() -> Iterator<(i64, i64)> {
    yield (1, 2);
    yield (3, 4);
}
fn main() -> i64 {
    let mut total: i64 = 0;
    for (a, b) in pairs() { total = total + a * 10 + b; }
    total
}
"""

ZIP_SOURCE = """\
fn nums(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n { yield i; i = i + 1; }
}
fn zip(first: Iterator<i64>, second: Iterator<i64>) -> Iterator<(i64, i64)> {
    let mut more: i64 = 1;
    while more == 1 {
        let a_opt: Option<i64> = first.resume();
        let b_opt: Option<i64> = second.resume();
        let a_ok: bool = match a_opt { Some(v) => true, None => false };
        let b_ok: bool = match b_opt { Some(v) => true, None => false };
        let a: i64 = match a_opt { Some(v) => v, None => 0 };
        let b: i64 = match b_opt { Some(v) => v, None => 0 };
        if a_ok && b_ok { yield (a, b); } else { more = 0; }
    }
}
fn main() -> i64 {
    let mut total: i64 = 0;
    for (a, b) in zip(nums(3), nums(2)) { total = total + a * 10 + b; }
    total
}
"""


def _compile(tmp_path, lane: str, name: str, source: str) -> int:
    if lane == "wasm":
        pytest.importorskip("wasmtime")
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / f"{name}.poly"
    path.write_text(source, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    return namespace["main"]()


@pytest.mark.parametrize("lane", ["python", "c99", "wasm", "zig"])
def test_nested_generator_iteration_survives_resume(tmp_path, lane: str) -> None:
    assert _compile(tmp_path, lane, f"nested_{lane}", NESTED_SOURCE) == 918


@pytest.mark.parametrize("lane", ["python", "c99", "wasm", "zig"])
def test_completed_generator_resume_and_send_agree(tmp_path, lane: str) -> None:
    assert _compile(tmp_path, lane, f"done_{lane}", DONE_SOURCE) == 89


@pytest.mark.parametrize("lane", ["python", "wasm"])
def test_wasm_tuple_element_generator(tmp_path, lane: str) -> None:
    assert _compile(tmp_path, lane, f"tuple_{lane}", TUPLE_SOURCE) == 46


@pytest.mark.parametrize("lane", ["python", "wasm"])
def test_wasm_zip_generator(tmp_path, lane: str) -> None:
    assert _compile(tmp_path, lane, f"zip_{lane}", ZIP_SOURCE) == 11


RELAY_SOURCE = """\
fn echo() -> Iterator<i64> {
    let got: i64 = yield 1;
    yield got + 1;
}
fn relay() -> Iterator<i64> { yield from echo(); }
fn main() -> i64 {
    let it: Iterator<i64> = relay();
    let a: Option<i64> = it.resume();
    let b: Option<i64> = it.send(7);
    let c: Option<i64> = it.resume();
    let x: i64 = match a { Some(v) => v, None => -1 };
    let y: i64 = match b { Some(v) => v, None => -1 };
    let z: i64 = match c { Some(v) => v, None => -1 };
    x * 100 + y * 10 + z
}
"""


@pytest.mark.parametrize("lane", ["python", "c99", "wasm", "zig"])
def test_yield_from_forwards_sent_values(tmp_path, lane: str) -> None:
    """A delegated generator receives values sent through the outer one."""
    assert _compile(tmp_path, lane, f"relay_{lane}", RELAY_SOURCE) == 179
