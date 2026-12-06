"""`Pin<T>`: one place rule, enforced once, obeyed by both backends.

A pin in this language means what `Pin<Box<T>>` means in Rust: the wrapper is
an ordinary owned value that may be moved, and the value inside is a place that
may be read when it is `Copy` and may not be moved out. The rule lives in the
shared move checker, so the Python backend and the native backend reject the
same program with the same five-line E009 instead of one of them discovering it
as an `AttributeError` at run time.
"""

from __future__ import annotations

import pathlib

import pytest

from backends import get_backend
from backends.move_check import MoveError, check_moves
from backends.python.translator import PythonBackend
from backends.rust.compiler import NativeBackend
from compiler.core.lexer import lex
from compiler.core.parser import parse

# Caches belong under build/, next to every other artifact this repo writes.
_BUILD = pathlib.Path(__file__).resolve().parents[1] / "build"
_BUILD.mkdir(parents=True, exist_ok=True)

# (name, source, expected value of main)
ALLOWED = [
    (
        "copy_deref_reads_the_value",
        """
fn main() -> i64 {
    let p: Pin<i64> = Pin::new(7);
    *p + 1
}
""",
        8,
    ),
    (
        "the_wrapper_moves_like_any_owned_value",
        """
fn main() -> i64 {
    let p: Pin<String> = Pin::new(String::from("abc"));
    let q = p;
    if q.len() == 3 { 0 } else { -1 }
}
""",
        0,
    ),
    (
        "a_copy_value_reads_through_a_reference",
        """
fn main() -> i64 {
    let p: Pin<i64> = Pin::new(42);
    let r: &i64 = &*p;
    *r
}
""",
        42,
    ),
]

# (name, source, headline, line)
REJECTED = [
    (
        "moving_out_of_a_pinned_string",
        """
fn main() -> i64 {
    let p: Pin<String> = Pin::new(String::from("abc"));
    let s = *p;
    s.len() as i64
}
""",
        "cannot move out of pinned value: `p`",
        4,
    ),
    (
        "mutable_access_to_a_pinned_value",
        """
fn main() -> i64 {
    let mut p: Pin<String> = Pin::new(String::from("abc"));
    let r = &mut *p;
    0
}
""",
        "cannot borrow the pinned value `p` mutably",
        4,
    ),
]


def _program(source: str):
    return parse(lex(source))


@pytest.mark.parametrize(
    "name,source,expected", ALLOWED, ids=[case[0] for case in ALLOWED]
)
def test_allowed_pin_programs_run_on_python(
    name: str, source: str, expected: int
) -> None:
    namespace = PythonBackend(trusted=True).compile(_program(source))
    assert namespace["main"]() == expected


@pytest.mark.parametrize(
    "name,source,expected", ALLOWED, ids=[case[0] for case in ALLOWED]
)
def test_allowed_pin_programs_pass_the_shared_check(
    name: str, source: str, expected: int
) -> None:
    check_moves(_program(source))


@pytest.mark.native
@pytest.mark.slow
@pytest.mark.parametrize(
    "name,source,expected", ALLOWED, ids=[case[0] for case in ALLOWED]
)
def test_allowed_pin_programs_build_and_run_natively(
    name: str, source: str, expected: int
) -> None:
    namespace = NativeBackend(cache_dir=_BUILD / "pin-native").compile(_program(source))
    assert namespace["main"]() == expected


@pytest.mark.parametrize(
    "name,source,headline,line", REJECTED, ids=[case[0] for case in REJECTED]
)
def test_both_backends_reject_with_the_same_e009(
    name: str, source: str, headline: str, line: int
) -> None:
    program = _program(source)

    with pytest.raises(MoveError) as python_error:
        PythonBackend(trusted=True).compile(program)

    with pytest.raises(MoveError) as native_error:
        NativeBackend(cache_dir=_BUILD / "pin-native").build(program)

    assert str(python_error.value) == str(native_error.value)
    assert str(python_error.value).splitlines()[0] == f"error[E009]: {headline}"
    assert python_error.value.line == line


def test_the_last_line_says_the_where_and_the_column() -> None:
    source = next(
        case[1] for case in REJECTED if case[0] == "moving_out_of_a_pinned_string"
    )
    with pytest.raises(MoveError) as error:
        check_moves(_program(source))
    assert str(error.value).splitlines()[-1].strip().startswith("at: line 4, column")


def test_the_other_three_backends_name_the_type_instead_of_emitting_it() -> None:
    """A type three backends cannot honour is refused by name, not half-emitted.

    The zig backend used to reach the register allocator and fail there with
    "Zig build-lib failed", which says nothing about the type; c99 and wasm
    already refused by name, and zig now does too.
    """
    program = _program("fn main() -> i64 { let p: Pin<i64> = Pin::new(7); *p }")
    for name in ("c99", "zig", "wasm"):
        with pytest.raises(Exception) as refusal:
            get_backend(name, trusted=True).compile(program)
        assert "Pin" in str(refusal.value)
        assert name in str(refusal.value)
