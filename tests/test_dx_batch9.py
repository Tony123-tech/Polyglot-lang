"""Batch 9: constant expressions and the docs --json/coverage/index/search/test views."""

from __future__ import annotations

from api.apidoc import as_json, coverage_line, examples, index_lines, search
from tests.test_f1_cli import _run_cli

SOURCE = """\
/// Add one.
///
/// ```polyglot
/// fn main() -> i64 { 1 + 1 }
/// ```
pub fn add_one(x: i64) -> i64 { x + 1 }

pub fn undocumented_helper() -> i64 { 2 }
"""

CONST = """\
const BASE: i64 = 2 + 3;
const TOTAL: i64 = BASE * 2;
fn main() -> i64 { TOTAL }
"""


def test_const_expressions_are_evaluated(tmp_path) -> None:
    path = tmp_path / "c.poly"
    path.write_text(CONST, encoding="utf-8")
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert result.stdout.strip() == "10"


def test_json_lists_declarations_and_marks_documentation() -> None:
    import json

    payload = json.loads(as_json(SOURCE))
    names = {entry["name"]: entry["documented"] for entry in payload}
    assert names["add_one"] is True
    assert names["undocumented_helper"] is False


def test_coverage_counts_documented_declarations() -> None:
    assert coverage_line(SOURCE) == "doc coverage: 1/2 declarations documented"


def test_index_skips_undocumented_items() -> None:
    lines = index_lines(SOURCE)
    assert len(lines) == 1
    assert "add_one" in lines[0]


def test_search_is_case_insensitive_on_doc_text() -> None:
    assert search(SOURCE, "add")[0].startswith("6: function add_one")
    assert search(SOURCE, "zzz") == []


def test_examples_are_extracted_with_their_line() -> None:
    blocks = examples(SOURCE)
    assert len(blocks) == 1
    assert blocks[0][0] == 3


def test_doc_test_runs_the_example(tmp_path) -> None:
    path = tmp_path / "demo.poly"
    path.write_text(SOURCE, encoding="utf-8")
    result = _run_cli("docs", "--generate", str(path), "--test")
    assert result.returncode == 0
    assert "1/1 examples ran" in result.stdout


def test_doc_search_cli_exits_one_when_nothing_matches(tmp_path) -> None:
    path = tmp_path / "demo.poly"
    path.write_text(SOURCE, encoding="utf-8")
    assert _run_cli("docs", "--generate", str(path), "--search", "zzz").returncode == 1
    assert _run_cli("docs", "--generate", str(path), "--search", "Add").returncode == 0
