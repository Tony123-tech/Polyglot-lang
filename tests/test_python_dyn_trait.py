"""`Box<dyn Trait>` on the Python backend: a real method table, not a cast.

The value is erased at the annotation but the method table is built from the
concrete class when the box is created, so two impls of one trait stay
distinguishable while the program runs (SPEC 10.139).
"""

import ast

import pytest

from backends.python.translator import Translator
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_c99_backend import _python

SHAPES = """
trait Shape {
    fn area(&self) -> i64;
    fn sides(&self) -> i64 { 1 }
}
struct Sq { s: i64 }
struct Rect { w: i64, h: i64 }
impl Shape for Sq {
    fn area(&self) -> i64 { self.s * self.s }
}
impl Shape for Rect {
    fn area(&self) -> i64 { self.w * self.h }
}
"""


def test_box_dyn_dispatches_on_the_concrete_type():
    source = (
        SHAPES
        + """
fn main(n: i64) -> i64 {
    let a: Box<dyn Shape> = Box::new(Sq { s: 3 });
    let b: Box<dyn Shape> = Box::new(Rect { w: 2, h: 5 });
    a.area() * 100 + b.area()
}
"""
    )
    assert _python(source)["main"](0) == 910


def test_box_dyn_reaches_trait_default_through_the_table():
    source = (
        SHAPES
        + """
fn main(n: i64) -> i64 {
    let a: Box<dyn Shape> = Box::new(Sq { s: 4 });
    let b: Box<dyn Shape> = Box::new(Rect { w: 2, h: 6 });
    a.sides() * 10 + b.area()
}
"""
    )
    assert _python(source)["main"](0) == 22


def test_box_dyn_parameter_dispatches_dynamically():
    source = (
        SHAPES
        + """
fn area_of(b: &Box<dyn Shape>) -> i64 { b.area() }
fn main(n: i64) -> i64 {
    let a: Box<dyn Shape> = Box::new(Sq { s: 2 });
    let b: Box<dyn Shape> = Box::new(Rect { w: 3, h: 4 });
    area_of(&a) * 100 + area_of(&b)
}
"""
    )
    assert _python(source)["main"](0) == 412


def test_box_dyn_value_parameter_and_call_site_boxing():
    source = (
        SHAPES
        + """
fn twice(b: Box<dyn Shape>) -> i64 { b.area() + b.sides() }
fn main(n: i64) -> i64 {
    twice(Box::new(Sq { s: 3 })) * 100 + twice(Box::new(Rect { w: 1, h: 7 }))
}
"""
    )
    assert _python(source)["main"](0) == 1008


def test_box_dyn_factory_returns_the_runtime_choice():
    source = (
        SHAPES
        + """
fn make(k: i64) -> Box<dyn Shape> {
    if k == 0 {
        return Box::new(Sq { s: 5 });
    }
    return Box::new(Rect { w: 2, h: 4 });
}
fn main(n: i64) -> i64 { make(n).area() }
"""
    )
    run = _python(source)["main"]
    assert run(0) == 25
    assert run(1) == 8


def test_box_dyn_missing_impl_names_the_trait_item():
    source = """
trait Shape { fn area(&self) -> i64; }
struct Dot { }
impl Shape for Dot { }
fn main(n: i64) -> i64 {
    let d: Box<dyn Shape> = Box::new(Dot { });
    d.area()
}
"""
    with pytest.raises(NotImplementedError, match="Shape::area"):
        _python(source)["main"](0)


def test_box_of_a_plain_type_is_the_value():
    source = """
fn main(n: i64) -> i64 {
    let b: Box<i64> = Box::new(n);
    b + 1
}
"""
    assert _python(source)["main"](7) == 8


def test_box_dyn_annotation_erases_to_object():
    source = """
trait Shape { fn area(&self) -> i64; }
struct Sq { s: i64 }
impl Shape for Sq { fn area(&self) -> i64 { self.s } }
fn take(b: Box<dyn Shape>) -> i64 { b.area() }
fn main(n: i64) -> i64 { take(Box::new(Sq { s: n })) }
"""
    module = Translator().translate_program(parse(lex(source)))
    text = ast.unparse(module)
    assert "def take(b: object) -> int:" in text
    assert "Box[" not in text


def test_box_new_rejects_a_bad_arity():
    source = """
fn main(n: i64) -> i64 { let b: Box<i64> = Box::new(n, n); b }
"""
    with pytest.raises(Exception, match="Box::new"):
        Translator().translate_program(parse(lex(source)))


MUTABLE = """
trait Ctr { fn bump(&mut self); fn get(&self) -> i64; }
struct C { v: i64 }
impl Ctr for C {
    fn bump(&mut self) { self.v = self.v + 1; }
    fn get(&self) -> i64 { self.v }
}
"""


def test_mut_dyn_method_persists_through_the_table():
    source = (
        MUTABLE
        + """
fn main(n: i64) -> i64 {
    let mut b: Box<dyn Ctr> = Box::new(C { v: n });
    b.bump();
    b.bump();
    b.get()
}
"""
    )
    assert _python(source)["main"](5) == 7


def test_mut_dyn_through_a_borrowed_parameter():
    source = (
        MUTABLE
        + """
fn bump_twice(b: &mut Box<dyn Ctr>) -> i64 { b.bump(); b.bump(); b.get() }
fn main(n: i64) -> i64 {
    let mut b: Box<dyn Ctr> = Box::new(C { v: n });
    bump_twice(&mut b)
}
"""
    )
    assert _python(source)["main"](5) == 7


def test_downcast_recovers_the_concrete_value():
    source = (
        SHAPES
        + """
fn main(n: i64) -> i64 {
    let b: Box<dyn Shape> = Box::new(Sq { s: n });
    match b.downcast::<Sq>() { Some(q) => q.s * 10, None => 1 }
}
"""
    )
    assert _python(source)["main"](5) == 50


def test_downcast_misses_a_different_impl():
    source = (
        SHAPES
        + """
fn main(n: i64) -> i64 {
    let b: Box<dyn Shape> = Box::new(Rect { w: 1, h: 1 });
    b.downcast::<Sq>().is_none()
}
"""
    )
    assert _python(source)["main"](0) == 1


def test_downcast_refuses_a_value_that_is_not_a_trait_object():
    source = """
trait Shape { fn area(&self) -> i64; }
struct Sq { s: i64 }
impl Shape for Sq { fn area(&self) -> i64 { self.s } }
fn main(n: i64) -> i64 { Sq { s: n }.downcast::<Sq>().is_none() }
"""
    with pytest.raises(TypeError, match="Box<dyn Trait>"):
        _python(source)["main"](1)
