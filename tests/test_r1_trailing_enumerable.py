"""R1-2: trailing blocks, the eight Enumerable methods, and `&.method`."""

from __future__ import annotations

import contextlib
import io

import pytest

from backends.errors import CallableArgError
from backends.registry import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse


def run(source: str) -> list[str]:
    ns = get_backend("python", trusted=True).compile(parse(lex(source)))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        ns["main"]()
    return [line for line in out.getvalue().splitlines() if line.strip()]


def test_a_trailing_block_matches_the_closure_form() -> None:
    assert run(
        """
fn main() {
    let xs = [1, 2, 3];
    println!("{:?}", xs.map { |x| x * 2 });
    println!("{:?}", xs.filter { |x| x > 1 });
}
"""
    ) == ["[2, 4, 6]", "[2, 3]"]


def test_a_trailing_block_is_the_last_argument() -> None:
    assert run(
        """
fn fold<T: Fn(i64, i64) -> i64>(xs: Vec<i64>, start: i64, step: T) -> i64 {
    let mut acc = start;
    for x in xs {
        acc = step(acc, x);
    }
    acc
}

fn main() {
    println!("{}", fold([1, 2, 3], 0, |a, b| a + b));
}
"""
    ) == ["6"]


def test_each_slice_and_each_cons_group_the_sequence() -> None:
    assert run(
        """
fn main() {
    println!("{:?}", [1, 2, 3, 4, 5].each_slice(2));
    println!("{:?}", [1, 2, 3, 4, 5].each_cons(2));
}
"""
    ) == ["[[1, 2], [3, 4], [5]]", "[[1, 2], [2, 3], [3, 4], [4, 5]]"]


def test_group_by_tally_and_chunk_while() -> None:
    assert run(
        """
fn main() {
    println!("{:?}", [1, 2, 3, 4, 5].tally());
    println!("{:?}", [1, 2, 3, 4, 5].chunk_while { |a, b| b == a + 1 });
    println!("{:?}", [1, 2, 3, 4].group_by { |x| x % 2 });
}
"""
    ) == [
        "{1: 1, 2: 1, 3: 1, 4: 1, 5: 1}",
        "[[1, 2, 3, 4, 5]]",
        "{1: [1, 3], 0: [2, 4]}",
    ]


def test_drop_while_interleave_and_to_sorted() -> None:
    assert run(
        """
fn main() {
    println!("{:?}", [5, 1, 2, 3].drop_while { |x| x > 3 });
    println!("{:?}", [1, 2, 3].interleave([9]));
    println!("{:?}", [5, 1, 3, 2, 4].to_sorted());
}
"""
    ) == ["[1, 2, 3]", "[1, 9, 2, 3]", "[1, 2, 3, 4, 5]"]


def test_a_non_positive_group_size_is_refused() -> None:
    for call in ("[1, 2].each_cons(0)", "[1, 2].each_slice(0)"):
        with pytest.raises(CallableArgError) as raised:
            get_backend("python", trusted=True).compile(
                parse(lex(f'fn main() {{ println!("{{:?}}", {call}); }}'))
            )
        assert raised.value.code == "E015"


def test_method_reference_becomes_a_closure() -> None:
    assert run(
        """
fn main() {
    let ss = ["ab", "cde"];
    println!("{:?}", ss.map(&.len));
}
"""
    ) == ["[2, 3]"]


def test_native_lane_refuses_the_python_only_methods_by_name() -> None:
    from backends.errors import UnsupportedNativePatternError
    from backends.rust.codegen import RustCodegen

    with pytest.raises(UnsupportedNativePatternError) as raised:
        RustCodegen().generate(
            parse(lex('fn main() { println!("{:?}", [1, 2].tally()); }'))
        )
    assert "tally" in str(raised.value)


def test_sort_is_in_place_and_answers_nothing() -> None:
    """14.4 keeps `sort` as the in-place member; `to_sorted` is the copy."""
    assert run(
        """
fn main() {
    let mut xs = [3, 1, 2];
    let answer = xs.sort();
    println!("{:?}", xs);
    println!("{:?}", answer);
}
"""
    ) == ["[1, 2, 3]", "None"]


def test_interleave_keeps_the_longer_tails() -> None:
    """The longer input finishes the alternation, as 14.4 now says."""
    assert run(
        """
fn main() {
    let a = [1, 2, 3];
    let b = [4];
    println!("{:?}", a.interleave(b));
}
"""
    ) == ["[1, 4, 2, 3]"]


def test_the_native_refusal_codes_are_e007() -> None:
    """SPEC 14.4 / 14.9 name the native lane's code, so a test has to read it.

    The refusal grew out of `UnsupportedNativePatternError` (E007, "stable Rust
    cannot represent this"), not out of a missing lowering (E003, the code the
    c99 / zig / wasm / jit lanes raise). The spec said E003 for a while; these
    two assertions are what keeps the sentence honest.
    """
    from backends.errors import UnsupportedNativePatternError
    from backends.rust.codegen import RustCodegen

    for source, method in (
        ('fn main() { println!("{:?}", [1, 2].tally()); }', "tally"),
        ('fn main() { println!("{:?}", [1, 2].each_cons(2)); }', "each_cons"),
    ):
        with pytest.raises(UnsupportedNativePatternError) as raised:
            RustCodegen().generate(parse(lex(source)))
        assert raised.value.code == "E007", method
        assert method in str(raised.value)

    with pytest.raises(UnsupportedNativePatternError) as raised:
        RustCodegen().generate(
            parse(
                lex(
                    """
struct S { xs: Vec<i64> }

fn main() {
    let s: Option<S> = Option::None;
    let r = s?.xs?[0];
}
"""
                )
            )
        )
    assert raised.value.code == "E007"
    assert "?[i]" in str(raised.value)
