"""The bug-record validator must reject the records a human would misread.

Each test builds a small NOTES-like file and asserts one rule of
docs/bug-records.md: required fields, a commit for a fixed bug and none for an
open one, a `Note-section` that really exists, unique kebab ids, template
names, and block delimiters.
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import pytest

from tools import bug_index

GOOD = """\
## A heading

<!-- BUG: sample-record -->
- Area: somewhere
- Symptom: it broke
- Root: a bad assumption
- Fixed: true
- Fix-commit: abc1234
- Note-section: A heading
- Gen-template: alpha_template, beta_template
<!-- END BUG -->
"""


def _notes(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "NOTES.md"
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


def test_good_record_parses(tmp_path: Path) -> None:
    records, findings = bug_index.load(_notes(tmp_path, GOOD))
    assert findings == []
    assert len(records) == 1
    record = records[0]
    assert record.id == "sample-record"
    assert record.templates() == ["alpha_template", "beta_template"]
    payload = record.as_dict()
    assert payload["gen_templates"] == ["alpha_template", "beta_template"]
    assert payload["fix_commit"] == "abc1234"


def test_none_template_is_empty_list(tmp_path: Path) -> None:
    records, findings = bug_index.load(
        _notes(
            tmp_path,
            GOOD.replace(
                "alpha_template, beta_template",
                "none\n- Template-note: the defect needs a toolchain this suite lacks",
            ),
        )
    )
    assert findings == []
    assert records[0].templates() == []
    assert "Template-note" in records[0].fields


def test_none_without_a_note_is_rejected(tmp_path: Path) -> None:
    records, findings = bug_index.load(
        _notes(tmp_path, GOOD.replace("alpha_template, beta_template", "none"))
    )
    assert records
    assert any("Template-note is missing" in finding.message for finding in findings)


def test_a_note_beside_templates_is_rejected(tmp_path: Path) -> None:
    records, findings = bug_index.load(
        _notes(
            tmp_path,
            GOOD.replace(
                "- Gen-template: alpha_template, beta_template",
                "- Gen-template: alpha_template, beta_template\n"
                "- Template-note: this record does not need one",
            ),
        )
    )
    assert records
    assert any("Template-note belongs only" in finding.message for finding in findings)


def test_duplicate_id_is_rejected(tmp_path: Path) -> None:
    body = GOOD + GOOD.replace("## A heading\n", "")
    _, findings = bug_index.load(_notes(tmp_path, body))
    assert any("duplicate id" in finding.message for finding in findings)


def test_non_kebab_id_is_rejected(tmp_path: Path) -> None:
    _, findings = bug_index.load(
        _notes(tmp_path, GOOD.replace("sample-record", "Sample_Record"))
    )
    messages = [finding.message for finding in findings]
    assert any("kebab" in message for message in messages) or any(
        "duplicate" in message for message in messages
    )
    assert any("kebab" in message for message in messages)


def test_missing_field_is_rejected(tmp_path: Path) -> None:
    body = GOOD.replace("- Root: a bad assumption\n", "")
    _, findings = bug_index.load(_notes(tmp_path, body))
    assert any(
        "missing required field 'Root'" in finding.message for finding in findings
    )


def test_fixed_true_needs_a_commit(tmp_path: Path) -> None:
    body = GOOD.replace("- Fix-commit: abc1234\n", "")
    _, findings = bug_index.load(_notes(tmp_path, body))
    assert any("Fix-commit is missing" in finding.message for finding in findings)

    body = GOOD.replace("abc1234", "not-a-hash")
    _, findings = bug_index.load(_notes(tmp_path, body))
    assert any("not a commit hash" in finding.message for finding in findings)


def test_unfixed_record_may_not_carry_a_commit(tmp_path: Path) -> None:
    body = GOOD.replace("- Fixed: true", "- Fixed: false")
    _, findings = bug_index.load(_notes(tmp_path, body))
    assert any(
        "Fixed is false but a Fix-commit" in finding.message for finding in findings
    )


def test_fixed_must_be_boolean(tmp_path: Path) -> None:
    _, findings = bug_index.load(
        _notes(tmp_path, GOOD.replace("- Fixed: true", "- Fixed: True"))
    )
    assert any("must be 'true' or 'false'" in finding.message for finding in findings)


def test_note_section_must_exist(tmp_path: Path) -> None:
    _, findings = bug_index.load(
        _notes(tmp_path, GOOD.replace("Note-section: A heading", "Note-section: Gone"))
    )
    assert any("is not a heading" in finding.message for finding in findings)


def test_block_delimiters_are_enforced(tmp_path: Path) -> None:
    body = GOOD.replace("<!-- END BUG -->\n", "")
    _, findings = bug_index.load(_notes(tmp_path, body))
    assert any("never closed" in finding.message for finding in findings)

    body = GOOD.replace("<!-- END BUG -->", "<!-- END BUG -->\n<!-- END BUG -->")
    _, findings = bug_index.load(_notes(tmp_path, body))
    assert any(
        "END BUG without an open block" in finding.message for finding in findings
    )

    body = GOOD.replace(
        "<!-- BUG: sample-record -->",
        "<!-- BUG: sample-record -->\n<!-- BUG: other -->",
    )
    _, findings = bug_index.load(_notes(tmp_path, body))
    assert any("inside an open block" in finding.message for finding in findings)


def test_record_lines_must_be_key_value(tmp_path: Path) -> None:
    body = GOOD.replace("- Root: a bad assumption", "Root: a bad assumption")
    _, findings = bug_index.load(_notes(tmp_path, body))
    assert any("'- Key: value'" in finding.message for finding in findings)


def test_template_names_are_snake_case(tmp_path: Path) -> None:
    body = GOOD.replace("alpha_template, beta_template", "AlphaTemplate, beta_template")
    _, findings = bug_index.load(_notes(tmp_path, body))
    assert any("is not snake_case" in finding.message for finding in findings)


def test_json_output_is_sorted_by_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notes = _notes(tmp_path, GOOD)
    out = tmp_path / "bugs.json"
    monkeypatch.setattr(bug_index, "NOTES", notes)
    monkeypatch.setattr(bug_index, "NOTES_DOC", notes)
    assert bug_index.main(["--json", str(out)]) == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert [record["id"] for record in payload["records"]] == ["sample-record"]


def test_main_fails_on_a_broken_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    notes = _notes(tmp_path, GOOD.replace("- Root: a bad assumption\n", ""))
    monkeypatch.setattr(bug_index, "NOTES", notes)
    monkeypatch.setattr(bug_index, "NOTES_DOC", notes)
    assert bug_index.main(["--check"]) == 1
    assert "missing required field" in capsys.readouterr().err


def test_main_reports_a_missing_format_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notes = _notes(tmp_path, GOOD)
    monkeypatch.setattr(bug_index, "NOTES", notes)
    monkeypatch.setattr(bug_index, "NOTES_DOC", tmp_path / "absent.md")
    assert bug_index.main([]) == 1
