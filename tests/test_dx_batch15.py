"""Batch 15: REPL history and debugger watch mode."""

from __future__ import annotations

from pathlib import Path

from tests.test_f1_cli import _run_cli


def test_repl_history_appends_submitted_lines(tmp_path: Path, monkeypatch) -> None:
    history = tmp_path / "history.txt"
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("let x = 1;\nx + 1\n"))
    result = _run_cli("repl", "--history", str(history))
    assert result.returncode == 0
    assert history.read_text() == "let x = 1;\nx + 1\n"


def test_repl_history_skips_blank_lines(tmp_path: Path, monkeypatch) -> None:
    history = tmp_path / "history.txt"
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("\n  \nlet y = 2;\n"))
    _run_cli("repl", "--history", str(history))
    assert history.read_text() == "let y = 2;\n"


def test_debug_watch_reports_a_missing_file(tmp_path: Path) -> None:
    result = _run_cli("debug", str(tmp_path / "absent.poly"), "--watch")
    assert result.returncode == 2
    assert "does not exist" in result.stderr


def test_debug_without_watch_still_runs(tmp_path: Path) -> None:
    path = tmp_path / "main.poly"
    path.write_text("fn main() -> i64 { 1 }\n")
    commands = tmp_path / "commands.txt"
    commands.write_text("continue\n")
    result = _run_cli("debug", str(path), "--commands", str(commands))
    assert result.returncode == 0
    assert "program finished" in result.stdout
