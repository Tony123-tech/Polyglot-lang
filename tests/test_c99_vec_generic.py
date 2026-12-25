"""`Vec<T>` element-type instantiations in the c99 backend (M3m).

`Vec<i64>` used to be the only instantiation, with one hard-coded C struct.
The element type now picks the struct: `pg_vec_i64`, `pg_vec_bool`,
`pg_vec_f64`, `pg_vec_String`. A `Vec<String>` stores borrowed element
pointers, so its buffer is freed but the strings are not.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from backends.c99 import C99Backend, C99UnsupportedError, emit
from backends.c99.compiler import find_cc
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


def _run_standalone(source: str, tmp_path: Path) -> int:
    """Compile the unit to a standalone executable and run `pg_main`."""
    body = emit(_program(source))
    c_path = tmp_path / "vec.c"
    c_path.write_text(
        body + "\nint main(void){return (int)pg_main();}\n", encoding="utf-8"
    )
    exe = tmp_path / "vec"
    completed = subprocess.run(
        [find_cc(), "-std=c11", "-O1", "-g", "-o", str(exe), str(c_path)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    run = subprocess.run(
        [str(exe)], check=False, capture_output=True, text=True, timeout=60
    )
    return run.returncode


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


def test_vector_elements_run_natively(tmp_path):
    source = (
        "fn main() -> i64 {\n"
        "    let a: Vec<bool> = vec![true, false, true];\n"
        "    let b: Vec<f64> = vec![1.5, 2.5];\n"
        "    b.push(3.5);\n"
        "    let n: i64 = if a[2] { 1 } else { 0 };\n"
        "    n + if b[2] > 3.0 { 1 } else { 0 }\n"
        "}"
    )
    assert _run_standalone(source, tmp_path) == 2


def test_returned_vector_transfers_ownership(tmp_path):
    source = (
        "fn build() -> Vec<i64> {\n"
        "    let v: Vec<i64> = vec![];\n"
        "    v.push(1);\n"
        "    v.push(2);\n"
        "    v\n"
        "}\n"
        "fn main() -> i64 { let xs = build(); xs.len() }"
    )
    text = emit(_program(source))
    assert "pg_vec_i64 pg_build(void);" in text
    assert "pg_vec_i64 v1_xs = pg_build();" in text
    assert "__poly_drop_vec_i64(&v1_xs);" in text
    assert _run_standalone(source, tmp_path) == 2


def test_returned_vector_with_literal_transfers_ownership(tmp_path):
    source = (
        "fn build() -> Vec<i64> { vec![4, 5, 6] }\n"
        "fn main() -> i64 { let xs = build(); xs[0] + xs[1] + xs[2] }"
    )
    assert _run_standalone(source, tmp_path) == 15


def test_borrowed_vector_parameter_reads_through_a_pointer():
    text = emit(
        _program(
            "fn sum(v: &Vec<i64>) -> i64 {\n"
            "    let mut total: i64 = 0;\n"
            "    let mut i: i64 = 0;\n"
            "    while i < v.len() { total = total + v[i]; i = i + 1; }\n"
            "    total\n"
            "}"
        )
    )
    assert "long long pg_sum(const pg_vec_i64 *a0);" in text
    assert "(a0->len)" in text
    assert "(a0->data[pg_vec_i64_index((*a0), v2_i)])" in text


def test_borrowed_vector_parameter_runs_natively(tmp_path):
    source = (
        "fn sum(v: &Vec<i64>) -> i64 {\n"
        "    let mut total: i64 = 0;\n"
        "    let mut i: i64 = 0;\n"
        "    while i < v.len() { total = total + v[i]; i = i + 1; }\n"
        "    total\n"
        "}\n"
        "fn main() -> i64 { let xs: Vec<i64> = vec![1, 2, 3]; sum(&xs) + xs.len() }"
    )
    assert _run_standalone(source, tmp_path) == 9


def test_borrowed_vector_forwards_as_a_pointer():
    text = emit(
        _program(
            "fn inner(v: &Vec<i64>) -> i64 { v.len() }\n"
            "fn outer(v: &Vec<i64>) -> i64 { inner(v) }"
        )
    )
    assert "pg_inner(a0)" in text


def test_mutable_vector_parameter_writes_through_a_pointer():
    text = emit(
        _program("fn bump(v: &mut Vec<i64>) -> i64 { v.push(7); v[0] = 42; v.len() }")
    )
    assert "long long pg_bump(pg_vec_i64 *a0);" in text
    assert "pg_vec_i64_push(a0, 7LL);" in text
    assert "(a0->data[0LL]) = 42LL;" in text
    assert "(a0->len)" in text


def test_mutable_vector_parameter_runs_natively(tmp_path):
    source = (
        "fn bump(v: &mut Vec<i64>) -> i64 { v.push(7); v[0] = 42; v.len() }\n"
        "fn main() -> i64 {\n"
        "    let xs: Vec<i64> = vec![1];\n"
        "    let n: i64 = bump(&mut xs);\n"
        "    n + xs.len() + xs[0]\n"
        "}"
    )
    assert _run_standalone(source, tmp_path) == 2 + 2 + 42


def test_mutable_and_shared_borrows_can_be_forwarded(tmp_path):
    source = (
        "fn push2(v: &mut Vec<i64>) -> i64 { v.push(2); v.len() }\n"
        "fn outer(v: &mut Vec<i64>) -> i64 { push2(v) }\n"
        "fn count(v: &Vec<i64>) -> i64 { v.len() }\n"
        "fn main() -> i64 {\n"
        "    let xs: Vec<i64> = vec![1];\n"
        "    outer(&mut xs) + count(&xs)\n"
        "}"
    )
    assert _run_standalone(source, tmp_path) == 2 + 2


def test_borrowed_vector_refusals_are_named():
    with pytest.raises(
        C99UnsupportedError, match="temporary to the borrowed parameter"
    ):
        emit(_program("fn s(v: &Vec<i64>) -> i64 { 0 }\nfn f() -> i64 { s(vec![1]) }"))
    with pytest.raises(C99UnsupportedError, match="by move to the borrowed parameter"):
        emit(
            _program(
                "fn s(v: &Vec<i64>) -> i64 { 0 }\nfn f() -> i64 { let x: Vec<i64> = vec![1]; s(x) }"
            )
        )
    with pytest.raises(C99UnsupportedError, match="`push` on a borrowed `Vec`"):
        emit(_program("fn s(v: &Vec<i64>) -> i64 { v.push(1); 0 }"))
    with pytest.raises(
        C99UnsupportedError, match="assignment through a borrowed `Vec`"
    ):
        emit(_program("fn s(v: &Vec<i64>) -> i64 { v[0] = 1; 0 }"))
    with pytest.raises(
        C99UnsupportedError, match="temporary to the borrowed parameter"
    ):
        emit(
            _program(
                "fn s(v: &mut Vec<i64>) -> i64 { 0 }\nfn f() -> i64 { s(&mut vec![1]) }"
            )
        )
    with pytest.raises(
        C99UnsupportedError, match="immutable borrow to the `&mut` parameter"
    ):
        emit(
            _program(
                "fn s(v: &mut Vec<i64>) -> i64 { 0 }\n"
                "fn f() -> i64 { let x: Vec<i64> = vec![1]; s(&x) }"
            )
        )
    with pytest.raises(
        C99UnsupportedError, match="mutable borrow to the `&` parameter"
    ):
        emit(
            _program(
                "fn s(v: &Vec<i64>) -> i64 { 0 }\n"
                "fn f() -> i64 { let x: Vec<i64> = vec![1]; s(&mut x) }"
            )
        )


def test_is_empty_lowers_to_a_length_comparison():
    text = emit(
        _program(
            "fn f(v: &Vec<i64>) -> bool { v.is_empty() }\n"
            "fn g() -> bool { let v: Vec<i64> = vec![]; v.is_empty() }"
        )
    )
    assert "(a0->len == 0)" in text
    assert "(v1_v.len == 0)" in text


def test_contains_gets_one_helper_per_element_type():
    text = emit(_program("fn f(v: &Vec<i64>) -> bool { v.contains(2) }"))
    assert "static inline int pg_vec_i64_contains(" in text
    assert "pg_vec_i64_contains(a0, 2LL)" in text


def test_string_contains_compares_with_strcmp():
    text = emit(_program('fn f(v: &Vec<String>) -> bool { v.contains("b") }'))
    assert "strcmp(v->data[i], x) == 0" in text


def test_is_empty_and_contains_run_natively(tmp_path):
    source = (
        "fn main() -> i64 {\n"
        "    let xs: Vec<i64> = vec![1, 2];\n"
        "    let hit: bool = xs.contains(2);\n"
        "    let miss: bool = xs.contains(9);\n"
        "    let empty: bool = xs.is_empty();\n"
        "    let none: Vec<i64> = vec![];\n"
        "    let void: bool = none.is_empty();\n"
        "    (hit as i64) * 10 + (miss as i64) * 10 + (empty as i64) * 10 + (void as i64)\n"
        "}"
    )
    assert _run_standalone(source, tmp_path) == 10 + 0 + 0 + 1


def test_string_vector_contains_runs_natively(tmp_path):
    source = (
        "fn main() -> i64 {\n"
        '    let ss: Vec<String> = vec!["a", "b"];\n'
        '    (ss.contains("b") as i64) * 10 + (ss.contains("z") as i64)\n'
        "}"
    )
    assert _run_standalone(source, tmp_path) == 10


def test_pop_and_first_last_get_helpers_after_the_option_typedef():
    text = emit(
        _program(
            "fn f(v: &mut Vec<i64>) -> i64 { v.pop() }\n"
            "fn g(v: &Vec<i64>) -> i64 { v.first() }"
        )
    )
    option_at = text.index("typedef struct { pg_option_i64_tag tag;")
    helper_at = text.index("pg_vec_i64_pop(pg_vec_i64 *v)")
    assert option_at < helper_at
    assert "pg_vec_i64_pop(a0)" in text
    assert "pg_vec_i64_first(a0)" in text


def test_get_helper_is_bounded_on_both_ends():
    text = emit(
        _program(
            "fn m() -> i64 { let xs: Vec<i64> = vec![7]; "
            "let a: Option<i64> = xs.get(0); "
            "match a { Some(x) => x, None => 0 } }"
        )
    )
    assert (
        "static inline pg_option_i64 pg_vec_i64_get(const pg_vec_i64 *v, long long i)"
        in text
    )
    assert "i < 0LL" in text
    assert "(unsigned long long)i >= (unsigned long long)v->len" in text


def test_get_reports_both_out_of_range_ends_natively(tmp_path):
    source = (
        "fn main() -> i64 {\n"
        "    let xs: Vec<i64> = vec![7, 8, 9];\n"
        "    let a: Option<i64> = xs.get(1);\n"
        "    let b: Option<i64> = xs.get(9);\n"
        "    let c: Option<i64> = xs.get(-1);\n"
        "    let va: i64 = match a { Some(x) => x, None => 0 };\n"
        "    let vb: i64 = match b { Some(x) => x, None => 5 };\n"
        "    let vc: i64 = match c { Some(x) => x, None => 6 };\n"
        "    va * 10 + vb + vc\n"
        "}\n"
    )
    assert _run_standalone(source, tmp_path) == 91


def test_option_wildcard_pattern_discards_the_payload(tmp_path):
    source = (
        "fn main() -> i64 {\n"
        '    let mut xs: Vec<String> = vec!["a", "b"];\n'
        "    let a: Option<String> = xs.pop();\n"
        "    let b: Option<String> = xs.pop();\n"
        "    let c: Option<String> = xs.pop();\n"
        "    let f: i64 = match a { Some(_) => 1, None => 0 };\n"
        "    let g: i64 = match b { Some(_) => 1, None => 0 };\n"
        "    let h: i64 = match c { Some(_) => 1, None => 0 };\n"
        "    f * 100 + g * 10 + h\n"
        "}\n"
    )
    assert _run_standalone(source, tmp_path) == 110


def test_pop_drains_the_tail_and_first_last_read_the_ends(tmp_path):
    source = (
        "fn main() -> i64 {\n"
        "    let mut xs: Vec<i64> = vec![10, 20, 30];\n"
        "    let a: Option<i64> = xs.pop();\n"
        "    let b: Option<i64> = xs.pop();\n"
        "    let c: Option<i64> = xs.pop();\n"
        "    let f: Option<i64> = xs.first();\n"
        "    let l: Option<i64> = xs.last();\n"
        "    let va: i64 = match a { Some(x) => x, None => 0 };\n"
        "    let vb: i64 = match b { Some(x) => x, None => 0 };\n"
        "    let vc: i64 = match c { Some(x) => x, None => 0 };\n"
        "    let vf: i64 = match f { Some(x) => x, None => 0 };\n"
        "    let vl: i64 = match l { Some(x) => x, None => 0 };\n"
        "    va + vb + vc + vf + vl\n"
        "}"
    )
    # exit codes are 8-bit here, so the assertion stays under 255.
    assert _run_standalone(source, tmp_path) == 30 + 20 + 10


def test_pop_on_an_empty_vector_is_none(tmp_path):
    source = (
        "fn main() -> i64 {\n"
        "    let mut v: Vec<i64> = vec![];\n"
        "    let o: Option<i64> = v.pop();\n"
        "    match o { Some(x) => x, None => 7 }\n"
        "}"
    )
    assert _run_standalone(source, tmp_path) == 7


def test_pop_is_refused_through_a_shared_borrow():
    with pytest.raises(C99UnsupportedError, match="`pop` on a borrowed `Vec`"):
        emit(_program("fn f(v: &Vec<i64>) -> i64 { let o: Option<i64> = v.pop(); 0 }"))


def test_pop_with_an_argument_is_refused():
    with pytest.raises(C99UnsupportedError, match="takes no arguments"):
        emit(
            _program(
                "fn f() -> i64 { let mut v: Vec<i64> = vec![1]; let o: Option<i64> = v.pop(1); 0 }"
            )
        )


def test_vec_swap_exchanges_two_elements(tmp_path: Path) -> None:
    source = (
        "fn main() -> i64 { let mut v: Vec<i64> = vec![1, 2, 3]; v.swap(0, 2); "
        "v[0] * 10 + v[2] }"
    )
    assert _run_standalone(source, tmp_path) == 31


def test_vec_swap_takes_a_mutable_borrow(tmp_path: Path) -> None:
    source = (
        "fn f(v: &mut Vec<i64>) { v.swap(0, 1); } "
        "fn main() -> i64 { let mut v: Vec<i64> = vec![4, 5]; f(&mut v); "
        "v[0] * 10 + v[1] }"
    )
    assert _run_standalone(source, tmp_path) == 54


def test_vec_swap_keeps_string_pointers_intact(tmp_path: Path) -> None:
    source = (
        'fn main() -> i64 { let mut v: Vec<String> = vec!["a", "b"]; '
        "v.swap(0, 1); v.len() }"
    )
    assert _run_standalone(source, tmp_path) == 2


def test_vec_swap_rejects_a_borrowed_vec_and_a_short_argument_list() -> None:
    borrowed = "fn f(v: &Vec<i64>) { v.swap(0, 1); } fn main() -> i64 { 1 }"
    with pytest.raises(C99UnsupportedError, match="borrowed `Vec`"):
        emit(_program(borrowed))
    short = "fn main() -> i64 { let mut v: Vec<i64> = vec![1]; v.swap(0); 1 }"
    with pytest.raises(C99UnsupportedError, match="`swap` with two arguments"):
        emit(_program(short))


def test_vec_insert_shifts_the_tail_to_make_room(tmp_path: Path) -> None:
    source = (
        "fn main() -> i64 { let mut v: Vec<i64> = vec![1, 3]; v.insert(1, 2); "
        "v[1] * 10 + v[2] }"
    )
    assert _run_standalone(source, tmp_path) == 23


def test_vec_insert_after_growth_keeps_every_element(tmp_path: Path) -> None:
    source = (
        "fn main() -> i64 { let mut v: Vec<i64> = vec![1, 2, 3]; "
        "v.insert(3, 4); v[3] * 10 + v.len() }"
    )
    assert _run_standalone(source, tmp_path) == 44


def test_vec_remove_returns_the_element_and_shifts(tmp_path: Path) -> None:
    source = (
        "fn main() -> i64 { let mut v: Vec<i64> = vec![1, 2, 3]; "
        "let x = v.remove(0); x * 10 + v.len() }"
    )
    assert _run_standalone(source, tmp_path) == 12


def test_vec_insert_and_remove_move_string_pointers(tmp_path: Path) -> None:
    source = (
        'fn main() -> i64 { let mut v: Vec<String> = vec!["a", "c"]; '
        'v.insert(1, "b"); let x = v.remove(0); v.len() }'
    )
    assert _run_standalone(source, tmp_path) == 2


def test_vec_reverse_swaps_the_ends(tmp_path: Path) -> None:
    source = (
        "fn main() -> i64 { let mut v: Vec<i64> = vec![1, 2, 3]; v.reverse(); "
        "v[0] * 10 + v[2] }"
    )
    assert _run_standalone(source, tmp_path) == 31


def test_vec_mutating_methods_take_a_mutable_borrow(tmp_path: Path) -> None:
    source = (
        "fn f(v: &mut Vec<i64>) { v.insert(0, 9); v.reverse(); } "
        "fn main() -> i64 { let mut v: Vec<i64> = vec![1, 2]; f(&mut v); "
        "v[0] * 10 + v[1] }"
    )
    assert _run_standalone(source, tmp_path) == 21


def test_vec_mutating_methods_refuse_a_shared_borrow() -> None:
    for body in ("v.insert(0, 1)", "v.reverse()", "v.remove(0)"):
        source = f"fn f(v: &Vec<i64>) {{ {body}; }} fn main() -> i64 {{ 1 }}"
        with pytest.raises(C99UnsupportedError, match="borrowed `Vec`"):
            emit(_program(source))


def test_vec_sort_orders_integers_in_place(tmp_path: Path) -> None:
    source = (
        "fn main() -> i64 { let mut v: Vec<i64> = vec![3, 1, 2]; v.sort(); "
        "v[0] * 10 + v[2] }"
    )
    assert _run_standalone(source, tmp_path) == 13


def test_vec_sort_keeps_duplicates_and_orders_strings(tmp_path: Path) -> None:
    integers = (
        "fn main() -> i64 { let mut v: Vec<i64> = vec![2, 2, 1]; v.sort(); "
        "v[0] * 10 + v[1] }"
    )
    assert _run_standalone(integers, tmp_path) == 12
    strings = (
        'fn main() -> i64 { let mut v: Vec<String> = vec!["b", "a"]; '
        "v.sort(); v.len() }"
    )
    assert _run_standalone(strings, tmp_path) == 2


def test_vec_sort_refuses_a_shared_borrow() -> None:
    source = "fn f(v: &Vec<i64>) { v.sort(); } fn main() -> i64 { 1 }"
    with pytest.raises(C99UnsupportedError, match="borrowed `Vec`"):
        emit(_program(source))


def test_vec_rotate_left_moves_the_head_to_the_tail(tmp_path: Path) -> None:
    source = (
        "fn main() -> i64 { let mut v: Vec<i64> = vec![1, 2, 3]; "
        "v.rotate_left(1); v[0] * 10 + v[2] }"
    )
    assert _run_standalone(source, tmp_path) == 21


def test_vec_rotate_right_moves_the_tail_to_the_head(tmp_path: Path) -> None:
    source = (
        "fn main() -> i64 { let mut v: Vec<i64> = vec![1, 2, 3]; "
        "v.rotate_right(1); v[0] * 10 + v[2] }"
    )
    assert _run_standalone(source, tmp_path) == 32


def test_vec_rotate_accepts_zero_and_the_full_length(tmp_path: Path) -> None:
    zero = (
        "fn main() -> i64 { let mut v: Vec<i64> = vec![1, 2]; "
        "v.rotate_left(0); v[0] * 10 + v[1] }"
    )
    assert _run_standalone(zero, tmp_path) == 12
    full = (
        "fn main() -> i64 { let mut v: Vec<i64> = vec![7, 8]; "
        "v.rotate_left(2); v[0] * 10 + v[1] }"
    )
    assert _run_standalone(full, tmp_path) == 78


def test_vec_rotate_moves_string_pointers(tmp_path: Path) -> None:
    source = (
        'fn main() -> i64 { let mut v: Vec<String> = vec!["a", "b", "c"]; '
        'v.rotate_left(2); v.contains("a") }'
    )
    assert _run_standalone(source, tmp_path) == 1


def test_vec_rotate_refuses_a_shared_borrow_and_a_missing_count() -> None:
    source = "fn f(v: &Vec<i64>) { v.rotate_left(1); } fn main() -> i64 { 1 }"
    with pytest.raises(C99UnsupportedError, match="borrowed `Vec`"):
        emit(_program(source))
    short = "fn main() -> i64 { let mut v: Vec<i64> = vec![1]; v.rotate_right(); 1 }"
    with pytest.raises(C99UnsupportedError, match="takes one count"):
        emit(_program(short))


def test_negative_vec_index_counts_from_the_end(tmp_path):
    """A negative index is normalised, not read before the buffer.

    The fuzzer found `v[-3]` lowering to `data[-3]`: ASan reported a
    heap-buffer-overflow before the allocation. The helper now adds `len` and
    bounds both ends, so `[-3]` addresses the first element and `[-1]` the last.
    """
    source = (
        "fn main() -> i64 {\n"
        "    let v = [1, 5, 9];\n"
        "    let last = v[-3];\n"
        "    let first = v[-1];\n"
        "    first + last\n"
        "}"
    )
    text = emit(_program(source))
    assert "pg_vec_i64_index(v1_v, (-3LL))" in text
    assert "pg_vec_i64_index(v1_v, (-1LL))" in text
    assert _run_standalone(source, tmp_path) == 10


def test_out_of_bounds_vec_index_exits_instead_of_reading(tmp_path):
    """An index past `len` exits with a message, never loads the tail."""
    source = "fn main() -> i64 {\n    let v = [1, 5, 9];\n    v[3]\n}"
    text = emit(_program(source))
    assert "index out of bounds" in text
    assert _run_standalone(source, tmp_path) != 0


def test_out_of_bounds_fixed_array_index_exits_instead_of_reading(tmp_path):
    """A fixed array is a C array, so `a[3]` used to read whatever followed it.

    The value it returned was the neighbouring stack word: `0` in one build,
    a stale pointer's low bits in another. The libc lane now checks the index
    the same way the `Vec` path does, while an in-bounds literal keeps the
    direct spelling so the emitted C stays readable.
    """
    source = "fn main() -> i64 {\n    let a: [i64; 3] = [1, 5, 9];\n    a[3]\n}"
    text = emit(_program(source))
    assert "pg_check_index(3LL, 3LL)" in text
    assert _run_standalone(source, tmp_path) != 0
    inside = emit(
        _program("fn main() -> i64 {\n    let a: [i64; 3] = [1, 5, 9];\n    a[1]\n}")
    )
    assert "(v1_a[1LL])" in inside


def test_out_of_bounds_vec_literal_index_exits_instead_of_reading(tmp_path):
    """Every `Vec` index is checked, including a literal one.

    `v[3]` on a three-element vector was emitted as `data[3LL]` on the theory
    that a literal index is in range for the literal that built the buffer;
    a `let v = vec![...]` followed by scratch allocations broke that theory and
    the read landed in freed heap.
    """
    source = "fn main() -> i64 {\n    let v = vec![1, 5, 9];\n    v[3]\n}"
    text = emit(_program(source))
    assert "_index(v1_v, 3LL)" in text
    assert _run_standalone(source, tmp_path) != 0
