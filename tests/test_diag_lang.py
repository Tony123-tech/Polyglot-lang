"""SPEC 8.23.13: the CLI's diagnostic block is English by default.

The block itself is assembled at the raise site, so the localisation happens in
``api.diag_lang`` at the printing boundary: the code's hand-written
title/meaning/tip plus a translated envelope, with the compiler's original
sentence kept underneath. English is the default, so no flag means the old block
byte for byte; ``--lang zh-Hant`` (or ``POLYGLOT_LANG=zh-Hant``) asks for the
Chinese frame.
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


def test_check_prints_the_english_block_without_a_flag_or_env() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", _source_file(d))
    assert result.returncode == 1
    assert ENGLISH_BLOCK in result.stderr
    assert "錯誤" not in result.stderr


def test_run_prints_the_english_block_by_default() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("run", _source_file(d))
    assert result.returncode == 1
    assert ENGLISH_BLOCK in result.stderr
    assert "錯誤" not in result.stderr


def test_lang_flag_selects_traditional_chinese() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", _source_file(d), "--lang", "zh-Hant")
    assert result.returncode == 1
    assert result.stderr.startswith("錯誤[E001]：型別不符\n")
    assert "  意思：" in result.stderr
    assert "  提示：" in result.stderr
    assert "  位置：第 2 行，第 7 列" in result.stderr


def test_lang_env_var_selects_traditional_chinese() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", _source_file(d), lang="zh-Hant")
    assert result.stderr.startswith("錯誤[E001]：型別不符\n")


def test_localised_block_keeps_the_compiler_sentence_verbatim() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", _source_file(d), "--lang", "zh-Hant")
    assert "  原文：\n    type mismatch at line 2, column 7\n" in result.stderr
    assert "      found:    usize\n" in result.stderr
    assert "      expected: i64\n" in result.stderr


def test_run_honours_the_lang_flag_too() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("run", _source_file(d), "--lang", "zh-Hant")
    assert result.returncode == 1
    assert result.stderr.startswith("錯誤[E001]：型別不符\n")


def test_build_honours_the_lang_flag_too() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("build", _source_file(d), "--lang", "zh-Hant")
    assert result.returncode == 1
    assert result.stderr.startswith("錯誤[E001]：型別不符\n")


def test_simplified_chinese_gets_its_own_envelope() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", _source_file(d), lang="zh-Hans")
    assert result.stderr.startswith("错误[E001]：类型不匹配\n")
    assert "  位置：第 2 行，第 7 列" in result.stderr


def test_a_catalog_without_an_envelope_keeps_the_english_block() -> None:
    with tempfile.TemporaryDirectory() as d:
        result = _run("check", _source_file(d), lang="ja")
    assert ENGLISH_BLOCK in result.stderr


def test_first_line_only_consumers_follow_the_flag() -> None:
    with tempfile.TemporaryDirectory() as d:
        english = _run("check", "--quiet", _source_file(d))
    assert english.stderr.strip() == "error[E001]: type mismatch at line 2, column 7"

    with tempfile.TemporaryDirectory() as d:
        chinese = _run("check", "--quiet", _source_file(d), "--lang", "zh-Hant")
    assert chinese.stderr.strip() == "錯誤[E001]：型別不符"


def test_render_ignores_blocks_it_did_not_produce() -> None:
    traceback = 'Traceback (most recent call last):\n  File "x.py", line 1\n'
    assert diag_lang.render(traceback, "zh-Hant") is None
    assert diag_lang.render("", "zh-Hant") is None


def test_render_leaves_an_uncoded_diagnostic_in_english() -> None:
    """No code means no catalog entry to head the block with."""
    block = "error: expected item, got IDENT 'include' at 1:1\n  at: line 1, column 1\n"
    assert diag_lang.render(block, "zh-Hant") is None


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
        result = _run("check", _source_file(d), "--lang", lang)
    assert result.stderr.startswith("錯誤[E001]：型別不符\n")
