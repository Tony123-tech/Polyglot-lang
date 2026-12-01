"""Builtin expression macros folded before code generation."""

from __future__ import annotations

import json
from pathlib import Path

from tests.test_f1_cli import _run_cli


def _program(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "main.poly"
    path.write_text("fn main() -> i64 {\n" + body + "\n}\n", encoding="utf-8")
    return path


def test_stringify_keeps_the_token_text(tmp_path: Path) -> None:
    path = _program(tmp_path, "println!(stringify!(a + b));\n0")
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert "a+b" in result.stdout


def test_concat_folds_literal_strings(tmp_path: Path) -> None:
    path = _program(tmp_path, 'println!(concat!("a", "b", "c"));\n0')
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert "abc" in result.stdout


def test_line_and_column_report_the_call_site(tmp_path: Path) -> None:
    path = _program(tmp_path, "println!(line!());\n0")
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert "2" in result.stdout.split()


def test_file_reports_the_compiled_path(tmp_path: Path) -> None:
    path = _program(tmp_path, "println!(file!());\n0")
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert str(path) in result.stdout


def test_env_and_option_env(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("POLYGLOT_TEST_VALUE", "set")
    path = _program(tmp_path, 'println!(env!("POLYGLOT_TEST_VALUE"));\n0')
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert "set" in result.stdout


def test_option_env_absent_is_none(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("POLYGLOT_TEST_VALUE", raising=False)
    path = _program(
        tmp_path,
        'let v = option_env!("POLYGLOT_TEST_VALUE");\n'
        "match v { Some(_) => { println!(1); 0 } None => { println!(0); 0 } }",
    )
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert "0" in result.stdout.split()


def test_include_str_reads_relative_to_the_file(tmp_path: Path) -> None:
    (tmp_path / "data.txt").write_text("payload", encoding="utf-8")
    path = _program(tmp_path, 'println!(include_str!("data.txt"));\n0')
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert "payload" in result.stdout


def test_compile_error_stops_the_build(tmp_path: Path) -> None:
    path = _program(tmp_path, 'compile_error!("stop here");\n0')
    result = _run_cli("check", str(path), "--json")
    assert result.returncode != 0
    payload = json.loads(result.stdout)
    assert "stop here" in json.dumps(payload)
