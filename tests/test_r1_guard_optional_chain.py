"""R1-1: `guard` and optional chaining `?.` / `?[` on the python lane."""

from __future__ import annotations

import contextlib
import io
from collections.abc import Iterator
from dataclasses import fields, is_dataclass
from typing import Any

import pytest

from backends.errors import (
    GuardError,
    OptionalChainMemberError,
    TryOnOptionError,
    UpdateExtensionError,
)
from backends.registry import get_backend
from backends.rust.codegen import RustCodegen
from compiler.core.ast_nodes import OptChain
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _walk(node: Any) -> Iterator[Any]:
    """Yield every node in the tree so a test can find one node by class."""
    yield node
    if not is_dataclass(node):
        return
    for field in fields(node):
        value = getattr(node, field.name)
        if isinstance(value, (list, tuple)):
            for item in value:
                if is_dataclass(item):
                    yield from _walk(item)
        elif is_dataclass(value):
            yield from _walk(value)


def _first_opt_chain(tree: Any) -> OptChain:
    for node in _walk(tree):
        if isinstance(node, OptChain):
            return node
    raise AssertionError("the program holds no optional chain")


def run(source: str) -> list[str]:
    """Compile on the python lane, call `main`, and return printed lines."""
    ns = get_backend("python", trusted=True).compile(parse(lex(source)))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        ns["main"]()
    return [line for line in out.getvalue().splitlines() if line.strip()]


STRUCTS = """
struct Inner { x: i64 }
struct Outer { inner: Inner }
"""


def test_guard_let_binds_the_unwrapped_value() -> None:
    assert run(
        STRUCTS
        + """
fn first(xs: Vec<i64>) -> i64 {
    guard let v = xs.first() else { return -1 };
    v
}

fn main() {
    println!("{}", first([7, 8]));
    let empty: Vec<i64> = [];
    println!("{}", first(empty));
}
"""
    ) == ["7", "-1"]


def test_guard_let_also_accepts_a_some_pattern() -> None:
    assert run(
        """
fn twice(o: Option<i64>) -> i64 {
    guard let Some(v) = o else { return 0 };
    v * 2
}

fn main() {
    println!("{}", twice(Option::Some(4)));
    println!("{}", twice(Option::None));
}
"""
    ) == ["8", "0"]


def test_guard_condition_returns_early() -> None:
    assert run(
        """
fn clamp(n: i64) -> i64 {
    guard n > 0 else { return 0 };
    n
}

fn main() {
    println!("{}", clamp(5));
    println!("{}", clamp(-3));
}
"""
    ) == ["5", "0"]


def test_guard_else_must_leave_the_scope() -> None:
    with pytest.raises(GuardError) as raised:
        get_backend("python", trusted=True).compile(
            parse(
                lex(
                    """
fn pick(o: Option<i64>) -> i64 {
    guard let v = o else { println!("missing"); };
    v
}

fn main() { println!("{}", pick(Option::Some(1))); }
"""
                )
            )
        )
    assert raised.value.code == "E014"
    assert "must return, break, continue or panic!" in str(raised.value)


def test_optional_chain_walks_fields_and_stops_at_none() -> None:
    assert run(
        STRUCTS
        + """
fn depth(w: Option<Outer>) -> Option<i64> {
    w?.inner?.x
}

fn main() {
    println!("{:?}", depth(Option::Some(Outer { inner: Inner { x: 7 } })));
    println!("{:?}", depth(Option::None));
}
"""
    ) == ["Option::Some(7)".replace("Option::Some(7)", "Some(7)"), "None"]


def test_optional_index_is_none_when_out_of_range() -> None:
    assert run(
        """
fn head(xs: Option<Vec<i64>>) -> Option<i64> {
    xs?[0]
}

fn main() {
    println!("{:?}", head(Option::Some([3, 4])));
    let empty: Option<Vec<i64>> = Option::Some([]);
    println!("{:?}", head(empty));
}
"""
    ) == ["Some(3)", "None"]


def test_optional_chain_mixes_field_and_index_steps() -> None:
    """`a?.xs?[i]`: the index is a step of the chain, not of the `Option`."""
    assert run(
        """
struct Holder { xs: Vec<i64>, name: String }

fn main() {
    let h: Option<Holder> = Option::Some(Holder { xs: [4, 5, 6], name: "h" });
    println!("{:?}", h?.xs?[1]);
    println!("{:?}", h?.xs?[9]);
    let none: Option<Holder> = Option::None;
    println!("{:?}", none?.xs?[1]);
}
"""
    ) == ["Some(5)", "None", "None"]


def test_optional_chain_method_step_runs_on_the_wrapped_value() -> None:
    """`a?.m(..)` calls `m` on the value inside the `Option`, or skips it."""
    assert run(
        """
struct Box { n: i64 }

impl Box {
    fn twice(self) -> i64 { self.n * 2 }
    fn plus(self, add: i64) -> i64 { self.n + add }
}

fn main() {
    let some: Option<Box> = Option::Some(Box { n: 21 });
    println!("{:?}", some?.twice());
    println!("{:?}", some?.plus(9));
    let none: Option<Box> = Option::None;
    println!("{:?}", none?.twice());
}
"""
    ) == ["Some(42)", "Some(30)", "None"]


def test_optional_chain_method_step_unwraps_an_option_result() -> None:
    """A method that answers `Option` hops like an `Option`-valued field."""
    assert run(
        """
struct Bag { xs: Vec<i64> }

impl Bag {
    fn head(self) -> Option<i64> { self.xs.first() }
}

fn main() {
    let full: Option<Bag> = Option::Some(Bag { xs: [8, 9] });
    println!("{:?}", full?.head());
    let empty: Option<Bag> = Option::Some(Bag { xs: [] });
    println!("{:?}", empty?.head());
}
"""
    ) == ["Some(8)", "None"]


def test_optional_chain_method_step_keeps_a_trailing_block() -> None:
    assert run(
        """
struct Box { n: i64 }

impl Box {
    fn apply(self, f: fn(i64) -> i64) -> i64 { f(self.n) }
}

fn main() {
    let some: Option<Box> = Option::Some(Box { n: 10 });
    println!("{:?}", some?.apply { |v| v + 1 });
    let none: Option<Box> = Option::None;
    println!("{:?}", none?.apply { |v| v + 1 });
}
"""
    ) == ["Some(11)", "None"]


def test_optional_chain_step_member_must_exist() -> None:
    """A misspelled step is a defect, not an absent value: it must not be `None`."""
    with pytest.raises(OptionalChainMemberError) as raised:
        run(
            """
struct Box { n: i64 }

fn main() {
    let some: Option<Box> = Option::Some(Box { n: 1 });
    println!("{:?}", some?.missing());
}
"""
        )
    assert raised.value.code == "E003"
    assert "`missing` is not a method on Box" in str(raised.value)


def _check_only(source: str) -> None:
    """Run the `check` pipeline: translate, never execute."""
    from backends.python.translator import Translator

    Translator().translate_program(parse(lex(source)))


def test_field_on_a_declared_struct_must_exist() -> None:
    """`p.missing` names a field no struct declares: E003 at check time."""
    from backends.errors import TranslateError

    with pytest.raises(TranslateError) as raised:
        _check_only(
            """
struct Point { x: i32 }

fn main() {
    let p: Point = Point { x: 1 };
    let r = p.missing;
}
"""
        )
    assert raised.value.code == "E003"
    assert "`Point` has no field `missing`" in str(raised.value)


def test_optional_chain_field_step_must_exist() -> None:
    """A misspelled `?.` field step is E003, never an `Option::None`."""
    from backends.errors import TranslateError

    with pytest.raises(TranslateError) as raised:
        _check_only(
            """
struct Point { x: i32 }

fn main() {
    let p: Option<Point> = Option::Some(Point { x: 1 });
    let r = p?.missing;
}
"""
        )
    assert raised.value.code == "E003"
    assert "`Point` has no field `missing`" in str(raised.value)


def test_optional_chain_field_step_reads_the_payload() -> None:
    """The declared field still reads, and `None` still short circuits."""
    assert run(
        """
struct Point { x: i32 }

fn main() {
    let p: Option<Point> = Option::Some(Point { x: 2 });
    println!("{:?}", p?.x);
    let none: Option<Point> = Option::None;
    println!("{:?}", none?.x);
}
"""
    ) == ["Some(2)", "None"]


def test_field_check_uses_the_parameter_type() -> None:
    """A parameter's `Option<T>` annotation names the payload too."""
    from backends.errors import TranslateError

    with pytest.raises(TranslateError) as raised:
        _check_only(
            """
struct Point { x: i32 }

fn grab(p: Option<Point>) -> Option<i32> {
    p?.missing
}

fn main() { }
"""
        )
    assert "`Point` has no field `missing`" in str(raised.value)


def test_field_check_reaches_a_nested_field() -> None:
    """The receiver's type comes from the outer struct's field table."""
    from backends.errors import TranslateError

    with pytest.raises(TranslateError) as raised:
        _check_only(
            """
struct Inner { y: i32 }
struct Outer { inner: Inner }

fn main() {
    let o = Outer { inner: Inner { y: 1 } };
    println!("{}", o.inner.nope);
}
"""
        )
    assert "`Inner` has no field `nope`" in str(raised.value)


def test_field_check_reaches_a_store() -> None:
    """`p.missing = 1` is the same typo on the store path."""
    from backends.errors import TranslateError

    with pytest.raises(TranslateError) as raised:
        _check_only(
            """
struct Point { x: i32 }

fn main() {
    let mut p = Point { x: 1 };
    p.missing = 2;
}
"""
        )
    assert "`Point` has no field `missing`" in str(raised.value)


def test_field_check_leaves_an_untracked_receiver_alone() -> None:
    """A subject the front end cannot name still answers at run time.

    Free functions, associated functions and calls on a known receiver are all
    typed now, so the untracked case is a function held in a binding: its
    declared answer is not reachable from the call's spelling. The run-time
    helper is the backstop there, and it reports the same E003.
    """
    source = """
struct Point { x: i32 }

fn make() -> Option<Point> { Option::Some(Point { x: 1 }) }

fn main() {
    let f = make;
    let r = f()?.missing;
}
"""
    _check_only(source)
    with pytest.raises(OptionalChainMemberError) as raised:
        run(source)
    assert raised.value.code == "E003"
    assert "`missing` is not a field on Point" in str(raised.value)


def test_an_associated_function_subject_is_typed() -> None:
    """`Point::make()?.x` reads the declaration, with the payload named."""
    from backends.errors import OptionalChainSubjectError, TranslateError

    with pytest.raises(TranslateError) as raised:
        _check_only(
            """
struct Point { x: i64 }

impl Point {
    fn make() -> Option<Point> { Option::Some(Point { x: 1 }) }
    fn plain() -> Point { Point { x: 1 } }
}

fn main() {
    let r = Point::make()?.missing;
}
"""
        )
    assert raised.value.code == "E003"

    with pytest.raises(OptionalChainSubjectError) as raised:
        _check_only(
            """
struct Point { x: i64 }

impl Point {
    fn plain() -> Point { Point { x: 1 } }
}

fn main() {
    let r = Point::plain()?.x;
}
"""
        )
    assert raised.value.code == "E014"


def test_a_method_call_subject_is_typed() -> None:
    """`p.get()?.x` is typed from the `impl` block that declares `get`."""
    from backends.errors import OptionalChainSubjectError, TranslateError

    with pytest.raises(TranslateError) as raised:
        _check_only(
            """
struct Point { x: i64 }

impl Point {
    fn get(self) -> Option<Point> { Option::Some(Point { x: 2 }) }
}

fn main() {
    let p = Point { x: 1 };
    let r = p.get()?.missing;
}
"""
        )
    assert raised.value.code == "E003"

    with pytest.raises(OptionalChainSubjectError) as raised:
        _check_only(
            """
struct Point { x: i64 }

impl Point {
    fn get_plain(self) -> Point { Point { x: 2 } }
}

fn main() {
    let p = Point { x: 1 };
    let r = p.get_plain()?.x;
}
"""
        )
    assert raised.value.code == "E014"


def test_a_method_call_subject_still_reads_a_real_field() -> None:
    """The new subject shapes never refuse a chain that names a real field."""
    assert run(
        """
struct Point { x: i64 }

impl Point {
    fn get(self) -> Option<Point> { Option::Some(Point { x: 2 }) }
    fn make() -> Option<Point> { Option::Some(Point { x: 3 }) }
}

fn main() {
    let p = Point { x: 1 };
    println!("{:?}", p.get()?.x);
    println!("{:?}", Point::make()?.x);
}
"""
    ) == ["Some(2)", "Some(3)"]


def test_field_check_ignores_tuple_and_exception_fields() -> None:
    """A tuple index and an exception's declared field are not struct fields."""
    assert run(
        """
exception Boom { code: i64 }

fn main() {
    let t = (1, 2);
    println!("{}", t.0);
    let b = Boom { code: 7 };
    println!("{}", b.code);
}
"""
    ) == ["1", "7"]


def test_optional_chain_rejects_a_plain_subject() -> None:
    """`?.` steps through an `Option`; a struct subject is E014."""
    from backends.errors import OptionalChainSubjectError

    with pytest.raises(OptionalChainSubjectError) as raised:
        _check_only(
            """
struct Point { x: i32 }

fn main() {
    let p = Point { x: 1 };
    let r = p?.x;
}
"""
        )
    assert raised.value.code == "E014"
    assert "`?.` needs an `Option`, but `Point` is not one" in str(raised.value)


def test_optional_chain_rejects_a_scalar_subject() -> None:
    """A scalar subject is the same defect, and says so in the same words."""
    from backends.errors import OptionalChainSubjectError

    with pytest.raises(OptionalChainSubjectError) as raised:
        _check_only("fn main() { let n: i64 = 1; let r = n?.x; }")
    assert raised.value.code == "E014"
    assert "`i64` is not one" in str(raised.value)


def test_optional_chain_still_takes_none_and_some_literals() -> None:
    """`None?.x` and `Some(..)?.x` are `Option` subjects and keep stepping."""
    assert run(
        """
struct Point { x: i32 }

fn main() {
    println!("{:?}", None?.x);
    println!("{:?}", Some(Point { x: 1 })?.x);
}
"""
    ) == ["None", "Some(1)"]


def test_dot_after_a_chain_refuses_a_wrapper_member() -> None:
    """`a?.b.len()` asks the wrapper for `len`: E003 with both ways out."""
    from backends.errors import TranslateError

    with pytest.raises(TranslateError) as raised:
        _check_only(
            """
struct Box { b: i64 }

fn main() {
    let a: Option<Box> = Option::None;
    let r = a?.b.len();
}
"""
        )
    assert raised.value.code == "E003"
    assert "`len` is not a member of `Option`" in str(raised.value)
    assert "`?.len()`" in str(raised.value)
    assert "`.unwrap()`" in str(raised.value)


def test_option_api_on_a_chain_result_still_runs() -> None:
    """The wrapper's own API is what a `.` after a `?.` is for."""
    assert run(
        """
struct Box { b: i64 }

fn main() {
    let some: Option<Box> = Option::Some(Box { b: 1 });
    println!("{}", some?.b.is_some());
    println!("{}", some?.b.unwrap());
    let none: Option<Box> = Option::None;
    println!("{}", none?.b.is_some());
}
"""
    ) == ["true", "1", "false"]


def test_option_member_table_reads_the_runtime_class() -> None:
    """The refusal list is the class, not a copy that can lose a member."""
    import inspect

    from backends.python import translator as py

    instance_methods = {
        name
        for name, member in inspect.getmembers(py._Option, inspect.isfunction)
        if not name.startswith("_")
    }
    assert py._OPTION_MEMBERS == instance_methods
    assert {"is_some", "unwrap", "map", "ok_or_else"} <= py._OPTION_MEMBERS
    # A constructor and a dunder are not members a `.` may name.
    assert "some" not in py._OPTION_MEMBERS
    assert "__eq__" not in py._OPTION_MEMBERS


def test_a_member_the_class_gains_is_accepted_without_editing_a_list() -> None:
    """Add a method to `_Option` and the `.`-after-a-hop check follows it."""
    from backends.python import translator as py

    def probe_member(self: object) -> int:
        return 1

    before = py._OPTION_MEMBERS
    py._Option.probe_member = probe_member  # type: ignore[attr-defined]
    py._OPTION_MEMBERS = py._option_member_names(py._Option)
    try:
        assert "probe_member" in py._OPTION_MEMBERS
        _check_only(
            """
struct Box { b: i64 }

fn main() {
    let o: Option<Box> = Option::Some(Box { b: 1 });
    println!("{}", o?.b.probe_member());
}
"""
        )
    finally:
        del py._Option.probe_member  # type: ignore[attr-defined]
        py._OPTION_MEMBERS = before


def test_optional_chain_parses_a_call_step() -> None:
    """`a?.m(1, 2)` is one `OptChain` whose second step carries the arguments."""
    chain = _first_opt_chain(parse(lex("fn main() { let x = a?.b?.m(1, 2); }")))
    assert [kind for kind, _key in chain.steps] == ["field", "call"]
    assert chain.steps[1][1][0] == "m"
    assert len(chain.steps[1][1][1]) == 2


def test_native_lane_matches_the_subject_once() -> None:
    """The subject is the `Option`, so one `match` binds it for every step."""
    rust = RustCodegen().generate(
        parse(
            lex(
                """
struct Box { n: i64 }

impl Box {
    fn twice(self) -> i64 { self.n * 2 }
}

fn main() {
    let some: Option<Box> = Option::Some(Box { n: 21 });
    println!("{:?}", some?.twice());
}
"""
            )
        )
    )
    assert (
        "match some { Option::Some(_opt_0) => "
        "Option::Some(_opt_0.twice()), Option::None => Option::None }"
    ) in rust
    assert "Option::Some(some)" not in rust


def test_an_option_binding_is_iterable() -> None:
    """`Option` is a zero-or-one sequence, so a `for` loop reads it directly."""
    assert run(
        """
fn main() {
    let a: Option<i64> = Some(5);
    let b: Option<i64> = None;
    for v in a { println!("a {}", v); }
    for v in b { println!("b {}", v); }
    println!("done");
}
"""
    ) == ["a 5", "done"]


def test_into_iter_on_an_option_yields_the_payload() -> None:
    """`into_iter` hands the receiver back, so the receiver must be iterable."""
    assert run(
        """
struct Point { x: i64 }

fn main() {
    let some: Option<Point> = Some(Point { x: 1 });
    let none: Option<Point> = None;
    for v in some.into_iter() { println!("{}", v.x); }
    for v in none.into_iter() { println!("{}", v.x); }
    println!("done");
}
"""
    ) == ["1", "done"]


def test_the_option_iterator_yields_at_most_once() -> None:
    """Two loops over the same `Some` each see one payload, never two."""
    from backends.python.translator import _Option

    some = _Option.some(7)
    assert list(some) == [7]
    assert list(some) == [7]
    assert list(_Option.none()) == []


def test_a_call_subject_is_checked_against_its_declared_payload() -> None:
    """`make()?.missing` is E003: the callee answers `Option<Point>`."""
    from backends.errors import TranslateError

    with pytest.raises(TranslateError) as raised:
        _check_only(
            """
struct Point { x: i64 }

fn make() -> Option<Point> {
    Some(Point { x: 1 })
}

fn main() {
    let r = make()?.missing;
}
"""
        )
    assert raised.value.code == "E003"
    assert "`Point` has no field `missing`" in str(raised.value)


def test_a_call_subject_that_is_not_an_option_is_e014() -> None:
    """`make_plain()?.x` is E014: a declared `Point` has nothing to step through."""
    from backends.errors import OptionalChainSubjectError

    with pytest.raises(OptionalChainSubjectError) as raised:
        _check_only(
            """
struct Point { x: i64 }

fn make_plain() -> Point {
    Point { x: 1 }
}

fn main() {
    let r = make_plain()?.x;
}
"""
        )
    assert raised.value.code == "E014"
    assert "`Point` is not one" in str(raised.value)


def test_a_call_subject_with_a_declared_payload_still_reads() -> None:
    """The new subject path never refuses a chain that names a real field."""
    assert run(
        """
struct Point { x: i64 }

fn make() -> Option<Point> {
    Some(Point { x: 1 })
}

fn main() {
    println!("{:?}", make()?.x);
}
"""
    ) == ["Some(1)"]


def test_try_on_an_option_is_refused_at_check_time() -> None:
    """`o?` used to emit `.__try__` and fail as `AttributeError` at run time."""
    with pytest.raises(TryOnOptionError) as raised:
        _check_only(
            """
fn take(o: Option<i64>) -> Option<i64> {
    o?
}

fn main() { }
"""
        )
    assert raised.value.code == "E014"
    assert "`?` cannot unwrap an `Option`" in str(raised.value)


def test_try_on_an_optional_chain_is_refused_at_check_time() -> None:
    """The chain itself answers `Option`, so a trailing `?` is the same defect."""
    with pytest.raises(TryOnOptionError) as raised:
        _check_only(
            """
struct Inner { x: Option<i64> }
struct Outer { inner: Option<Inner> }

fn take(o: Option<Outer>) -> Option<i64> {
    o?.inner?.x?
}

fn main() { }
"""
        )
    assert raised.value.code == "E014"


def test_guard_let_consumes_an_optional_chain_result() -> None:
    """The supported spelling for the same shape: bind the chain, then guard."""
    assert run(
        """
struct Inner { x: i64 }
struct Outer { inner: Inner }

fn take(o: Option<Outer>) -> i64 {
    guard let v = o?.inner?.x else { return -1 };
    v
}

fn main() {
    println!("{}", take(Option::Some(Outer { inner: Inner { x: 9 } })));
    println!("{}", take(Option::None));
}
"""
    ) == ["9", "-1"]


def test_with_on_an_optional_chain_is_refused() -> None:
    """`with` needs a struct; a chain answers `Option`, so this is E016."""
    with pytest.raises(UpdateExtensionError) as raised:
        get_backend("python", trusted=True).compile(
            parse(
                lex(
                    """
struct P { x: i64, y: i64 }
fn main() {
    let o: Option<P> = Option::Some(P { x: 1, y: 2 });
    let q = o?.x with { y: 9 };
    println!("{}", q.y);
}
"""
                )
            )
        )
    assert raised.value.code == "E016"
    assert "optional chain answers" in str(raised.value)


def test_an_extend_method_is_a_chain_step() -> None:
    """An `#[extend]` method lowers to a helper, so the chain calls it."""
    assert run(
        """
struct P { x: i64, y: i64 }
#[extend] impl P { fn moved(self) -> P { self with { x: self.x + 1 } } }

fn main() {
    let o: Option<P> = Option::Some(P { x: 1, y: 2 });
    println!("{}", o?.moved().unwrap().x);
    let n: Option<P> = Option::None;
    println!("{}", n?.moved().is_none());
}
"""
    ) == ["2", "true"]


def test_a_string_binding_is_not_a_chain_subject() -> None:
    """`s?.len()` on a `String` is E014, not an `Option` chain.

    `let s = "ell"` keeps its type in `_string_bindings` rather than the binding
    table, so the subject check used to see no type and let the step through.
    The reference then answered an `Option` where the program asked for a
    number, and the fuzzer read that as a reference/ lane divergence.
    """
    from backends.errors import OptionalChainSubjectError

    with pytest.raises(OptionalChainSubjectError) as raised:
        _check_only(
            """
fn main() -> i64 {
    let s = "ell";
    let n = s?.len();
    n
}
"""
        )
    assert raised.value.code == "E014"
    assert "String" in str(raised.value)


def test_a_string_literal_is_not_a_chain_subject_either() -> None:
    from backends.errors import OptionalChainSubjectError

    with pytest.raises(OptionalChainSubjectError) as raised:
        _check_only(
            """
fn main() -> bool {
    "ell"?.contains("l")
}
"""
        )
    assert raised.value.code == "E014"
