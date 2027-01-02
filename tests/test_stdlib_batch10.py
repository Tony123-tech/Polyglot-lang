"""Batch-10 stdlib helpers: num_clz, num_ctz, variance_f64.

Lane note: `std:num` lowers to every lane (pure integer arithmetic). The
`std:algo` module is outside the c99/zig baseline (nested vectors, Vec.reverse),
mirroring the batch-8/9 reports.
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


def test_variance_population_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["variance_f64"]
    assert f([1, 2, 3, 4]).unwrap() == pytest.approx(1.25)
    assert f([1, 1, 1]).unwrap() == pytest.approx(0.0)
    assert f([10, 20, 30]).unwrap() == pytest.approx(66.66666666666667)
    assert f([]).is_none()


# ---------------------------------------------------------------------------
# Lane probes
# ---------------------------------------------------------------------------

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
def test_num_bitwise_lane_probe(tmp_path, lane: str) -> None:
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "bitwise.poly"
    path.write_text(BITCOUNT_LIKE_PROBE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 0
