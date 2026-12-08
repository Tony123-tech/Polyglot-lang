"""Batch A: `try`, `const fn`, tuple rest, `VecDeque`, and the derive check.

Five surfaces, each of which either did not parse, bound the wrong value, or
failed at run time with no source position:

* `try { .. }` – `return` inside a block expression is not a value, so the
  whole shape was `E003 unsupported statement in block expression`. It now
  lowers to a `Result`, and `?` inside it no longer leaves the outer function.
* `const fn` – `const` followed by `fn` did not parse. It now parses, and a
  call whose arguments are literals is folded at translation time, so the
  generated source contains the number instead of the call.
* `(a, ..rest)` – the tuple pattern was checked for an exact length and bound
  `rest` to `subject[1]`, a scalar. `rest.len()` then raised
  `object of type 'int' has no len()`. The rest slot is now a slice.
* `VecDeque` – `VecDeque::new()` was `E003 unknown name`.
* `#[derive(..)]` – the derive lowering already worked; what was missing was
  the refusal when a struct that never promised `Ord` or `Hash` is used in a
  place that needs one. That refusal is now `E001` at the expression.
"""

from __future__ import annotations

import ast

import pytest

from backends import get_backend
from backends.errors import TraitBoundError, UnsupportedNativePatternError
from backends.python.translator import Translator
from backends.rust.codegen import RustCodegen
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _run(source: str) -> None:
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))
    namespace["main"]()


def _python_source(source: str) -> str:
    program = Translator().translate_program(parse(lex(source)))
    return ast.unparse(program)


def _rust_source(source: str) -> str:
    return RustCodegen().generate(parse(lex(source)))


TRY_OK = """
fn half(n: i64) -> Result<i64, i64> {
    if n < 0 {
        Err(-1)
    } else {
        Ok(n / 2)
    }
}

fn both(a: i64, b: i64) -> Result<i64, i64> {
    try {
        let x = half(a)?;
        let y = half(b)?;
        Ok(x + y)
    }
}

fn main() {
    match both(4, 6) {
        Ok(v) => print(v),
        Err(e) => print(e),
    }
}
"""

TRY_ERR = """
fn half(n: i64) -> Result<i64, i64> {
    if n < 0 {
        Err(-1)
    } else {
        Ok(n / 2)
    }
}

fn both(a: i64, b: i64) -> Result<i64, i64> {
    try {
        let x = half(a)?;
        let y = half(b)?;
        Ok(x + y)
    }
}

fn main() {
    match both(-2, 6) {
        Ok(v) => print(v),
        Err(e) => print(e),
    }
}
"""

TRY_QUESTION_STAYS_IN_THE_BLOCK = """
fn fail() -> Result<i64, i64> {
    Err(7)
}

fn outer() -> i64 {
    let r: Result<i64, i64> = try { fail()? };
    match r {
        Ok(v) => v,
        Err(_) => 0,
    }
}

fn main() {
    print(outer());
}
"""

TRY_WITH_RETURN = """
fn main() {
    let r: Result<i64, i64> = try { return Ok(12); };
    print(1);
}
"""

CONST_FN = """
const fn square(n: i64) -> i64 {
    n * n
}

const fn double(n: i64) -> i64 {
    n + n
}

const fn four(n: i64) -> i64 {
    double(double(n))
}

fn main() {
    print(square(4));
    print(four(3));
}
"""

CONST_FN_NOT_LITERAL = """
const fn square(n: i64) -> i64 {
    n * n
}

fn main() {
    let v = 5;
    print(square(v));
    print(square(4));
}
"""

TUPLE_REST = """
fn main() {
    let t = (1, 2, 3);
    let (a, ..rest) = t;
    print(a);
    print(rest.len());
    print(rest);
}
"""

TUPLE_REST_MIDDLE = """
fn main() {
    let t = (1, 2, 3, 4);
    let (a, ..mid, d) = t;
    print(a);
    print(mid);
    print(d);
}
"""

VECDEQUE = """
use std::collections::VecDeque;

fn main() {
    let mut q: VecDeque<i64> = VecDeque::new();
    q.push_back(1);
    q.push_back(2);
    q.push_front(0);
    print(q.len());
    print(q.pop_front());
    print(q.pop_back());
    print(q.is_empty());
    q.clear();
    print(q.is_empty());
}
"""

VECDEQUE_ITER = """
use std::collections::VecDeque;

fn main() {
    let mut q: VecDeque<i64> = VecDeque::with_capacity(4);
    q.push_back(10);
    q.push_back(20);
    q.push_front(5);
    for x in q.iter() {
        print(x);
    }
}
"""

DERIVE_ORD = """
#[derive(Ord)]
struct P { v: i64 }

fn main() {
    let a = P { v: 1 };
    let b = P { v: 2 };
    print(a < b);
    print(a == b);
    print(a >= b);
}
"""

NO_ORD = """
struct P { v: i64 }

fn main() {
    let a = P { v: 1 };
    let b = P { v: 2 };
    print(a < b);
}
"""

MANUAL_ORD = """
struct P { v: i64 }

impl Ord for P {
    fn cmp(&self, other: &P) -> i64 {
        self.v - other.v
    }
}

fn main() {
    let a = P { v: 1 };
    let b = P { v: 2 };
    print(a < b);
}
"""

HASH_KEY = """
#[derive(PartialEq, Eq, Hash)]
struct K { x: i64 }

fn main() {
    let mut m: HashMap<K, i64> = HashMap::new();
    m.insert(K { x: 1 }, 10);
    m.insert(K { x: 1 }, 11);
    print(m.len());
}
"""

NO_HASH_KEY = """
struct K { x: i64 }

fn main() {
    let mut m: HashMap<K, i64> = HashMap::new();
    m.insert(K { x: 1 }, 10);
    print(m.len());
}
"""


# ---- try --------------------------------------------------------------------


def test_try_block_returns_ok(capsys: pytest.CaptureFixture) -> None:
    _run(TRY_OK)
    assert capsys.readouterr().out.strip() == "5"


def test_try_block_propagates_err(capsys: pytest.CaptureFixture) -> None:
    _run(TRY_ERR)
    assert capsys.readouterr().out.strip() == "-1"


def test_question_mark_inside_try_does_not_leave_the_function(
    capsys: pytest.CaptureFixture,
) -> None:
    _run(TRY_QUESTION_STAYS_IN_THE_BLOCK)
    assert capsys.readouterr().out.strip() == "0"


def test_return_inside_try_is_refused_by_name() -> None:
    with pytest.raises(Exception) as raised:
        get_backend("python", trusted=True).compile(parse(lex(TRY_WITH_RETURN)))
    message = str(raised.value)
    assert "try" in message
    assert "return" in message


# ---- const fn ---------------------------------------------------------------


def test_const_fn_call_with_literals_is_folded_into_the_source() -> None:
    generated = _python_source(CONST_FN)
    assert "square(4)" not in generated
    assert "16" in generated


def test_const_fn_nested_call_is_folded_into_the_source() -> None:
    generated = _python_source(CONST_FN)
    assert "four(3)" not in generated
    assert "12" in generated


def test_const_fn_still_runs(capsys: pytest.CaptureFixture) -> None:
    _run(CONST_FN)
    assert capsys.readouterr().out.split() == ["16", "12"]


def test_const_fn_with_a_non_literal_argument_is_not_folded(
    capsys: pytest.CaptureFixture,
) -> None:
    generated = _python_source(CONST_FN_NOT_LITERAL)
    assert "square(v)" in generated
    _run(CONST_FN_NOT_LITERAL)
    assert capsys.readouterr().out.split() == ["25", "16"]


# ---- tuple rest -------------------------------------------------------------


def test_tuple_rest_binds_the_tail_as_a_tuple(capsys: pytest.CaptureFixture) -> None:
    _run(TUPLE_REST)
    assert [line for line in capsys.readouterr().out.strip().splitlines()] == [
        "1",
        "2",
        "(2, 3)",
    ]


def test_tuple_rest_in_the_middle_binds_both_sides(
    capsys: pytest.CaptureFixture,
) -> None:
    _run(TUPLE_REST_MIDDLE)
    assert [line for line in capsys.readouterr().out.strip().splitlines()] == [
        "1",
        "(2, 3)",
        "4",
    ]


# ---- VecDeque ---------------------------------------------------------------


def test_vecdeque_end_operations_in_order(capsys: pytest.CaptureFixture) -> None:
    _run(VECDEQUE)
    assert capsys.readouterr().out.split() == [
        "3",
        "Some(0)",
        "Some(2)",
        "False",
        "True",
    ]


def test_vecdeque_iterates_from_the_front(capsys: pytest.CaptureFixture) -> None:
    _run(VECDEQUE_ITER)
    assert capsys.readouterr().out.split() == ["5", "10", "20"]


# ---- derive -----------------------------------------------------------------


def test_derived_ord_orders_by_field(capsys: pytest.CaptureFixture) -> None:
    _run(DERIVE_ORD)
    assert capsys.readouterr().out.split() == ["True", "False", "False"]


def test_ordering_a_struct_without_ord_is_e001() -> None:
    with pytest.raises(TraitBoundError) as raised:
        get_backend("python", trusted=True).compile(parse(lex(NO_ORD)))
    assert raised.value.code == "E001"
    assert "Ord" in str(raised.value)
    assert raised.value.line == 7


def test_a_written_ord_impl_is_refused_with_an_explanation() -> None:
    with pytest.raises(TraitBoundError) as raised:
        get_backend("python", trusted=True).compile(parse(lex(MANUAL_ORD)))
    assert "impl Ord" in str(raised.value)
    assert "#[derive(Ord)]" in str(raised.value)


def test_derived_hash_makes_a_struct_a_usable_key(
    capsys: pytest.CaptureFixture,
) -> None:
    _run(HASH_KEY)
    assert capsys.readouterr().out.strip() == "1"


def test_map_key_without_hash_is_e001() -> None:
    with pytest.raises(TraitBoundError) as raised:
        get_backend("python", trusted=True).compile(parse(lex(NO_HASH_KEY)))
    assert raised.value.code == "E001"
    assert "Hash" in str(raised.value)


# ---- cross-lane -------------------------------------------------------------


def test_native_lane_refuses_try_with_a_named_pattern_error() -> None:
    with pytest.raises(UnsupportedNativePatternError) as raised:
        _rust_source(TRY_OK)
    assert raised.value.code == "E007"
    assert "try" in str(raised.value)


def test_native_lane_keeps_const_fn_as_const_fn() -> None:
    generated = _rust_source(CONST_FN)
    assert "const fn square" in generated
    assert "const fn four" in generated


def test_native_lane_has_a_real_vecdeque() -> None:
    generated = _rust_source(VECDEQUE)
    assert "VecDeque::new()" in generated
    assert "push_front" in generated


def test_zig_lane_refuses_vecdeque_by_name() -> None:
    with pytest.raises(Exception) as raised:
        get_backend("zig", trusted=True).compile(parse(lex(VECDEQUE)))
    assert "VecDeque" in str(raised.value)


def test_wasm_lane_refuses_vecdeque_by_name() -> None:
    with pytest.raises(Exception) as raised:
        get_backend("wasm", trusted=True).compile(parse(lex(VECDEQUE)))
    assert "VecDeque" in str(raised.value)
