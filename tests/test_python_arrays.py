"""`[T; N]` annotations on the Python backend.

The annotation used to crash the move checker, which rendered the element type
from a field that `TypeArray` does not have.
"""

from tests.test_c99_backend import _python


def test_array_annotation_and_indexing():
    source = """
fn main(n: i64) -> i64 {
    let a: [i64; 3] = [n, 2, 3];
    a[0] + a[2]
}
"""
    assert _python(source)["main"](3) == 6


def test_repeat_array_initialiser():
    source = """
fn main(n: i64) -> i64 {
    let a: [i64; 3] = [0; 3];
    a[0] + a[1] + a[2]
}
"""
    assert _python(source)["main"](5) == 0


def test_array_in_a_struct_field():
    source = """
struct Block { cells: [i64; 3] }
fn main(n: i64) -> i64 {
    let b: Block = Block { cells: [n, 1, 1] };
    b.cells[0] + b.cells[2]
}
"""
    assert _python(source)["main"](4) == 5


def test_array_of_strings():
    source = """
fn main(n: i64) -> i64 {
    let a: [String; 2] = ["ab".to_string(), "cde".to_string()];
    a[0].len() + a[1].len()
}
"""
    assert _python(source)["main"](0) == 5


def test_array_element_read_of_a_copy_type_is_not_a_move():
    source = """
struct Sq { s: i64 }
fn main(n: i64) -> i64 {
    let a: [i64; 2] = [n, 1];
    let b: Sq = Sq { s: a[0] };
    a[1] + b.s
}
"""
    assert _python(source)["main"](2) == 3
