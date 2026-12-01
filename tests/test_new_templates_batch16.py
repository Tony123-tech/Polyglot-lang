"""Batch 16: `new --template` starters stay runnable and say only what runs."""

from __future__ import annotations

from pathlib import Path

from tests.test_f1_cli import _run_cli


def _make(tmp_path: Path, *flags: str) -> Path:
    target = tmp_path / "proj"
    result = _run_cli("new", str(target), *flags)
    assert result.returncode == 0, result.stderr
    return target


def test_default_template_runs(tmp_path: Path) -> None:
    target = _make(tmp_path)
    result = _run_cli("run", str(target / "main.poly"))
    assert result.returncode == 0
    assert "hello" in result.stdout


def test_counter_template_accumulates(tmp_path: Path) -> None:
    target = _make(tmp_path, "--template", "counter")
    result = _run_cli("run", str(target / "main.poly"))
    assert result.returncode == 0
    assert result.stdout.strip().splitlines()[-1] == "10"


def test_counter_template_does_not_print_literal_braces(tmp_path: Path) -> None:
    target = _make(tmp_path, "--template", "counter")
    text = (target / "main.poly").read_text()
    assert "{i}" not in text


def test_math_template_runs(tmp_path: Path) -> None:
    target = _make(tmp_path, "--template", "math")
    result = _run_cli("run", str(target / "main.poly"))
    assert result.returncode == 0
    assert "twice(3) =" in result.stdout
    assert "6" in result.stdout


def test_unknown_template_is_refused(tmp_path: Path) -> None:
    result = _run_cli("new", str(tmp_path / "proj"), "--template", "nope")
    assert result.returncode == 2
    assert "invalid choice" in result.stderr


def test_template_with_minimal_skips_readme(tmp_path: Path) -> None:
    target = _make(tmp_path, "--template", "math", "--minimal")
    assert not (target / "README.md").exists()


def test_raw_strings_keep_backslashes(tmp_path: Path) -> None:
    path = tmp_path / "main.poly"
    path.write_text('fn main() -> i64 { print(r"a\\b\\n"); 0 }\n')
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert result.stdout == "a\\b\\n\n0\n"
