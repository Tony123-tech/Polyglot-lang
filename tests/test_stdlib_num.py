"""std:num scalar integer helpers: bit ops, abs, min/max, powers, euclid.

`std:num` is pure integer arithmetic and lowers to every scalar lane; the lane
probes cover python/c99/zig, plus a python/zig/wasm scalar baseline where the
wasm lane folds scalars at compile time and is xfailed under `wasm-1`.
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


# ---------------------------------------------------------------------------
# Python facade checks
# ---------------------------------------------------------------------------


def test_num_bit_count_matches_popcount_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:num")
    f = ns["num_bit_count"]
    assert f(13) == 3  # 1101
    assert f(0) == 0
    assert f(1) == 1
    assert f(-13) == 3


def test_num_clz_matches_bit_width_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:num")
    f = ns["num_clz"]
    assert f(13) == 60  # 1101, width 4
    assert f(0) == 64
    assert f(1) == 63
    assert f(-13) == 60


def test_num_ctz_matches_trailing_zero_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:num")
    f = ns["num_ctz"]
    assert f(13) == 0
    assert f(8) == 3
    assert f(0) == 64
    assert f(-8) == 3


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


def test_num_bit_length_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:num")
    f = ns["num_bit_length"]
    for value in [0, 1, 2, 3, 4, 7, 8, -3, -255]:
        assert f(value) == value.bit_length()


def test_num_abs_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:num")
    f = ns["num_abs"]
    for value in [0, 5, -5, -1, 1, -255]:
        assert f(value) == abs(value)


def test_num_min_max_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:num")
    lo, hi = ns["num_min"], ns["num_max"]
    for a, b in [(3, 5), (5, 3), (-5, -3), (0, 0), (-1, 7)]:
        assert lo(a, b) == min(a, b)
        assert hi(a, b) == max(a, b)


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


# ---------------------------------------------------------------------------
# Lane probes
# ---------------------------------------------------------------------------

BITCOUNT_PROBE = """\
include!("std:num");

fn main() -> i64 {
    let a = num_bit_count(13);
    let b = num_bit_count(0);
    let c = num_bit_count(7);
    if a == 3 && b == 0 && c == 3 { 0 } else { 1 }
}
"""


@pytest.mark.parametrize("lane", ["python", "c99", "zig"])
def test_bit_count_lane_probe(tmp_path, lane: str) -> None:
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "bitcount.poly"
    path.write_text(BITCOUNT_PROBE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 0


BITCOUNT_LIKE_PROBE = """\
include!("std:num");

fn main() -> i64 {
    let a = num_clz(13);
    let b = num_ctz(8);
    let c = num_bit_count(13);
    if a == 60 && b == 3 && c == 3 { 0 } else { 1 }
}
"""


@pytest.mark.parametrize("lane", ["python", "c99", "zig"])
def test_num_clz_ctz_lane_probe(tmp_path, lane: str) -> None:
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "bitwise.poly"
    path.write_text(BITCOUNT_LIKE_PROBE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 0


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
