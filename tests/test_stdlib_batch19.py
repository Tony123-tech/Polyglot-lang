"""Batch-19 stdlib helper: product (Vec<i64> aggregate).

Lane note: lives in `std:algo`, outside the c99/zig baseline, mirroring batch 8–18.
Verified on the Python facade only.
"""

from __future__ import annotations

from math import prod

from backends.python.translator import compile_rust
from compiler.core.include_expander import load_program


def _module_namespace(tmp_path, module: str):
    path = tmp_path / "probe.poly"
    path.write_text(
        f'include!("{module}");\nfn main() -> i64 {{ 0 }}\n',
        encoding="utf-8",
    )
    return compile_rust(load_program(path))


def test_product_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["product"]
    assert f([2, 3, 4]) == prod([2, 3, 4])
    assert f([2, 3]) == prod([2, 3])
    assert f([]) == 1
    assert f([0, 5]) == 0
    assert f([-2, 3]) == -6
    assert f([1]) == 1
