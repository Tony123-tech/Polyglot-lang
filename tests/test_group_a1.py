"""Group A batch 1: mutual termination, let destructuring, iterator while-let,
Result chains, and constant/box patterns."""

from __future__ import annotations

import pytest

from backends.registry import get_backend
from backends.rust.codegen import UnsupportedNativePatternError
from compiler.analysis.termination import TerminationError, check_program
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _run_py(source: str):
    return get_backend("python", trusted=True).compile(parse(lex(source)))["main"]()


def _run_native(source: str):
    from backends.rust.compiler import NativeBackend

    return NativeBackend().compile(parse(lex(source)))["main"]()


# -- item 1: mutual recursion with a shared measure ----------------------


def test_mutual_cycle_with_common_measure_passes():
    source = """
#[terminates]
fn even(n: i64) -> bool {
    if n > 0 { odd(n - 1) } else { true }
}

#[terminates]
fn odd(n: i64) -> bool {
    if n > 0 { even(n - 1) } else { false }
}

fn main() -> i64 { 0 }
"""
    assert check_program(parse(lex(source))) == {"even", "odd"}


def test_mutual_cycle_without_a_decrease_is_rejected():
    source = """
#[terminates]
fn a(n: i64) -> i64 {
    if n > 0 { b(n) } else { 0 }
}

#[terminates]
fn b(n: i64) -> i64 {
    a(n - 1)
}
"""
    with pytest.raises(TerminationError):
        check_program(parse(lex(source)))


# -- item 2: let destructuring ------------------------------------------


DESTRUCTURE_SOURCE = """
struct Point { x: i64, y: i64 }

fn main() -> i64 {
    let pair: (i64, i64) = (1, 2);
    let (a, b) = pair;
    let p: Point = Point { x: 3, y: 4 };
    let Point { x, y } = p;
    a + b + x + y
}
"""


def test_tuple_and_struct_let_patterns_bind_in_python():
    assert _run_py(DESTRUCTURE_SOURCE) == 10


@pytest.mark.native
def test_tuple_and_struct_let_patterns_bind_natively():
    assert _run_native(DESTRUCTURE_SOURCE) == 10


def test_destructuring_is_rejected_without_a_value():
    from backends.python.translator import TranslateError

    with pytest.raises(TranslateError):
        get_backend("python", trusted=True).compile(
            parse(lex("fn main() -> i64 { let (a, b): (i64, i64); 0 }\n"))
        )


# -- item 3: while let over an iterator ---------------------------------


WHILE_LET_SOURCE = """
fn main() -> i64 {
    let xs: Vec<i64> = vec![1, 2, 3];
    let it = xs.iter();
    let mut total: i64 = 0;
    while let Some(x) = it.next() {
        total = total + x;
    }
    total
}
"""


def test_while_let_drains_an_iterator_in_python():
    assert _run_py(WHILE_LET_SOURCE) == 6


@pytest.mark.native
def test_while_let_drains_an_iterator_natively():
    assert _run_native(WHILE_LET_SOURCE) == 6


def test_while_let_stops_on_an_empty_iterator():
    source = """
fn main() -> i64 {
    let xs: Vec<i64> = vec![];
    let it = xs.iter();
    let mut total: i64 = 0;
    while let Some(x) = it.next() {
        total = total + x;
    }
    total
}
"""
    assert _run_py(source) == 0


# -- item 4: Result chains keep the error value -------------------------


RESULT_CHAIN_SOURCE = """
fn parse(x: i64) -> Result<i64, String> {
    if x < 0 {
        Err("negative input".to_string())
    } else {
        Ok(x)
    }
}

fn main() -> i64 {
    let r: Result<i64, String> = parse(-1)
        .and_then(|v| Ok(v * 2))
        .or_else(|_| Ok(7));
    match r {
        Ok(v) => v,
        Err(_) => 0,
    }
}
"""


def test_result_chain_recovers_in_python():
    assert _run_py(RESULT_CHAIN_SOURCE) == 7


@pytest.mark.native
def test_result_chain_recovers_natively():
    assert _run_native(RESULT_CHAIN_SOURCE) == 7


def test_result_chain_keeps_the_error_message():
    source = """
fn main() -> i64 {
    let r: Result<i64, String> = Err("pain".to_string())
        .and_then(|v| Ok(v + 1));
    match r {
        Ok(_) => 0,
        Err(message) => message.len() as i64,
    }
}
"""
    assert _run_py(source) == 4


# -- item 5: constant and box patterns -----------------------------------


PAT_CONST_SOURCE = """
const LIMIT: i64 = 10;

fn main() -> i64 {
    let x: i64 = 10;
    match x {
        LIMIT => 1,
        _ => 0,
    }
}
"""


def test_constant_pattern_matches_in_python():
    assert _run_py(PAT_CONST_SOURCE) == 1


@pytest.mark.native
def test_constant_pattern_matches_natively():
    assert _run_native(PAT_CONST_SOURCE) == 1


def test_constant_pattern_misses_other_values():
    source = """
const LIMIT: i64 = 10;

fn main() -> i64 {
    let x: i64 = 11;
    match x {
        LIMIT => 1,
        _ => 0,
    }
}
"""
    assert _run_py(source) == 0


PAT_BOX_SOURCE = """
fn main() -> i64 {
    match 5 {
        box x => x,
        _ => 0,
    }
}
"""


def test_box_pattern_matches_in_python():
    assert _run_py(PAT_BOX_SOURCE) == 5


@pytest.mark.native
def test_box_pattern_is_a_documented_native_exemption():
    with pytest.raises(UnsupportedNativePatternError):
        _run_native(PAT_BOX_SOURCE)
