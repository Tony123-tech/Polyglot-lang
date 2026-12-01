"""Batch 14: `polyglot fmt` shares the LSP's whitespace rules."""

from __future__ import annotations

from pathlib import Path

from tests.test_f1_cli import _run_cli

MESSY = "fn main() -> i64 {\nlet x: i64 = 1;\n   x\n}\n"


def test_fmt_rewrites_indentation(tmp_path: Path) -> None:
    path = tmp_path / "main.poly"
    path.write_text(MESSY)
    result = _run_cli("fmt", str(path))
    assert result.returncode == 0
    assert path.read_text() == "fn main() -> i64 {\n    let x: i64 = 1;\n    x\n}\n"


def test_fmt_check_reports_without_writing(tmp_path: Path) -> None:
    path = tmp_path / "main.poly"
    path.write_text(MESSY)
    result = _run_cli("fmt", str(path), "--check")
    assert result.returncode == 1
    assert "would reformat" in result.stdout
    assert path.read_text() == MESSY


def test_fmt_leaves_formatted_files_alone(tmp_path: Path) -> None:
    path = tmp_path / "main.poly"
    clean = "fn main() -> i64 {\n    let x: i64 = 1;\n    x\n}\n"
    path.write_text(clean)
    result = _run_cli("fmt", str(path))
    assert result.returncode == 0
    assert result.stdout == ""
    assert path.read_text() == clean


def test_fmt_config_sets_the_indent_width(tmp_path: Path) -> None:
    path = tmp_path / "main.poly"
    path.write_text(MESSY)
    config = tmp_path / "fmt.json"
    config.write_text('{"indent": 2}')
    result = _run_cli("fmt", str(path), "--config", str(config))
    assert result.returncode == 0
    assert path.read_text() == "fn main() -> i64 {\n  let x: i64 = 1;\n  x\n}\n"


def test_fmt_rejects_a_bad_config(tmp_path: Path) -> None:
    path = tmp_path / "main.poly"
    path.write_text(MESSY)
    config = tmp_path / "fmt.json"
    config.write_text('{"indent": 0}')
    result = _run_cli("fmt", str(path), "--config", str(config))
    assert result.returncode == 2
    assert "indent" in result.stderr
