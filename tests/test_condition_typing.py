"""An `if`/`while` condition has to be a `bool`, and the front end says so.

An `if` in expression position without an `else` answers `()`. Putting one in a
condition slot used to pass `check`, then reach the Python backend, which renders
a condition as `int(...)` and raised a host `TypeError: int() argument must be a
string ... not 'NoneType'` at run time — while the shared lane answered `None`
and disagreed. The fuzzer found it as `reference_divergence`; the fix is a
front-end rule, so every lane refuses the same program at the same place.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from compiler.core.lexer import lex
from compiler.core.parser import parse
from compiler.lowering import driver
from compiler.lowering.codegen.python_lane import PythonLane
from compiler.types.framework import (
    typecheck_assignment_diagnostics,
    typecheck_infer_expressions,
)
from runtime.diagnostics import PillarError

NESTED_IF = """
fn main() -> i64 {
    let x = 1;
    let mut total = 0;
    if if 3 > 100 {
        let x = x + 1;
        total = total + x;
    }
    { total + x }
}
"""

WHILE_NESTED_IF = """
fn main() -> i64 {
    let mut total = 0;
    while if 99 > 100 { total = total + 1; }
    { total }
}
"""

UNIT_BLOCK_CONDITION = """
fn main() -> i64 {
    if { let x = 1; } { 0 } else { 1 }
}
"""


def _diagnostics(source: str) -> tuple:
    program = parse(lex(source))
    return typecheck_assignment_diagnostics(program)


def _lane_refusal(source: str) -> str:
    try:
        PythonLane().emit(driver.lower_text(source))
    except Exception as error:
        return f"{type(error).__name__}: {error}"
    return ""


def test_nested_if_condition_is_reported_by_check() -> None:
    diagnostics = _diagnostics(NESTED_IF)
    assert diagnostics, "check must refuse an `if` without `else` as a condition"
    assert diagnostics[0].code == "E003"
    assert diagnostics[0].origin == "condition"
    assert "`if` condition has no value" in diagnostics[0].message
    assert "without `else`" in diagnostics[0].message


def test_nested_if_condition_is_reported_at_the_inner_if() -> None:
    diagnostic = _diagnostics(NESTED_IF)[0]
    # The inner `if` sits at line 5, column 8 of the source above.
    assert (diagnostic.line, diagnostic.col) == (5, 8)


def test_while_condition_rejects_the_same_shape() -> None:
    diagnostics = _diagnostics(WHILE_NESTED_IF)
    assert diagnostics, "a `while` condition has the same rule"
    assert "`while` condition has no value" in diagnostics[0].message


def test_unit_block_condition_is_refused() -> None:
    diagnostics = _diagnostics(UNIT_BLOCK_CONDITION)
    assert diagnostics, "a block with no tail answers `()` and cannot be a condition"
    assert "block without a tail" in diagnostics[0].message


def test_run_refuses_before_translation() -> None:
    """`run` must not reach the host `TypeError` the fuzzer reported."""
    path = Path(__file__).with_name("_condition_tmp.poly")
    path.write_text(NESTED_IF, encoding="utf-8")
    try:
        result = subprocess.run(
            [sys.executable, "-m", "api.cli", "run", str(path)],
            check=False,
            capture_output=True,
            text=True,
            cwd=Path(__file__).resolve().parent.parent,
        )
    finally:
        path.unlink(missing_ok=True)
    assert result.returncode == 1
    assert "E003" in result.stderr
    assert "int() argument must be" not in result.stderr
    # The five-line report names the condition rule, not the generic operand one.
    assert "give the condition a `bool`" in result.stderr


def test_lane_refuses_the_same_program() -> None:
    refusal = _lane_refusal(NESTED_IF)
    # Either sentence is the condition rule at work: the block is not a bool.
    assert "condition" in refusal and "bool" in refusal
    assert refusal.startswith(("NotLowered", "PillarError")), refusal


def test_the_lane_refuses_a_unit_while_condition_too() -> None:
    """`expr_while` renders its condition through the same check as `expr_if`.

    Missing that call emitted `while None:` — a loop the reference never ran,
    scored by the fuzzer as a divergence instead of a refusal.
    """
    refusal = _lane_refusal(WHILE_NESTED_IF)
    assert "`while` condition" in refusal and "bool" in refusal, refusal
    assert refusal.startswith(("NotLowered", "PillarError")), refusal


def test_a_bool_if_expression_is_still_a_valid_condition() -> None:
    source = """
fn main() -> i64 {
    let a = 3;
    if if a > 1 { true } else { false } { 1 } else { 2 }
}
"""
    assert not typecheck_infer_expressions(parse(lex(source))).diagnostics
    assert _lane_refusal(source) == ""


def test_statement_if_without_else_is_untouched() -> None:
    source = """
fn main() -> i64 {
    let mut total = 0;
    if 1 > 0 { total = total + 1; }
    total
}
"""
    assert not typecheck_infer_expressions(parse(lex(source))).diagnostics
    lane = PythonLane().emit(driver.lower_text(source))
    result = subprocess.run(
        [sys.executable, "-c", lane], check=False, capture_output=True, text=True
    )
    assert result.stdout.strip() == "1"


def test_run_of_a_valid_condition_still_works() -> None:
    path = Path(__file__).with_name("_condition_ok.poly")
    source = """
fn main() -> i64 {
    let a = 3;
    if if a > 1 { true } else { false } { 10 } else { 20 }
}
"""
    path.write_text(source, encoding="utf-8")
    try:
        result = subprocess.run(
            [sys.executable, "-m", "api.cli", "run", str(path)],
            check=False,
            capture_output=True,
            text=True,
            cwd=Path(__file__).resolve().parent.parent,
        )
    finally:
        path.unlink(missing_ok=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "10"


def test_pillar_error_is_what_the_cli_raises() -> None:
    """The refusal travels as `PillarError`, so `run` prints the five-line form."""
    program = parse(lex(NESTED_IF))
    diagnostics = typecheck_assignment_diagnostics(program)
    error = PillarError("E003", diagnostics[0].message)
    assert error.code == "E003"


UNIT_CALL_IF = """
fn nothing() {}

fn main() -> i64 {
    if nothing() { 1 } else { 0 }
}
"""

UNIT_BINDING_IF = """
fn main() -> i64 {
    let c = { 1; };
    if c { 1 } else { 0 }
}
"""


def test_a_call_that_answers_unit_is_refused_as_a_condition() -> None:
    """`if nothing()` is E003: the declaration says the call answers `()`.

    The inferrer answers nothing for the call, so the old check read `None` as
    "no evidence" and let the program through; the lane then refused it with
    `if condition must be bool, found ()`, which the fuzzer counted as a
    backend gap. The declaration is the evidence.
    """
    diagnostics = _diagnostics(UNIT_CALL_IF)
    assert diagnostics, "check must refuse a unit call in condition position"
    assert diagnostics[0].code == "E003"
    assert "must be bool" in diagnostics[0].message


def test_a_block_without_a_tail_binds_unit_not_bool() -> None:
    """`let c = { 1; };` is unit, so `if c` cannot pass.

    The block branch used to answer the last statement's type, which made `c` a
    `bool` binding and hid the defect until the lane refused it.
    """
    diagnostics = _diagnostics(UNIT_BINDING_IF)
    assert diagnostics, "a unit binding cannot be a condition"
    assert diagnostics[0].code == "E003"


def test_the_lane_agrees_with_the_front_end_on_both_shapes() -> None:
    """Both programs stop at `check`, so the lane refusal is unreachable now."""
    for source in (UNIT_CALL_IF, UNIT_BINDING_IF):
        assert _diagnostics(source), source
        assert "must be bool" in _lane_refusal(source)
