"""Batch-16 stdlib helpers: max_value_f64, min_value_f64.

Lane note: both live in `std:algo`, outside the c99/zig baseline (nested vectors,
Vec.reverse), mirroring batch 8–11. Verified on the Python facade only.
"""

from __future__ import annotations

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
