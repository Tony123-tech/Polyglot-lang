"""`std:iter` consumer helpers over a synchronous generator, on every lane."""

from __future__ import annotations

import shutil

import pytest

from backends import get_backend
from compiler.core.include_expander import load_program

SOURCE = """\
include!("std:iter");

fn numbers(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n { yield i; i = i + 1; }
}

fn main() -> i64 {
    let mut score = sum(numbers(4)) + count(numbers(3)) + product(numbers(4));
    if contains(numbers(3), 2) { score = score + 1; }
    if !contains(numbers(3), 9) { score = score + 1; }
    score
}
"""


@pytest.mark.parametrize("lane", ["python", "c99", "wasm", "zig"])
def test_std_iter_helpers_run_every_lane(tmp_path, lane: str) -> None:
    if lane == "wasm":
        pytest.importorskip("wasmtime")
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "iter_probe.poly"
    path.write_text(SOURCE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 11


CHAIN_SOURCE = """\
include!("std:iter");

fn nums(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n { yield i; i = i + 1; }
}

fn main() -> i64 {
    let mut total: i64 = 0;
    for value in chain(nums(3), nums(3)) { total = total + value; }
    let mut kept: i64 = 0;
    for value in take_while(nums(5), 3) { kept = kept + value; }
    total * 10 + kept
}
"""


@pytest.mark.parametrize("lane", ["python", "c99", "wasm", "zig"])
def test_std_iter_chain_and_take_every_lane(tmp_path, lane: str) -> None:
    if lane == "wasm":
        pytest.importorskip("wasmtime")
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "iter_chain_probe.poly"
    path.write_text(CHAIN_SOURCE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 63


SKIP_ENUM_SOURCE = """\
include!("std:iter");

fn nums(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n { yield i; i = i + 1; }
}

fn main() -> i64 {
    let mut skipped: i64 = 0;
    for value in skip_while(nums(5), 3) { skipped = skipped + value; }
    let mut indexed: i64 = 0;
    for value in enumerate_sum(nums(3)) { indexed = indexed + value; }
    skipped * 10 + indexed
}
"""


@pytest.mark.parametrize("lane", ["python", "c99", "wasm", "zig"])
def test_std_iter_skip_and_enumerate_every_lane(tmp_path, lane: str) -> None:
    if lane == "wasm":
        pytest.importorskip("wasmtime")
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "iter_skip_probe.poly"
    path.write_text(SKIP_ENUM_SOURCE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 76
