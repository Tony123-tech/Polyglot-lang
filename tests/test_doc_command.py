"""`polyglot doc` must answer from the manual itself, not from a second index.

Each test asks one question a reader would ask — a code, a clause number, a
word — and asserts the answer comes from the file that owns it: the explainer
table for a code, ``SPECIFICATION.md`` for a clause, the Markdown for a word.
"""

from __future__ import annotations

import json
from pathlib import Path

from api import manual
from api.cli import _ERROR_EXPLAINERS, main

ROOT = Path(__file__).resolve().parent.parent


def test_a_code_prints_the_same_title_explain_owns(capsys) -> None:
    assert main(["doc", "E003"]) == 0
    out = capsys.readouterr().out
    assert "E003  " + _ERROR_EXPLAINERS["E003"]["title"] in out
    assert "docs/error-codes.md" in out


def test_a_code_lookup_is_case_insensitive(capsys) -> None:
    assert main(["doc", "e009"]) == 0
    assert "E009" in capsys.readouterr().out


def test_an_unknown_code_names_the_ones_that_exist(capsys) -> None:
    assert main(["doc", "E999"]) == 1
    err = capsys.readouterr().err
    assert "unknown code 'E999'" in err
    assert "E001" in err


def test_json_for_a_code_carries_the_explainer_fields(capsys) -> None:
    assert main(["doc", "E003", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["kind"] == "code"
    assert payload["title"] == _ERROR_EXPLAINERS["E003"]["title"]
    assert payload["meaning"] == _ERROR_EXPLAINERS["E003"]["meaning"]
    assert payload["page"] == "docs/error-codes.md"


def test_a_clause_is_quoted_from_the_specification() -> None:
    section = manual.clause(ROOT, "14.6")
    assert section is not None
    assert section.heading.startswith("14.6 ")
    assert section.body
    assert any("with" in line for line in section.body)


def test_a_clause_stops_at_the_next_heading_of_the_same_level() -> None:
    first = manual.clause(ROOT, "14.1")
    second = manual.clause(ROOT, "14.2")
    assert first is not None and second is not None
    assert not any("### 14.2" in line for line in first.body)
    assert first.line < second.line


def test_an_unknown_clause_exits_one(capsys) -> None:
    assert main(["doc", "99.9"]) == 1
    assert "no clause 99.9" in capsys.readouterr().err


def test_a_clause_print_can_be_shortened(capsys) -> None:
    assert main(["doc", "14.6", "--lines", "3"]) == 0
    out = capsys.readouterr().out
    assert "more line(s)" in out
    assert "--full prints all" in out


def test_a_word_puts_the_matching_heading_first() -> None:
    matches = manual.search("optional chaining", ROOT, limit=5)
    assert matches
    assert matches[0].rank == 0
    assert "Optional chaining" in matches[0].heading


def test_a_word_print_is_capped(capsys) -> None:
    assert main(["doc", "error", "--limit", "2"]) == 0
    out = capsys.readouterr().out
    assert "2 match(es)" in out
    assert "capped at 2" in out


def test_an_absent_word_exits_one_with_a_hint(capsys) -> None:
    assert main(["doc", "nonsense-xyz"]) == 1
    err = capsys.readouterr().err
    assert "nothing in the manual mentions" in err
    assert "polyglot explain" in err


def test_no_topic_is_a_usage_error(capsys) -> None:
    assert main(["doc"]) == 2
    assert "name a topic" in capsys.readouterr().err


def test_lang_translates_a_code_through_the_catalog(capsys) -> None:
    assert main(["doc", "E003", "--lang", "zh-Hant"]) == 0
    out = capsys.readouterr().out
    assert "轉譯錯誤" in out


def test_search_documents_are_the_entry_pages_and_docs() -> None:
    names = [path.name for path in manual.documents(ROOT)]
    assert names[:3] == ["SPECIFICATION.md", "README.md", "GUIDE.md"]
    assert "cheatsheet.md" in names
