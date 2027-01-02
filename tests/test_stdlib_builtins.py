"""Focused parity tests for the audited basic builtin surface."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from backends import get_backend
from compiler.core.include_expander import load_program


def _compile(tmp_path: Path, lane: str, source: str) -> dict:
    path = tmp_path / f"{lane}_builtins.poly"
    path.write_text(source, encoding="utf-8")
    return get_backend(lane, trusted=True).compile(load_program(path))


PRELUDE_SOURCE = """\
include!("std:prelude");
fn to_string_len() -> i64 { to_string(42).len() as i64 }
fn main() -> i64 { 0 }
"""


def test_prelude_exposes_basic_builtins_and_numeric_cases(tmp_path: Path) -> None:
    ns = _compile(tmp_path, "python", PRELUDE_SOURCE)
    for name in (
        "abs_i64",
        "abs_f64",
        "min_i64",
        "max_i64",
        "clamp_i64",
        "min_f64",
        "max_f64",
        "clamp_f64",
        "sum",
        "sort",
        "reverse_values",
        "is_sorted",
    ):
        assert name in ns, name

    assert ns["abs_i64"](-7) == 7
    assert ns["abs_i64"](7) == 7
    assert ns["abs_i64"](0) == 0
    assert ns["abs_f64"](-2.5) == 2.5
    assert ns["min_i64"](3, 7) == 3
    assert ns["max_i64"](3, 7) == 7
    assert ns["min_i64"](-7, 3) == -7
    assert ns["max_i64"](-7, 3) == 3
    assert ns["min_f64"](-2.5, 1.5) == -2.5
    assert ns["max_f64"](-2.5, 1.5) == 1.5
    assert ns["to_string_len"]() == 2


def test_empty_collections_and_ordering(tmp_path: Path) -> None:
    ns = _compile(tmp_path, "python", PRELUDE_SOURCE)
    assert ns["sum"]([]) == 0
    assert ns["sum"]([4, 5, 6]) == 15
    assert ns["sort"]([]) == []
    assert ns["sort"]([3, 1, 2, 1, -4]) == [-4, 1, 1, 2, 3]
    assert ns["reverse_values"]([]) == []
    assert ns["reverse_values"]([1, 2, 3]) == [3, 2, 1]
    assert ns["is_sorted"]([]) is True
    assert ns["is_sorted"]([1, 1, 2]) is True
    assert ns["is_sorted"]([2, 1]) is False
    assert ns["max_value"]([]).is_none()
    assert ns["min_value"]([]).is_none()
    assert ns["max_value"]([-4, 7, 2]).unwrap() == 7
    assert ns["min_value"]([-4, 7, 2]).unwrap() == -4


ROUND_CLAMP_SOURCE = """\
include!("std:prelude");
fn round_cases() -> i64 {
    let a: f64 = 2.5;
    let b: f64 = -1.5;
    let c: f64 = -2.5;
    let d: f64 = 0.5;
    let e: f64 = -0.5;
    let f: f64 = 1.4;
    let mut out: i64 = 0;
    out = out * 100 + (a.round() as i64 + 10);
    out = out * 100 + (b.round() as i64 + 10);
    out = out * 100 + (c.round() as i64 + 10);
    out = out * 100 + (d.round() as i64 + 10);
    out = out * 100 + (e.round() as i64 + 10);
    out = out * 100 + (f.round() as i64 + 10);
    out
}
fn clamp_methods() -> i64 {
    let x = -5;
    let y = 5;
    let z = 15;
    x.clamp(0, 10) + y.clamp(0, 10) * 10 + z.clamp(0, 10) * 100
}
fn abs_min_max_methods() -> i64 {
    let a = -7;
    let b = 3;
    a.abs() * 10000 + a.min(b) * 1000 + a.max(b) * 100 + b.min(a) * 10 + b.max(a)
}
fn main() -> i64 { 0 }
"""


def test_rounding_and_clamping_boundaries(tmp_path: Path) -> None:
    ns = _compile(tmp_path, "python", ROUND_CLAMP_SOURCE)
    # 2.5 -> 3, -1.5 -> -1, -2.5 -> -2, 0.5 -> 1, -0.5 -> 0, 1.4 -> 1.
    assert ns["round_cases"]() == 130908111011
    assert ns["clamp_methods"]() == 1050
    assert ns["abs_min_max_methods"]() == 63233

    assert ns["clamp_i64"](15, 0, 10) == 10
    assert ns["clamp_i64"](-5, 0, 10) == 0
    assert ns["clamp_i64"](5, 0, 10) == 5
    assert ns["clamp_i64"](5, 5, 5) == 5
    assert ns["clamp_f64"](9.0, 0.0, 2.0) == 2.0
    assert ns["clamp_f64"](-9.0, 0.0, 2.0) == 0.0
    assert ns["clamp_f64"](1.0, 0.0, 2.0) == 1.0


ITER_SOURCE = """\
include!("std:iter");
fn nums() -> Iterator<i64> { yield 1; yield 2; yield 3; }
fn two() -> Iterator<i64> { yield 10; yield 20; }
fn empty() -> Iterator<i64> {
    let mut i = 0;
    while i < 0 { yield i; i = i + 1; }
}
fn iter_cases() -> i64 {
    let mut en: i64 = 0;
    for v in enumerate_sum(two()) { en = en * 100 + v; }
    let mut zs: i64 = 0;
    for v in zip_sum(nums(), two()) { zs = zs * 100 + v; }
    sum(nums()) * 1000000 + product(nums()) * 100000
        + min_or(nums(), 0) * 10000 + max_or(nums(), 0) * 1000
        + zs * 10 + en
}
fn empty_iter_cases() -> i64 {
    min_or(empty(), 99) * 100 + max_or(empty(), 98)
}
fn vec_cases() -> i64 {
    let xs = vec![10, 20, 30];
    let ys = vec![1, 2];
    let mut acc: i64 = 0;
    for (i, v) in xs.clone().enumerate() { acc = acc * 100 + i * 10 + v; }
    let mut z: i64 = 0;
    for (a, b) in xs.clone().zip(ys.clone()) { z = z * 100 + a + b; }
    acc * 1000000 + z
}
fn main() -> i64 { 0 }
"""


def test_iterators_enumerate_and_zip(tmp_path: Path) -> None:
    ns = _compile(tmp_path, "python", ITER_SOURCE)
    assert ns["iter_cases"]() == 6625241
    assert ns["empty_iter_cases"]() == 9998
    assert ns["vec_cases"]() == 103050001122


CMP_GOLDEN = """\
fn main() -> i64 {
    std::cmp::max(3, 9) * 10 + std::cmp::min(3, 9)
}
"""


def test_std_cmp_matches_on_reference_and_c99(tmp_path: Path) -> None:
    if shutil.which("cc") is None and shutil.which("gcc") is None:
        pytest.skip("no C compiler on this machine")
    for lane in ("python", "c99"):
        ns = _compile(tmp_path, lane, CMP_GOLDEN)
        assert ns["main"]() == 93, lane


@pytest.mark.native
def test_std_cmp_matches_on_native(tmp_path: Path) -> None:
    ns = _compile(tmp_path, "native", CMP_GOLDEN)
    assert ns["main"]() == 93
