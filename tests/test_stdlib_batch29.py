"""Batch-29 stdlib helpers: num_div_euclid, num_rem_euclid.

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


# Euclidean quotient/remainder pairs, matching Rust `div_euclid`/`rem_euclid`.
CASES = [
    (7, 3, 2, 1),
    (-7, 3, -3, 2),
    (7, -3, -2, 1),
    (-7, -3, 3, 2),
    (0, 5, 0, 0),
    (5, -5, -1, 0),
]


def test_euclid_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:num")
    div, rem = ns["num_div_euclid"], ns["num_rem_euclid"]
    for a, b, q, r in CASES:
        assert div(a, b).unwrap() == q
        assert rem(a, b).unwrap() == r
    assert rem(10, 0).is_none()
    assert div(10, 0).is_none()


EUCLID_PROBE = """\
include!("std:num");

fn main() -> i64 {
    let q = num_div_euclid(-7, 3);
    let r = num_rem_euclid(-7, 3);
    match q {
        Some(x) => match r {
            Some(y) => if x == -3 && y == 2 { 0 } else { 1 },
            None => -1,
        },
        None => -1,
    }
}
"""


@pytest.mark.parametrize("lane", ["python", "zig", "wasm"])
def test_euclid_lane_probe(tmp_path, lane: str) -> None:
    if lane == "wasm":
        pytest.importorskip("wasmtime")
        pytest.xfail("wasm-1: scalar evaluation at compile time")
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "euclid.poly"
    path.write_text(EUCLID_PROBE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 0
