"""Batch 10 DX: run --benchmark, run --coverage, check --fix, new --minimal."""

from __future__ import annotations

from pathlib import Path

from tests.test_f1_cli import _run_cli

SOURCE = """\
fn helper() -> i64 { 2 }
fn main() -> i64 { helper() }
"""

E001_SOURCE = """\
fn main() -> i64 {
    let x: i64 = 1 as usize;
    x
}
"""


def _write(tmp_path: Path, source: str, name: str = "main.poly") -> Path:
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    return path


def test_new_minimal_writes_only_main(tmp_path: Path) -> None:
    result = _run_cli("new", "--minimal", str(tmp_path / "proj"))
    assert result.returncode == 0
    files = {path.name for path in (tmp_path / "proj").iterdir()}
    assert files == {"main.poly"}


def test_new_keeps_the_readme_by_default(tmp_path: Path) -> None:
    result = _run_cli("new", str(tmp_path / "proj"))
    assert result.returncode == 0
    assert (tmp_path / "proj" / "README.md").is_file()


def test_run_benchmark_reports_percentiles(tmp_path: Path) -> None:
    path = _write(tmp_path, SOURCE)
    result = _run_cli("run", str(path), "--benchmark", "--rounds", "3")
    assert result.returncode == 0
    assert "3 runs" in result.stdout
    assert "median" in result.stdout
    assert "host timing" in result.stdout


def test_run_coverage_lists_the_declared_functions(tmp_path: Path) -> None:
    path = _write(tmp_path, SOURCE)
    result = _run_cli("run", str(path), "--coverage")
    assert result.returncode == 0
    assert "2/2 after one run of main()" in result.stdout
    assert "called: helper, main" in result.stdout


def test_check_fix_applies_the_compiler_edit(tmp_path: Path) -> None:
    path = _write(tmp_path, E001_SOURCE)
    result = _run_cli("check", str(path), "--fix")
    assert result.returncode == 0
    assert "fixed" in result.stdout
    text = path.read_text(encoding="utf-8")
    assert "as usize as i64" in text


def test_check_fix_on_a_clean_file_does_nothing(tmp_path: Path) -> None:
    path = _write(tmp_path, SOURCE)
    result = _run_cli("check", str(path), "--fix")
    assert result.returncode == 0
    assert "nothing to fix" in result.stdout
