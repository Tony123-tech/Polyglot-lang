"""`if`/`match` branches are block-valued on every backend."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from backends.python.translator import compile_rust
from backends.rust.codegen import RustCodegen
from compiler.core.lexer import lex
from compiler.core.parser import parse
from compiler.types.framework import typecheck_assignment_diagnostics
from tests._native_parity import parity_backends
from tests.test_interpolation import ROOT

IF_VALUE = """
fn pick(x: i64) -> i64 {
    let y = if x > 0 {
        let base = x * 2;
        base + 1
    } else {
        0
    };
    y
}

fn main() -> i64 {
    println!("{}", pick(3));
    println!("{}", pick(0));
    0
}
"""

MATCH_VALUE = """
fn classify(x: i64) -> i64 {
    let label = match x {
        1 => {
            let y = 2;
            y
        },
        _ => 0,
    };
    label
}

fn main() -> i64 {
    println!("{}", classify(1));
    println!("{}", classify(9));
    0
}
"""

NEXT_VALUE = """
struct Counter {
    n: i64,
}

impl Counter {
    fn new(n: i64) -> Counter {
        Counter { n: n }
    }

    fn next(&mut self) -> Option<i64> {
        if self.n > 0 {
            let value = self.n;
            self.n = self.n - 1;
            Option::Some(value)
        } else {
            Option::None
        }
    }
}

fn main() -> i64 {
    let mut counter = Counter::new(2);
    while let Option::Some(value) = counter.next() {
        println!("v={}", value);
    }
    0
}
"""

MATCH_ARM_RETURN = """
fn blockval_match_return(n: i64) -> Option<i64> {
    match n {
        0 => { return Some(1); }
        _ => { return None; }
    }
}

fn blockval_match_return_plain(n: i64) -> Option<i64> {
    match n {
        1 => return Some(2),
        _ => return None,
    }
}
"""

SOURCES = {
    "blockval_match_return": MATCH_ARM_RETURN,
}

UNIT_BRANCH = """
fn touch(flag: bool) {
    if flag {
        let left = 1;
        println!("left={}", left);
    } else {
        let right = 2;
        println!("right={}", right);
    }
}

fn main() -> i64 {
    touch(true);
    touch(false);
    0
}
"""


def _run(body: str, tmp_path: Path, backend: str) -> subprocess.CompletedProcess[str]:
    program = tmp_path / "main.poly"
    program.write_text(body, encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env.pop("POLYGLOT_CLI_SUBPROCESS", None)
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(program), "--backend", backend],
        check=False,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
    )


def _outputs(body: str, tmp_path: Path) -> dict[str, list[str]]:
    seen: dict[str, list[str]] = {}
    for backend in parity_backends():
        completed = _run(body, tmp_path, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        seen[backend] = [line for line in completed.stdout.splitlines() if line.strip()]
    return seen


def test_if_branch_value_on_both_backends(tmp_path: Path) -> None:
    seen = _outputs(IF_VALUE, tmp_path)
    assert seen["python"][:2] == ["7", "0"]
    assert seen["native"][:2] == ["7", "0"]


def test_match_branch_value_on_both_backends(tmp_path: Path) -> None:
    seen = _outputs(MATCH_VALUE, tmp_path)
    assert seen["python"][:2] == ["2", "0"]
    assert seen["native"][:2] == ["2", "0"]


def test_iterator_next_returns_branch_value(tmp_path: Path) -> None:
    seen = _outputs(NEXT_VALUE, tmp_path)
    assert seen["python"][:2] == ["v=2", "v=1"]
    assert seen["native"][:2] == ["v=2", "v=1"]


def test_branch_without_tail_is_unit(tmp_path: Path) -> None:
    seen = _outputs(UNIT_BRANCH, tmp_path)
    assert seen["python"][:2] == ["left=1", "right=2"]
    assert seen["native"][:2] == ["left=1", "right=2"]


def test_backends_agree(tmp_path: Path) -> None:
    for body in (IF_VALUE, MATCH_VALUE, NEXT_VALUE, UNIT_BRANCH):
        seen = _outputs(body, tmp_path)
        assert seen["python"] == seen["native"], body


def test_match_arm_return_reference_lane() -> None:
    program = parse(lex(MATCH_ARM_RETURN))
    assert typecheck_assignment_diagnostics(program) == ()
    namespace = compile_rust(program)
    option = namespace["_Option"]
    assert namespace["blockval_match_return"](0) == option.some(1)
    assert namespace["blockval_match_return"](5) == option.none()
    assert namespace["blockval_match_return_plain"](1) == option.some(2)
    assert namespace["blockval_match_return_plain"](5) == option.none()


@pytest.mark.native
def test_match_arm_return_native_lane(native_ns) -> None:
    assert native_ns["blockval_match_return"](0) == 1
    assert native_ns["blockval_match_return"](5) is None
    assert native_ns["blockval_match_return_plain"](1) == 2
    assert native_ns["blockval_match_return_plain"](5) is None


def test_match_arm_return_codegen_keeps_return() -> None:
    rust = RustCodegen().generate(parse(lex(MATCH_ARM_RETURN)))
    assert "0 => { return Some(1); }" in rust
    assert "1 => return Some(2)," in rust
