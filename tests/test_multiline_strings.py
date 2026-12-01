"""A string literal may span lines, and the newline survives."""

from __future__ import annotations

from pathlib import Path

from tests.test_f1_cli import _run_cli


def _program(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "main.poly"
    path.write_text("fn main() -> i64 {\n" + body + "\n}\n", encoding="utf-8")
    return path


def test_triple_quoted_literal_keeps_the_newline(tmp_path: Path) -> None:
    path = _program(tmp_path, 'println!("""first\nsecond""");\n0')
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:2] == ["first", "second"]


def test_escaped_newline_is_the_same_value(tmp_path: Path) -> None:
    path = _program(tmp_path, 'println!("first\\nsecond");\n0')
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:2] == ["first", "second"]


def test_raw_literal_spans_lines_without_escapes(tmp_path: Path) -> None:
    path = _program(tmp_path, 'println!(r"a\\nb");\n0')
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert "a\\nb" in result.stdout


def test_escapes_still_run_inside_a_multiline_literal(tmp_path: Path) -> None:
    path = _program(tmp_path, 'println!("""a\\tb""");\n0')
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert "a\tb" in result.stdout


def test_an_unterminated_multiline_literal_is_an_error(tmp_path: Path) -> None:
    path = _program(tmp_path, 'println!("""never closed");\n0')
    result = _run_cli("check", str(path))
    assert result.returncode != 0
    assert "unterminated" in result.stdout + result.stderr
