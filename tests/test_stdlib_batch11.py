"""Batch-11 stdlib helpers: std_dev_f64, chunks_exact.

Lane note: both live in `std:algo`, which is outside the c99/zig baseline
(nested vectors, Vec.reverse), mirroring the batch-8/9/10 reports. They are
therefore verified on the Python facade only; other lanes keep the documented
baseline gap.
"""

from __future__ import annotations

import statistics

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
