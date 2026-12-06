"""Tier 2.5: a borrow that comes from the control flow still counts.

`for x in &v { ... }` creates a borrow with no binding to point at. The pass
tracked bindings only, so a `v.push(2)` inside the body looked unborrowed and
was waved through, although rustc refuses it with E0502. The same blindness
hid `for x in &mut v { v.push(2); }`.

The synthetic holder covers the whole body and dies with the loop, so the
NLL cases stay legal: reading `v` inside the loop, and mutating it after the
loop, are both accepted.
"""

from __future__ import annotations

import pytest

from api.cli import _format_five_line_english
from backends.borrow_checker import BorrowError
from backends.move_check import check_moves
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _check(source: str) -> None:
    check_moves(parse(lex(source)))


MUTATE_UNDER_SHARED_LOOP = """
fn main() {
    let mut v: Vec<i64> = Vec::new();
    v.push(1);
    for x in &v {
        v.push(2);
    }
}
"""

MUTATE_UNDER_MUTABLE_LOOP = """
fn main() {
    let mut v: Vec<i64> = Vec::new();
    v.push(1);
    for x in &mut v {
        v.push(2);
    }
}
"""

READ_UNDER_SHARED_LOOP = """
fn main() {
    let mut v: Vec<i64> = Vec::new();
    v.push(1);
    for x in &v {
        print(v.len());
    }
}
"""

MUTATE_AFTER_LOOP = """
fn main() {
    let mut v: Vec<i64> = Vec::new();
    v.push(1);
    for x in &v {
        print(x);
    }
    v.push(2);
}
"""

NESTED_LOOPS = """
fn main() {
    let mut v: Vec<i64> = Vec::new();
    v.push(1);
    for x in &v {
        for y in &v {
            print(y);
        }
    }
    v.push(2);
}
"""

CLEAR_UNDER_SHARED_LOOP = """
fn main() {
    let mut v: Vec<i64> = Vec::new();
    v.push(1);
    for x in &v {
        v.clear();
    }
}
"""

SORT_UNDER_SHARED_BINDING = """
fn main() {
    let mut v: Vec<i64> = Vec::new();
    let a = &v;
    v.sort();
    print(a.len());
}
"""


def test_mutating_inside_a_shared_for_borrow_is_refused() -> None:
    with pytest.raises(BorrowError) as caught:
        _check(MUTATE_UNDER_SHARED_LOOP)
    block = _format_five_line_english(caught.value)
    assert caught.value.code == "E009"
    assert "cannot borrow `v` as mutable while the `for` loop borrows it" in block
    assert "__for_borrow" not in block


def test_touching_a_place_inside_a_mutable_for_borrow_is_refused() -> None:
    with pytest.raises(BorrowError) as caught:
        _check(MUTATE_UNDER_MUTABLE_LOOP)
    block = _format_five_line_english(caught.value)
    assert caught.value.code == "E009"
    assert "borrows `v` mutably" in block
    assert "__for_borrow" not in block


def test_reading_the_place_inside_a_shared_for_borrow_is_allowed() -> None:
    _check(READ_UNDER_SHARED_LOOP)


def test_mutating_after_the_loop_is_allowed() -> None:
    _check(MUTATE_AFTER_LOOP)


def test_nested_shared_loops_are_allowed() -> None:
    _check(NESTED_LOOPS)


def test_every_consuming_method_is_on_the_list() -> None:
    with pytest.raises(BorrowError) as caught:
        _check(CLEAR_UNDER_SHARED_LOOP)
    assert "needs it mutably" in _format_five_line_english(caught.value)


def test_a_live_shared_binding_also_blocks_a_mutating_method() -> None:
    with pytest.raises(BorrowError) as caught:
        _check(SORT_UNDER_SHARED_BINDING)
    block = _format_five_line_english(caught.value)
    assert caught.value.code == "E009"
    assert "cannot borrow `v` as mutable" in block
