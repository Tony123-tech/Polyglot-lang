"""Batch-27 stdlib helper: num_abs (integer absolute value).

Verified on the Python facade, with a scalar lane probe on python/zig/wasm
following the existing num scalar baseline.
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


def test_num_abs_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:num")
    f = ns["num_abs"]
    for value in [0, 5, -5, -1, 1, -255]:
        assert f(value) == abs(value)


ABS_PROBE = """\
include!("std:num");

fn main() -> i64 {
    let a = num_abs(-5);
    let b = num_abs(5);
    if a == 5 && b == 5 { 0 } else { 1 }
}
"""


@pytest.mark.parametrize("lane", ["python", "zig", "wasm"])
def test_num_abs_lane_probe(tmp_path, lane: str) -> None:
    if lane == "wasm":
        pytest.importorskip("wasmtime")
        pytest.xfail("wasm-1: scalar evaluation at compile time")
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "abs.poly"
    path.write_text(ABS_PROBE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 0
