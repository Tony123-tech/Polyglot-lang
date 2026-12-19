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
