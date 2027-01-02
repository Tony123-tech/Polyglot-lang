"""std:algo vector aggregate helpers: windows, order stats, sums, extrema.

Verified on the Python facade only; the vector/collection shapes share the
pre-existing c99/zig baseline (nested vectors, Vec.reverse).
"""

from __future__ import annotations

import statistics
from math import prod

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


def test_windows_matches_sliding_window_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["windows"]
    assert f([1, 2, 3, 4], 2) == [[1, 2], [2, 3], [3, 4]]
    assert f([7], 2) == []
    assert f([], 2) == []
    assert f([1, 2, 3], 3) == [[1, 2, 3]]


def test_median_lower_median_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["median_i64"]
    assert f([1, 3, 2]).unwrap() == 2
    assert f([1, 2, 3, 4]).unwrap() == 3  # even length: lower median
    assert f([]).is_none()


def test_variance_population_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["variance_f64"]
    assert f([1, 2, 3, 4]).unwrap() == pytest.approx(1.25)
    assert f([1, 1, 1]).unwrap() == pytest.approx(0.0)
    assert f([10, 20, 30]).unwrap() == pytest.approx(66.66666666666667)
    assert f([]).is_none()


def test_std_dev_population_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["std_dev_f64"]
    assert f([1, 2, 3, 4]).unwrap() == pytest.approx(statistics.pstdev([1, 2, 3, 4]))
    assert f([1, 1, 1]).unwrap() == pytest.approx(0.0)
    assert f([]).is_none()


def test_chunks_exact_drops_trailing_remainder(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["chunks_exact"]
    assert f([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4]]
    assert f([1, 2, 3, 4], 2) == [[1, 2], [3, 4]]
    assert f([1, 2, 3], 1) == [[1], [2], [3]]
    assert f([1, 2, 3], 0) == []
    assert f([], 2) == []


def test_max_value_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["max_value_f64"]
    assert f([1.5, 3.1, 2.7]).unwrap() == pytest.approx(3.1)
    assert f([-1.0, -4.5, -2.2]).unwrap() == pytest.approx(-1.0)
    assert f([0.0]).unwrap() == pytest.approx(0.0)
    assert f([]).is_none()


def test_min_value_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["min_value_f64"]
    assert f([1.5, 3.1, 2.7]).unwrap() == pytest.approx(1.5)
    assert f([-1.0, -4.5, -2.2]).unwrap() == pytest.approx(-4.5)
    assert f([0.0]).unwrap() == pytest.approx(0.0)
    assert f([]).is_none()


def test_sum_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["sum_f64"]
    assert f([1.5, 2.5, 3.0]) == pytest.approx(7.0)
    assert f([-1.0, 2.5]) == pytest.approx(1.5)
    assert f([0.0]) == pytest.approx(0.0)
    assert f([]) == pytest.approx(0.0)


def test_mean_value_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["mean_value_f64"]
    assert f([1.5, 2.5]).unwrap() == pytest.approx(statistics.mean([1.5, 2.5]))
    assert f([1.0, 2.0, 3.0]).unwrap() == pytest.approx(
        statistics.mean([1.0, 2.0, 3.0])
    )
    assert f([-1.0, 1.0]).unwrap() == pytest.approx(0.0)
    assert f([0.0]).unwrap() == pytest.approx(0.0)
    assert f([]).is_none()


def test_product_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["product"]
    assert f([2, 3, 4]) == prod([2, 3, 4])
    assert f([2, 3]) == prod([2, 3])
    assert f([]) == 1
    assert f([0, 5]) == 0
    assert f([-2, 3]) == -6
    assert f([1]) == 1


def test_running_min_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["running_min"]
    assert f([3, 1, 4, 1, 5, 9, 2, 6]) == [3, 1, 1, 1, 1, 1, 1, 1]
    assert f([5, 4, 3, 2, 1]) == [5, 4, 3, 2, 1]
    assert f([1, 2, 3]) == [1, 1, 1]
    assert f([]) == []
