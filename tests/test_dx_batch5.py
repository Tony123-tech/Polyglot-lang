"""Batch 5 DX: explain --example, test --coverage, repl --load."""

from __future__ import annotations

import io
from pathlib import Path

from api.repl import repl_loop
from tests.test_f1_cli import _run_cli

PROGRAM = """\
fn used(x: i64) -> i64 { x + 1 }
fn unused(x: i64) -> i64 { x - 1 }
#[test]
fn checks() -> i64 { used(1) }
fn main() -> i64 { 0 }
"""

NO_TESTS = """\
fn main() -> i64 { 0 }
"""


def test_explain_example_prints_the_snippet(tmp_path: Path) -> None:
    result = _run_cli("explain", "--example", "E001")
    assert result.returncode == 0
    assert "wrong:" in result.stdout
    assert "xs.len()" in result.stdout
    assert "xs.len() as i64" in result.stdout


def test_explain_example_marks_multi_file_codes(tmp_path: Path) -> None:
    result = _run_cli("explain", "--example", "E011")
    assert result.returncode == 0
    assert "more than one file" in result.stdout


def test_explain_example_needs_a_known_code() -> None:
    assert _run_cli("explain", "--example").returncode == 2
    assert _run_cli("explain", "--example", "E999").returncode == 1


def test_test_coverage_reports_called_and_never_called(tmp_path: Path) -> None:
    path = tmp_path / "cov.poly"
    path.write_text(PROGRAM, encoding="utf-8")
    result = _run_cli("test", str(path), "--coverage")
    assert result.returncode == 0
    assert "function coverage 2/4" in result.stdout
    assert "called: checks, used" in result.stdout
    assert "never called: main, unused" in result.stdout


def test_test_coverage_without_tests_says_so(tmp_path: Path) -> None:
    path = tmp_path / "plain.poly"
    path.write_text(NO_TESTS, encoding="utf-8")
    result = _run_cli("test", str(path), "--coverage")
    assert result.returncode == 2
    assert "no #[test] functions" in result.stdout


def test_repl_load_defines_names_for_later_lines(tmp_path: Path) -> None:
    path = tmp_path / "lib.poly"
    path.write_text(
        "fn twice(x: i64) -> i64 { x * 2 }\nfn main() -> i64 { 0 }\n", encoding="utf-8"
    )
    out = io.StringIO()
    code = repl_loop(stdin=io.StringIO("twice(3)\n"), stdout=out, load=[str(path)])
    assert code == 0
    assert out.getvalue().strip() == "6"


def test_repl_load_failure_ends_before_reading() -> None:
    out = io.StringIO()
    code = repl_loop(stdin=io.StringIO(""), stdout=out, load=["/nonexistent/lib.poly"])
    assert code == 2
