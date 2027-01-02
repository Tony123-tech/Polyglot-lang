"""std:math f64 scalar helpers: rounding, sign, fract, copysign, lerp, isclose.

Verified on the Python facade only; the f64 math helpers share the pre-existing
c99/zig module baseline (i128 in c99, comptime failure in zig).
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


def test_isclose_matches_python_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["isclose_f64"]
    # abs diff 1e-9; bound is max(1e-9 * 1.0, 1e-8) = 1e-8, so close.
    assert f(1.0, 1.000000001, 1e-9, 1e-8) is True
    assert f(1.0, 2.0, 1e-9, 1e-8) is False
    assert f(0.0, 0.0, 1e-9, 1e-8) is True
    assert f(100.0, 100.0001, 1e-9, 1e-8) is False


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


def test_trunc_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["trunc_f64"]
    for value in [3.7, -3.7, 0.4, -0.4, 5.0, -5.0]:
        assert f(value) == math.trunc(value)


def test_fract_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["fract_f64"]
    for value in [3.7, -3.7, 0.4, -0.4, 5.0, -5.0]:
        assert f(value) == value - math.trunc(value)


def test_copysign_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["copysign_f64"]
    for magnitude, sign in [
        (3.0, -1.0),
        (-3.0, -1.0),
        (-3.0, 2.0),
        (3.0, 0.0),
        (0.0, -5.0),
    ]:
        assert f(magnitude, sign) == math.copysign(magnitude, sign)


def test_sign_f64(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["sign_f64"]
    assert f(-3.7) == -1.0
    assert f(3.7) == 1.0
    assert f(0.0) == 0.0


def test_lerp_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["lerp_f64"]
    for a, b, t in [
        (0.0, 10.0, 0.5),
        (2.0, 8.0, 0.0),
        (2.0, 8.0, 1.0),
        (2.0, 8.0, 0.25),
    ]:
        assert f(a, b, t) == a + t * (b - a)


def test_cbrt_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["cbrt_f64"]
    for value in [8.0, -27.0, 0.0, 64.0, -8.0, 27.0]:
        assert f(value) == pytest.approx(math.cbrt(value))


def test_hypot_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["hypot_f64"]
    for a, b in [(3.0, 4.0), (0.0, 0.0), (-5.0, 12.0), (-1.0, -1.0)]:
        assert f(a, b) == pytest.approx(math.hypot(a, b))


def test_deg2rad_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["deg2rad_f64"]
    for deg in [0.0, 180.0, 90.0, 360.0]:
        assert f(deg) == pytest.approx(math.radians(deg))


def test_rad2deg_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["rad2deg_f64"]
    for rad in [0.0, math.pi, math.pi / 2.0, 2.0 * math.pi]:
        assert f(rad) == pytest.approx(math.degrees(rad))


def test_is_nan_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["is_nan_f64"]
    assert f(1.0) is False
    assert f(0.0) is False
    assert f(-2.5) is False
    assert f(float("nan")) is True


def test_fmod_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["fmod_f64"]
    for a, b in [(7.0, 3.0), (-7.0, 3.0), (7.0, -3.0), (0.0, 5.0), (-7.5, 2.5)]:
        assert f(a, b) == pytest.approx(math.fmod(a, b))
