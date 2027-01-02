"""Batch-17 stdlib helper: sum_f64.

Lane note: lives in `std:algo`, outside the c99/zig baseline, mirroring batch 8–16.
Verified on the Python facade only.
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


def test_sum_f64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["sum_f64"]
    assert f([1.5, 2.5, 3.0]) == pytest.approx(7.0)
    assert f([-1.0, 2.5]) == pytest.approx(1.5)
    assert f([0.0]) == pytest.approx(0.0)
    assert f([]) == pytest.approx(0.0)
