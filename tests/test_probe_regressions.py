"""Six defects found by probing the R1/R2 surfaces on `6b7911f`.

Each one shares the same shape: `polyglot check` returned 0 and said nothing, and
`polyglot run` then produced a wrong answer, a bare host exception, or a refusal
with the wrong error code. That is the failure mode the antibug rules exist to
prevent, so the cases live here rather than in a scratch file.

The markers are `strict=False` on purpose: fixing the defect turns these into
ordinary passes, and an unexpected pass while the record is open is not an error.
The records are in `NOTES.md`; `docs/bug-records.md` explains the format.
"""

from __future__ import annotations

import contextlib
import io

import pytest

from backends.registry import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse


def compile_source(source: str):
    return get_backend("python", trusted=True).compile(parse(lex(source)))


def run(source: str) -> list[str]:
    namespace = compile_source(source)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        namespace["main"]()
    return [line for line in out.getvalue().splitlines() if line.strip()]


# -- the six defects -----------------------------------------------------------


@pytest.mark.xfail(
    strict=False,
    reason="extend-method-unregistered: #[extend] is parsed but never registered",
)
def test_extend_method_is_callable():
    source = """
#[extend]
impl String {
    fn shout(&self) -> String {
        self.to_upper() + "!"
    }
}

fn main() -> i64 {
    let loud = "hello".shout();
    println!("{}", loud);
    0
}
"""
    assert run(source) == ["HELLO!"]


@pytest.mark.xfail(
    strict=False,
    reason="method-reference-not-callable: `&.m` lowers to the field value",
)
def test_method_reference_maps_fields():
    source = """
struct Point {
    x: i64,
}

fn main() -> i64 {
    let mut ps: Vec<Point> = Vec::new();
    ps.push(Point { x: 3 });
    ps.push(Point { x: 4 });
    let xs = ps.map(&.x);
    println!("{:?}", xs);
    0
}
"""
    assert run(source) == ["[3, 4]"]


@pytest.mark.xfail(
    strict=False,
    reason="guard-option-falls-through: a non-bool guard operand is accepted",
)
def test_guard_option_none_returns_early():
    source = """
struct Point {
    x: i64,
}

fn pick(p: Option<Point>) -> i64 {
    guard p else { return -1 };
    p.unwrap().x
}

fn main() -> i64 {
    println!("{}", pick(None));
    0
}
"""
    assert run(source) == ["-1"]


@pytest.mark.xfail(
    strict=False,
    reason="unit-as-conversion-refused: `as` between declared scales is E017",
)
def test_unit_as_conversion_is_accepted():
    source = """
unit s;
unit h;
unit m;
unit km;

fn speed(d: f64<m>, t: f64<s>) -> f64<m/s> {
    d / t
}

fn main() -> i64 {
    let d: f64<km> = 12.5;
    let t: f64<h> = 2.0;
    let v = speed(d as f64<m>, t as f64<s>);
    println!("{}", v);
    0
}
"""
    assert run(source)


@pytest.mark.xfail(
    strict=False,
    reason="question-in-scope-refused: `?` inside a scope is E003, not `let!` sugar",
)
def test_question_inside_scope_binds():
    source = """
fn one(n: i64) -> Result<i64, i64> { Ok(n) }

fn main() -> i64 {
    let r = result {
        let x = one(5)?;
        let y = one(6)?;
        return x * y;
    };
    r.unwrap()
}
"""
    assert run(source) == ["30"]


@pytest.mark.xfail(
    strict=False, reason="hex-suffix-wrong-code: `0x10_ms` is refused as E003, not E017"
)
def test_hex_unit_suffix_reports_units_code():
    source = "fn main() -> i64 { let t = 0x10_ms; 0 }\n"
    with pytest.raises(Exception) as exc_info:
        compile_source(source)
    assert "E017" in str(exc_info.value)


# -- controls: the same surfaces, already working -----------------------------


def test_scope_returns_the_bound_sum():
    source = """
fn one(n: i64) -> Result<i64, i64> {
    if n > 0 { Ok(n) } else { Err(0) }
}

fn main() -> i64 {
    let r = result {
        let! x = one(3);
        let! y = one(4);
        return x + y;
    };
    r.unwrap()
}
"""
    namespace = compile_source(source)
    assert namespace["main"]() == 7


def test_guard_on_a_bool_returns_early():
    source = """
fn check(n: i64) -> i64 {
    guard n > 0 else { return -1 };
    n
}

fn main() -> i64 {
    println!("{} {}", check(5), check(-5));
    0
}
"""
    assert run(source) == ["5 -1"]


def test_optional_chain_on_none_is_none():
    source = """
struct Point {
    x: i64,
}

fn main() -> i64 {
    let p: Option<Point> = None;
    let v = p?.x;
    if let Some(n) = v { println!("some {}", n); } else { println!("none"); }
    0
}
"""
    assert run(source) == ["none"]


def test_record_update_keeps_the_untouched_fields():
    source = """
struct Point {
    x: i64,
    y: i64,
}

fn main() -> i64 {
    let p = Point { x: 1, y: 2 };
    let q = p with { x: 10 } with { y: 20 };
    println!("{} {}", q.x, q.y);
    0
}
"""
    assert run(source) == ["10 20"]


def test_trailing_block_maps_the_collection():
    source = """
fn main() -> i64 {
    let mut values: Vec<i64> = Vec::new();
    values.push(1);
    values.push(2);
    values.push(3);
    let doubled = values.map { |v| v * 2 };
    println!("{:?}", doubled);
    0
}
"""
    assert run(source) == ["[2, 4, 6]"]
