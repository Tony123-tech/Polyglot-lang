"""Lanes and their masks: `Vector<T, N>` / `Mask<N>` (SPEC 8.23.17, #94).

A lane is a fixed-length group of scalar elements with one register per lane
and a mask whose width is the same N. The tests below pin two things: the
two backends that can model lanes agree lane for lane, and the backends that
cannot say so in words instead of lowering the type into something else.
"""

from __future__ import annotations

import pytest

from backends.python.translator import TranslateError, compile_rust
from compiler.core.lexer import lex
from compiler.core.parser import parse

LANES = """\
fn lane_sum() -> f64 {
    let a: Vector<f64, 4> = Vector::splat(1.5);
    let b: Vector<f64, 4> = Vector::splat(2.0);
    let c: Vector<f64, 4> = Vector::add(a, b);
    c[0] + c[1] + c[2] + c[3]
}

fn picked() -> f64 {
    let a: Vector<f64, 4> = Vector::splat(1.5);
    let b: Vector<f64, 4> = Vector::splat(2.0);
    let c: Vector<f64, 4> = Vector::add(a, b);
    let m: Mask<4> = Vector::gt(a, b);
    let s: Vector<f64, 4> = Mask::select(m, c, a);
    s[0]
}

fn any_lane_below() -> bool {
    let a: Vector<f64, 4> = Vector::splat(1.5);
    let b: Vector<f64, 4> = Vector::splat(2.0);
    Mask::any(Vector::lt(a, b))
}

fn all_lane_below() -> bool {
    let a: Vector<f64, 4> = Vector::splat(1.5);
    let b: Vector<f64, 4> = Vector::splat(2.0);
    Mask::all(Vector::lt(a, b))
}

fn lane_write() -> f64 {
    let mut v: Vector<f64, 4> = Vector::splat(0.0);
    v[2] = 4.0;
    v[2]
}

fn int_lanes() -> i64 {
    let a: Vector<i64, 3> = Vector::splat(2);
    let b: Vector<i64, 3> = Vector::mul(a, a);
    let four: Vector<i64, 3> = Vector::splat(4);
    Mask::count(Vector::eq(b, four))
}
"""

NAMES = (
    "lane_sum",
    "picked",
    "any_lane_below",
    "all_lane_below",
    "lane_write",
    "int_lanes",
)
EXPECTED = [14.0, 1.5, True, True, 4.0, 3]


def _python_namespace(source: str) -> dict:
    return compile_rust(parse(lex(source)))


# ---- the two backends that model lanes -------------------------------------


def test_the_python_backend_keeps_lanes_per_element() -> None:
    namespace = _python_namespace(LANES)
    assert [namespace[name]() for name in NAMES] == EXPECTED


def test_the_native_backend_agrees_with_python_lane_for_lane(native_backend) -> None:
    namespace = native_backend.compile(parse(lex(LANES)))
    assert [namespace[name]() for name in NAMES] == EXPECTED


# ---- the type itself -------------------------------------------------------


def test_a_lane_count_is_a_value_not_a_type() -> None:
    """`Vector<f64, 4>` keeps the 4 as a value, and `Mask<4>` has no element."""
    from compiler.core.ast_nodes import LitInt, TypeMask, TypeName, TypeVector

    program = parse(
        lex("fn f() -> i64 { let v: Vector<f64, 4> = Vector::splat(1.0); 1 }")
    )
    body = program.items[0].body
    first = body.stmts[0]
    ty = first.ty
    assert isinstance(ty, TypeVector)
    assert isinstance(ty.elem, TypeName) and ty.elem.name == "f64"
    assert isinstance(ty.size, LitInt) and ty.size.value == 4

    mask_program = parse(
        lex(
            "fn h() -> i64 { let m: Mask<4> = Vector::lt(Vector::splat(1.0), Vector::splat(2.0)); 1 }"
        )
    )
    mask_body = mask_program.items[0].body
    mask_first = mask_body.stmts[0]
    assert isinstance(mask_first.ty, TypeMask)


def test_an_unannotated_lane_binding_is_refused() -> None:
    """The element type and the width come from the annotation, so it is required."""
    source = "fn f() -> f64 { let v = Vector::splat(1.0); v[0] }\n"
    with pytest.raises(TranslateError) as excinfo:
        _python_namespace(source)
    message = str(excinfo.value)
    assert "needs the lane count and element type" in message
    assert "let a: Vector<f64, 4> = Vector::splat(1.0);" in message


# ---- the backends that cannot model lanes say so ---------------------------


def test_c99_refuses_lanes_by_name() -> None:
    from backends.c99 import emit

    with pytest.raises(Exception) as excinfo:
        emit(parse(lex(LANES)))
    assert "the lane layer" in str(excinfo.value)


def test_zig_refuses_lanes_and_points_at_its_own_simd_mode() -> None:
    from zig.backend import ZigCodegen

    with pytest.raises(Exception) as excinfo:
        ZigCodegen("t").generate(parse(lex(LANES)))
    assert "Simd4<T>" in str(excinfo.value)
    assert "8.12.8" in str(excinfo.value)


def test_wasm_refuses_lanes_by_name() -> None:
    from backends import get_backend

    with pytest.raises(Exception) as excinfo:
        get_backend("wasm", trusted=True).compile(parse(lex(LANES)))
    assert "one register per lane" in str(excinfo.value)
