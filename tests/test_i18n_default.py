"""English is the shipped default message language (SPEC 10.120).

The catalog layer already served `--lang`; what the resolution order fixes is
that `--lang` wins, then `POLYGLOT_LANG`, then the default, and the default is
`en` because that is the language most readers of a young compiler arrive with.
Every other catalog is one flag away, and `zh-Hant` stays hand-written rather
than generated.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from api import i18n

ROOT = Path(__file__).resolve().parent.parent


def _run_cli(*args: str, env_lang: str | None = None):
    from tests.test_f1_cli import _run_cli as helper

    previous = os.environ.get("POLYGLOT_LANG")
    if env_lang is None:
        os.environ.pop("POLYGLOT_LANG", None)
    else:
        os.environ["POLYGLOT_LANG"] = env_lang
    try:
        return helper(*args)
    finally:
        if previous is None:
            os.environ.pop("POLYGLOT_LANG", None)
        else:
            os.environ["POLYGLOT_LANG"] = previous


def test_default_language_is_english():
    assert i18n.DEFAULT_LANG == "en"


def test_resolution_order_is_flag_then_env_then_default():
    assert i18n.resolve_lang(None) == "en"
    os.environ["POLYGLOT_LANG"] = "zh-Hant"
    try:
        assert i18n.resolve_lang(None) == "zh-Hant"
        assert i18n.resolve_lang("ja") == "ja"
    finally:
        os.environ.pop("POLYGLOT_LANG")


def test_common_spellings_alias_onto_the_catalogs():
    for spelling in ("zh", "zh-TW", "zh-HK", "繁體", "繁體中文", "traditional"):
        assert i18n.resolve_lang(spelling) == "zh-Hant"
    for spelling in ("en-US", "en-GB", "English"):
        assert i18n.resolve_lang(spelling) == "en"


def test_unknown_language_is_still_refused():
    with pytest.raises(i18n.I18nError) as caught:
        i18n.resolve_lang("eo")
    assert "zh-Hant" in str(caught.value)


def test_explain_defaults_to_english_labels():
    result = _run_cli("explain", "E001")
    assert result.returncode == 0
    assert "type mismatch" in result.stdout
    assert "  Meaning:" in result.stdout
    assert "意思：" not in result.stdout


def test_explain_speaks_traditional_chinese_on_request():
    result = _run_cli("explain", "E001", "--lang", "zh-Hant")
    assert result.returncode == 0
    assert "型別不符" in result.stdout
    assert "意思：" in result.stdout
    assert "錯誤寫法：" in result.stdout


def test_environment_variable_changes_the_language():
    result = _run_cli("explain", "E001", env_lang="zh-Hant")
    assert result.returncode == 0
    assert " 意思：" in result.stdout


def test_the_flag_wins_over_the_environment():
    result = _run_cli("explain", "E001", "--lang", "en", env_lang="zh-Hant")
    assert result.returncode == 0
    assert "  Meaning:" in result.stdout
    assert "意思：" not in result.stdout


def test_code_list_is_english_by_default():
    result = _run_cli("explain")
    assert result.returncode == 0
    assert "Polyglot error codes:" in result.stdout


def test_unknown_language_on_the_cli_exits_two_with_the_catalogs():
    result = _run_cli("explain", "E001", "--lang", "eo")
    assert result.returncode == 2
    expected = ", ".join(sorted(p.stem for p in (ROOT / "i18n").glob("*.yaml")))
    assert f"available: {expected}" in result.stderr


def test_beginner_paragraph_follows_the_flag(tmp_path: Path):
    file = tmp_path / "bad.poly"
    file.write_text(
        "fn main() -> i64 { let x: i64 = 1; assert_type::<f64>(x); x }\n",
        encoding="utf-8",
    )
    default = _run_cli("check", str(file), "--beginner")
    assert default.returncode == 1
    assert "plain:" in default.stderr
    assert "型別" not in default.stderr

    chinese = _run_cli("check", str(file), "--beginner", "--lang", "zh-Hant")
    assert chinese.returncode == 1
    assert "型別" in chinese.stderr


def test_both_catalogs_carry_the_translated_labels():
    langs = [p.stem for p in sorted((ROOT / "i18n").glob("*.yaml"))]
    assert len(langs) >= 2
    for lang in langs:
        catalog = i18n.load(lang)
        for key in ("codes", "hint", "meaning", "wrong", "fixed", "tip", "partial"):
            assert f"label.{key}" in catalog, (lang, key)
    assert i18n.label("zh-Hant", "meaning") == "意思："
    assert i18n.label("en", "meaning") == "Meaning:"
    assert i18n.label(None, "meaning") == "Meaning:"  # type: ignore[arg-type]
