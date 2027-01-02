"""std:collections container helpers: HashMap setdefault, Counter.top_n.

Verified on the Python facade; the nested/collection shapes share the
pre-existing c99/zig baseline.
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


SETDEFAULT_PROBE = """\
include!("std:collections");

fn main() -> i64 {
    let mut m: HashMap<String, i64> = HashMap::new();
    let x = setdefault(&mut m, "a", 7);
    let y = setdefault(&mut m, "a", 9);
    let z = setdefault(&mut m, "b", 5);
    if x == 7 && y == 7 && z == 5 { 0 } else { 1 }
}
"""


def test_setdefault_probe_python(tmp_path) -> None:
    path = tmp_path / "setdefault.poly"
    path.write_text(SETDEFAULT_PROBE, encoding="utf-8")
    ns = compile_rust(load_program(path))
    assert ns["main"]() == 0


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
