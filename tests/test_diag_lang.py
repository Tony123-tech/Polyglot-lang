"""SPEC 8.23.13: the CLI's diagnostic block defaults to Traditional Chinese.

The block itself is assembled at the raise site, so the localisation happens in
``api.diag_lang`` at the printing boundary: the code's hand-written
title/meaning/tip plus a Chinese envelope, with the compiler's original sentence
kept underneath. ``--lang en`` (or ``POLYGLOT_LANG=en``) must reproduce the old
English block byte for byte.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from api import diag_lang

ROOT = Path(__file__).resolve().parent.parent

TYPE_ERROR = """fn f(xs: Vec<i64>) -> i64 {
    xs.len()
}
fn main() -> i64 { 0 }
"""

ENGLISH_BLOCK = (
    "error[E001]: type mismatch at line 2, column 7\n"
    "  found:    usize\n"
    "  expected: i64\n"
    "  help: write `as i64` here\n"
    "  note: `as` may wrap or truncate the value; check the range first\n"
    "  at: line 2, column 7 (span 32..34)\n"
)


def _run(*args: str, lang: str | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    pythonpath = str(ROOT)
    if env.get("PYTHONPATH"):
        pythonpath = pythonpath + os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = pythonpath
    env.pop("POLYGLOT_LANG", None)
    if lang is not None:
        env["POLYGLOT_LANG"] = lang
    return subprocess.run(
        [sys.executable, "-m", "api.cli", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _source_file(directory: str) -> str:
    path = Path(directory) / "t.poly"
    path.write_text(TYPE_ERROR, encoding="utf-8")
    return str(path)


def test_check_defaults_to_traditional_chinese_without_a_flag_or_env() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", _source_file(d))
    assert result.returncode == 1
    assert result.stderr.startswith("錯誤[E001]：型別不符\n")
    assert "  意思：" in result.stderr
    assert "  提示：" in result.stderr
    assert "  位置：第 2 行，第 7 列" in result.stderr


def test_localised_block_keeps_the_compiler_sentence_verbatim() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", _source_file(d))
    assert "  原文：\n    type mismatch at line 2, column 7\n" in result.stderr
    assert "      found:    usize\n" in result.stderr
    assert "      expected: i64\n" in result.stderr


def test_check_lang_en_restores_the_original_english_block() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", _source_file(d), "--lang", "en")
    assert result.returncode == 1
    assert ENGLISH_BLOCK in result.stderr
    assert "錯誤" not in result.stderr


def test_lang_env_var_en_restores_the_original_english_block() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", _source_file(d), lang="en")
    assert ENGLISH_BLOCK in result.stderr
    assert "錯誤" not in result.stderr


def test_run_uses_the_same_default_block() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("run", _source_file(d))
    assert result.returncode == 1
    assert result.stderr.startswith("錯誤[E001]：型別不符\n")


def test_run_honours_the_environment_variable() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("run", _source_file(d), lang="en")
    assert ENGLISH_BLOCK in result.stderr
    assert "錯誤" not in result.stderr


def test_simplified_chinese_gets_its_own_envelope() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", _source_file(d), lang="zh-Hans")
    assert result.stderr.startswith("错误[E001]：类型不匹配\n")
    assert "  位置：第 2 行，第 7 列" in result.stderr


def test_a_catalog_without_an_envelope_keeps_the_english_block() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", _source_file(d), lang="ja")
    assert ENGLISH_BLOCK in result.stderr


def test_first_line_only_consumers_see_the_localised_head() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", "--quiet", _source_file(d))
    assert result.stderr.strip() == "錯誤[E001]：型別不符"


def test_render_ignores_blocks_it_did_not_produce() -> None:
    traceback = 'Traceback (most recent call last):\n  File "x.py", line 1\n'
    assert diag_lang.render(traceback, "zh-Hant") is None
    assert diag_lang.render("", "zh-Hant") is None


def test_render_reports_an_unknown_position_without_inventing_one() -> None:
    block = "error[E012]: cannot append this type\n  found: i64\n"
    text = diag_lang.render(block, "zh-Hant")
    assert text is not None
    assert "  位置：不明" in text
    assert "  原文：\n    cannot append this type\n      found: i64" in text


def test_render_falls_back_to_the_bare_code_when_the_catalog_has_no_title() -> None:
    block = "error[E999]: not a real code\n"
    text = diag_lang.render(block, "zh-Hant")
    assert text is not None
    assert text.splitlines()[0] == "錯誤[E999]"


def test_render_returns_none_for_english() -> None:
    block = "error[E001]: type mismatch at line 1, column 1\n"
    assert diag_lang.render(block, "en") is None
    assert diag_lang.render(block, None) is None


@pytest.mark.parametrize("lang", ["zh-TW", "zh-HK", "繁體", "traditional"])
def test_aliases_reach_the_traditional_chinese_envelope(lang: str) -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", _source_file(d), lang=lang)
    assert result.stderr.startswith("錯誤[E001]：型別不符\n")
