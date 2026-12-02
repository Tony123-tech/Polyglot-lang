"""Regressions from the fourth bugs.md audit sweep (BUG-22/24/25/32/36/37)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from backends.jit import codegen_arm64 as arm64
from backends.jit.errors import JITCompileError
from backends.jit.ir import (
    BOOL,
    I64,
    U8,
    BasicBlock,
    BrCond,
    Const,
    FunctionSignature,
    IRFunction,
    Phi,
    Ret,
    UnOp,
)
from backends.jit.memory import is_supported_host
from tests.test_f1_cli import _run_cli

ENUM_DEBUG = """
enum Shape { Circle(i64), Empty }

fn main() -> i64 {
    let s = Shape::Empty;
    let c = Shape::Circle(3);
    println!("{:?}", s);
    println!("{:?}", c);
    0
}
"""

TUPLE_DEBUG = """
fn main() -> i64 {
    println!("{:?}", (1, "a"));
    0
}
"""

SHADOW_LEAK = """
fn main() -> i64 {
    if true { let x = 1; }
    let mut x = 2;
    x = 3;
    x
}
"""

MUTATE_THROUGH_SHARED = """
struct C { n: i64 }

impl C {
    async fn bad(&self) { self.n = 3; }
}

fn main() -> i64 { 0 }
"""


def _write(tmp_path: Path, source: str, name: str = "audit.poly") -> Path:
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    return path


def _run(tmp_path: Path, source: str, backend: str):
    previous = os.environ.get("POLYGLOT_CLI_SUBPROCESS")
    if backend == "native":
        os.environ["POLYGLOT_CLI_SUBPROCESS"] = "1"
    try:
        return _run_cli("run", str(_write(tmp_path, source)), "--backend", backend)
    finally:
        if backend == "native":
            if previous is None:
                os.environ.pop("POLYGLOT_CLI_SUBPROCESS", None)
            else:
                os.environ["POLYGLOT_CLI_SUBPROCESS"] = previous


def test_enum_variants_debug_prints_like_rust(tmp_path: Path) -> None:
    result = _run(tmp_path, ENUM_DEBUG, "python")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:2] == ["Empty", "Circle(3)"]


def test_tuple_debug_uses_rust_syntax(tmp_path: Path) -> None:
    result = _run(tmp_path, TUPLE_DEBUG, "python")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == '(1, "a")'


def test_runtime_debug_spells_float_specials() -> None:
    from backends.python.translator import _runtime_debug

    assert _runtime_debug(float("nan")) == "NaN"
    assert _runtime_debug(float("inf")) == "inf"
    assert _runtime_debug(float("-inf")) == "-inf"
    assert _runtime_debug(1.5) == "1.5"


def test_inner_block_shadowing_does_not_leak_bindings(tmp_path: Path) -> None:
    # The inner immutable `x` used to stay registered, so `let mut x` outside
    # could not be reassigned.
    result = _run(tmp_path, SHADOW_LEAK, "python")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "3"


def test_mutation_through_shared_self_is_rejected(tmp_path: Path) -> None:
    python = _run(tmp_path, MUTATE_THROUGH_SHARED, "python")
    native = _run(tmp_path, MUTATE_THROUGH_SHARED, "native")
    assert python.returncode != 0
    assert native.returncode != 0
    assert "&self" in python.stderr + python.stdout


# ---------------------------------------------------------------------------
# JIT unary lowering and Phi placement
# ---------------------------------------------------------------------------

pytestmark_open = pytest.mark.skipif(
    not is_supported_host(), reason="AArch64 JIT needs macOS on arm64"
)


def _run_ir(function: IRFunction, signature: FunctionSignature):
    from backends.jit.backend import JITModule
    from backends.jit.ir import LoweredProgram

    lowered = LoweredProgram(
        {function.name: function},
        {function.name: signature},
        {},
        [function.name],
    )
    return JITModule(lowered).functions[function.name]()


@pytestmark_open
def test_jit_integer_negation() -> None:
    function = IRFunction("main", [], I64, BasicBlock("entry"))
    block = function.entry
    operand = function.new_value(I64, "five")
    block.add(Const(operand, 5))
    result = function.new_value(I64, "neg")
    block.add(UnOp("neg", operand, result))
    block.terminator = Ret(result)
    assert _run_ir(function, FunctionSignature("main", [], I64)) == -5


@pytestmark_open
def test_jit_bitwise_not() -> None:
    function = IRFunction("main", [], U8, BasicBlock("entry"))
    block = function.entry
    operand = function.new_value(U8, "zero")
    block.add(Const(operand, 0))
    result = function.new_value(U8, "not")
    block.add(UnOp("not", operand, result))
    block.terminator = Ret(result)
    assert _run_ir(function, FunctionSignature("main", [], U8)) == 255


@pytestmark_open
def test_jit_phi_on_multi_successor_block_is_reported() -> None:
    entry = BasicBlock("entry")
    function = IRFunction("main", [], I64, entry)
    then = function.new_block("then")
    other = function.new_block("other")
    cond_value = function.new_value(BOOL, "cond")
    entry.add(Const(cond_value, 1))
    entry.terminator = BrCond(cond_value, then, other)
    incoming_value = function.new_value(I64, "one")
    entry.add(Const(incoming_value, 1))
    phi_result = function.new_value(I64, "phi")
    then.add(Phi(phi_result, [(entry, incoming_value)]))
    then.terminator = Ret(phi_result)
    other.terminator = Ret(incoming_value)
    with pytest.raises(JITCompileError, match="split_critical_edges"):
        arm64.FunctionCodegen(function, 0).compile()
