"""Batch-23 stdlib helper: sign_f64 (float signum).

Verified on the Python facade only; f64 helpers share the c99/zig baseline.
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


def test_sign_f64(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["sign_f64"]
    assert f(-3.7) == -1.0
    assert f(3.7) == 1.0
    assert f(0.0) == 0.0
