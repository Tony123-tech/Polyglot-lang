"""`#[verify]` requires a complete bounded symbolic proof at compile time."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

PROVED = """\
#[verify]
fn abs_diff(x: i64) -> i64 {
    if x > 0 { return x; }
    return -x;
}

fn main() -> i64 { abs_diff(-3) }
"""

INCOMPLETE = """\
#[verify(max_steps = 1)]
fn sum3(a: i64, b: i64, c: i64) -> i64 {
    let s: i64 = a + b;
    let t: i64 = s + c;
    if t > 10 { return t; }
    return 0;
}

fn main() -> i64 { sum3(1, 2, 3) }
"""

HOST_CALL = """\
#[verify]
fn f(x: i64) -> i64 {
    println!("x");
    x
}

fn main() -> i64 { 0 }
"""

NON_SCALAR = """\
#[verify]
fn half(x: f64) -> f64 { x / 2 }

fn main() -> f64 { half(1.0) }
"""

BAD_BOUND = """\
#[verify(nonsense = 3)]
fn f(x: i64) -> i64 { x }

fn main() -> i64 { 0 }
"""

UNMARKED = """\
fn f(x: i64) -> i64 { x }

fn main() -> i64 { 0 }
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "v.poly"
    path.write_text(source, encoding="utf-8")
    return path


def test_proved_function_is_accepted_and_runs(tmp_path: Path) -> None:
    result = _run_cli("run", str(_write(tmp_path, PROVED)))
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("3")


def test_exhausted_bound_is_e002(tmp_path: Path) -> None:
    result = _run_cli("check", str(_write(tmp_path, INCOMPLETE)))
    assert result.returncode == 1
    assert "E002" in result.stderr
    assert "bounded proof is incomplete" in result.stderr
    assert "VerifyIncomplete" in result.stderr


def test_host_call_is_outside_the_subset(tmp_path: Path) -> None:
    result = _run_cli("check", str(_write(tmp_path, HOST_CALL)))
    assert result.returncode == 1
    assert "E003" in result.stderr
    assert "outside the bounded subset" in result.stderr
    assert "VerifyUnsupported" in result.stderr


def test_non_scalar_signature_is_rejected(tmp_path: Path) -> None:
    result = _run_cli("check", str(_write(tmp_path, NON_SCALAR)))
    assert result.returncode == 1
    assert "parameter type `f64` is not a bounded scalar" in result.stderr


def test_unknown_bound_name_is_rejected(tmp_path: Path) -> None:
    result = _run_cli("check", str(_write(tmp_path, BAD_BOUND)))
    assert result.returncode == 1
    assert "no bound named `nonsense`" in result.stderr


def test_absent_attribute_changes_nothing(tmp_path: Path) -> None:
    result = _run_cli("run", str(_write(tmp_path, UNMARKED)))
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("0")


@pytest.mark.parametrize("backend", ["python", "native"])
def test_proof_is_checked_before_both_backends(tmp_path: Path, backend: str) -> None:
    result = _run_cli("run", str(_write(tmp_path, INCOMPLETE)), "--backend", backend)
    assert result.returncode == 1
    assert "VerifyIncomplete" in result.stderr
