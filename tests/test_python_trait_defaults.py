"""Trait default methods in the Python backend (SPEC 10.138).

A trait item with a body is a default: an `impl Trait for T` that omits the
method still answers the call, because the body is re-bound to the impl
target. A declaration without a body stays abstract, so an unimplemented
override still raises at the call site rather than silently disappearing.
"""

from __future__ import annotations

import pytest

from tests.test_c99_backend import _python

GREET = """
trait Greet { fn hi(&self) -> i64; fn twice(&self) -> i64 { self.hi() * 2 } }
struct P { v: i64 }
"""


def test_impl_without_the_method_answers_from_the_trait_body():
    source = (
        GREET
        + """
impl Greet for P { fn hi(&self) -> i64 { self.v } }
fn main(n: i64) -> i64 { let p = P { v: n }; p.twice() }
"""
    )
    assert _python(source)["main"](5) == 10


def test_an_impl_body_overrides_the_trait_default():
    source = (
        GREET
        + """
impl Greet for P {
    fn hi(&self) -> i64 { self.v }
    fn twice(&self) -> i64 { self.v * 3 }
}
fn main(n: i64) -> i64 { let p = P { v: n }; p.twice() }
"""
    )
    assert _python(source)["main"](5) == 15


def test_defaults_are_per_impl_target():
    source = (
        GREET
        + """
struct Q { w: i64 }
impl Greet for P { fn hi(&self) -> i64 { self.v } }
impl Greet for Q { fn hi(&self) -> i64 { self.w + 1 } }
fn main(n: i64) -> i64 { let p = P { v: n }; let q = Q { w: n }; p.twice() + q.twice() }
"""
    )
    assert _python(source)["main"](5) == 22


def test_an_abstract_method_is_not_inherited():
    source = """
trait Only { fn go(&self) -> i64; }
struct P { v: i64 }
impl Only for P { }
fn main(n: i64) -> i64 { let p = P { v: n }; p.go() }
"""
    namespace = _python(source)
    with pytest.raises(NotImplementedError):
        namespace["main"](1)


def test_a_default_may_call_a_method_the_impl_provides():
    source = """
trait Step { fn one(&self) -> i64; fn three(&self) -> i64 { self.one() + self.one() + self.one() } }
struct P { v: i64 }
impl Step for P { fn one(&self) -> i64 { self.v } }
fn main(n: i64) -> i64 { let p = P { v: n }; p.three() }
"""
    assert _python(source)["main"](4) == 12
