"""Batch-12 stdlib helpers: floor_f64, ceil_f64, round_f64.

Lane note: `std:math` is a pre-existing module baseline on c99/zig (i128 type
in c99, comptime failure in zig), so these helpers are verified on the Python
facade only, mirroring the batch-8 math helpers.
"""

from __future__ import annotations

import math

import pytest

from backends.python.translator import compile_rust
from compiler.core.include_expander import load_program


def _module_namespace(tmp_path, module: str):
    path = tmp_path / "probe.poly"
    path.write_text(
        f'include!("{module}");\nfn main() -> i64 {{ 0 }}\n',
        encoding="utf-8",
    )
    return compile_rust(load_program(path))


def _half_away(x: float) -> int:
    return int(x + 0.5) if x >= 0 else int(x - 0.5)


def test_floor_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["floor_f64"]
    assert f(1.3) == pytest.approx(math.floor(1.3))
    assert f(-1.3) == pytest.approx(math.floor(-1.3))
    assert f(2.0) == pytest.approx(math.floor(2.0))
    assert f(-2.7) == pytest.approx(math.floor(-2.7))


def test_ceil_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["ceil_f64"]
    assert f(1.3) == pytest.approx(math.ceil(1.3))
    assert f(-1.3) == pytest.approx(math.ceil(-1.3))
    assert f(2.0) == pytest.approx(math.ceil(2.0))
    assert f(-2.7) == pytest.approx(math.ceil(-2.7))


def test_round_f64_rounds_half_away_from_zero(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["round_f64"]
    for x in [1.3, 1.6, 1.5, -1.3, -1.6, -1.5, 2.0, -2.7, 3.5]:
        assert f(x) == pytest.approx(_half_away(x))
