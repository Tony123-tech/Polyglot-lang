"""Definite assignment (E019) is a path-sensitive check, not a lint.

Each case is a whole program, because the property under test is what every
path into the binding has done by the time control reaches the read.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from compiler.analysis.definite_assignment import UninitializedReadError
from compiler.core.include_expander import load_program

ROOT = Path(__file__).resolve().parents[1]


def _check(source: str, tmp_path: Path) -> None:
    path = tmp_path / "case.poly"
    path.write_text(source, encoding="utf-8")
    load_program(str(path))


def test_read_before_any_assignment_is_an_error(tmp_path):
    with pytest.raises(UninitializedReadError) as caught:
        _check("fn main() -> i64 {\n    let mut x: i64;\n    x\n}", tmp_path)
    assert caught.value.code == "E019"
    assert caught.value.name == "x"


def test_one_branch_assignment_does_not_count(tmp_path):
    with pytest.raises(UninitializedReadError):
        _check(
            "fn main() -> i64 {\n"
            "    let mut x: i64;\n"
            "    if false { x = 1; }\n"
            "    x\n"
            "}",
            tmp_path,
        )


def test_loop_that_may_not_run_does_not_count(tmp_path):
    with pytest.raises(UninitializedReadError):
        _check(
            "fn main() -> i64 {\n"
            "    let mut x: i64;\n"
            "    while false { x = 1; }\n"
            "    x\n"
            "}",
            tmp_path,
        )


def test_both_branches_assign(tmp_path):
    _check(
        "fn main() -> i64 {\n"
        "    let mut x: i64;\n"
        "    if true { x = 1; } else { x = 2; }\n"
        "    x\n"
        "}",
        tmp_path,
    )


def test_returning_branch_does_not_need_the_assignment(tmp_path):
    _check(
        "fn f(c: bool) -> i64 {\n"
        "    let mut x: i64;\n"
        "    if c { x = 1; return x; }\n"
        "    x = 2;\n"
        "    x\n"
        "}",
        tmp_path,
    )


def test_initialisers_and_parameters_are_initialized(tmp_path):
    _check("fn f(x: i64) -> i64 {\n    let y: i64 = x;\n    y\n}", tmp_path)


def test_loop_with_break_after_assignment_is_initialized(tmp_path):
    _check(
        "fn main() -> i64 {\n    let mut x: i64;\n    loop { x = 1; break; }\n    x\n}",
        tmp_path,
    )


def test_check_command_prints_the_code_and_location(tmp_path):
    path = tmp_path / "bad.poly"
    path.write_text(
        "fn main() -> i64 {\n    let mut x: i64;\n    x\n}\n",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, "-m", "api.cli", "check", str(path)],
        capture_output=True,
        text=True,
        check=False,
        cwd=ROOT,
    )
    assert completed.returncode == 1
    assert "error[E019]" in completed.stderr
    assert "uninitialized binding `x`" in completed.stderr
