"""Tier 3 language edges: nested patterns, scalar borrows and std shims.

The probes behind this file found that most of the surface already worked on
the python and native lanes, so the tests pin that behaviour instead of
reimplementing it.  The real gaps were:

* `&mut i64` across a call: the python lane passed a raw integer, so the
  callee wrote through a cell it never received; the c99 lane refused any
  `&` parameter that was not a `Vec`.
* struct patterns on c99, including nested fields, bindings and or-patterns.
* `std::cmp::max` / `min` on c99, which fell through to the enum-variant path.

Everything else (`Option::map`, `dyn Trait`, `fn(i64) -> i64` values,
`"héllo".len()`) already ran on python; those cases are pinned here so a
future change cannot quietly drop them.
"""

from __future__ import annotations

import pytest

from backends import get_backend
from backends.c99 import C99Backend
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _python(source: str) -> dict:
    return get_backend("python", trusted=True).compile(parse(lex(source)))


def _c99(source: str) -> dict:
    return C99Backend().compile(parse(lex(source)))


NESTED_STRUCT = """
struct Inner { x: i64, y: i64 }
struct Outer { inner: Inner, z: i64 }

fn main() -> i64 {
    let o = Outer { inner: Inner { x: 4, y: 8 }, z: 3 };
    o.inner.x + o.inner.y + o.z
}
"""

NESTED_OR_PATTERN = """
struct Inner { x: i64, y: i64 }
struct Outer { inner: Inner, z: i64 }

fn main() -> i64 {
    let o = Outer { inner: Inner { x: 1, y: 2 }, z: 3 };
    match o {
        Outer { inner: Inner { x: n @ (1 | 2), y }, z } if y > 1 => n + y + z,
        _ => 0,
    }
}
"""

MUT_SCALAR_REF = """
fn inc(r: &mut i64) {
    *r = *r + 1;
}

fn main() -> i64 {
    let mut x = 4;
    inc(&mut x);
    inc(&mut x);
    x
}
"""

MUT_SCALAR_SHADOW = """
fn inc(r: &mut i64) { *r = *r + 1; }
fn take(x: i64) -> i64 { x + 1 }

fn main() -> i64 {
    let mut x = 4;
    inc(&mut x);
    x += 10;
    x = x + 1;
    let y = take(x);
    let x = 2;
    take(x) + y
}
"""

SHARED_SCALAR_REF = """
fn add_one(r: &i64) -> i64 {
    *r + 1
}

fn main() -> i64 {
    let x = 4;
    add_one(&x)
}
"""

STD_CMP = """
fn main() -> i64 {
    std::cmp::max(3, 9) + std::cmp::min(3, 9)
}
"""


def test_nested_struct_reads_on_both_lanes():
    assert _python(NESTED_STRUCT)["main"]() == 15
    assert _c99(NESTED_STRUCT)["main"]() == 15


def test_nested_or_pattern_and_guard_on_both_lanes():
    assert _python(NESTED_OR_PATTERN)["main"]() == 6
    assert _c99(NESTED_OR_PATTERN)["main"]() == 6


def test_mut_scalar_reference_writes_back_on_both_lanes():
    assert _python(MUT_SCALAR_REF)["main"]() == 6
    assert _c99(MUT_SCALAR_REF)["main"]() == 6
    # Reassignment, compound assignment, and an unrelated same-named local.
    assert _python(MUT_SCALAR_SHADOW)["main"]() == 20
    assert _c99(MUT_SCALAR_SHADOW)["main"]() == 20


def test_shared_scalar_reference_reads_through_on_both_lanes():
    assert _python(SHARED_SCALAR_REF)["main"]() == 5
    assert _c99(SHARED_SCALAR_REF)["main"]() == 5


def test_std_cmp_on_both_lanes():
    assert _python(STD_CMP)["main"]() == 12
    assert _c99(STD_CMP)["main"]() == 12


def test_native_codegen_keeps_scalar_reference_functions_rust_side():
    from backends.rust.codegen import RustCodegen

    rust = RustCodegen(module_name="polyglot_native").generate(
        parse(lex(MUT_SCALAR_REF))
    )
    assert "fn inc(mut r: &mut i64) {" in rust
    assert "#[pyfunction]\nfn inc" not in rust
    assert "wrap_pyfunction!(inc" not in rust
    assert "wrap_pyfunction!(main" in rust


def test_native_codegen_keeps_shared_scalar_reference_rust_side():
    from backends.rust.codegen import RustCodegen

    rust = RustCodegen(module_name="polyglot_native").generate(
        parse(lex(SHARED_SCALAR_REF))
    )
    assert "fn add_one(mut r: &i64) -> i64" in rust
    assert "#[pyfunction]\nfn add_one" not in rust
    assert "wrap_pyfunction!(add_one" not in rust


@pytest.mark.native
def test_native_scalar_references_run():
    assert (
        get_backend("native", trusted=True).compile(parse(lex(MUT_SCALAR_REF)))[
            "main"
        ]()
        == 6
    )
    assert (
        get_backend("native", trusted=True).compile(parse(lex(MUT_SCALAR_SHADOW)))[
            "main"
        ]()
        == 20
    )
    assert (
        get_backend("native", trusted=True).compile(parse(lex(SHARED_SCALAR_REF)))[
            "main"
        ]()
        == 5
    )


OPTION_HELPERS = """
fn main() -> i64 {
    Some(3).map(|x| x + 1).and_then(|x| Some(x * 2)).unwrap_or(0)
}
"""

DYN_DISPATCH = """
trait Show { fn show(&self) -> i64; }
struct S { v: i64 }
impl Show for S { fn show(&self) -> i64 { self.v } }

fn main() -> i64 {
    let s = S { v: 7 };
    let d: &dyn Show = &s;
    d.show()
}
"""

FN_POINTER = """
fn double(x: i64) -> i64 { x * 2 }
fn apply(f: fn(i64) -> i64, x: i64) -> i64 { f(x) }

fn main() -> i64 {
    apply(double, 5)
}
"""

FN_POINTER_LOCAL = """
fn double(x: i64) -> i64 { x * 2 }

fn main() -> i64 {
    let f: fn(i64) -> i64 = double;
    f(5)
}
"""

UTF8_LEN = """
fn main() -> i64 {
    "héllo".len() as i64
}
"""


def test_option_helpers_on_python():
    assert _python(OPTION_HELPERS)["main"]() == 8


def test_dyn_dispatch_on_python():
    assert _python(DYN_DISPATCH)["main"]() == 7


def test_function_pointer_value_on_both_lanes():
    assert _python(FN_POINTER)["main"]() == 10
    assert _c99(FN_POINTER)["main"]() == 10


def test_function_pointer_local_on_both_lanes():
    assert _python(FN_POINTER_LOCAL)["main"]() == 10
    assert _c99(FN_POINTER_LOCAL)["main"]() == 10


def test_string_len_is_utf8_bytes_on_both_lanes():
    assert _python(UTF8_LEN)["main"]() == 6
    assert _c99(UTF8_LEN)["main"]() == 6
