"""Batch-24 stdlib helpers: num_bit_length, running_min.

Verified on the Python facade only; collection shapes share the c99/zig baseline.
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


def test_num_bit_length_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:num")
    f = ns["num_bit_length"]
    for value in [0, 1, 2, 3, 4, 7, 8, -3, -255]:
        assert f(value) == value.bit_length()


def test_running_min_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["running_min"]
    assert f([3, 1, 4, 1, 5, 9, 2, 6]) == [3, 1, 1, 1, 1, 1, 1, 1]
    assert f([5, 4, 3, 2, 1]) == [5, 4, 3, 2, 1]
    assert f([1, 2, 3]) == [1, 1, 1]
    assert f([]) == []
