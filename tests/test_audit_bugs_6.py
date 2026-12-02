"""Regressions from the second bugs.md audit sweep.

BUG-21 (`parse::<T>` ignored the turbofish), BUG-29 (struct `String` fields
were not recognised as strings for `+`), BUG-30 (`sum`/`product` hard-coded
`i64`), and the JIT-side findings BUG-34/35/38/39.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from backends.jit import codegen_arm64 as arm64
from backends.jit.errors import JITCompileError, JITUnsupportedError
from backends.jit.memory import is_supported_host
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_f1_cli import _run_cli

PARSE_TURBOFISH = """
fn main() -> i64 {
    let a: f64 = "3.5".parse::<f64>();
    let b: i64 = "41".parse::<i64>();
    if a + b as f64 == 44.5 { 0 } else { 1 }
}
"""

SUM_FLOAT_VEC = """
fn main() -> i64 {
    let v: Vec<f64> = vec![1.5, 2.5, 3.0];
    let s: f64 = v.sum();
    if s == 7.0 { 0 } else { 1 }
}
"""

STRUCT_STRING_CONCAT = """
struct P { name: String, n: i64 }

fn suffix() -> String { "ab".to_string() }

fn main() -> i64 {
    let p = P { name: "cd".to_string(), n: 1 };
    let joined = p.name.clone() + "!" + suffix();
    if joined == "cd!ab" { 0 } else { 1 }
}
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "audit.poly"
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


@pytest.mark.parametrize("backend", ["python", "native"])
def test_parse_respects_turbofish_target_type(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, PARSE_TURBOFISH, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "0"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_sum_uses_vec_element_type(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, SUM_FLOAT_VEC, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "0"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_string_field_and_string_call_concatenate(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, STRUCT_STRING_CONCAT, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "0"


# ---------------------------------------------------------------------------
# JIT: argument moves, immutable assignment, bitwise `!`, branch range
# ---------------------------------------------------------------------------

_REVERSED_CALL = """
fn sub(a: i64, b: i64) -> i64 { a - b }

fn main() -> i64 {
    let a = 10;
    let b = 3;
    if sub(b, a) == -7 { 0 } else { 1 }
}
"""

_IMMUTABLE_ASSIGN = """
fn main() -> i64 {
    let a = 1;
    a = 2;
    a
}
"""

_REVERSED_FLOAT_CALL = """
fn mix(a: f64, b: f64) -> f64 { a - b }

fn main() -> i64 {
    let x = 5.0;
    let y = 2.0;
    if mix(y, x) == -3.0 { 0 } else { 1 }
}
"""

_BITWISE_NOT = """
fn main() -> i64 {
    let a: u8 = 0;
    let b: u8 = !a;
    if b == 255 { 0 } else { 1 }
}
"""


pytestmark = pytest.mark.skipif(
    not is_supported_host(), reason="AArch64 JIT needs macOS on arm64"
)


def test_jit_reversed_call_arguments_are_not_clobbered() -> None:
    from backends import get_backend

    module = get_backend("jit", trusted=True).compile(parse(lex(_REVERSED_CALL)))
    assert module["main"]() == 0


def test_jit_rejects_assignment_to_immutable_binding() -> None:
    from backends import get_backend

    with pytest.raises(JITUnsupportedError, match="immutable variable"):
        get_backend("jit", trusted=True).compile(parse(lex(_IMMUTABLE_ASSIGN)))


def test_jit_bitwise_not_on_integer() -> None:
    from backends import get_backend

    module = get_backend("jit", trusted=True).compile(parse(lex(_BITWISE_NOT)))
    assert module["main"]() == 0


def test_jit_reversed_float_arguments_are_not_clobbered() -> None:
    from backends import get_backend

    module = get_backend("jit", trusted=True).compile(parse(lex(_REVERSED_FLOAT_CALL)))
    assert module["main"]() == 0


def test_assembler_rejects_out_of_range_branch() -> None:
    assembler = arm64.Assembler()
    label = object()
    index = assembler.b(label)
    assembler._labels[label] = index + (1 << 25) + 1  # type: ignore[attr-defined]
    with pytest.raises(JITCompileError, match="out of range"):
        assembler.resolve()


def test_assembler_rejects_out_of_range_conditional_branch() -> None:
    assembler = arm64.Assembler()
    label = object()
    index = assembler.bcond(arm64.EQ, label)
    assembler._labels[label] = index + (1 << 18) + 1  # type: ignore[attr-defined]
    with pytest.raises(JITCompileError, match="out of range"):
        assembler.resolve()
