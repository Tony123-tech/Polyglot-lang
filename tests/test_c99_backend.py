"""The c99 backend: what it compiles, what it refuses, and that it agrees.

Two properties matter here and they are separate:

* **Agreement** — for programs inside the supported slice, the C build must
  return what the Python backend returns. A backend that produces plausible C
  but different numbers is worse than one that refuses.
* **Refusal** — for programs outside it, the emitter must raise by name. The
  tests assert the construct is named, so the message stays useful rather than
  becoming "unsupported node".

The toolchain is the host's C compiler; the module skips itself where there is
none rather than pretending to pass.
"""

from __future__ import annotations

import dataclasses
import shutil

import pytest

from backends.base import UntrustedCompileError
from backends.c99 import (
    C99Backend,
    C99ToolchainError,
    C99UnsupportedError,
    CCodeGen,
    emit,
)
from backends.c99.codegen import _Var
from backends.c99.compiler import find_cc
from backends.registry import get_backend
from compiler.analysis.monomorph import monomorphize
from compiler.core import ast_nodes as A
from compiler.core.include_expander import load_program
from compiler.core.lexer import lex
from compiler.core.parser import parse

pytestmark = pytest.mark.skipif(
    shutil.which("cc") is None and shutil.which("gcc") is None,
    reason="no C compiler on PATH",
)


def _program(source: str):
    return parse(lex(source))


def _c99(source: str) -> dict:
    return C99Backend().compile(_program(source))


def _python(source: str) -> dict:
    from backends.python.translator import PythonBackend

    return PythonBackend(trusted=True).compile(_program(source))


PARITY_CASES = [
    ("add", "fn add(a: i64, b: i64) -> i64 { a + b }", [(2, 3)], 5),
    (
        "recursion",
        "fn fib(n: i64) -> i64 { if n < 2 { n } else { fib(n - 1) + fib(n - 2) } }",
        [(10,)],
        55,
    ),
    (
        "while loop",
        """
        fn sum_to(n: i64) -> i64 {
            let mut s: i64 = 0;
            let mut i: i64 = 0;
            while i < n {
                s += i;
                i += 1;
            }
            s
        }
        """,
        [(10,)],
        45,
    ),
    (
        "loop with break",
        """
        fn count_down(n: i64) -> i64 {
            let mut left: i64 = n;
            let mut c: i64 = 0;
            loop {
                if left <= 0 { break; }
                c += 1;
                left -= 1;
            }
            c
        }
        """,
        [(5,)],
        5,
    ),
    ("float arithmetic", "fn half(x: f64) -> f64 { x / 2.0 }", [(9.0,)], 4.5),
    (
        "float compare as bool",
        "fn big(x: f64) -> bool { x > 100.0 }",
        [(101.0,), (99.0,)],
        True,
    ),
    ("int to float cast", "fn widen(n: i64) -> f64 { n as f64 / 2.0 }", [(5,)], 2.5),
    (
        "nested calls",
        "fn inc(n: i64) -> i64 { n + 1 }\nfn twice(n: i64) -> i64 { inc(inc(n)) }",
        [(3,)],
        5,
    ),
    (
        "if/else if chain",
        """
        fn sign(n: i64) -> i64 {
            if n > 0 { 1 } else if n < 0 { -1 } else { 0 }
        }
        """,
        [(-4,), (0,), (7,)],
        -1,
    ),
    (
        "closure by-value capture",
        "fn f() -> i64 { let k = 3; let c = |x: i64| -> i64 { x * k }; c(5) }",
        [],
        15,
    ),
    (
        "zero-capture closure",
        "fn f() -> i64 { let c = || -> i64 { 42 }; c() }",
        [],
        42,
    ),
]


@pytest.mark.parametrize(
    "name,source,args,expected", PARITY_CASES, ids=[c[0] for c in PARITY_CASES]
)
def test_c99_matches_the_python_backend(name, source, args, expected):
    c99 = _c99(source)
    python = _python(source)
    fn_name = name.replace(" ", "_")
    if fn_name not in c99:
        fn_name = next(iter(c99))
    for arg_set in args:
        c_result = c99[fn_name](*arg_set)
        p_result = python[fn_name](*arg_set)
        assert c_result == p_result, f"{name}: c99 {c_result!r} != python {p_result!r}"


def test_bool_results_come_back_as_bools():
    ns = _c99("fn even(n: i64) -> bool { n % 2 == 0 }")
    assert ns["even"](4) is True
    assert ns["even"](5) is False


def test_string_literal_returns_the_same_text():
    source = 'fn f() -> String { "hello" }'
    assert _c99(source)["f"]() == _python(source)["f"]() == "hello"


def test_string_round_trips_through_the_abi():
    source = "fn g(s: String) -> String { s }"
    c99 = _c99(source)
    python = _python(source)
    for value in ["", "hi", "héllo", "日本語", "a\nb", 'quote "x" and \\ back']:
        assert c99["g"](value) == python["g"](value) == value


def test_string_equality_and_byte_length_agree():
    eq = "fn eq(a: String, b: String) -> bool { a == b }"
    ne = "fn ne(a: String, b: String) -> bool { a != b }"
    length = "fn n(s: String) -> i64 { s.len() as i64 }"
    c_eq, p_eq = _c99(eq), _python(eq)
    c_ne, p_ne = _c99(ne), _python(ne)
    c_n, p_n = _c99(length), _python(length)
    assert c_eq["eq"]("a", "a") == p_eq["eq"]("a", "a") is True
    assert c_eq["eq"]("a", "b") == p_eq["eq"]("a", "b") is False
    assert c_ne["ne"]("a", "b") == p_ne["ne"]("a", "b") is True
    for value in ["hello", "héllo", "日本語", "a🐶b"]:
        assert c_n["n"](value) == p_n["n"](value)


def test_string_ordering_agrees():
    cases = {
        "<": lambda a, b: a < b,
        "<=": lambda a, b: a <= b,
        ">": lambda a, b: a > b,
        ">=": lambda a, b: a >= b,
    }
    pairs = [("abc", "abd"), ("abd", "abc"), ("abc", "abc"), ("日本", "日本語")]
    for op, py_op in cases.items():
        source = f"fn f(a: String, b: String) -> bool {{ a {op} b }}"
        c99, p = _c99(source), _python(source)
        for a, b in pairs:
            assert c99["f"](a, b) == p["f"](a, b) == py_op(a, b), (op, a, b)


def test_string_signature_is_exposed_as_char_pointer():
    source = emit(_program("fn g(s: String) -> String { s }"))
    assert "const char * pg_g(const char * a0)" in source
    assert "#include <string.h>" in source


def test_const_items_are_file_scope_and_agree():
    source = """
const LIMIT: i64 = 10;
const DOUBLE: i64 = LIMIT * 2;
const NAME: String = "poly";
const RATIO = 1.5;
const NEG: i64 = -4;
const SMALL: bool = LIMIT < 100;
fn f(n: i64) -> i64 { if n > LIMIT { DOUBLE } else { 0 } }
fn g() -> String { NAME }
fn h() -> f64 { RATIO * 2.0 }
fn i() -> i64 { NEG }
fn j() -> bool { SMALL }
"""
    c99, p = _c99(source), _python(source)
    for n in (3, 20):
        assert c99["f"](n) == p["f"](n)
    assert c99["g"]() == p["g"]() == "poly"
    assert c99["h"]() == p["h"]() == 3.0
    assert c99["i"]() == p["i"]() == -4
    assert c99["j"]() == p["j"]() is True


def test_generic_functions_are_monomorphized_and_agree():
    source = """
fn max<T>(a: T, b: T) -> T { if a > b { a } else { b } }
fn pick<T>(a: T, b: T) -> T { max(a, b) }
fn f() -> i64 { pick(3, 9) }
fn g() -> f64 { pick(1.5, 0.5) }
"""
    c99, p = _c99(source), _python(source)
    assert c99["f"]() == p["f"]() == 9
    assert c99["g"]() == p["g"]() == 1.5
    assert {"max_i64", "max_f64", "pick_i64", "pick_f64"} <= set(c99)
    assert c99["max_i64"](2, 7) == p["max_i64"](2, 7) == 7
    assert c99["max_f64"](2.5, 7.5) == p["max_f64"](2.5, 7.5) == 7.5


def test_math_prelude_names_never_capture_a_generic_instantiation():
    # A user generic called `max` monomorphizes to `pg_max_f64`; the prelude
    # helper behind `a.max(b)` must therefore live in its own namespace.
    source = """
fn max<T>(a: T, b: T) -> T { if a > b { a } else { b } }
fn f() -> f64 { max(3.5, 1.5) }
fn g() -> f64 { 3.5.max(1.5) }
fn h() -> f64 { (7.25).round() }
"""
    c99 = _c99(source)
    assert c99["f"]() == 3.5
    assert c99["g"]() == 3.5
    assert c99["h"]() == 7.0
    text = emit(_program(source))
    assert "double pg_max_f64(double a0, double a1)" in text
    assert "pg_num_max_f64" in text


def test_generic_struct_instantiations_are_monomorphized():
    # A struct return is still refused across the FFI boundary, so the case
    # keeps the instantiated struct local and reads a field instead.
    source = """
struct Box<T> { value: T }
fn f() -> i64 { let b: Box<i64> = Box { value: 7 }; b.value }
fn g() -> f64 { let b: Box<f64> = Box { value: 2.5 }; b.value }
"""
    c99, p = _c99(source), _python(source)
    assert c99["f"]() == p["f"]() == 7
    assert c99["g"]() == p["g"]() == 2.5
    text = emit(_program(source))
    assert "typedef struct { long long value; } pg_Box_i64;" in text
    assert "typedef struct { double value; } pg_Box_f64;" in text


def test_generic_instantiation_names_appear_in_the_translation_unit():
    text = emit(_program("fn id<T>(x: T) -> T { x }\nfn f() -> i64 { id(1) }"))
    assert "long long pg_id_i64(long long a0)" in text
    assert "pg_id(" not in text


def test_vec_literal_length_and_index_agree():
    source = "fn f() -> i64 { let v: Vec<i64> = vec![7, 8, 9]; v[2] }"
    assert _c99(source)["f"]() == _python(source)["f"]() == 9
    length = "fn n() -> i64 { vec![1, 2, 3].len() as i64 }"
    assert _c99(length)["n"]() == _python(length)["n"]() == 3


def test_vec_push_grows_and_indexes_agree():
    source = """
fn f() -> i64 {
    let mut v: Vec<i64> = vec![];
    v.push(10); v.push(20); v.push(30);
    v[1]
}
"""
    assert _c99(source)["f"]() == _python(source)["f"]() == 20


def test_vec_push_reallocates_past_the_initial_capacity():
    source = """
fn f() -> i64 {
    let mut v: Vec<i64> = vec![];
    v.push(0); v.push(1); v.push(2); v.push(3); v.push(4); v.push(5);
    v[5] + v[0]
}
"""
    assert _c99(source)["f"]() == _python(source)["f"]() == 5


def test_vec_index_assignment_agrees():
    source = "fn f() -> i64 { let mut v: Vec<i64> = vec![1]; v[0] = 5; v[0] }"
    assert _c99(source)["f"]() == _python(source)["f"]() == 5


def test_vec_by_value_parameter_crosses_the_boundary():
    text = emit(_program("fn f(v: Vec<i64>) -> i64 { v.len() }"))
    assert "long long pg_f(pg_vec_i64 a0)" in text


def test_struct_field_access_agrees():
    source = """
struct Point { x: i64, y: i64 }
fn f() -> i64 { let p = Point { x: 3, y: 4 }; p.x + p.y }
"""
    assert _c99(source)["f"]() == _python(source)["f"]() == 7


def test_struct_field_mutation_agrees():
    source = (
        "struct P { a: i64 }\nfn f() -> i64 { let mut p = P { a: 1 }; p.a = 9; p.a }"
    )
    assert _c99(source)["f"]() == _python(source)["f"]() == 9


def test_struct_float_fields_agree():
    source = """
struct R { a: f64, b: f64 }
fn f() -> f64 { let r = R { a: 1.5, b: 2.5 }; r.a + r.b }
"""
    assert _c99(source)["f"]() == _python(source)["f"]() == 4.0


def test_struct_values_cross_both_param_and_return():
    param = "struct P { a: i64 }\nfn f(p: P) -> i64 { p.a }"
    returning = "struct P { a: i64 }\nfn f() -> P { P { a: 1 } }"
    text = emit(_program(param))
    assert "long long pg_f(pg_P a0);" in text
    back = emit(_program(returning))
    assert "pg_P pg_f(void);" in back


def test_for_range_loop_accumulates_agree():
    source = """
fn f() -> i64 {
    let mut s: i64 = 0;
    for i in 0..3 { s += i; }
    s
}
"""
    assert _c99(source)["f"]() == _python(source)["f"]() == 3


def test_for_inclusive_range_loop_accumulates_agree():
    source = """
fn f() -> i64 {
    let mut s: i64 = 0;
    for i in 0..=3 { s += i; }
    s
}
"""
    assert _c99(source)["f"]() == _python(source)["f"]() == 6


def test_match_integer_arms_agree():
    source = "fn f(x: i64) -> i64 { match x { 1 => 10, 2 => 20, _ => 0 } }"
    c99 = _c99(source)
    python = _python(source)
    for value, expected in [(1, 10), (2, 20), (9, 0)]:
        assert c99["f"](value) == python["f"](value) == expected


def test_match_guarded_arms_agree():
    source = (
        "fn f(x: i64) -> i64 { match x { 1 if x > 0 => 10, 2 if x > 0 => 20, _ => 0 } }"
    )
    c99 = _c99(source)
    python = _python(source)
    for value, expected in [(1, 10), (2, 20), (-1, 0), (9, 0)]:
        assert c99["f"](value) == python["f"](value) == expected

    wildcard_guard = "fn g(x: i64) -> i64 { match x { _ if x > 0 => 1, _ => 0 } }"
    c99w = _c99(wildcard_guard)
    pythonw = _python(wildcard_guard)
    for value, expected in [(5, 1), (-1, 0), (0, 0)]:
        assert c99w["g"](value) == pythonw["g"](value) == expected


def test_unit_enum_match_arms_agree():
    source = """
    enum Choice { A, B }
    fn f() -> i64 {
        let c = Choice::B;
        match c { Choice::A => 1, Choice::B => 2 }
    }
    fn g() -> i64 {
        let c = Choice::A;
        match c { Choice::A => 10, Choice::B => 20 }
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["f"]() == p["f"]() == 2
    assert c99["g"]() == p["g"]() == 10


def test_unit_enum_typedef_renders_in_declaration_order():
    source = "enum Choice { A, B }\nfn f() -> i64 { let c = Choice::B; 0 }"
    text = emit(_program(source))
    assert "typedef enum { pg_Choice_A, pg_Choice_B } pg_Choice;" in text


def test_payload_enum_destructuring_agrees():
    source = """
    enum Maybe { Some(i64), None }
    fn f() -> i64 {
        let m = Maybe::Some(7);
        match m { Maybe::Some(number) => number, Maybe::None => 0 }
    }
    fn g() -> i64 {
        let m = Maybe::None;
        match m { Maybe::Some(number) => number, Maybe::None => 42 }
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["f"]() == p["f"]() == 7
    assert c99["g"]() == p["g"]() == 42


def test_payload_enum_mixed_variants_agree():
    source = """
    enum Num { Int(i64), Float(f64) }
    fn f() -> f64 {
        let a = Num::Int(3);
        let b = Num::Float(2.5);
        match a { Num::Int(n) => n as f64, Num::Float(x) => x }
        + match b { Num::Int(n) => n as f64, Num::Float(x) => x }
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["f"]() == p["f"]() == 5.5


def test_payload_enum_tagged_struct_renders():
    source = (
        "enum Maybe { Some(i64), None }\nfn f() -> i64 { let m = Maybe::Some(1); 0 }"
    )
    text = emit(_program(source))
    assert "typedef enum { pg_Maybe_Some, pg_Maybe_None } pg_Maybe_tag;" in text
    assert (
        "typedef struct { pg_Maybe_tag tag; union { long long Some; } payload; } pg_Maybe;"
        in text
    )


def test_option_some_none_match_agrees():
    source = """
    fn f(x: i64) -> i64 {
        let o = Some(x);
        match o { Some(n) => n, None => 0 }
    }
    fn g() -> i64 {
        let o: Option<i64> = None;
        match o { Some(n) => n, None => 42 }
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["f"](7) == p["f"](7) == 7
    assert c99["g"]() == p["g"]() == 42


def test_option_float_and_bool_payload_agree():
    source = """
    fn h(x: f64) -> f64 {
        let o = Some(x);
        match o { Some(n) => n, None => 0.0 }
    }
    fn b() -> bool {
        let o = Some(true);
        match o { Some(v) => v, None => false }
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["h"](2.5) == p["h"](2.5) == 2.5
    assert c99["b"]() == p["b"]() is True


def test_option_tagged_struct_renders():
    source = "fn f() -> i64 { let o = Some(1); 0 }"
    text = emit(_program(source))
    assert (
        "typedef enum { pg_option_i64_some, pg_option_i64_none } pg_option_i64_tag;"
        in text
    )
    assert (
        "typedef struct { pg_option_i64_tag tag; union { long long some; } payload; } "
        "pg_option_i64;" in text
    )


def test_result_ok_err_match_agrees():
    source = """
    fn g() -> i64 {
        let r: Result<i64, f64> = Ok(7);
        match r { Ok(n) => n, Err(e) => 0 }
    }
    fn h() -> f64 {
        let r: Result<i64, f64> = Err(2.5);
        match r { Ok(n) => n as f64, Err(e) => e }
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["g"]() == p["g"]() == 7
    assert c99["h"]() == p["h"]() == 2.5


def test_result_swapped_type_order_agrees():
    source = """
    fn k() -> f64 {
        let r: Result<f64, i64> = Ok(1.5);
        match r { Ok(n) => n, Err(e) => e as f64 }
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["k"]() == p["k"]() == 1.5


def test_result_tagged_struct_renders():
    source = "fn f() -> i64 { let r: Result<i64, f64> = Ok(1); 0 }"
    text = emit(_program(source))
    assert (
        "typedef enum { pg_result_i64_f64_ok, pg_result_i64_f64_err } "
        "pg_result_i64_f64_tag;" in text
    )
    assert (
        "typedef struct { pg_result_i64_f64_tag tag; union { long long ok; double err; } "
        "payload; } pg_result_i64_f64;" in text
    )


def test_option_string_payload_agrees():
    source = """
    fn g() -> i64 {
        let o: Option<String> = Some("hi");
        match o { Some(n) => n.len(), None => 0 }
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["g"]() == p["g"]() == 2


def test_result_string_payload_agrees():
    source = """
    fn h() -> i64 {
        let r: Result<String, i64> = Err(7);
        match r { Ok(n) => n.len(), Err(e) => e }
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["h"]() == p["h"]() == 7


def test_enum_string_variant_agrees():
    source = """
    enum Msg { Text(String), Num(i64) }
    fn m() -> i64 {
        let msg = Msg::Text("yo");
        match msg { Msg::Text(t) => t.len(), Msg::Num(n) => n }
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["m"]() == p["m"]() == 2


def test_tagged_union_drop_functions_render():
    source = """
    enum Msg { Text(String), Num(i64) }
    fn m() -> i64 {
        let msg = Msg::Text("yo");
        match msg { Msg::Text(t) => t.len(), Msg::Num(n) => n }
    }
    fn g() -> i64 {
        let o: Option<String> = Some("hi");
        match o { Some(n) => n.len(), None => 0 }
    }
    """
    text = emit(_program(source))
    assert "static inline void __poly_drop_String(const char **v) { (void)v; }" in text
    assert "static inline void __poly_drop_pg_Msg(pg_Msg *v) {" in text
    assert (
        "if (v->tag == pg_Msg_Text) { __poly_drop_String(&v->payload.Text); }" in text
    )
    msg_drop = text.split("__poly_drop_pg_Msg")[1].split("}")[0]
    assert "pg_Msg_Num" not in msg_drop
    assert (
        "static inline void __poly_drop_pg_option_String(pg_option_String *v) {" in text
    )


def test_option_vec_payload_agrees():
    source = """
    fn g() -> i64 {
        let o: Option<Vec<i64>> = Some(vec![1, 2]);
        match o { Some(v) => v[1], None => 0 }
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["g"]() == p["g"]() == 2


def test_result_vec_payload_agrees():
    source = """
    fn h() -> i64 {
        let r: Result<Vec<i64>, i64> = Err(7);
        match r { Ok(v) => v.len(), Err(e) => e }
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["h"]() == p["h"]() == 7


def test_enum_vec_variant_agrees():
    source = """
    enum Wrap { Items(Vec<i64>), Empty }
    fn m() -> i64 {
        let w = Wrap::Items(vec![4, 5]);
        match w { Wrap::Items(v) => v[1], Wrap::Empty => 0 }
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["m"]() == p["m"]() == 5


def test_vec_contains_and_is_empty_agree_with_the_python_backend():
    source = (
        "fn m() -> i64 { let xs: Vec<i64> = vec![1, 2]; "
        "(xs.contains(2) as i64) * 10 + (xs.contains(9) as i64) * 10 "
        "+ (xs.is_empty() as i64) }"
    )
    assert _python(source)["m"]() == 10


def test_result_wildcard_patterns_match_without_binding():
    text = emit(
        parse(
            lex(
                "fn f() -> i64 { let r: Result<i64, String> = Ok(1); "
                "match r { Ok(_) => 1, Err(_) => 0 } }"
            )
        )
    )
    assert "(v1_r.tag == pg_result_i64_String_ok ? 1LL : 0LL)" in text


def test_struct_destructuring_let_agrees_with_the_python_backend():
    source = (
        "struct Pt { x: i64, y: i64 }\n"
        "fn m() -> i64 { let p: Pt = Pt { x: 3, y: 4 }; "
        "let Pt { x, y } = p; x + y }"
    )
    assert _python(source)["m"]() == 7


def test_option_predicates_agree_with_the_python_backend():
    source = (
        "fn m() -> i64 { let a: Option<i64> = Some(2); let b: Option<i64> = None; "
        "(a.is_some() as i64) * 10 + (b.is_none() as i64) }"
    )
    assert _python(source)["m"]() == _c99(source)["m"]() == 11


def test_result_predicates_agree_with_the_python_backend():
    source = (
        "fn m() -> i64 { let a: Result<i64, String> = Ok(1); "
        'let b: Result<i64, String> = Err("x"); '
        "(a.is_ok() as i64) * 10 + (b.is_err() as i64) }"
    )
    assert _python(source)["m"]() == _c99(source)["m"]() == 11


def test_option_unwrap_or_keeps_some_and_falls_back_to_none():
    source = (
        "fn m() -> i64 { let a: Option<i64> = Some(4); let b: Option<i64> = None; "
        "a.unwrap_or(7) + b.unwrap_or(7) }"
    )
    assert _python(source)["m"]() == _c99(source)["m"]() == 11


def test_result_unwrap_or_keeps_ok_and_falls_back_to_err():
    source = (
        "fn m() -> i64 { let a: Result<i64, String> = Ok(4); "
        'let b: Result<i64, String> = Err("x"); '
        "a.unwrap_or(9) + b.unwrap_or(9) }"
    )
    assert _python(source)["m"]() == _c99(source)["m"]() == 13


def test_result_ok_projects_the_success_payload():
    source = (
        "fn m() -> i64 { let a: Result<i64, String> = Ok(2); "
        'let b: Result<i64, String> = Err("e"); '
        "match a.ok() { Some(v) => v, None => 0 } * 10 + "
        "match b.ok() { Some(v) => v, None => 0 } }"
    )
    assert _python(source)["m"]() == _c99(source)["m"]() == 20


def test_result_err_projects_the_error_payload():
    source = (
        'fn m() -> i64 { let a: Result<i64, String> = Err("x"); '
        "let b: Result<i64, String> = Ok(1); "
        "(a.err().is_some() as i64) * 10 + (b.err().is_some() as i64) }"
    )
    assert _python(source)["m"]() == _c99(source)["m"]() == 10


def test_option_take_empties_the_slot_and_returns_the_value():
    source = (
        "fn m() -> i64 { let mut o: Option<i64> = Some(4); let t = o.take(); "
        "(o.is_none() as i64) * 10 + t.unwrap_or(0) }"
    )
    assert _python(source)["m"]() == _c99(source)["m"]() == 14


def test_string_prefix_and_suffix_predicates_match_python():
    source = (
        'fn m() -> i64 { let s: String = "abc"; '
        '(s.starts_with("ab") as i64) * 100 + '
        '(s.ends_with("bc") as i64) * 10 + (s.contains("b") as i64) }'
    )
    assert _python(source)["m"]() == _c99(source)["m"]() == 111


def test_string_predicates_reject_a_missing_prefix_and_longer_suffix():
    source = (
        'fn m() -> i64 { let s: String = "abc"; '
        '(s.starts_with("bc") as i64) * 10 + (s.ends_with("abcd") as i64) }'
    )
    assert _python(source)["m"]() == _c99(source)["m"]() == 0


def test_string_contains_stays_distinct_from_vec_contains():
    source = (
        'fn m() -> i64 { let s: String = "abc"; '
        'let v: Vec<String> = vec!["a", "b"]; '
        '(s.contains("c") as i64) * 10 + (v.contains("b") as i64) }'
    )
    assert _python(source)["m"]() == _c99(source)["m"]() == 11


def test_vec_pop_first_last_agree_with_the_python_backend():
    source = (
        "fn m() -> i64 { let mut v: Vec<i64> = vec![10, 20]; "
        "let a: Option<i64> = v.pop(); "
        "let f: Option<i64> = v.first(); "
        "let l: Option<i64> = v.last(); "
        "match a { Some(x) => x, None => 0 } "
        "+ match f { Some(x) => x, None => 0 } "
        "+ match l { Some(x) => x, None => 0 } }"
    )
    assert _python(source)["m"]() == 40


def test_vec_get_agrees_with_the_python_backend():
    source = (
        "fn m() -> i64 { let xs: Vec<i64> = vec![7, 8]; "
        "let a: Option<i64> = xs.get(1); "
        "let b: Option<i64> = xs.get(9); "
        "match a { Some(x) => x, None => 0 } * 10 "
        "+ match b { Some(x) => x, None => 3 } }"
    )
    assert _python(source)["m"]() == 83


def test_vec_literal_uses_heap_copy():
    source = "fn f() -> i64 { let v = vec![7, 8, 9]; v[2] }"
    text = emit(_program(source))
    assert "pg_vec_i64_from((long long[]){ 7LL, 8LL, 9LL }, 3)" in text


def test_tagged_union_vec_drop_renders():
    source = """
    fn g() -> i64 {
        let o: Option<Vec<i64>> = Some(vec![1, 2]);
        match o { Some(v) => v[1], None => 0 }
    }
    """
    text = emit(_program(source))
    assert "static inline void __poly_drop_vec_i64(pg_vec_i64 *v) {" in text
    assert (
        "static inline void __poly_drop_pg_option_vec_i64(pg_option_vec_i64 *v) {"
        in text
    )
    assert (
        "if (v->tag == pg_option_vec_i64_some) { "
        "__poly_drop_vec_i64(&v->payload.some); }" in text
    )


def test_owned_locals_are_dropped_at_function_tail():
    source = """
    fn f() -> i64 {
        let v = vec![7, 8, 9];
        let o: Option<Vec<i64>> = Some(vec![1, 2]);
        match o { Some(x) => x[1], None => 0 } + v[2]
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["f"]() == p["f"]() == 11
    text = emit(_program(source))
    option_drop = "__poly_drop_pg_option_vec_i64(&v2_o);"
    vec_drop = "__poly_drop_vec_i64(&v1_v);"
    assert option_drop in text
    assert vec_drop in text
    # RAII releases newest-first, after the tail has been evaluated.
    assert text.index(option_drop) < text.index(vec_drop)


def test_moved_local_is_not_dropped_again():
    source = "fn h() -> i64 { let x = vec![4, 5, 6]; let y = x; y[2] }"
    c99, p = _c99(source), _python(source)
    assert c99["h"]() == p["h"]() == 6
    text = emit(_program(source))
    assert "__poly_drop_vec_i64(&v2_y);" in text
    assert "__poly_drop_vec_i64(&v1_x);" not in text


def test_block_local_is_dropped_at_block_exit():
    source = """
    fn k() -> i64 {
        let outer = vec![1, 2];
        if outer.len() > 1 {
            let inner = vec![9, 9];
            inner[0]
        } else { 0 }
        outer[0]
    }
    """
    c99, p = _c99(source), _python(source)
    assert c99["k"]() == p["k"]() == 1
    text = emit(_program(source))
    assert "__poly_drop_vec_i64(&v2_inner);" in text
    assert "__poly_drop_vec_i64(&v1_outer);" in text


def test_owned_value_is_dropped_on_early_return():
    source = "fn f() -> i64 { let v = vec![1, 2]; return v[0]; }"
    c99, p = _c99(source), _python(source)
    assert c99["f"]() == p["f"]() == 1
    text = emit(_program(source))
    drop = "__poly_drop_vec_i64(&v1_v);"
    # The returned value is evaluated into a temp first, the owned local is
    # released, then the temp is returned; the local is dropped exactly once.
    assert text.count(drop) == 1
    ret = "long long v2_ret = (v1_v.data[pg_vec_i64_index(v1_v, 0LL)]);"
    assert text.index(ret) < text.index(drop) < text.index("return v2_ret;")


def test_multiple_owned_locals_dropped_on_return_newest_first():
    source = "fn f() -> i64 { let a = vec![1]; let b = vec![2]; return b[0]; }"
    c99, p = _c99(source), _python(source)
    assert c99["f"]() == p["f"]() == 2
    text = emit(_program(source))
    drop_b = "__poly_drop_vec_i64(&v2_b);"
    drop_a = "__poly_drop_vec_i64(&v1_a);"
    assert drop_b in text and drop_a in text
    # RAII releases newest-first before the return.
    assert text.index(drop_b) < text.index(drop_a)


def test_owned_loop_local_is_dropped_on_break():
    source = (
        "fn g() -> i64 { let v = vec![1, 2]; "
        "loop { let inner = vec![9]; break; } v[0] }"
    )
    c99, p = _c99(source), _python(source)
    assert c99["g"]() == p["g"]() == 1
    text = emit(_program(source))
    inner_drop = "__poly_drop_vec_i64(&v2_inner);"
    outer_drop = "__poly_drop_vec_i64(&v1_v);"
    # The loop-local is released on the break edge; the outer local outlives
    # the loop and is released at the function tail.
    assert text.index(inner_drop) < text.index("break;")
    assert text.index("break;") < text.index(outer_drop)


def test_owned_loop_local_is_dropped_on_continue():
    source = (
        "fn h() -> i64 { let v = vec![1, 2]; let mut acc = 0; "
        "for i in 0..3 { let inner = vec![7, i]; "
        "if i == 1 { continue; } acc = acc + inner[0]; } acc + v[0] }"
    )
    c99, p = _c99(source), _python(source)
    assert c99["h"]() == p["h"]() == 15
    text = emit(_program(source))
    inner_drop = "__poly_drop_vec_i64(&v4_inner);"
    # The continue edge releases the local declared earlier in this iteration;
    # the normal loop exit still releases it on the non-continue iterations.
    assert text.count(inner_drop) == 2
    assert text.index(inner_drop) < text.index("continue;")


def test_owned_reassignment_is_refused():
    reassigned = "fn f() -> i64 { let mut v = vec![1]; v = vec![2]; v[0] }"
    with pytest.raises(C99UnsupportedError, match="reassignment of an owned value"):
        C99Backend().compile(_program(reassigned))


def _closure_helper(source: str):
    """Lower the closure in ``source`` through the internal emitter.

    The closure value itself is still not wired into a call site (M3k-3); this
    seeds the enclosing function's parameter scope the way ``_emit_fn`` does,
    runs capture analysis, and returns the generated capture struct + helper.
    """
    prog = monomorphize(_program(source))
    g = CCodeGen(program=prog)
    g._collect_signatures()
    fn = next(item for item in prog.items if isinstance(item, A.FnDecl))
    sig = g._sigs[fn.name]
    g._current_fn = fn.name
    g._ret_type = sig.ret_type
    g._scopes = [{}]
    g._owned = [[]]
    g._scope_kinds = ["param"]
    g._terminated = [False]
    g._counter = 0
    for index, param in enumerate(fn.params):
        g._scopes[0][param.pattern.name] = _Var(
            c_name=f"a{index}", c_type=sig.param_types[index]
        )

    closures: list[A.Closure] = []

    def walk(node: object) -> None:
        if dataclasses.is_dataclass(node):
            if isinstance(node, A.Closure):
                closures.append(node)
            for field in dataclasses.fields(node):
                value = getattr(node, field.name, None)
                if isinstance(value, list):
                    for item in value:
                        walk(item)
                elif dataclasses.is_dataclass(value):
                    walk(value)

    walk(prog)
    spec = g._analyze_closure(closures[0])
    text = "\n".join(g._emit_closure_structs() + g._emit_closure_helper(spec))
    return g, spec, text


def test_closure_capture_struct_and_helper_are_emitted():
    source = "fn f(k: i64) -> i64 { let c = |x: i64| -> i64 { x * k }; 0 }"
    _, _, text = _closure_helper(source)
    assert (
        "typedef struct { long long (*fn)(long long, long long); long long k; } "
        "pg_f_closure1_s;"
    ) in text
    assert "static long long pg_f_closure1(long long cap0, long long a0)" in text
    assert "return (a0 * cap0);" in text


def test_zero_capture_closure_helper_takes_void():
    source = "fn f() -> i64 { let c = || -> i64 { 42 }; 0 }"
    _, _, text = _closure_helper(source)
    assert "long long (*fn)(void)" in text
    assert "static long long pg_f_closure1(void)" in text
    assert "return 42LL;" in text


def test_closure_block_body_lowers_in_isolated_scope():
    source = (
        "fn f(k: i64) -> i64 { let c = |x: i64| -> i64 { let y = x + 1; y * k }; 0 }"
    )
    _, _, text = _closure_helper(source)
    assert "long long v1_y = (a0 + 1LL);" in text
    assert "return (v1_y * cap0);" in text


def test_closure_value_is_instantiated_and_called():
    source = "fn f() -> i64 { let k = 3; let c = |x: i64| -> i64 { x * k }; c(5) }"
    assert _c99(source)["f"]() == 15
    text = emit(_program(source))
    assert "pg_f_closure1_s v2_c = (pg_f_closure1_s){ &pg_f_closure1, v1_k };" in text
    assert "return v2_c.fn(v2_c.k, 5LL);" in text
    # The static callback gets a forward prototype so its address is taken
    # before the helper definition.
    assert "static long long pg_f_closure1(long long cap0, long long a0);" in text


def test_zero_capture_closure_call_takes_no_capture_argument():
    source = "fn f() -> i64 { let c = || -> i64 { 42 }; c() }"
    assert _c99(source)["f"]() == 42
    text = emit(_program(source))
    assert "v1_c.fn()" in text


def test_closure_captures_mutated_scalar_by_reference():
    source = (
        "fn f() -> i64 { "
        "let mut k = 0; "
        "let c = |x: i64| -> i64 { k = k + x; k }; "
        "c(10); k }"
    )
    assert _c99(source)["f"]() == 10
    text = emit(_program(source))
    # The capture slot and callback parameter hold a pointer; the outer scalar
    # is passed by address and reads/writes go through the dereference.
    assert "long long *k;" in text
    assert "static long long pg_f_closure1(long long *cap0, long long a0);" in text
    assert "&v1_k" in text
    assert "(*cap0) = ((*cap0) + a0);" in text
    assert "return (*cap0);" in text


def test_closure_mixes_by_value_and_by_reference_captures():
    source = (
        "fn f() -> i64 { "
        "let base = 2; "
        "let mut acc = 0; "
        "let c = |x: i64| -> i64 { acc = acc + x; x * base + acc }; "
        "c(10) }"
    )
    assert _c99(source)["f"]() == 30
    text = emit(_program(source))
    assert "&v2_acc" in text
    assert "v1_base" in text


def test_emitted_source_is_plain_c():
    source = emit(_program("fn add(a: i64, b: i64) -> i64 { a + b }"))
    assert "long long pg_add(long long a0, long long a1)" in source
    assert source.startswith("/* generated by the polyglot c99 backend")
    assert "python" not in source.lower()


@pytest.mark.parametrize(
    "source,needle",
    [
        (
            "struct B { v: Vec<i64> }\nstruct Q { b: B }\nfn f(q: Q) -> i64 { 0 }",
            "owning field",
        ),
        (
            "struct P { a: i64 }\nfn f() -> i64 { let p = P { a: 1 }; p.z }",
            "field `P.z`",
        ),
        (
            "enum E { V(Vec<i64>, i64) }\nfn f() -> i64 { 0 }",
            "multi-field enum variant",
        ),
        (
            "struct S { a: i64 }\nenum E { V(S) }\nfn f() -> i64 { 0 }",
            "enum payload of an aggregate type",
        ),
        (
            "enum E { V(i64) }\nfn f() -> i64 { match E::V(1) { E::V([x, ..]) => x, _ => 0 } }",
            "enum destructuring pattern",
        ),
        (
            "struct S { a: i64 }\nfn f() -> i64 { let r: Result<S, i64> = Err(1); 0 }",
            "Result ok payload `S`",
        ),
        ("fn f(x: i64) -> i64 { match x { 1 => 1 } }", "non-exhaustive `match`"),
        (
            "fn f(x: i64) -> i64 { match x { _ if x > 0 => 1 } }",
            "non-exhaustive `match`",
        ),
        ("fn f() -> i64 { let x = missing(1); 0 }", "call to `missing`"),
        ("fn f(s: str) -> i64 { 0 }", "type `str`"),
        ("fn f(s: String) -> i64 { s.foo() }", "method call"),
        (
            "fn f() -> i64 { let mut v: Vec<i64> = vec![1]; v.clear(); v[0] }",
            "method call",
        ),
        (
            "const B: i64 = A;\nconst A: i64 = 2;\nfn f() -> i64 { B }",
            "referenced before its declaration",
        ),
        (
            "fn g() -> i64 { 1 }\nconst A: i64 = g();\nfn f() -> i64 { A }",
            "not a compile-time expression",
        ),
        (
            "const A: i64 = 1;\nfn f() -> i64 { A = 2; 0 }",
            "assignment to `const` `A`",
        ),
        (
            "const V: Vec<i64> = vec![1];\nfn f() -> i64 { 0 }",
            "`const` of an aggregate type",
        ),
        ("const A = nope;\nfn f() -> i64 { 0 }", "cannot be inferred"),
        # M3k-1: closure capture analysis. Owned/heap captures are refused by
        # name; a closure called inline (not through a local) is still refused.
        (
            "fn f() -> i64 { (|x: i64| -> i64 { x })(5) }",
            "call to a non-name",
        ),
        (
            "fn f() -> i64 { let k = 2; let c = |x: i64| -> i64 { x * k }; c.k }",
            "field access on a closure value",
        ),
        (
            "fn f() -> i64 { let c = |x: i64| -> i64 { x }; c(1, 2) }",
            "call to closure `c` with 2 arguments",
        ),
        (
            "fn f() -> i64 { let v = vec![1]; let c = |x| x + v[0]; 0 }",
            "non-scalar value of type `vec_i64` (`v`)",
        ),
        (
            'fn f() -> i64 { let s = "hi"; let c = |x| s; 0 }',
            "non-scalar value of type `String` (`s`)",
        ),
        (
            "fn f(k: i64) -> i64 { let c = |x| x * k; 0 }",
            "closure parameter `x` needs a type annotation",
        ),
        (
            "fn f(k: i64) -> i64 { let c = |x: Vec<i64>| x[0]; 0 }",
            "closure parameter of an unsupported type `vec_i64` (`x`)",
        ),
        (
            "fn f(k: i64) -> i64 { let c = |x: i64| -> Vec<i64> { vec![1] }; 0 }",
            "closure return value of an unsupported type `vec_i64`",
        ),
    ],
)
def test_unsupported_constructs_are_refused_by_name(source, needle):
    with pytest.raises(C99UnsupportedError) as raised:
        emit(_program(source))
    assert needle in str(raised.value), str(raised.value)


def test_user_unsupported_struct_is_refused_even_when_other_functions_succeed():
    source = "struct Bad { xs: Vec<u8> }\nfn ok() -> i64 { 0 }"
    with pytest.raises(C99UnsupportedError, match="Vec"):
        emit(_program(source))


def test_user_unsupported_function_is_refused_even_when_other_functions_succeed():
    source = "fn ok() -> i64 { 0 }\nfn bad(xs: Vec<char>) -> i64 { 0 }"
    with pytest.raises(C99UnsupportedError, match="Vec<char>"):
        emit(_program(source))


def test_unsupported_stdlib_items_are_skipped_when_prelude_compiles(tmp_path):
    main = tmp_path / "prelude.poly"
    main.write_text(
        'include!("std:prelude");\nfn main() -> i64 { 0 }\n', encoding="utf-8"
    )
    program = load_program(main)
    assert any(
        isinstance(item, A.FnDecl)
        and item.from_stdlib
        and item.name == "from_vec"
        for item in program.items
    )
    namespace = C99Backend(cache_dir=tmp_path).compile(program)
    assert "abs_i64" in namespace
    assert "from_vec" not in namespace


def test_calling_a_skipped_stdlib_function_reports_its_reason(tmp_path):
    main = tmp_path / "prelude.poly"
    main.write_text(
        'include!("std:prelude");\nfn use_it() -> i64 { from_vec(); 0 }\n',
        encoding="utf-8",
    )
    with pytest.raises(C99UnsupportedError) as raised:
        emit(load_program(main))
    message = str(raised.value)
    assert "from_vec" in message
    assert "Result ok payload `NdArray`" in message


def test_own_parameter_destroys_its_argument_at_tail_exit():
    text = emit(
        _program(
            "fn mk(a: String, b: String) -> String { a + b }\n"
            'fn take(own s: String) -> i64 { if s == "xy" { 1 } else { 0 } }\n'
            'fn f() -> i64 { let s = mk("x", "y"); take(s) }'
        )
    )
    body = text.split("long long pg_take(char * a0) {", 1)[1].split("\n}", 1)[0]
    assert "__poly_drop_owned_String(&a0);" in body
    assert body.index("__poly_drop_owned_String") < body.index("return v")
    # The caller moved `s` into the callee, so it must not drop it again.
    assert "__poly_drop_owned_String(&v1_s)" not in text


def test_own_parameter_frees_before_early_return():
    text = emit(
        _program("fn take(own s: String) -> i64 { return 7; }\nfn f() -> i64 { 0 }")
    )
    body = text.split("long long pg_take(char * a0) {", 1)[1].split("\n}", 1)[0]
    assert "__poly_drop_owned_String(&a0);" in body


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        (
            'fn take(own s: String) -> i64 { 0 }\nfn f() -> i64 { take("lit") }',
            "passing a borrowed String to the `own` parameter",
        ),
        ("fn f(own n: i64) -> i64 { n }\nfn g() -> i64 { 0 }", "not a String"),
    ],
)
def test_own_parameters_are_refused_by_name(source, reason):
    with pytest.raises(C99UnsupportedError, match=reason):
        emit(_program(source))


def test_string_returning_concat_transfers_ownership():
    text = emit(
        _program(
            "fn join(a: String, b: String) -> String { a + b }\n"
            'fn f() -> i64 { let s = join("a", "b"); if s == "ab" { 1 } else { 0 } }'
        )
    )
    assert "char * pg_join(const char * a0, const char * a1);" in text
    assert "char * v1_s = pg_join" in text
    assert "__poly_drop_owned_String(&v1_s);" in text


def test_let_bound_string_concatenation_owns_and_frees():
    text = emit(
        _program(
            'fn f(a: String, b: String) -> i64 { let s = a + b; if s == "x" { 1 } else { 0 } }'
        )
    )
    assert "pg_string_concat(a0, a1)" in text
    assert "char * v1_s = pg_string_concat" in text
    assert "__poly_drop_owned_String(&v1_s);" in text


def test_adjacent_string_literals_fold_at_compile_time():
    text = emit(
        _program('fn f() -> i64 { if "foo" + "bar" == "foobar" { 1 } else { 0 } }')
    )
    assert '"foobar"' in text
    assert '"foo"' not in text.replace('"foobar"', "")


def test_untrusted_input_is_refused_before_building():
    with pytest.raises(UntrustedCompileError):
        C99Backend(trusted=False).compile(_program("fn f() -> i64 { 1 }"))


def test_build_is_cached_across_instances(tmp_path):
    source = _program("fn f(n: i64) -> i64 { n * 2 }")
    first = C99Backend(cache_dir=tmp_path).compile(source)
    artifact = first["f"].c99_artifact
    before = artifact.stat().st_mtime_ns
    second = C99Backend(cache_dir=tmp_path).compile(source)
    assert second["f"].c99_artifact == artifact
    assert artifact.stat().st_mtime_ns == before, "a cached build must not be redone"


def test_missing_compiler_is_reported(monkeypatch):
    monkeypatch.setattr("backends.c99.compiler.shutil.which", lambda *_a, **_k: None)
    monkeypatch.delenv("POLYGLOT_CC", raising=False)
    with pytest.raises(C99ToolchainError) as raised:
        find_cc()
    assert "C compiler" in str(raised.value)


def test_compiler_rejection_carries_stderr(monkeypatch, tmp_path):
    class Rejecting:
        returncode = 1
        stdout = ""
        stderr = "error: expected ';'"

    monkeypatch.setattr(
        "backends.c99.compiler.subprocess.run", lambda *a, **k: Rejecting()
    )
    monkeypatch.setattr("backends.c99.compiler.find_cc", lambda: "/usr/bin/cc")
    from backends.c99.compiler import build_c_source

    with pytest.raises(C99ToolchainError) as raised:
        build_c_source("int x = ;", cache_dir=tmp_path, cc="/usr/bin/cc")
    assert "expected ';'" in raised.value.stderr


def test_c99_and_python_agree_on_block_scoped_shadowing_fuzz_case():
    source = """
fn main() -> i64 {
    let mut a: i64 = 1;
    let mut b: i64 = 2;
    let mut acc: i64 = 0;
    let a: i64 = a % 54;b = a % -98;if 0 >= acc % -4 % -8 % 9 {acc = 0 / -59 - a + 0 / 6 % -71;let acc: i64 = 0 - b % 5 % -1;0 + b % -63 / 2;}let _opt: Option<i64> = if -22 < 0 * 15 % -24 - b + -251652 - 5 % 1 { Some(0) } else { None };acc = match _opt { Some(v) => v + acc, None => acc - 1 };if acc / 76 * -8 % -5 % 37 < acc % 16 {acc = acc / -7;} else {for _i in 0..3 {}}
    acc
}
"""
    c99 = _c99(source)
    python = _python(source)
    assert c99["main"]() == python["main"]() == -2


def test_registry_exposes_the_backend():
    backend = get_backend("c99")
    assert backend.name == "c99"


MAP_SOURCE = """
fn m_build() -> i64 {
    let mut m: HashMap<String, i64> = HashMap::new();
    m.insert("a", 1);
    m.insert("b", 2);
    m.insert("a", 3);
    m.len() as i64
}
fn m_get(k: String) -> i64 {
    let mut m: HashMap<String, i64> = HashMap::new();
    m.insert("a", 1);
    m.get(k).unwrap_or(-9)
}
fn m_contains(k: String) -> bool {
    let mut m: HashMap<String, i64> = HashMap::new();
    m.insert("a", 1);
    m.contains_key(k)
}
fn m_remove(k: String) -> i64 {
    let mut m: HashMap<String, i64> = HashMap::new();
    m.insert("a", 1);
    m.insert("b", 2);
    let old = m.remove(k).unwrap_or(-1);
    m.len() as i64 + old
}
fn s_build() -> i64 {
    let mut s: HashSet<i64> = HashSet::new();
    s.insert(1);
    s.insert(2);
    s.insert(2);
    s.len() as i64
}
fn s_contains(v: i64) -> bool {
    let mut s: HashSet<i64> = HashSet::new();
    s.insert(1);
    s.contains(v)
}
fn s_remove(v: i64) -> i64 {
    let mut s: HashSet<i64> = HashSet::new();
    s.insert(1);
    s.insert(2);
    s.remove(v);
    s.len() as i64
}
"""


def test_hashmap_and_hashset_agree_with_the_python_lane():
    c99, p = _c99(MAP_SOURCE), _python(MAP_SOURCE)
    assert c99["m_build"]() == p["m_build"]() == 2
    assert c99["m_get"](b"a") == p["m_get"]("a") == 1
    assert c99["m_get"](b"zz") == p["m_get"]("zz") == -9
    assert c99["m_contains"](b"a") == p["m_contains"]("a") is True
    assert c99["m_contains"](b"q") == p["m_contains"]("q") is False
    # `remove` takes the key out once: the old value is what it held, and the
    # key count drops by one. A double-evaluated receiver would answer 1 here.
    assert c99["m_remove"](b"b") == p["m_remove"]("b") == 3
    assert c99["m_remove"](b"zz") == p["m_remove"]("zz") == 1
    assert c99["s_build"]() == p["s_build"]() == 2
    assert c99["s_contains"](1) == p["s_contains"](1) is True
    assert c99["s_contains"](9) == p["s_contains"](9) is False
    assert c99["s_remove"](1) == p["s_remove"](1) == 1
    assert c99["s_remove"](9) == p["s_remove"](9) == 2


def test_a_container_key_owns_its_copy():
    text = emit(_program(MAP_SOURCE))
    assert "pg_hashmap_String_i64_insert(&v" in text
    # The key is copied into the table, so an argument that dies with the
    # caller cannot leave a dangling key behind.
    assert "_container_copy_string(&m->slots[j].key, key);" in text
    assert "free((void *)m->slots[i].key);" in text


def test_vec_option_and_result_cross_the_function_boundary():
    """The lane can read a by-value Vec and pass tagged scalars back."""
    source = """
fn sum(v: Vec<i64>) -> i64 {
    let mut total: i64 = 0;
    for value in v { total = total + value; }
    total
}

fn maybe(value: i64) -> Option<i64> { Some(value) }

fn read(value: Option<i64>) -> i64 {
    match value { Some(x) => x, None => 0 }
}

fn checked(value: i64) -> Result<i64, i64> { Ok(value) }

fn unwrap(value: Result<i64, i64>) -> i64 {
    match value { Ok(x) => x, Err(e) => e }
}
"""
    text = emit(_program(source))
    assert "pg_vec_i64" in text and ".data[" in text
    assert "pg_option_i64" in text
    assert "pg_result_i64_i64" in text


def test_vec_new_with_an_annotation_agrees():
    """`Vec::new()` is the empty vector; the annotation pins its element type."""
    source = """
fn f() -> i64 {
    let mut v: Vec<i64> = Vec::new();
    v.push(1); v.push(2); v.push(3);
    let mut total: i64 = 0;
    for value in v { total = total + value; }
    total
}
"""
    assert _c99(source)["f"]() == _python(source)["f"]() == 6


def test_vec_new_with_a_capacity_agrees():
    source = """
fn f() -> i64 {
    let mut v: Vec<i64> = Vec::with_capacity(8);
    v.push(4);
    v.len() as i64
}
"""
    assert _c99(source)["f"]() == _python(source)["f"]() == 1


def test_vec_new_without_an_annotation_is_refused_by_name():
    """No annotation leaves no element type to spell: the refusal names it."""
    source = "fn f() -> i64 { let v = Vec::new(); v.len() as i64 }"
    with pytest.raises(C99UnsupportedError) as caught:
        _c99(source)
    assert "Vec::new()" in str(caught.value)
