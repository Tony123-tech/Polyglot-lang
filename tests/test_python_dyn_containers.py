"""Trait objects inside containers and struct fields (SPEC 10.142).

`Vec<Box<dyn T>>` and a struct field of type `Box<dyn T>` are the places a
trait object is actually stored, so the method table has to be built there too.
"""

import pytest

from tests.test_c99_backend import _python

SHAPES = """
trait Shape {
    fn area(&self) -> i64;
    fn sides(&self) -> i64 { 1 }
}
struct Sq { s: i64 }
struct Rect { w: i64, h: i64 }
impl Shape for Sq { fn area(&self) -> i64 { self.s * self.s } }
impl Shape for Rect { fn area(&self) -> i64 { self.w * self.h } }
"""


def test_vec_literal_of_trait_objects():
    source = (
        SHAPES
        + """
fn main(n: i64) -> i64 {
    let v: Vec<Box<dyn Shape>> = vec![
        Box::new(Sq { s: 2 }),
        Box::new(Rect { w: 2, h: 3 }),
    ];
    v[0].area() * 100 + v[1].area()
}
"""
    )
    assert _python(source)["main"](0) == 406


def test_push_into_a_trait_object_vec():
    source = (
        SHAPES
        + """
fn main(n: i64) -> i64 {
    let mut v: Vec<Box<dyn Shape>> = vec![Box::new(Sq { s: 2 })];
    v.push(Box::new(Rect { w: 3, h: 3 }));
    v[0].area() * 100 + v[1].area()
}
"""
    )
    assert _python(source)["main"](0) == 409


def test_push_inside_a_borrowed_vec_parameter():
    source = (
        SHAPES
        + """
fn add(v: &mut Vec<Box<dyn Shape>>, b: Box<dyn Shape>) -> i64 {
    v.push(b);
    v[0].area() + v[1].area()
}
fn main(n: i64) -> i64 {
    let mut v: Vec<Box<dyn Shape>> = vec![Box::new(Sq { s: 2 })];
    add(&mut v, Box::new(Rect { w: 3, h: 4 }))
}
"""
    )
    assert _python(source)["main"](0) == 16


def test_iterating_a_trait_object_vec():
    source = (
        SHAPES
        + """
fn main(n: i64) -> i64 {
    let v: Vec<Box<dyn Shape>> = vec![
        Box::new(Sq { s: 2 }),
        Box::new(Sq { s: 3 }),
    ];
    let mut total: i64 = 0;
    for b in &v { total = total + b.area(); }
    total
}
"""
    )
    assert _python(source)["main"](0) == 13


def test_struct_field_holds_a_trait_object():
    source = (
        SHAPES
        + """
struct Holder { item: Box<dyn Shape>, tag: i64 }
fn main(n: i64) -> i64 {
    let h: Holder = Holder { item: Box::new(Rect { w: 2, h: 5 }), tag: 7 };
    h.item.area() + h.tag
}
"""
    )
    assert _python(source)["main"](0) == 17


def test_struct_field_trait_object_names_a_missing_impl():
    source = """
trait Shape { fn area(&self) -> i64; }
struct Dot { }
impl Shape for Dot { }
struct Holder { item: Box<dyn Shape> }
fn main(n: i64) -> i64 {
    let h: Holder = Holder { item: Box::new(Dot { }) };
    h.item.area()
}
"""
    with pytest.raises(NotImplementedError, match="Shape::area"):
        _python(source)["main"](0)


def test_element_assignment_boxes_the_new_value():
    source = (
        SHAPES
        + """
fn main(n: i64) -> i64 {
    let mut v: Vec<Box<dyn Shape>> = vec![Box::new(Sq { s: 2 })];
    v[0] = Box::new(Rect { w: 3, h: 3 });
    v[0].area()
}
"""
    )
    assert _python(source)["main"](0) == 9


def test_enum_payload_holds_a_trait_object():
    source = (
        SHAPES
        + """
enum Held { Item(Box<dyn Shape>), Empty }
fn main(n: i64) -> i64 {
    let h: Held = Held::Item(Box::new(Rect { w: 2, h: 5 }));
    match h { Held::Item(x) => x.area(), _ => 0 }
}
"""
    )
    assert _python(source)["main"](0) == 10


def test_enum_payload_names_a_missing_impl():
    source = """
trait Shape { fn area(&self) -> i64; }
struct Dot { }
impl Shape for Dot { }
enum Held { Item(Box<dyn Shape>) }
fn main(n: i64) -> i64 {
    let h: Held = Held::Item(Box::new(Dot { }));
    match h { Held::Item(x) => x.area(), _ => 0 }
}
"""
    with pytest.raises(NotImplementedError, match="Shape::area"):
        _python(source)["main"](0)
