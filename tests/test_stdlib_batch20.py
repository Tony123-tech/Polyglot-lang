"""Batch-20 stdlib helpers: split_lines, Counter.top_n.

Lane note: verified on the Python facade only; nested/collection shapes live
outside the c99/zig baseline, mirroring batch 8–19.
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


def test_split_lines_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["split_lines"]
    assert f("a\r\nb\nc\n") == ["a", "b", "c"]
    assert f("a\nb") == ["a", "b"]
    assert f("single") == ["single"]
    assert f("") == []
    assert f("\n") == [""]
    assert f("\n\n") == ["", ""]
    assert f("x\r\ny\r\nz") == ["x", "y", "z"]


def test_counter_top_n_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:collections")
    counter = ns["Counter"].new()
    for key, amount in [("a", 3), ("b", 5), ("c", 5), ("d", 1)]:
        counter.add_many(key, amount)

    # Model: sort by descending count, stable by insertion order.
    ordered = ["b", "c", "a", "d"]
    assert counter.top_n(3) == ordered[:3]
    assert counter.top_n(0) == []
    assert counter.top_n(99) == ordered
    assert counter.top_n(1) == ["b"]

    empty = ns["Counter"].new()
    assert empty.top_n(5) == []
