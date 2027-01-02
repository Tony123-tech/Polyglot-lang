"""Batch-22 stdlib helpers: fract_f64, copysign_f64.

Verified on the Python facade only; f64 helpers share the c99/zig baseline.
"""

from __future__ import annotations

import math

from backends.python.translator import compile_rust
from compiler.core.include_expander import load_program


def _module_namespace(tmp_path, module: str):
    path = tmp_path / "probe.poly"
    path.write_text(
        f'include!("{module}");\nfn main() -> i64 {{ 0 }}\n',
        encoding="utf-8",
    )
    return compile_rust(load_program(path))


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
