"""`Vec<T>` element-type instantiations in the c99 backend (M3m).

`Vec<i64>` used to be the only instantiation, with one hard-coded C struct.
The element type now picks the struct: `pg_vec_i64`, `pg_vec_bool`,
`pg_vec_f64`, `pg_vec_String`. A `Vec<String>` stores borrowed element
pointers, so its buffer is freed but the strings are not.
"""

from __future__ import annotations

import shutil

import pytest

from backends.c99 import C99Backend, C99UnsupportedError, emit
from compiler.core.lexer import lex
from compiler.core.parser import parse

pytestmark = [
    pytest.mark.skipif(
        shutil.which("cc") is None and shutil.which("gcc") is None,
        reason="no host C compiler",
    ),
]


def _program(source: str):
    return parse(lex(source))


def _c99(source: str) -> dict:
    return C99Backend().compile(_program(source))


def test_scalar_element_types_get_their_own_structs():
    text = emit(
        _program(
            "fn f() -> i64 {\n"
            "    let a: Vec<bool> = vec![true, false];\n"
            "    let b: Vec<f64> = vec![1.5, 2.5];\n"
            '    let c: Vec<String> = vec!["x", "y"];\n'
            "    a.len() + b.len() + c.len()\n"
            "}"
        )
    )
    assert (
        "typedef struct { int *data; long long len; long long cap; } pg_vec_bool;"
        in text
    )
    assert (
        "typedef struct { double *data; long long len; long long cap; } pg_vec_f64;"
        in text
    )
    assert "pg_vec_String_from(const char * *arr" in text
    assert "static inline void __poly_drop_vec_bool(pg_vec_bool *v) {" in text
    assert "static inline void __poly_drop_vec_String(pg_vec_String *v) {" in text


def test_annotated_empty_vector_picks_its_instantiation():
    text = emit(_program("fn f() -> i64 { let v: Vec<bool> = vec![]; v.len() }"))
    assert "pg_vec_bool v1_v = (pg_vec_bool){ 0, 0, 0 };" in text
    assert "pg_vec_i64 v1_v" not in text


def test_push_and_index_follow_the_element_type():
    text = emit(
        _program(
            "fn f() -> i64 {\n"
            "    let a: Vec<bool> = vec![];\n"
            "    a.push(true);\n"
            '    let b: Vec<String> = vec!["x"];\n'
            '    b[0] = "y";\n'
            "    if a[0] { 1 } else { 0 }\n"
            "}"
        )
    )
    assert "pg_vec_bool_push(&v1_a, 1);" in text
    assert '(v2_b.data[0LL]) = "y";' in text


def test_mixed_element_types_are_refused_by_name():
    with pytest.raises(C99UnsupportedError, match="`Vec` element types"):
        emit(_program("fn f() -> i64 { let v: Vec<i64> = vec![1, 2.5]; 0 }"))


def test_vector_of_aggregates_is_refused_by_name():
    with pytest.raises(C99UnsupportedError, match="`Vec` element"):
        emit(
            _program(
                "struct P { a: i64 }\nfn f() -> i64 { let v = vec![P { a: 1 }]; 0 }"
            )
        )


def test_option_of_scalar_vector_payload_agrees():
    source = (
        "fn f(flag: bool) -> i64 {\n"
        "    let o: Option<Vec<f64>> = if flag { Some(vec![1.5]) } else { None };\n"
        "    match o { Some(v) => 1, None => 0 }\n"
        "}"
    )
    assert _c99(source)["f"](True) == 1
    assert _c99(source)["f"](False) == 0


def test_vector_elements_run_natively():
    source = (
        "fn f() -> i64 {\n"
        "    let a: Vec<bool> = vec![true, false, true];\n"
        "    let b: Vec<f64> = vec![1.5, 2.5];\n"
        "    b.push(3.5);\n"
        "    let n: i64 = if a[2] { 1 } else { 0 };\n"
        "    n + if b[2] > 3.0 { 1 } else { 0 }\n"
        "}"
    )
    assert _c99(source)["f"]() == 2
