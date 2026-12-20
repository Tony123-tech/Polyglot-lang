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


def test_a_statement_closure_is_refused_with_advice():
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


def test_a_yield_is_reported_as_a_lowering_gap_not_an_emitter_gap():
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
    assert verdict.status == "unlowered", verdict.detail
