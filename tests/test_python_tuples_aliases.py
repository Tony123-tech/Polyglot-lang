"""Tuple fields and generic type aliases on the Python backend.

`pair.0` used to be a parse error because the field name was required to be an
identifier, and `type Pair<T> = (T, T)` was expanded without substituting `T`.
"""

import ast

from backends.python.translator import Translator
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_c99_backend import _python


def test_tuple_field_read():
    source = """
fn main(n: i64) -> i64 {
    let p: (i64, i64) = (n, 2);
    p.0 + p.1
}
"""
    assert _python(source)["main"](3) == 5


def test_nested_tuple_field_read():
    source = """
fn main(n: i64) -> i64 {
    let q: ((i64, i64), i64) = ((n, 4), 3);
    q.0.1 + q.1
}
"""
    assert _python(source)["main"](2) == 7


def test_mutable_tuple_field_write():
    source = """
fn main(n: i64) -> i64 {
    let mut p: (i64, i64) = (n, 2);
    p.0 = 7;
    p.0 * 10 + p.1
}
"""
    assert _python(source)["main"](3) == 72


def test_tuple_field_write_through_an_alias():
    source = """
type Pair<T> = (T, T);
fn main(n: i64) -> i64 {
    let mut p: Pair<i64> = (n, 2);
    p.1 = 5;
    p.0 * 10 + p.1
}
"""
    assert _python(source)["main"](3) == 35


def test_generic_alias_substitutes_its_parameter():
    source = """
type Pair<T> = (T, T);
type Quad<T> = (Pair<T>, Pair<T>);
fn main(n: i64) -> i64 {
    let q: Quad<i64> = ((n, 1), (2, 3));
    q.0.1 + q.1.0
}
"""
    assert _python(source)["main"](3) == 3


def test_generic_alias_over_an_array():
    source = """
type Blk<T> = [T; 3];
fn main(n: i64) -> i64 {
    let a: Blk<i64> = [n, 1, 2];
    a[0] + a[2]
}
"""
    assert _python(source)["main"](3) == 5


def test_alias_substitution_is_visible_in_the_annotation():
    source = """
type Pair<T> = (T, T);
fn take(p: Pair<i64>) -> i64 { p.0 + p.1 }
fn main(n: i64) -> i64 { take((n, 2)) }
"""
    module = Translator().translate_program(parse(lex(source)))
    text = ast.unparse(module)
    assert "def take(p: (int, int)) -> int:" in text
