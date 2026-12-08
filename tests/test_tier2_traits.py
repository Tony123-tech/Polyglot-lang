"""Tier 2.2: GAT use sites, associated-type conformance, bounds at a call.

The rules under test are the ones `backends/trait_conformance.py` runs before
either backend lowers a program, plus the parser change that lets a lifetime
occupy a type-argument slot (`Self::Item<'a>`).
"""

from __future__ import annotations

import pytest

from backends.trait_conformance import TraitConformanceError, check_trait_conformance
from compiler.core.lexer import lex
from compiler.core.parser import parse

GAT_USE = """
trait Container {
    type Item<'a>;
    fn get<'a>(&'a self) -> Self::Item<'a>;
}

struct Boxed { value: i64 }

impl Container for Boxed {
    type Item<'b> = &'b i64;
    fn get<'a>(&'a self) -> &'a i64 {
        &self.value
    }
}
"""

GAT_ARITY = """
trait Container {
    type Item<'a>;
}

struct Boxed { value: i64 }

impl Container for Boxed {
    type Item<'b, 'c> = &'b i64;
}
"""

GAT_MISSING = """
trait Container {
    type Item;
    fn get(&self) -> i64;
}

struct Boxed { value: i64 }

impl Container for Boxed {
    fn get(&self) -> i64 { 1 }
}
"""

GAT_UNKNOWN = """
trait Container {
    type Item;
}

struct Boxed { value: i64 }

impl Container for Boxed {
    type Wrong = i64;
}
"""

BOUND_MISSING = """
trait Speak {
    fn speak(&self) -> i64;
}

struct Rock { }

fn talk<T: Speak>(t: T) -> i64 {
    t.speak()
}

fn main() {
    let r = Rock { };
    print(talk(r));
}
"""

BOUND_PRESENT = """
trait Speak {
    fn speak(&self) -> i64;
}

struct Dog { }

impl Speak for Dog {
    fn speak(&self) -> i64 { 1 }
}

fn talk<T: Speak>(t: T) -> i64 {
    t.speak()
}

fn main() {
    let d = Dog { };
    print(talk(d));
}
"""

HRTB_UNUSED = """
fn apply<F>(f: F) -> i64
where
    F: for<'a> Fn(i64) -> i64,
{
    f(1)
}
"""

HRTB_DUPLICATE = """
fn apply<F>(f: F) -> i64
where
    F: for<'a, 'a> Fn(&'a i64) -> i64,
{
    let x = 3;
    f(&x)
}
"""

HRTB_CLOSURE_WRONG = """
fn apply<F>(f: F) -> i64
where
    F: for<'a> Fn(&'a i64) -> i64,
{
    let x = 3;
    f(&x)
}

fn main() {
    let r = apply(|v: i64| v + 1);
    print(r);
}
"""

HRTB_CLOSURE_RIGHT = """
fn apply<F>(f: F) -> i64
where
    F: for<'a> Fn(&'a i64) -> i64,
{
    let x = 3;
    f(&x)
}

fn main() {
    let r = apply(|v: &i64| *v + 1);
    print(r);
}
"""

BOUND_UNKNOWN_ARGUMENT = """
trait Speak {
    fn speak(&self) -> i64;
}

fn talk<T: Speak>(t: T) -> i64 {
    t.speak()
}

fn make() -> i64 { 1 }

fn main() {
    print(talk(make()));
}
"""


def _check(source: str) -> None:
    check_trait_conformance(parse(lex(source)))


def test_gat_use_site_parses_and_checks() -> None:
    _check(GAT_USE)


def test_gat_arity_mismatch_is_refused() -> None:
    with pytest.raises(TraitConformanceError) as caught:
        _check(GAT_ARITY)
    assert "takes 1 lifetime" in str(caught.value)
    assert caught.value.code == "E001"


def test_gat_missing_associated_type_is_refused() -> None:
    with pytest.raises(TraitConformanceError) as caught:
        _check(GAT_MISSING)
    assert "missing `type Item`" in str(caught.value)


def test_unknown_associated_type_is_refused() -> None:
    with pytest.raises(TraitConformanceError) as caught:
        _check(GAT_UNKNOWN)
    assert "`Wrong` is not an associated type" in str(caught.value)


def test_missing_trait_impl_is_refused_at_the_call() -> None:
    with pytest.raises(TraitConformanceError) as caught:
        _check(BOUND_MISSING)
    assert "`Rock: Speak` is not satisfied" in str(caught.value)


def test_satisfied_bound_passes() -> None:
    _check(BOUND_PRESENT)


def test_unused_higher_ranked_binder_is_refused() -> None:
    with pytest.raises(TraitConformanceError) as caught:
        _check(HRTB_UNUSED)
    assert "never used" in str(caught.value)


def test_duplicate_higher_ranked_binder_is_refused() -> None:
    with pytest.raises(TraitConformanceError) as caught:
        _check(HRTB_DUPLICATE)
    assert "bound twice" in str(caught.value)


def test_closure_parameter_must_match_the_bound() -> None:
    with pytest.raises(TraitConformanceError) as caught:
        _check(HRTB_CLOSURE_WRONG)
    assert "does not match" in str(caught.value)


def test_matching_closure_passes() -> None:
    _check(HRTB_CLOSURE_RIGHT)


def test_unknown_argument_type_is_not_guessed() -> None:
    _check(BOUND_UNKNOWN_ARGUMENT)
