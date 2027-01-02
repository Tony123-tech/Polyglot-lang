"""Batch-26 stdlib helper: lerp_f64 (linear interpolation).

Verified on the Python facade only; math f64 helpers share the c99/zig baseline.
"""

from __future__ import annotations

from backends.python.translator import compile_rust
from compiler.core.include_expander import load_program


def _module_namespace(tmp_path, module: str):
    path = tmp_path / "probe.poly"
    path.write_text(
        f'include!("{module}");\nfn main() -> i64 {{ 0 }}\n',
        encoding="utf-8",
    )
    return compile_rust(load_program(path))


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
