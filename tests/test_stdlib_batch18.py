"""Batch-18 stdlib helper: mean_value_f64.

Lane note: lives in `std:algo`, outside the c99/zig baseline, mirroring batch 8–17.
Verified on the Python facade only.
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
