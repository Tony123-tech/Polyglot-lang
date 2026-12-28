"""Borrow checker completion coverage: negative (E009) and positive cases."""

from __future__ import annotations

from pathlib import Path

import pytest

from compiler.core.lexer import lex
from compiler.core.parser import parse
from backends.borrow_checker import check_program_borrows
from tests.test_f1_cli import _run_cli


def _check_source(source: str):
    return check_program_borrows(parse(lex(source)))


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "case.poly"
    path.write_text(source, encoding="utf-8")
    return path


def _cli_check(tmp_path: Path, source: str):
    return _run_cli("check", str(_write(tmp_path, source)))


# --- partial move -------------------------------------------------------


def test_partial_move_field_rejected() -> None:
    src = """
struct Pair { a: String, b: String }
fn f(p: Pair) -> i64 {
    let x = p.a;
    let y = p.a.len();
    0
}
"""
    with pytest.raises(Exception) as caught:
        _check_source(src)
    assert getattr(caught.value, "code", None) == "E009"


def test_partial_move_other_field_accepted() -> None:
    src = """
struct Pair { a: String, b: String }
fn f(p: Pair) -> i64 {
    let x = p.a;
    let y = p.b.len();
    0
}
"""
    _check_source(src)


# --- reborrow -----------------------------------------------------------


def test_shared_during_mutable_rejected() -> None:
    src = """
fn f() -> i64 {
    let mut v = 0;
    let r = &mut v;
    let s = &v;
    *r = 1;
    0
}
"""
    with pytest.raises(Exception) as caught:
        _check_source(src)
    assert getattr(caught.value, "code", None) == "E009"


def test_reborrow_mut_accepted() -> None:
    src = """
fn f(x: &mut i64) -> i64 {
    let r = &mut *x;
    *r = 5;
    0
}
"""
    _check_source(src)


def test_nested_field_borrows_accepted() -> None:
    src = """
struct S { a: i64, b: i64 }
fn f(s: &mut S) -> i64 {
    let ra = &mut s.a;
    let rb = &mut s.b;
    *ra = 1;
    *rb = 2;
    0
}
"""
    _check_source(src)


# --- NLL ----------------------------------------------------------------


def test_last_use_nll_accepted() -> None:
    src = """
fn f() -> i64 {
    let mut v = 5;
    let r = &mut v;
    *r = 1;
    v = 2;
    0
}
"""
    _check_source(src)


def test_branch_merged_accepted() -> None:
    src = """
fn f(cond: bool) -> i64 {
    let mut v = 5;
    if cond {
        let r = &mut v;
        *r = 1;
    } else {
        v = 2;
    }
    v
}
"""
    _check_source(src)


# --- borrow across calls -----------------------------------------------


def test_borrow_passed_to_function_accepted() -> None:
    src = """
fn g(x: &i64) -> i64 { *x }
fn f() -> i64 {
    let mut v = 5;
    let r = &v;
    g(r);
    0
}
"""
    _check_source(src)


def test_return_borrow_rejected() -> None:
    src = """
fn f() -> &i64 {
    let mut v = 5;
    &v
}
"""
    with pytest.raises(Exception) as caught:
        _check_source(src)
    assert getattr(caught.value, "code", None) == "E009"


def test_store_borrow_accepted() -> None:
    src = """
struct S { r: &i64 }
fn f() -> i64 {
    let mut v = 5;
    let s = S { r: &v };
    0
}
"""
    _check_source(src)


# --- lifetimes ----------------------------------------------------------


def test_lifetime_mismatch_rejected() -> None:
    src = """
fn f<'a, 'b>(x: &'a i64, y: &'b i64) -> &'a i64 { y }
"""
    with pytest.raises(Exception) as caught:
        _check_source(src)
    assert getattr(caught.value, "code", None) == "E009"


def test_explicit_lifetime_accepted() -> None:
    src = """
fn f<'a>(x: &'a i64) -> &'a i64 { x }
"""
    _check_source(src)


def test_elision_accepted() -> None:
    src = """
fn f(x: &i64) -> &i64 { x }
"""
    _check_source(src)


# --- move in loop -------------------------------------------------------


def test_move_in_loop_rejected() -> None:
    src = """
fn f() -> i64 {
    let s = String::from("hi");
    let mut n = 0;
    while n < 2 {
        let t = s;
        n = n + 1;
    }
    println!("{}", s.len() as i64);
    0
}
"""
    with pytest.raises(Exception) as caught:
        _check_source(src)
    assert getattr(caught.value, "code", None) == "E009"


# --- move out of field --------------------------------------------------


def test_move_out_of_field_rejected() -> None:
    src = """
struct Pair { a: String, b: String }
fn f(p: Pair) -> i64 {
    let x = p.a;
    println!("{}", p.a.len() as i64);
    0
}
"""
    with pytest.raises(Exception) as caught:
        _check_source(src)
    assert getattr(caught.value, "code", None) == "E009"


# --- use-after-move -----------------------------------------------------


def test_use_after_move_rejected() -> None:
    src = """
fn f() -> i64 {
    let s = String::from("hi");
    let t = s;
    println!("{}", s.len() as i64);
    0
}
"""
    with pytest.raises(Exception) as caught:
        _check_source(src)
    assert getattr(caught.value, "code", None) == "E009"


def test_partial_move_whole_value_rejected() -> None:
    src = """
struct Pair { a: String, b: String }
fn f(p: Pair) -> i64 {
    let x = p.a;
    let y = p;
    0
}
"""
    with pytest.raises(Exception) as caught:
        _check_source(src)
    assert getattr(caught.value, "code", None) == "E009"


def test_use_after_move_positive() -> None:
    src = """
fn f() -> i64 {
    let s = String::from("hi");
    let t = s.clone();
    println!("{}", s.len() as i64);
    0
}
"""
    _check_source(src)


def test_cfg_failure_falls_back_to_last_use(monkeypatch) -> None:
    """A CFG failure records CFG_LAST_ERROR and falls back to last_use."""
    from backends import cfg as _cfg_mod

    def boom(fn):
        raise RuntimeError("cfg boom")

    monkeypatch.setattr(_cfg_mod, "compute_node_live_after", boom)

    src = """
fn f() -> i64 {
    let mut v = 5;
    let r = &mut v;
    *r = 1;
    v = 2;
    0
}
"""
    # No crash, and CFG_LAST_ERROR is set
    _check_source(src)
    assert _cfg_mod.CFG_LAST_ERROR is not None
