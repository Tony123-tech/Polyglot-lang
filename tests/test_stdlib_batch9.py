"""Batch-9 stdlib helpers: num_bit_count, median_i64, trim_start/end_matches.

Lane note: `std:num` lowers to every lane (pure integer arithmetic). The
`std:algo` and `std:str_utils` modules are outside the c99/wasm baseline
(nested vectors, char), mirroring the batch-8 report; those helpers are
probed on the lanes that already compile their module.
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


def test_median_lower_median_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["median_i64"]
    assert f([1, 3, 2]).unwrap() == 2
    assert f([1, 2, 3, 4]).unwrap() == 3  # even length: lower median
    assert f([]).is_none()


def test_trim_start_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["trim_start_matches"]
    assert f("ababx", "ab") == "x"
    assert f("xab", "ab") == "xab"
    assert f("abc", "") == "abc"


def test_trim_end_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["trim_end_matches"]
    assert f("xabab", "ab") == "x"
    assert f("abx", "ab") == "abx"
    assert f("abc", "") == "abc"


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


TRIM_PROBE = """\
include!("std:str_utils");

fn main() -> i64 {
    let a = trim_start_matches("ababx", "ab");
    let b = trim_end_matches("xabab", "ab");
    if a == "x" && b == "x" { 0 } else { 1 }
}
"""


@pytest.mark.parametrize("lane", ["python", "zig", "wasm"])
def test_trim_matches_lane_probe(tmp_path, lane: str) -> None:
    if lane == "wasm":
        pytest.importorskip("wasmtime")
        pytest.xfail("wasm-1: vector/string evaluation at compile time")
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "trim.poly"
    path.write_text(TRIM_PROBE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 0
