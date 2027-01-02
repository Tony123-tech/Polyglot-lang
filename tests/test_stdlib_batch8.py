"""Batch-8 stdlib functions: remove_suffix, isclose_f64, windows, setdefault.

These cover the functions added in the first stdlib parity audit (Python, Rust,
Zig). Functions already present in the bundle are listed in the batch report
rather than reimplemented here.

Lane note: `std:algo`, `std:math` and `std:collections` are not yet lowered to
the c99 backend (nested vectors, tuples, char and i128 are unsupported there),
which is a pre-existing module baseline. The c99 lane is therefore not probed
for these helpers; the wasm lane folds vectors at compile time, as in
`std:iter`, and is marked xfail under `wasm-1`.
"""

from __future__ import annotations

import shutil

import pytest

from backends import get_backend
from backends.python.translator import compile_rust
from compiler.core.include_expander import load_program


def _module_namespace(tmp_path, module: str):
    path = tmp_path / "probe.poly"
    path.write_text(
        f'include!("{module}");\nfn main() -> i64 {{ 0 }}\n',
        encoding="utf-8",
    )
    return compile_rust(load_program(path))


# ---------------------------------------------------------------------------
# Python facade checks (non-generic helpers)
# ---------------------------------------------------------------------------


def test_remove_suffix_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["remove_suffix"]
    assert f("foobar", "bar") == "foo"
    assert f("foobar", "zzz") == "foobar"
    assert f("abc", "") == "abc"
    assert f("", "x") == ""


def test_isclose_matches_python_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:math")
    f = ns["isclose_f64"]
    # abs diff 1e-9; bound is max(1e-9 * 1.0, 1e-8) = 1e-8, so close.
    assert f(1.0, 1.000000001, 1e-9, 1e-8) is True
    assert f(1.0, 2.0, 1e-9, 1e-8) is False
    assert f(0.0, 0.0, 1e-9, 1e-8) is True
    assert f(100.0, 100.0001, 1e-9, 1e-8) is False


def test_windows_matches_sliding_window_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:algo")
    f = ns["windows"]
    assert f([1, 2, 3, 4], 2) == [[1, 2], [2, 3], [3, 4]]
    assert f([7], 2) == []
    assert f([], 2) == []
    assert f([1, 2, 3], 3) == [[1, 2, 3]]


# ---------------------------------------------------------------------------
# setdefault (generic HashMap helper — reached through a probe `main`)
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Lane probe for the string helper (the only batch-8 helper the zig lane
# already compiles: std:str_utils lowers there; algo/math/collections do not
# yet). c99 and wasm coverage follow the existing module baseline.
# ---------------------------------------------------------------------------

SUFFIX_PROBE = """\
include!("std:str_utils");

fn main() -> i64 {
    let a = remove_suffix("foobar", "bar");
    let b = remove_suffix("foobar", "zzz");
    if a == "foo" && b == "foobar" { 0 } else { 1 }
}
"""


@pytest.mark.parametrize("lane", ["python", "zig", "wasm"])
def test_remove_suffix_lane_probe(tmp_path, lane: str) -> None:
    if lane == "wasm":
        pytest.importorskip("wasmtime")
        pytest.xfail("wasm-1: vector/string evaluation at compile time")
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "suffix.poly"
    path.write_text(SUFFIX_PROBE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 0
