"""Batch 4 documentation and i18n: apidoc, perf baseline, i18n, diff page, error wiki."""

from __future__ import annotations

from pathlib import Path

import pytest

from api import apidoc, astdiff_html, error_wiki, i18n
from api.beginner import PLAIN
from api.cli import _ERROR_EXPLAINERS
from tools import perf_regression as perf


def _run_cli(*args: str):
    from tests.test_f1_cli import _run_cli as helper

    return helper(*args)


DOC_SOURCE = """\
/// Adds two values.
///
/// A second paragraph.
fn add(a: i64, b: i64) -> i64 { a + b }

fn undocumented(a: i64) -> i64 { a }

/// A point.
struct Point { x: i64 }

/// A constant.
const LIMIT: i64 = 10;
"""


# -- apidoc ---------------------------------------------------------------


def test_doc_block_pairs_with_the_declaration_below_it():
    items = {item.name: item for item in apidoc.collect(DOC_SOURCE)}
    assert "Adds two values." in items["add"].doc
    assert "A second paragraph." in items["add"].doc
    assert items["undocumented"].doc == ""


def test_a_blank_line_breaks_the_block():
    source = "/// orphan\n\nfn f() -> i64 { 0 }\n"
    items = apidoc.collect(source)
    assert items[0].doc == ""


def test_signature_comes_from_the_ast_not_the_doc():
    items = {item.name: item for item in apidoc.collect(DOC_SOURCE)}
    assert items["add"].signature == "fn add(a: i64, b: i64) -> i64"
    assert items["Point"].signature == "struct Point { x: i64 }"


def test_markdown_lists_undocumented_items_separately():
    text = apidoc.markdown(DOC_SOURCE, "api")
    assert "### `fn add(a: i64, b: i64) -> i64`" in text
    assert "## Missing docs" in text
    assert "fn undocumented(a: i64) -> i64" in text


def test_build_uses_a_section_per_file(tmp_path: Path):
    (tmp_path / "a.poly").write_text(DOC_SOURCE, encoding="utf-8")
    (tmp_path / "b.poly").write_text(
        "/// Doc.\nfn g() -> i64 { 0 }\n", encoding="utf-8"
    )
    text = apidoc.build(tmp_path)
    assert text.count("\n## `") == 2
    assert "### `fn g() -> i64`" in text


def test_docs_generate_writes_the_file(tmp_path: Path):
    (tmp_path / "a.poly").write_text(DOC_SOURCE, encoding="utf-8")
    out = tmp_path / "api.md"
    result = _run_cli("docs", "--generate", str(tmp_path), "--out", str(out))
    assert result.returncode == 0 and "wrote" in result.stdout
    assert "fn add" in out.read_text(encoding="utf-8")


# -- perf baseline --------------------------------------------------------


def _baseline(seconds: float = 0.1) -> perf.Baseline:
    return perf.Baseline("w", seconds, "test host", "0.4.0")


def test_perf_within_tolerance_passes():
    assert perf.evaluate(_baseline(), 0.12, 1.35).ok


def test_perf_over_tolerance_fails_with_both_numbers():
    verdict = perf.evaluate(_baseline(), 0.2, 1.35)
    assert not verdict.ok
    text = "\n".join(verdict.render())
    assert "regression" in text and "100.0 ms" in text and "200.0 ms" in text


def test_perf_ratio_is_reported():
    assert perf.evaluate(_baseline(0.1), 0.15, 1.35).ratio == pytest.approx(1.5)


def test_perf_record_and_load_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(perf, "measure", lambda source=perf.WORKLOAD, repeats=5: 0.02)
    path = tmp_path / "baseline.json"
    recorded = perf.record(path, repeats=1)
    loaded = perf.load(path)
    assert loaded.median_seconds == pytest.approx(0.02)
    assert loaded.workload == recorded.workload
    assert "Python" in loaded.recorded_on


def test_perf_check_without_a_baseline_is_an_error(tmp_path: Path):
    result = _run_cli("--help")
    assert result.returncode == 0
    code = perf.main(["--check", "--baseline", str(tmp_path / "missing.json")])
    assert code == 1


# -- i18n -----------------------------------------------------------------


def test_catalogs_cover_every_code_and_plain_text():
    for lang in ("en", "zh-Hant"):
        catalog = i18n.load(lang)
        for code in _ERROR_EXPLAINERS:
            assert f"code.{code}.title" in catalog
            assert f"code.{code}.meaning" in catalog
            assert f"code.{code}.tip" in catalog
            if code in PLAIN:
                assert f"plain.{code}" in catalog


def test_english_catalog_matches_the_source_strings():
    catalog = i18n.load("en")
    for code, entry in _ERROR_EXPLAINERS.items():
        assert catalog[f"code.{code}.title"] == entry["title"]
        assert catalog[f"code.{code}.meaning"] == entry["meaning"]


def test_translated_explainer_keeps_the_code_samples():
    entry = _ERROR_EXPLAINERS["E001"]
    translated = i18n.translated_explainer("zh-Hant", "E001", entry)
    assert translated["title"] == "型別不符"
    assert translated["wrong"] == entry["wrong"]


def test_unknown_language_names_the_available_ones():
    with pytest.raises(i18n.I18nError) as caught:
        i18n.load("xx")
    assert "en" in str(caught.value) and "zh-Hant" in str(caught.value)


def test_explain_translates_prose_and_says_what_stays_english():
    result = _run_cli("explain", "E001", "--lang", "zh-Hant")
    assert result.returncode == 0
    assert "型別不符" in result.stdout
    assert "意思：" in result.stdout
    assert "仍然係英文" in result.stdout
    assert "Meaning:" not in result.stdout


def test_beginner_text_is_translated(tmp_path: Path):
    file = tmp_path / "bad.poly"
    file.write_text(
        "fn main() -> i64 { let x: i64 = 1; assert_type::<f64>(x); x }\n",
        encoding="utf-8",
    )
    result = _run_cli("check", str(file), "--beginner", "--lang", "zh-Hant")
    assert result.returncode == 1
    assert "plain:" in result.stderr
    assert "型別" in result.stderr


def test_extractor_reproduces_the_english_catalog(tmp_path: Path):
    from tools import extract_i18n

    path = tmp_path / "en.yaml"
    assert extract_i18n.main(["--out", str(path)]) == 0
    assert i18n.load("en")["code.E001.title"] == "type mismatch"
    assert path.read_text(encoding="utf-8").count("code.E00") >= 9


# -- AST diff page --------------------------------------------------------

BEFORE = "fn area(p: i64) -> i64 { p }\nfn gone() -> i64 { 0 }\nfn main() -> i64 { area(1) }\n"
AFTER = "fn area(p: i64) -> f64 { p as f64 }\nfn main() -> i64 { 0 }\n"


def test_diff_page_marks_changed_and_removed_declarations():
    page = astdiff_html.build(BEFORE, AFTER, "a.poly", "b.poly")
    assert 'class="node changed"' in page
    assert 'class="node removed"' in page
    assert "a.poly" in page and "b.poly" in page


def test_diff_page_animates_one_change_per_step():
    page = astdiff_html.build(BEFORE, AFTER)
    assert "Play changes" in page
    assert "querySelectorAll('.node.changed')" in page
    assert "classList.add('hit')" in page


def test_diff_page_states_what_it_does_not_do():
    page = astdiff_html.build(BEFORE, AFTER)
    assert "does not re-layout the tree" in page


def test_diff_command_writes_the_page(tmp_path: Path):
    before = tmp_path / "a.poly"
    after = tmp_path / "b.poly"
    before.write_text(BEFORE, encoding="utf-8")
    after.write_text(AFTER, encoding="utf-8")
    out = tmp_path / "page.html"
    result = _run_cli("diff", str(before), str(after), "--animate", "--out", str(out))
    assert result.returncode == 0 and "wrote" in result.stdout
    assert out.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


# -- error wiki -----------------------------------------------------------


def test_wiki_has_one_anchored_section_per_code():
    page = error_wiki.build_html(_ERROR_EXPLAINERS)
    for code in _ERROR_EXPLAINERS:
        assert f'<section id="{code}">' in page
    assert page.count("<section") == len(_ERROR_EXPLAINERS)


def test_wiki_escapes_html_in_the_metadata():
    entry = {
        "E001": {
            "title": "a < b",
            "meaning": "x & y",
            "wrong": "<x>",
            "fixed": "<y>",
            "tip": "z",
        }
    }
    page = error_wiki.build_html(entry)
    assert "a &lt; b" in page
    assert "&lt;x&gt;" in page
    assert "<x>" not in page


def test_wiki_includes_the_plain_paragraph():
    page = error_wiki.build_html(_ERROR_EXPLAINERS)
    assert "In plain words:" in page
    assert "Two types met where one was expected" in page


def test_wiki_command_writes_the_page(tmp_path: Path):
    out = tmp_path / "wiki.html"
    result = _run_cli("explain", "--wiki", "--out", str(out))
    assert result.returncode == 0 and "wrote" in result.stdout
    assert "Polyglot error codes" in out.read_text(encoding="utf-8")
