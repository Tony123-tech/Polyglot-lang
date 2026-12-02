"""`polyglot test --generate --filter` narrows the generated cases by name."""

from __future__ import annotations

from pathlib import Path

from tests.test_f1_cli import _run_cli

SOURCE = """\
fn add_one(x: i64) -> i64 { x + 1 }

fn mul_two(x: i64) -> i64 { x * 2 }

fn main() -> i64 { 0 }
"""


def test_filter_keeps_only_matching_functions(tmp_path: Path) -> None:
    path = tmp_path / "m.poly"
    path.write_text(SOURCE, encoding="utf-8")
    result = _run_cli("test", str(path), "--generate", "--filter", "add")
    assert result.returncode == 0, result.stderr
    assert "for 1 function(s)" in result.stdout
    assert "skipped `mul_two`: filtered out by --filter add" in result.stdout


def test_filter_without_matches_generates_nothing(tmp_path: Path) -> None:
    path = tmp_path / "m.poly"
    path.write_text(SOURCE, encoding="utf-8")
    result = _run_cli("test", str(path), "--generate", "--filter", "zzz")
    assert result.returncode == 0, result.stderr
    assert "for 0 function(s)" in result.stdout
    assert "filtered out by --filter zzz" in result.stdout


def test_no_filter_keeps_every_function(tmp_path: Path) -> None:
    path = tmp_path / "m.poly"
    path.write_text(SOURCE, encoding="utf-8")
    result = _run_cli("test", str(path), "--generate")
    assert result.returncode == 0, result.stderr
    assert "for 3 function(s)" in result.stdout
    assert "--filter" not in result.stdout
