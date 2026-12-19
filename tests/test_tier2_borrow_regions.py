"""Tier 2.1: a borrow owns its place for as long as the holder is live.

Two shapes used to pass `check` and only fail at run time (or not at all):
a second mutable borrow of a place, and a use of that place while the mutable
borrow is still live. A returned reference had the same problem from the other
direction: `&local` handed back a place that dies with the frame, and a
parameter with the wrong lifetime was returned under a promised region.

The pass is shared by both backends (`check_moves` runs it before lowering),
so the same source reports the same code, line and column on both lanes.
"""

from __future__ import annotations

import pytest

from api.cli import _format_five_line_english
from backends import get_backend
from backends.borrow_checker import BorrowError
from backends.move_check import check_moves
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _check(source: str) -> None:
    check_moves(parse(lex(source)))


TWO_MUTABLE = """
fn main() {
    let mut v: Vec<i64> = Vec::new();
    let a = &mut v;
    let b = &mut v;
    print(a.len());
    print(b.len());
}
"""

USE_WHILE_MUTABLE = """
fn main() {
    let mut v: Vec<i64> = Vec::new();
    let a = &mut v;
    v.push(1);
    print(a.len());
}
"""

RETURN_LOCAL = """
fn f() -> &i64 {
    let x = 1;
    &x
}

fn main() { }
"""

LIFETIME_MISMATCH = """
fn f<'a, 'b>(x: &'a i64, y: &'b i64) -> &'a i64 {
    y
}

fn main() { }
"""

TWO_SHARED = """
fn main() {
    let v: Vec<i64> = Vec::new();
    let a = &v;
    let b = &v;
    print(a.len());
    print(b.len());
}
"""

DISJOINT_FIELDS = """
struct Pair { left: i64, right: i64 }

fn main() {
    let mut p = Pair { left: 1, right: 2 };
    let l = &p.left;
    let r = &mut p.right;
    print(l);
    print(r);
}
"""

MATCHING_LIFETIME = """
fn f<'a>(x: &'a i64) -> &'a i64 {
    x
}

fn main() { }
"""


def test_two_mutable_borrows_of_one_place_are_refused() -> None:
    with pytest.raises(BorrowError) as caught:
        _check(TWO_MUTABLE)
    assert caught.value.code == "E009"
    assert "cannot borrow `v` twice" in _format_five_line_english(caught.value)


def test_using_a_place_under_a_live_mutable_borrow_is_refused() -> None:
    with pytest.raises(BorrowError) as caught:
        _check(USE_WHILE_MUTABLE)
    block = _format_five_line_english(caught.value)
    assert caught.value.code == "E009"
    assert "mutably borrowed" in block


def test_two_shared_borrows_are_allowed() -> None:
    _check(TWO_SHARED)


def test_disjoint_fields_can_be_borrowed_together() -> None:
    # `&p.left` and `&mut p.right` do not overlap, so both are legal at once.
    _check(DISJOINT_FIELDS)


def test_returning_a_reference_to_a_local_is_refused() -> None:
    with pytest.raises(BorrowError) as caught:
        _check(RETURN_LOCAL)
    block = _format_five_line_english(caught.value)
    assert "cannot return a reference to a local" in block
    assert caught.value.code == "E009"


def test_returning_a_parameter_under_the_wrong_lifetime_is_refused() -> None:
    with pytest.raises(BorrowError) as caught:
        _check(LIFETIME_MISMATCH)
    block = _format_five_line_english(caught.value)
    assert "lifetime mismatch" in block
    assert "'a" in block and "'b" in block


def test_returning_the_promised_parameter_is_allowed() -> None:
    _check(MATCHING_LIFETIME)


AMBIGUOUS_ELISION = """
fn f(x: &i64, y: &i64) -> &i64 {
    x
}

fn main() { }
"""


def test_two_inputs_without_an_annotation_cannot_be_elided() -> None:
    with pytest.raises(BorrowError) as caught:
        _check(AMBIGUOUS_ELISION)
    block = _format_five_line_english(caught.value)
    assert "cannot infer the lifetime" in block


def test_a_cell_conflict_is_named_by_the_rule_not_by_the_host_class() -> None:
    error = RuntimeError("already borrowed")
    block = _format_five_line_english(error)
    assert block.splitlines()[0].startswith("error[E009]: ")
    assert "cell" in block
    assert "RuntimeError" not in block


def test_a_cell_conflict_reaches_the_cli_with_the_same_code() -> None:
    source = """
fn main() {
    let c = RefCell::new(1);
    let a = c.borrow_mut();
    let b = c.borrow_mut();
    print(a);
}
"""
    backend = get_backend("python", trusted=True)
    namespace = backend.compile(parse(lex(source)))
    with pytest.raises(RuntimeError) as caught:
        namespace["main"]()
    assert "already mutably borrowed" in str(caught.value)
    assert _format_five_line_english(caught.value).startswith("error[E009]: ")
    assert getattr(caught.value, "code", None) == "E009"
