"""Tier 3, first slice: the collection and pattern surfaces that lied.

Three shapes checked and then failed, or did not parse at all:

* `iter().count()` – `count` was missing from the method registry and from the
  lowering, so the call fell through to the receiver and Python ran
  `list_iterator.count()`, which takes an argument. The program compiled and
  then died.
* `flat_map(f)` – same gap, with `flat_map` missing from both places.
* `BTreeSet` – `BTreeSet::new()` lowered to a bare `new()`, the same shape that
  `Vec::new` had. `HashSet` worked, so the ordered set had no reason to fail.
* `[first, ..rest]` – the parser returned a bare `PatRest` for `..` and never
  consumed the name, so the tail could not be bound. The backends already knew
  `PatBinding(inner=PatRest)`.
"""

from __future__ import annotations

import pytest

from backends import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _run(source: str) -> None:
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))
    namespace["main"]()


COUNT = """
fn main() {
    let v: Vec<i64> = vec![1, 2, 3];
    print(v.iter().count());
}
"""

COUNT_AFTER_FILTER = """
fn main() {
    let v: Vec<i64> = vec![1, 2, 3];
    print(v.iter().filter(|x| *x > 1).count());
}
"""

FLAT_MAP = """
fn main() {
    let v: Vec<i64> = vec![1, 2];
    let out: Vec<i64> = v.iter().flat_map(|x| vec![*x, *x]).collect();
    print(out.len());
    print(out[3]);
}
"""

BTREE_SET = """
use std::collections::BTreeSet;

fn main() {
    let mut s = BTreeSet::new();
    s.insert(1);
    s.insert(2);
    s.insert(1);
    print(s.len());
    print(s.contains(2));
    s.remove(1);
    print(s.len());
}
"""

REST_PATTERN = """
fn main() {
    let a: [i64; 3] = [1, 2, 3];
    match a {
        [first, ..rest] => {
            print(first);
            print(rest.len());
            print(rest[1]);
        }
        _ => { print(0); }
    }
}
"""

ANONYMOUS_REST = """
fn main() {
    let a: [i64; 2] = [4, 5];
    match a {
        [x, ..] => { print(x); }
        _ => { print(0); }
    }
}
"""

DOUBLE_REST = """
fn main() {
    let a: [i64; 3] = [1, 2, 3];
    match a {
        [..start, ..end] => { print(1); }
        _ => { print(0); }
    }
}
"""


def test_count_reaches_the_iterator_not_the_receiver(
    capsys: pytest.CaptureFixture,
) -> None:
    _run(COUNT)
    assert capsys.readouterr().out.strip() == "3"


def test_count_after_filter_counts_the_survivors(capsys: pytest.CaptureFixture) -> None:
    _run(COUNT_AFTER_FILTER)
    assert capsys.readouterr().out.strip() == "2"


def test_flat_map_flattens_one_level(capsys: pytest.CaptureFixture) -> None:
    _run(FLAT_MAP)
    assert capsys.readouterr().out.split() == ["4", "2"]


def test_btree_set_behaves_like_the_hash_set(capsys: pytest.CaptureFixture) -> None:
    _run(BTREE_SET)
    assert capsys.readouterr().out.split() == ["2", "True", "1"]


def test_a_named_rest_binds_the_tail(capsys: pytest.CaptureFixture) -> None:
    _run(REST_PATTERN)
    assert capsys.readouterr().out.split() == ["1", "2", "3"]


def test_an_anonymous_rest_still_works(capsys: pytest.CaptureFixture) -> None:
    _run(ANONYMOUS_REST)
    assert capsys.readouterr().out.strip() == "4"


def test_two_rests_in_one_slice_pattern_are_refused() -> None:
    from compiler.core.parser import ParseError

    with pytest.raises(ParseError) as caught:
        parse(lex(DOUBLE_REST))
    assert "only one rest" in str(caught.value)
