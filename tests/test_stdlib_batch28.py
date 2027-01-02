"""Batch-28 stdlib helpers: num_min, num_max (scalar comparisons).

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


def test_num_min_max_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:num")
    lo, hi = ns["num_min"], ns["num_max"]
    for a, b in [(3, 5), (5, 3), (-5, -3), (0, 0), (-1, 7)]:
        assert lo(a, b) == min(a, b)
        assert hi(a, b) == max(a, b)


MIN_MAX_PROBE = """\
include!("std:num");

fn main() -> i64 {
    let lo = num_min(3, 5);
    let hi = num_max(3, 5);
    if lo == 3 && hi == 5 { 0 } else { 1 }
}
"""


@pytest.mark.parametrize("lane", ["python", "zig", "wasm"])
def test_num_min_max_lane_probe(tmp_path, lane: str) -> None:
    if lane == "wasm":
        pytest.importorskip("wasmtime")
        pytest.xfail("wasm-1: scalar evaluation at compile time")
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "minmax.poly"
    path.write_text(MIN_MAX_PROBE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 0
