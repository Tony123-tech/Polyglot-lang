"""The three holes the campaign report kept pointing at, closed.

Each case here came out of a run, not out of the design: the Python lane refused
`EAssign` on a binding that was mutable, refused every closure, and refused an
`impl` on a primitive. The first was a scoping bug, the second and third were
missing emission. They are pinned as programs whose *stdout* must match the
reference backend, because that is the claim that matters: the lane is right,
not merely quiet.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from compiler.lowering import driver
from compiler.lowering.codegen.base import NotLowered
from compiler.lowering.codegen.python_lane import PythonLane
from tools import fuzz_oracles

ROOT = Path(__file__).resolve().parent.parent


def _run(source: str) -> str:
    """Emit the Python lane for *source* and run it, returning stdout."""
    module = driver.lower_text(source)
    text = PythonLane().emit(module)
    result = subprocess.run(
        [sys.executable, "-c", text],
        cwd=str(ROOT),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _reference(source: str, tmp_path: Path) -> str:
    path = tmp_path / "case.poly"
    path.write_text(source, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path)],
        cwd=str(ROOT),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_an_inner_shadow_does_not_make_an_outer_binding_immutable(tmp_path: Path):
    """The refusal is gone; the assignment reaches the emitter.

    Both lanes print the inner value twice because both keep one flat namespace
    per function, so the inner `let` overwrites the outer binding. That shared
    divergence is recorded in NOTES.md; what this test pins is that a *legal*
    reassignment no longer stops at the lane.
    """
    source = """fn main() {
    let mut total: i64 = 0;
    {
        let total: i64 = 9;
        println!("{}", total);
    }
    total = total + 1;
    println!("{}", total);
}
"""
    assert _run(source) == _reference(source, tmp_path)


def test_a_really_immutable_binding_is_still_refused():
    source = """fn main() {
    let total: i64 = 0;
    total = total + 1;
    println!("{}", total);
}
"""
    with pytest.raises(NotLowered) as caught:
        PythonLane().emit(driver.lower_text(source))
    assert "let mut total" in str(caught.value)


def test_an_expression_closure_becomes_a_lambda(tmp_path: Path):
    source = """fn main() {
    let double = |x: i64| x * 2;
    println!("{}", double(21));
}
"""
    assert _run(source) == _reference(source, tmp_path) == "42\n"


def test_a_block_body_closure_becomes_a_nested_function(tmp_path: Path):
    """An `if` body cannot be a lambda, so it becomes a local `def`.

    `self.expr` writes an `if` as statements, and a lambda can only hold one
    expression: the old emission put the `if` in the *enclosing* function and
    the lambda returned a temp nobody reassigned, which read `n` before it was
    bound. The nested `def` keeps the statements inside the closure, where the
    reference backend puts them too.
    """
    source = """fn main() {
    let base: i64 = 4;
    let mk = |n: i64| -> Option<i64> { if n > base { Some(n) } else { None } };
    println!("{}", mk(9).unwrap_or(0 - 1) + mk(2).unwrap_or(7));
}
"""
    assert _run(source) == _reference(source, tmp_path) == "16\n"


def test_a_statement_closure_is_refused_by_the_lane_and_the_reference():
    """A body with statements is a refusal on both sides, not a lane gap.

    The reference backend answers "name the body as a function", so lowering it
    would make the lane more capable than the oracle.
    """
    source = """fn main() {
    let bump = |x: i64| { let y = x + 1; y };
    println!("{}", bump(1));
}
"""
    with pytest.raises(NotLowered) as caught:
        PythonLane().emit(driver.lower_text(source))
    assert "named function" in str(caught.value)


def test_an_impl_on_a_primitive_is_refused_because_the_reference_rejects_it():
    """`impl i64` has no class body, and the reference backend refuses it too.

    Lowering it as a free function would make the lane *more* capable than the
    oracle, which turns a design decision into a differential bug. The refusal
    says so, so the report does not list it as an emitter gap.
    """
    source = """impl i64 {
    fn doubled(self) -> i64 {
        self * 2
    }
}

fn main() {
    let five: i64 = 5;
    println!("{}", five.doubled());
}
"""
    with pytest.raises(NotLowered) as caught:
        PythonLane().emit(driver.lower_text(source))
    assert "reference backend rejects this too" in str(caught.value)


def test_an_impl_on_an_enum_still_lands_in_the_class():
    source = """enum Colour {
    Red,
    Green,
}

impl Colour {
    fn rank(self) -> i64 {
        1
    }
}

fn main() {
    let c = Colour::Red;
    println!("{}", c.rank());
}
"""
    text = PythonLane().emit(driver.lower_text(source))
    assert "def rank(self):" in text
    assert "_pl_m_Colour_rank" not in text


# --- the fuzzer's classification, tested on the three shapes it sees -----


def test_an_illegal_assignment_is_a_front_end_refusal_not_a_lane_gap():
    source = """fn main() {
    let total: i64 = 0;
    total = total + 1;
    println!("{}", total);
}
"""
    verdict = fuzz_oracles.evaluate(0, source, name="immutable", feature="test")
    assert verdict.status == "refused_by_front_end", verdict.detail


def test_a_yield_is_no_longer_a_lowering_gap():
    """`EYield` reaches the Python lane now, so the oracle stops calling it unlowered.

    The program still cannot be compared: printing a generator prints its
    address. What matters here is only that the case is live rather than parked
    in the lowering bucket.
    """
    source = """fn gen() -> i64 {
    let x: i64 = 1;
    yield x;
    0
}

fn main() {
    println!("{}", gen());
}
"""
    verdict = fuzz_oracles.evaluate(0, source, name="yield", feature="test")
    assert verdict.status != "unlowered", verdict.detail


def test_to_vec_on_a_slice_copies() -> None:
    """`to_vec` on `[T]` produced a value the reference prints as a Vec."""
    source = """fn copy_of(xs: [i64]) -> Vec<i64> {
    xs.to_vec()
}

fn main() {
    let v: Vec<i64> = vec![1, 2, 3];
    println!("{}", copy_of(v)[1]);
}
"""
    assert _run(source) == "2\n"


def test_iter_on_a_vec_yields_the_elements() -> None:
    """`v.iter()` is a borrowed view; Python iterates the list itself."""
    source = """fn main() {
    let v: Vec<i64> = vec![1, 2, 3];
    let mut total: i64 = 0;
    for x in v.iter() {
        total = total + x;
    }
    println!("{}", total);
}
"""
    assert _run(source) == "6\n"


def test_clone_of_a_vec_does_not_alias() -> None:
    """A cloned Vec must survive a later `push` on the original."""
    source = """fn main() {
    let mut v: Vec<i64> = vec![1];
    let w = v.clone();
    v.push(2);
    println!("{}", w.len());
}
"""
    assert _run(source) == "1\n"


@pytest.mark.parametrize(
    "source",
    [
        'fn main() {\n    let o: Option<i64> = Some(3);\n    println!("{}", o.len());\n}\n',
        'struct P { x: i64 }\nfn main() {\n    let p: Option<P> = Some(P { x: 1 });\n    println!("{}", p.x);\n}\n',
    ],
)
def test_option_members_stay_refused_and_say_why(source: str) -> None:
    """The front end calls these E003; the lane must not silently invent them."""
    module = driver.lower_text(source)
    with pytest.raises(NotLowered) as caught:
        PythonLane().emit(module)
    assert "by design" in str(caught.value)


def test_a_trailing_match_still_runs() -> None:
    """A `match` left as the block's tail must print, not vanish."""
    source = """fn main() {
    let v: Result<i64, String> = Ok(1);
    match v {
        Ok(n) => println!("{}", n),
        Err(e) => println!("{}", e),
    }
}
"""
    assert _run(source) == "1\n"


def test_display_spells_bools_the_language_way() -> None:
    source = """fn main() {
    println!("{} {}", true, false);
}
"""
    assert _run(source) == "true false\n"


def test_debug_matches_the_reference_for_lists_structs_and_results() -> None:
    source = """struct P { x: i64, flag: bool }

fn main() {
    let v: Vec<i64> = vec![1, 2];
    println!("{:?}", v);
    let p = P { x: -3, flag: true };
    println!("{:?}", p);
    let r: Result<i64, String> = Ok(7);
    println!("{:?}", r);
}
"""
    assert _run(source) == "[1, 2]\nP { x: -3, flag: true }\nOk(7)\n"


def test_an_argument_past_the_last_slot_still_runs() -> None:
    """`println!("ell", f())` prints `ell`, but `f()` must still be evaluated."""
    source = """fn loud(n: i64) -> i64 {
    println!("HELLO");
    n * 3
}

fn main() {
    println!("ell", loud(2));
}
"""
    assert _run(source) == "HELLO\nell\n"


def test_a_block_arm_keeps_its_value(tmp_path: Path):
    """A `match` arm whose body is a block still answers the block's value.

    The arm's value is stored in the arm's own temp, and the block stores its
    value in one of its own. Skipping the copy between them left the arm's
    temp at its `None` placeholder, so `match x { 0 => { 10 }, _ => { 20 } }`
    printed `None` instead of the number.
    """
    source = """fn arm_block(a: i64) -> i64 {
    match a {
        0 => { 10 },
        _ => { 20 },
    }
}

fn arm_if(a: i64) -> i64 {
    match a {
        0 => {
            if a > 1 { 1 } else { 0 - 1 }
        }
        _ => { 30 },
    }
}

fn main() {
    println!("{} {} {}", arm_block(0), arm_block(5), arm_if(0));
}
"""
    assert _run(source) == _reference(source, tmp_path) == "10 20 -1\n"


def test_the_iterator_adapters_match_the_reference(tmp_path: Path):
    """The adapters SPECIFICATION.md 5.7 promises, on a Vec and on its iter.

    The lane had no table for them, so `fold`, `filter`, `count`, `skip`,
    `take`, `sum`, `rev`, `chain`, `zip`, `enumerate`, `any` and `all`
    refused a program the reference runs.
    """
    source = """fn main() {
    let xs = vec![1, 2, 3, 4, 5];
    println!("{}", xs.fold(0, |acc: i64, x: i64| acc + x));
    println!("{}", xs.iter().filter(|x: i64| x % 2 == 0).count());
    println!("{}", xs.iter().skip(1).take(2).sum());
    println!("{}", xs.iter().rev().take(2).sum());
    println!("{}", xs.iter().chain(xs.iter()).count());
    println!("{}", xs.iter().zip(xs.iter()).count());
    println!("{}", xs.iter().enumerate().count());
    println!("{}", xs.iter().map(|x: i64| x * 10).sum());
    println!("{}", xs.iter().flat_map(|x: i64| vec![x, x]).count());
    println!("{}", xs.iter().any(|x: i64| x > 4));
    println!("{}", xs.iter().all(|x: i64| x > 0));
    println!("{}", xs.iter().skip(-1).take(2).sum());
    println!("{}", xs.iter().take(-1).sum());
}
"""
    assert (
        _run(source)
        == _reference(source, tmp_path)
        == ("15\n2\n5\n9\n10\n5\n5\n150\n10\ntrue\ntrue\n3\n0\n")
    )


def test_an_implicit_capture_is_interpolated(tmp_path: Path):
    """`print("{total}")` reads the local by name; the lane printed the braces.

    `_pl_fmt` binds its slots to the arguments it is handed, and a named field
    hands it nothing, so the name stayed as literal text. `_named_captures`
    turns `{name}` into a `{}` slot plus the name as an argument, which also
    covers the mixed form `"{} {name}"` and keeps `{{`/`}}` for the runtime.
    """
    source = """fn main() {
    let total: i64 = 14;
    let evens: i64 = 2;
    let label: String = "hi";
    print("total = {total}, evens = {evens}");
    println!("label = {label}");
    println!("{} {total}", label);
    println!("{{literal}}");
    println!("{}");
    println!("same {total} twice {total}");
}
"""
    assert (
        _run(source)
        == _reference(source, tmp_path)
        == (
            "total = 14, evens = 2\n"
            "label = hi\n"
            "hi 14\n"
            "{{literal}}\n"
            "{}\n"
            "same 14 twice 14\n"
        )
    )


def test_a_spec_reaches_the_formatter(tmp_path: Path):
    """`{:>5}`, `{:#x}` and `{total:>5}`: the lane printed the spec verbatim.

    The lane only knew `{}` and `{:?}`, and its slot count only counted those,
    so a field with any other spec was treated as literal text and no argument
    was consumed for it. `_pl_format` hands the spec to `format`, and
    `_slot_count` counts every field whatever its spec.
    """
    source = """fn main() {
    let n: i64 = 3;
    println!("w = [{:>5}]", n);
    println!("hex = {:#x}", n);
    println!("dbg = {:?}", n);
    println!("named = [{n:>5}]");
    println!("pad = [{:05}]", n);
}
"""
    assert (
        _run(source)
        == _reference(source, tmp_path)
        == ("w = [    3]\nhex = 0x3\ndbg = 3\nnamed = [    3]\npad = [00003]\n")
    )


def test_a_remainder_keeps_the_dividend_sign_inside_a_closure(tmp_path: Path):
    """`x % 100 == -3` is true for `x = -3`; Python's `%` says 97.

    `expr_binary` routed `/` and `%` through `_pl_div`/`_pl_mod` only when the
    left operand carried an integer type. A closure parameter reaches the
    operator untyped, so the lane fell back to Python's modulo and the
    filter counted zero matches where the reference counted one.
    """
    source = """fn main() -> i64 {
    let xs = vec![0, 100, 0, 10, -3];
    let folded = xs.fold(0, |acc: i64, x: i64| acc + x);
    let evens = xs.iter().filter(|x: i64| x % 100 == -3).count();
    let tail = xs.iter().skip(10).take(5).sum();
    println!("{} {} {}", folded, evens, tail);
    println!("{} {} {}", -7 % 3, 7 % -3, -7 % -3);
    folded + evens + tail
}
"""
    assert _run(source) == _reference(source, tmp_path) == ("107 1 0\n-1 1 -1\n108\n")


def test_to_string_on_a_str_is_the_value_itself(tmp_path: Path):
    """`"missing".to_string()` is how the tour writes an owned `Err` payload.

    Python has one string type, so the conversion is the value; the lane had no
    entry for it and refused the whole program with E002 while the reference ran
    it, which is a capability hole rather than a design choice.
    """
    source = """fn load(n: i64) -> Result<i64, String> {
    if n > 0 {
        Ok(n)
    } else {
        Err("missing".to_string())
    }
}

fn main() {
    println!("{}", load(4).unwrap_or(0 - 1));
    println!("{}", load(0).unwrap_or(0 - 2));
    let owned = "x".to_string();
    println!("{} {}", owned.len(), owned.to_upper());
}
"""
    assert _run(source) == _reference(source, tmp_path) == ("4\n-2\n1 X\n")


def test_a_chain_continues_past_a_vec_lookup(tmp_path: Path):
    """`values.first().unwrap_or(-1)` reads the option, not its default.

    `first`, `last`, `get` and `pop` all render as a conditional expression, and
    a conditional is not an atom: `A if C else B.unwrap_or(d)` binds the call to
    `B` alone. The result was `Some(10)` where the reference answered `10`.
    """
    source = """fn main() {
    let xs: Vec<i64> = vec![10, 20];
    println!("{}", xs.first().unwrap_or(0 - 1));
    println!("{}", xs.last().unwrap_or(0 - 2));
    println!("{}", xs.get(5).unwrap_or(0 - 3));
    let mut ys: Vec<i64> = vec![7];
    println!("{}", ys.pop().unwrap_or(0 - 4));
    let empty: Vec<i64> = Vec::new();
    println!("{}", empty.first().unwrap_or(0 - 5));
}
"""
    assert _run(source) == _reference(source, tmp_path) == ("10\n20\n-3\n7\n-5\n")


def test_a_match_guard_sees_the_name_its_pattern_binds(tmp_path: Path):
    """`Some(v) if v > 1` reads `v`, and `v` exists only once the arm is taken.

    Both paths tested the guard before running the bindings: the lane emitted
    `if v > 1:` above `v = ...` and raised `UnboundLocalError`, and the
    reference wrapped the arm in `if guard:` with the assignments inside, so it
    raised `unknown name`. The binding now joins the test itself.
    """
    source = """fn main() {
    let xs: Vec<i64> = vec![1, 2, 3];
    match xs.get(2) {
        Some(v) if v > 1 => println!("big {}", v),
        Some(v) => println!("small {}", v),
        None => println!("none"),
    };
    let o: Option<Option<i64>> = Some(Some(9));
    let scored = match o {
        Some(Some(v)) if v > 5 => v * 100,
        Some(Some(v)) => v,
        Some(None) => 0 - 3,
        None => 0 - 4,
    };
    println!("{}", scored);
}
"""
    assert _run(source) == _reference(source, tmp_path) == ("big 3\n900\n")


def test_the_oracle_expands_string_holes_like_the_cli():
    """The funnel's reference arm parsed without `expand_inline_args`.

    A string literal with a hole reached the reference unexpanded, so the
    reference tried to interpolate `{total}` itself and raised `KeyError`, and
    the run recorded a `reference_divergence` that was the harness's own fault.
    """
    source = """fn main() {
    let total = 10;
    println!("total = {total}");
    print("twice = {total}");
}
"""
    verdict = fuzz_oracles.evaluate(0, source, name="unit", feature="unit")
    assert verdict.status == "agree"
    assert verdict.kind == ""


def test_collect_builds_the_sequence_the_adapters_produced(tmp_path: Path):
    """`collect()` arrived as an unknown method: the adapter table had no row.

    The lazy adapters already answer lists, so collecting from one is that list;
    the type of a `Vec<Result<i64, i64>>` binding then comes from the receiver,
    which is what lets `.iter()` after it be typed at all.
    """
    source = """fn parse(x: i64) -> Result<i64, i64> {
    if x % 3 == 0 {
        Err(x)
    } else {
        Ok(x * 10)
    }
}

fn main() {
    let values: Vec<i64> = vec![1, 3, 4, 6, 7];
    let collected: Vec<Result<i64, i64>> = values.iter().map(|v: i64| parse(v)).collect();
    let oks = collected.iter().filter(|r: Result<i64, i64>| r.is_ok()).count();
    let kept: Vec<i64> = values.iter().filter(|v: i64| v % 2 == 1).collect();
    println!("{} {} {}", oks, kept.len(), kept.first().unwrap_or(0 - 1));
}
"""
    assert _run(source) == _reference(source, tmp_path) == ("3 3 1\n")


def test_a_chain_inside_a_closure_stays_inside_the_closure(tmp_path: Path):
    """`|v| v?.unwrap_or(1)` is one expression, and a `?.` needs a temp.

    The lane emits that temp as a statement, and a lambda body holds no
    statements, so the line landed in `main` reading `v` -- a name only the
    lambda binds. The lane raised `NameError: name 'v' is not defined` on a
    program the reference ran. A body that needs statements now becomes a
    nested `def`, which puts them where the reference puts them.
    """
    source = """fn nested(a: i64) -> Option<Option<i64>> {
    if a > 100 { Some(Some(a)) } else { None }
}

fn main() {
    let deep = nested(5)?.map(|inner: Option<i64>| inner?.unwrap_or(1))?.unwrap_or(0 - 99);
    println!("{}", deep);
    let shallow = nested(500);
    println!("{:?}", shallow.is_some());
}
"""
    assert _run(source) == _reference(source, tmp_path)


def test_c99_refuses_a_loop_used_as_a_value():
    # The reference types a loop as `()`, so `let x = for ... ;` is an `E003` on
    # its side. The C lane used to emit `void x = ({ ... })`, which no C compiler
    # accepts — a refusal that names the shape is the honest answer, and the
    # fuzzer's `value_loops` seed is what found it.
    from compiler.lowering.codegen.c99_lane import C99Lane

    module = driver.lower_text(
        'fn main() -> i64 { let x = for i in 0..3 { i }; 0 }'
    )
    with pytest.raises(NotLowered) as caught:
        C99Lane().emit(module)
    assert "a loop used as a value" in str(caught.value)
