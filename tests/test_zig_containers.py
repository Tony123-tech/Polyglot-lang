"""Container, enum-payload and string coverage for the Zig backend.

Every test compiles the program with the real Zig toolchain and runs the
resulting C-ABI library through ``ctypes``; none of them inspect emitted text.
"""

import shutil

import pytest

from compiler.core.lexer import lex
from compiler.core.parser import parse
from zig import compile_zig

pytestmark = pytest.mark.skipif(
    shutil.which("zig") is None, reason="zig toolchain not installed"
)


def _run(src: str):
    return compile_zig(parse(lex(src)))


def test_zig_vec_push_len_and_index():
    src = """
    fn main() -> i64 {
        let mut v: Vec<i64> = Vec::new();
        v.push(10);
        v.push(20);
        let mut i: i64 = 0;
        let mut s: i64 = 0;
        while i < v.len() {
            s += v[i];
            i += 1;
        }
        s
    }
    """
    ns = _run(src)
    assert ns["main"]() == 30


def test_zig_vec_grows_past_initial_capacity():
    src = """
    fn main() -> i64 {
        let mut v: Vec<i64> = Vec::new();
        let mut i: i64 = 0;
        while i < 100 {
            v.push(i);
            i += 1;
        }
        let mut total: i64 = 0;
        for x in v {
            total += x;
        }
        total
    }
    """
    ns = _run(src)
    assert ns["main"]() == sum(range(100))
    assert ns["main"]() == 4950


def test_zig_vec_structural_methods():
    src = """
    fn main() -> i64 {
        let mut v: Vec<i64> = Vec::new();
        v.push(5); v.push(3); v.push(9);
        v.sort();
        let a = v[0];
        v.insert(1, 7);
        let b = v[1];
        let c = v.remove(0);
        v.swap(0, 1);
        let d = v[0];
        v.rotate_left(1);
        let e = v[0];
        let f = v.len();
        a * 1000 + b * 100 + c * 10 + d + e + f
    }
    """
    ns = _run(src)
    assert ns["main"]() == 3745


def test_zig_vec_pop_first_last_return_optionals():
    src = """
    fn pick(o: Option<i64>) -> i64 {
        match o { Some(x) => x, None => 0 }
    }
    fn main() -> i64 {
        let mut v: Vec<i64> = Vec::new();
        v.push(4);
        v.push(8);
        let p = v.pop();
        let f = v.first();
        let l = v.last();
        pick(p) + pick(f) + pick(l)
    }
    """
    ns = _run(src)
    # pop removes 8, leaving [4]: first and last are both 4.
    assert ns["main"]() == 16


def test_zig_vec_contains_clear_truncate():
    src = """
    fn main() -> i64 {
        let mut v: Vec<i64> = Vec::new();
        v.push(1); v.push(2);
        let has = if v.contains(2) { 1 } else { 0 };
        v.truncate(1);
        let kept = v.len();
        v.clear();
        has * 100 + kept * 10 + v.len()
    }
    """
    ns = _run(src)
    assert ns["main"]() == 110


def test_zig_vec_index_assignment_writes_through():
    src = """
    fn main() -> i64 {
        let mut v: Vec<i64> = Vec::new();
        v.push(1); v.push(2);
        v[0] = 10;
        v[0] + v[1]
    }
    """
    ns = _run(src)
    assert ns["main"]() == 12


def test_zig_vec_of_structs():
    src = """
    struct P { x: i64 }
    fn main() -> i64 {
        let mut v: Vec<P> = Vec::new();
        v.push(P { x: 5 });
        v.push(P { x: 7 });
        v[0].x + v[1].x
    }
    """
    ns = _run(src)
    assert ns["main"]() == 12


def test_zig_nested_vec_indexes():
    src = """
    fn main() -> i64 {
        let mut outer: Vec<Vec<i64>> = Vec::new();
        let mut a: Vec<i64> = Vec::new();
        a.push(1); a.push(2);
        outer.push(a);
        outer[0][1]
    }
    """
    ns = _run(src)
    assert ns["main"]() == 2


def test_zig_vec_local_scope_runs_deinit_per_iteration():
    src = """
    fn main() -> i64 {
        let mut total: i64 = 0;
        let mut k: i64 = 0;
        while k < 3 {
            let mut v: Vec<i64> = Vec::new();
            v.push(k);
            total += v[0];
            k += 1;
        }
        total
    }
    """
    ns = _run(src)
    assert ns["main"]() == 3


def test_zig_vec_returned_from_function_is_not_destroyed():
    src = """
    fn build() -> Vec<i64> {
        let mut v: Vec<i64> = Vec::new();
        v.push(1);
        v.push(2);
        v
    }
    fn main() -> i64 {
        let v = build();
        v[0] + v[1]
    }
    """
    ns = _run(src)
    assert ns["main"]() == 3


def test_zig_enum_payload_single_and_multi_field():
    src = """
    enum Shape { Square(i64), Rect(i64, i64), Empty }
    fn area(s: Shape) -> i64 {
        match s {
            Shape::Square(a) => a * a,
            Shape::Rect(w, h) => w * h,
            Shape::Empty => 0,
        }
    }
    fn main() -> i64 { area(Shape::Rect(3, 4)) + area(Shape::Square(5)) + area(Shape::Empty) }
    """
    ns = _run(src)
    assert ns["main"]() == 37


def test_zig_enum_payload_inside_vec():
    src = """
    enum Op { Add(i64), Mul(i64) }
    fn apply(op: Op, seed: i64) -> i64 {
        match op {
            Op::Add(v) => seed + v,
            Op::Mul(v) => seed * v,
        }
    }
    fn main() -> i64 {
        let mut ops: Vec<Op> = Vec::new();
        ops.push(Op::Add(3));
        ops.push(Op::Mul(2));
        apply(ops[0], 5) + apply(ops[1], 5)
    }
    """
    ns = _run(src)
    assert ns["main"]() == 18


def test_zig_string_concat_and_compare():
    src = """
    fn main() -> i64 {
        let a = "ab";
        let b = "cd";
        let c = a + b;
        let equal = if c == "abcd" { 1 } else { 0 };
        let shorter = if a < c { 1 } else { 0 };
        equal * 10 + shorter
    }
    """
    ns = _run(src)
    assert ns["main"]() == 11


def test_zig_generic_function_gets_type_arguments():
    src = """
    fn id<T>(x: T) -> T { x }
    fn twice<T>(x: T) -> T { id(x) + id(x) }
    fn main() -> i64 { twice(5) }
    """
    ns = _run(src)
    assert ns["main"]() == 10


def test_zig_capture_free_closure_lifts_to_function():
    src = """
    fn main() -> i64 {
        let add = |a: i64, b: i64| a + b;
        let neg = |x: i64| { if x > 0 { 0 - x } else { x } };
        add(2, 3) + neg(4)
    }
    """
    ns = _run(src)
    assert ns["main"]() == 1


def test_zig_closure_capture_is_rejected_by_name():
    from compiler.frontend.errors import PolyglotError
    from zig import compile_zig

    src = """
    fn main() -> i64 {
        let k = 3;
        let f = |x: i64| x * k;
        f(2)
    }
    """
    with pytest.raises(PolyglotError) as error:
        compile_zig(parse(lex(src)))
    assert error.value.code == "E008"
    assert "k" in str(error.value)


def test_zig_box_dyn_dispatches_per_concrete_type():
    src = """
    trait Area { fn area(self) -> i64; }
    struct Sq { s: i64 }
    struct Rect { w: i64, h: i64 }
    impl Area for Sq { fn area(self) -> i64 { self.s * self.s } }
    impl Area for Rect { fn area(self) -> i64 { self.w * self.h } }
    fn main() -> i64 {
        let a: Box<dyn Area> = Box::new(Sq { s: 3 });
        let r: Box<dyn Area> = Box::new(Rect { w: 2, h: 5 });
        a.area() + r.area()
    }
    """
    assert _run(src)["main"]() == 19


def test_zig_box_dyn_takes_value_arguments():
    src = """
    trait Shift { fn shift(self, by: i64) -> i64; }
    struct Base { v: i64 }
    impl Shift for Base { fn shift(self, by: i64) -> i64 { self.v + by } }
    fn main() -> i64 {
        let b: Box<dyn Shift> = Box::new(Base { v: 4 });
        b.shift(6)
    }
    """
    assert _run(src)["main"]() == 10


def test_zig_slice_pattern_matches_length():
    src = """
    fn main() -> i64 {
        let mut v: Vec<i64> = Vec::new();
        v.push(1);
        v.push(2);
        let mut out = 0;
        match v { [a, b] => { out = a + b; }, [a] => { out = a; }, _ => { out = 0 - 1; } }
        out
    }
    """
    assert _run(src)["main"]() == 3


def test_zig_slice_pattern_with_rest():
    src = """
    fn main() -> i64 {
        let mut v: Vec<i64> = Vec::new();
        v.push(7);
        v.push(1);
        v.push(2);
        match v { [head, ..] => head * 10, _ => 0 }
    }
    """
    assert _run(src)["main"]() == 70


def test_zig_slice_pattern_on_nested_vector():
    src = """
    fn main() -> i64 {
        let mut rows: Vec<Vec<i64>> = Vec::new();
        let mut row: Vec<i64> = Vec::new();
        row.push(4);
        row.push(5);
        rows.push(row);
        match rows[0] { [a, b] => a * 10 + b, _ => 0 }
    }
    """
    assert _run(src)["main"]() == 45


def test_zig_an_unannotated_vec_literal_is_a_vector():
    """`vec![1, 2, 3]` used to be typed `i64`, so `for` emitted a tuple loop."""
    src = """
    fn main() -> i64 {
        let v = vec![1, 2, 3];
        let mut total = 0;
        for x in v {
            total = total + x;
        }
        total
    }
    """
    assert _run(src)["main"]() == 6


def test_zig_an_array_annotation_keeps_the_array_shape():
    src = """
    fn main() -> i64 {
        let a: [i64; 3] = [4, 5, 6];
        a[0] + a[2]
    }
    """
    assert _run(src)["main"]() == 10


def test_zig_unused_parameters_and_a_name_that_collides_with_a_prelude():
    """Zig rejects an unused parameter and a shadowed container declaration.

    The prelude's `PolyVec.truncate` names its argument `keep_len` rather than
    `keep`, so a user function called `keep` no longer makes the generated
    module fail to compile, and an unused parameter is emitted as `_`.
    """
    src = """
    fn keep(unused: i64, also_unused: bool) -> i64 {
        7
    }

    fn main() -> i64 {
        keep(1, true)
    }
    """
    ns = _run(src)
    assert ns["main"]() == 7


def test_zig_print_fills_format_holes(capfd):
    """`{}` used to reach Zig verbatim, and every argument followed the format."""
    src = """
    fn main() -> i64 {
        let a = 5;
        let b = 6;
        println!("{} {}", a, b);
        println!("sum={}", a + b);
        0
    }
    """
    assert _run(src)["main"]() == 0
    captured = capfd.readouterr()
    # `println!` writes to fd 1 like the python lane's `print`, not to stderr
    # through the debug printer.
    assert captured.out.splitlines() == ["5 6", "sum=11"]
