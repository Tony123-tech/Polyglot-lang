"""Lock-order ranks (E010)."""

from __future__ import annotations

import pytest

from compiler.analysis.lock_order import LockOrderError, check_lock_order
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _check(source: str) -> None:
    check_lock_order(parse(lex(source)).items)


def test_lower_rank_calling_higher_rank_is_rejected():
    source = """\
#[lock(rank = 1)]
fn outer() -> i64 { inner() }

#[lock(rank = 2)]
fn inner() -> i64 { 1 }
"""
    with pytest.raises(LockOrderError) as error:
        _check(source)
    assert "outer (rank 1) -> inner (rank 2)" in str(error.value)


def test_descending_ranks_are_allowed():
    _check(
        """\
#[lock(rank = 3)]
fn outer() -> i64 { middle() }

#[lock(rank = 2)]
fn middle() -> i64 { inner() }

#[lock(rank = 1)]
fn inner() -> i64 { 1 }
"""
    )


def test_equal_ranks_are_allowed():
    _check(
        """\
#[lock(rank = 2)]
fn a() -> i64 { b() }

#[lock(rank = 2)]
fn b() -> i64 { 1 }
"""
    )


def test_unranked_function_may_call_anything():
    _check(
        """\
fn plain() -> i64 { locked() }

#[lock(rank = 9)]
fn locked() -> i64 { 1 }
"""
    )


def test_struct_rank_is_inherited_by_its_methods():
    source = """\
#[lock(rank = 1)]
struct Guard { x: i64 }

impl Guard {
    fn touch(&self) -> i64 { deep() }
}

#[lock(rank = 4)]
fn deep() -> i64 { 1 }
"""
    with pytest.raises(LockOrderError):
        _check(source)
