"""std:iter_fn iterator helpers: map, filter, any, all.

These carry a TypeFn parameter. The wasm backend rejects TypeFn by design; on
this VM the c99/zig TypeFn baseline also fails for `fold` itself, so the python
lane is asserted here and the wasm refusal is pinned.
"""

from __future__ import annotations

import pytest

from backends import get_backend
from backends.python.translator import compile_rust
from compiler.core.include_expander import load_program

MAP_FILTER_SOURCE = """\
include!("std:iter_fn");

fn double(x: i64) -> i64 { x * 2 }
fn evens(x: i64) -> bool { x % 2 == 0 }
fn digits() -> Iterator<i64> {
    yield 1;
    yield 2;
    yield 3;
    yield 4;
}

fn collect(it: Iterator<i64>) -> Vec<i64> {
    let mut out: Vec<i64> = [];
    for v in it { out.push(v); }
    out
}

fn main() -> i64 {
    let m = collect(map(digits(), double));
    let f = collect(filter(digits(), evens));
    if m[0] == 2 && m[1] == 4 && m[2] == 6 && m[3] == 8 && f[0] == 2 && f[1] == 4 {
        0
    } else {
        1
    }
}
"""


def test_map_filter_facade(tmp_path) -> None:
    path = tmp_path / "probe.poly"
    path.write_text(MAP_FILTER_SOURCE, encoding="utf-8")
    namespace = compile_rust(load_program(path))
    assert namespace["main"]() == 0


def test_map_filter_python_lane(tmp_path) -> None:
    path = tmp_path / "probe.poly"
    path.write_text(MAP_FILTER_SOURCE, encoding="utf-8")
    namespace = get_backend("python", trusted=True).compile(load_program(path))
    assert namespace["main"]() == 0


def test_map_filter_rejected_on_wasm(tmp_path) -> None:
    pytest.importorskip("wasmtime")
    from backends.wasm.codegen import WasmUnsupportedError

    path = tmp_path / "probe.poly"
    path.write_text(MAP_FILTER_SOURCE, encoding="utf-8")
    with pytest.raises(WasmUnsupportedError):
        get_backend("wasm", trusted=True).compile(load_program(path))


ANY_ALL_SOURCE = """\
include!("std:iter_fn");

fn evens(x: i64) -> bool { x % 2 == 0 }
fn gt9(x: i64) -> bool { x > 9 }
fn pos(x: i64) -> bool { x > 0 }
fn digits() -> Iterator<i64> {
    yield 1;
    yield 2;
    yield 3;
    yield 4;
}
fn none() -> Iterator<i64> { }

fn main() -> i64 {
    let a1 = any(digits(), evens);
    let a2 = any(digits(), gt9);
    let a3 = any(none(), evens);
    let b1 = all(digits(), evens);
    let b2 = all(digits(), pos);
    let b3 = all(none(), evens);
    if a1 == true && a2 == false && a3 == false && b1 == false && b2 == true && b3 == true {
        0
    } else {
        1
    }
}
"""


def test_any_all_facade(tmp_path) -> None:
    path = tmp_path / "probe.poly"
    path.write_text(ANY_ALL_SOURCE, encoding="utf-8")
    namespace = compile_rust(load_program(path))
    assert namespace["main"]() == 0


def test_any_all_python_lane(tmp_path) -> None:
    path = tmp_path / "probe.poly"
    path.write_text(ANY_ALL_SOURCE, encoding="utf-8")
    namespace = get_backend("python", trusted=True).compile(load_program(path))
    assert namespace["main"]() == 0


def test_any_all_rejected_on_wasm(tmp_path) -> None:
    pytest.importorskip("wasmtime")
    from backends.wasm.codegen import WasmUnsupportedError

    path = tmp_path / "probe.poly"
    path.write_text(ANY_ALL_SOURCE, encoding="utf-8")
    with pytest.raises(WasmUnsupportedError):
        get_backend("wasm", trusted=True).compile(load_program(path))
