"""The inference surface the friendly `let` syntax depends on.

Most of it already existed in `compiler/types/framework.py`: a `let` without an
annotation gets a fresh type variable and the initializer solves it, generic
calls instantiate from the arguments, and closures take their parameter types
from the surrounding call. This batch closes the place that was still unchecked:
reassignment. `let mut x = 1; x = "s";` used to pass `check` and fail at run time
with a bare host TypeError.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from backends import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse
from compiler.types.framework import typecheck_infer_expressions


def _result(source: str):
    return typecheck_infer_expressions(parse(lex(source)))


def _run(source: str) -> object:
    ns = get_backend("python", trusted=True).compile(parse(lex(source)))
    return ns["main"]()


def test_let_without_annotation_runs() -> None:
    source = """
fn main() -> i64 {
    let x = 5;
    let s = "hi";
    let mut y = x + 2;
    y = y + 1;
    println!("{} {}", x, s);
    y
}
"""
    assert _run(source) == 8
    assert _result(source).diagnostics == ()


def test_deferred_mut_initialisation_infers_at_the_assignment() -> None:
    source = """
fn main() -> i64 {
    let mut x;
    x = 42;
    x
}
"""
    assert _run(source) == 42
    assert _result(source).diagnostics == ()


def test_reassignment_to_another_type_is_reported() -> None:
    source = """
fn main() -> i64 {
    let mut x = 1;
    x = "hello";
    x
}
"""
    diagnostics = _result(source).diagnostics
    assert any("expected i64, found String" in item.message for item in diagnostics)


def test_compound_assignment_is_checked_too() -> None:
    source = """
fn main() -> i64 {
    let mut x = 1;
    x += "hello";
    x
}
"""
    diagnostics = _result(source).diagnostics
    assert any("expected i64, found String" in item.message for item in diagnostics)


def test_binary_operands_are_unified() -> None:
    source = """
fn main() -> i64 {
    let x = 1;
    let y = x + "s";
    y
}
"""
    diagnostics = _result(source).diagnostics
    assert any("expected i64, found String" in item.message for item in diagnostics)


def test_check_command_reports_the_assignment(tmp_path: Path) -> None:
    source = tmp_path / "bad_mut.poly"
    source.write_text(
        """
fn main() -> i64 {
    let mut x = 1;
    x = "hello";
    x
}
""",
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "check", str(source)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "expected i64, found String" in result.stderr


def test_let_generalisation_instantiates_the_identity_closure() -> None:
    source = """
fn main() -> i64 {
    let id = |x| x;
    let a = id(1);
    let b = id("s");
    a
}
"""
    result = _result(source)
    assert result.diagnostics == ()
    assert _run(source) == 1


def test_mutable_closures_are_not_generalised() -> None:
    source = """
fn main() -> i64 {
    let mut id = |x| x;
    let a = id(1);
    let b = id("s");
    a
}
"""
    diagnostics = _result(source).diagnostics
    assert [item.message for item in diagnostics] == [
        "type mismatch: expected i64, found String"
    ]


def test_annotated_closure_stays_monomorphic() -> None:
    source = """
fn main() -> i64 {
    let id = |x: i64| x;
    let a = id(1);
    let b = id("s");
    a
}
"""
    diagnostics = _result(source).diagnostics
    assert any("expected i64, found String" in item.message for item in diagnostics)
