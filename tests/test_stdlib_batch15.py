"""Batch-15 stdlib helper: num_pow.

`std:num` is pure integer arithmetic and lowers to every scalar lane, like the
batch-10 bit helpers.
"""

from __future__ import annotations

import shutil

import pytest

from backends import get_backend
from backends.python.translator import compile_rust
from compiler.core.include_expander import load_program


def _module_namespace(tmp_path, module: str):
    path = tmp_path / "probe.poly"
    path.write_text(
        f'include!("{module}");\nfn main() -> i64 {{ 0 }}\n',
        encoding="utf-8",
    )
    return compile_rust(load_program(path))


def test_num_pow_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:num")
    f = ns["num_pow"]
    assert f(2, 10).unwrap() == 1024
    assert f(-2, 3).unwrap() == -8
    assert f(0, 5).unwrap() == 0
    assert f(5, 0).unwrap() == 1
    assert f(-3, 2).unwrap() == 9
    assert f(0, 0).unwrap() == 1
    assert f(7, -1).is_none()


POW_PROBE = """\
include!("std:num");

fn main() -> i64 {
    let a = num_pow(2, 10);
    let b = num_pow(-2, 3);
    let c = num_pow(7, -1);
    match a {
        Some(x) => match b {
            Some(y) => if x == 1024 && y == -8 && c.is_none() { 0 } else { 1 },
            None => -1,
        },
        None => -1,
    }
}
"""


@pytest.mark.parametrize("lane", ["python", "c99", "zig"])
def test_num_pow_lane_probe(tmp_path, lane: str) -> None:
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "pow.poly"
    path.write_text(POW_PROBE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 0
