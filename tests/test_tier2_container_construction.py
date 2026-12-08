"""`Vec::new()` must lower to an empty list, not to a bare `new()`.

`Vec<T>` is a Python list on that lane, and both `HashMap::new` and
`HashSet::new` already had a lowering branch while `Vec::new` did not: the call
reached the generic path as `new()`, which nothing defines, so the program
failed at run time with `name 'new' is not defined` instead of compiling.
"""

from __future__ import annotations

from backends import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _run(source: str) -> dict[str, object]:
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))
    namespace["main"]()
    return namespace


def test_vec_new_is_an_empty_list() -> None:
    _run(
        """
fn main() {
    let mut v: Vec<i64> = Vec::new();
    v.push(2);
    print(v.len());
}
"""
    )


def test_vec_with_capacity_is_also_empty() -> None:
    _run(
        """
fn main() {
    let v: Vec<i64> = Vec::with_capacity(4);
    print(v.len());
}
"""
    )
