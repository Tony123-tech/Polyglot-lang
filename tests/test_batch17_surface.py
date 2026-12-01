"""Batch 17: the duplicate machine-readable flags resolve to one implementation."""

from __future__ import annotations

from tests.test_f1_cli import _run_cli


def _help(*args: str) -> str:
    return _run_cli(*args, "--help").stdout


def test_check_flags_are_on_one_command() -> None:
    text = _help("check")
    for flag in ("--fix", "--watch", "--quiet", "--json"):
        assert flag in text


def test_explain_json_flag_exists() -> None:
    assert "--json" in _help("explain")
