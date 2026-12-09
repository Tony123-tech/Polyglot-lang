"""Python-lane spellings for associated constructors the host language lacks.

`String` lowers to `str` and `Vec` to `list`; neither host type has `new()`,
so each needs an explicit branch or the call reaches the generic path as a bare
`new()` and fails at run time with a NameError instead of a diagnostic. These
are the cases that class of bug reached.
"""

from __future__ import annotations

import contextlib
import io

from backends.registry import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse


def run(source: str) -> list[str]:
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        namespace["main"]()
    return [line for line in out.getvalue().splitlines() if line.strip()]


def test_string_new_is_an_empty_string_not_a_name_error() -> None:
    assert run(
        """
fn main() {
    let s: String = String::new();
    println!(s.len());
}
"""
    ) == ["0"]


def test_string_new_grows_through_the_plus_operator() -> None:
    assert run(
        """
fn main() {
    let mut s: String = String::new();
    s = s + "ab";
    s = s + "cde";
    println!(s);
    println!(s.len());
}
"""
    ) == ["abcde", "5"]


def test_vec_new_is_still_an_empty_vector() -> None:
    assert run(
        """
fn main() {
    let xs: Vec<i64> = Vec::new();
    println!(xs.len());
}
"""
    ) == ["0"]
