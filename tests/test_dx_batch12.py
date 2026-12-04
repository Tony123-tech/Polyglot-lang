"""Batch 12: function attributes and machine-readable check/explain output."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backends.rust.codegen import RustCodegen
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_f1_cli import _run_cli


def _rust(source: str) -> str:
    return RustCodegen().generate(parse(lex(source)))


def test_inline_always_and_cold_reach_the_rust_backend() -> None:
    code = _rust(
        "#[inline(always)]\n#[cold]\nfn f() -> i64 { 1 }\nfn main() -> i64 { f() }\n"
    )
    assert "#[inline(always)]" in code
    assert "#[cold]" in code


def test_track_caller_is_passed_through() -> None:
    assert "#[track_caller]" in _rust("#[track_caller]\nfn f() -> i64 { 1 }\n")


def test_allow_dead_code_is_passed_through() -> None:
    assert "#[allow(dead_code)]" in _rust("#[allow(dead_code)]\nfn f() -> i64 { 1 }\n")


def test_bare_allow_is_not_emitted() -> None:
    code = _rust("#[allow]\nfn f() -> i64 { 1 }\n")
    assert "#[allow]\nfn f" not in code


def test_must_use_is_kept_for_result_returning_functions() -> None:
    code = _rust(
        "#[must_use]\nfn f() -> Result<i64, i64> { Result::Ok(1) }\nfn main() -> i64 { 0 }\n"
    )
    assert "#[must_use]" in code


def test_check_json_reports_ok_for_a_clean_file(tmp_path: Path) -> None:
    path = tmp_path / "main.poly"
    path.write_text("fn main() -> i64 { 1 }\n")
    result = _run_cli("check", str(path), "--json")
    assert result.returncode == 0
    assert json.loads(result.stdout) == {"ok": True, "file": str(path)}


def test_check_json_reports_a_diagnostic(tmp_path: Path) -> None:
    path = tmp_path / "main.poly"
    path.write_text(
        "fn main() -> i64 {\n    let xs: Vec<i64> = Vec::new();\n    xs.len()\n}\n"
    )
    result = _run_cli("check", str(path), "--json")
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["diagnostics"][0]["code"] == "E001"


def test_check_quiet_prints_only_the_error_line(tmp_path: Path) -> None:
    path = tmp_path / "main.poly"
    path.write_text(
        "fn main() -> i64 {\n    let xs: Vec<i64> = Vec::new();\n    xs.len()\n}\n"
    )
    result = _run_cli("check", str(path), "--quiet")
    assert result.returncode == 1
    lines = result.stderr.strip().splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("error[E001]")


def test_check_watch_reports_a_missing_file(tmp_path: Path) -> None:
    result = _run_cli("check", str(tmp_path / "absent.poly"), "--watch")
    assert result.returncode == 2
    assert "does not exist" in result.stderr


def test_explain_json_carries_the_four_sections() -> None:
    result = _run_cli("explain", "E001", "--json")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["code"] == "E001"
    assert set(payload) == {
        "code",
        "lang",
        "title",
        "meaning",
        "wrong",
        "fixed",
        "tip",
        "partial",
    }


def test_explain_json_lists_codes() -> None:
    result = _run_cli("explain", "--json")
    assert result.returncode == 0
    codes = [item["code"] for item in json.loads(result.stdout)["codes"]]
    assert "E001" in codes and "E009" in codes


def test_rename_dry_run_does_not_write(tmp_path: Path) -> None:
    path = tmp_path / "main.poly"
    path.write_text("fn add(a: i64) -> i64 { a }\nfn main() -> i64 { add(1) }\n")
    result = _run_cli("rename", "--root", str(tmp_path), "add", "plus", "--dry-run")
    assert result.returncode == 0
    assert "would rename" in result.stdout
    assert "add" in path.read_text()


@pytest.fixture(autouse=True)
def _english_diagnostics(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the English diagnostic block these tests assert (SPEC 8.23)."""
    monkeypatch.setenv("POLYGLOT_LANG", "en")
