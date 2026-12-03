"""`Box<dyn A + B>` dispatches through one merged vtable."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from backends.c99 import emit
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_interpolation import ROOT
from zig import compile_zig

SOURCE = """
trait Shape { fn area(&self) -> i64; }
trait Label { fn rank(&self) -> i64; }
struct Sq { s: i64 }
impl Shape for Sq { fn area(&self) -> i64 { self.s * self.s } }
impl Label for Sq { fn rank(&self) -> i64 { self.s + 4 } }
fn main() -> i64 {
    let b: Box<dyn Shape + Label> = Box::new(Sq { s: 3 });
    b.area() + b.rank()
}
"""


def _run_python(tmp_path: Path) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "main.poly"
    path.write_text(SOURCE, encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env.pop("POLYGLOT_CLI_SUBPROCESS", None)
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path), "--backend", "python"],
        check=False,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
    )


def test_display_names_both_bounds() -> None:
    from compiler.core.ast_nodes import type_display_name

    program = parse(lex("fn f(b: Box<dyn Shape + Label>) -> i64 { 0 }"))
    annotation = program.items[0].params[0].ty
    assert type_display_name(annotation) == "Box<dyn Shape + Label>"


def test_python_dispatches_each_bound(tmp_path: Path) -> None:
    completed = _run_python(tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip().splitlines()[-1] == "16"


@pytest.mark.skipif(
    shutil.which("cc") is None and shutil.which("gcc") is None,
    reason="no host C compiler",
)
def test_c99_merges_vtable_slots(tmp_path: Path) -> None:
    from backends.c99.compiler import find_cc

    body = emit(parse(lex(SOURCE)))
    path = tmp_path / "dyn.c"
    path.write_text(
        body + "\nint main(void){return (int)pg_main();}\n", encoding="utf-8"
    )
    exe = tmp_path / "dyn"
    completed = subprocess.run(
        [find_cc(), "-std=c11", "-O1", "-g", "-o", str(exe), str(path)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    run = subprocess.run(
        [str(exe)], check=False, capture_output=True, text=True, timeout=60
    )
    assert run.returncode == 16, run.stderr


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_merges_vtable_slots() -> None:
    namespace = compile_zig(parse(lex(SOURCE)))
    assert namespace["main"]() == 16


def test_duplicate_bound_is_rejected() -> None:
    from compiler.core.parser import ParseError

    with pytest.raises(ParseError, match="duplicate bound `Shape`"):
        parse(lex("fn f(b: Box<dyn Shape + Shape>) -> i64 { 0 }"))


def test_method_shared_by_two_bounds_is_ambiguous() -> None:
    from runtime.diagnostics import PillarError
    from runtime.feature_gates import check_dyn_bound_ambiguity

    program = parse(
        lex(
            """
trait A { fn len(&self) -> i64; }
trait B { fn len(&self) -> i64; }
fn f(b: Box<dyn A + B>) -> i64 { b.len() }
"""
        )
    )
    with pytest.raises(PillarError) as error:
        check_dyn_bound_ambiguity(program)
    assert error.value.code == "E003"
