"""`tools/spec_order.py` guards two rules the specification cannot check itself.

The numbering rule is append-only (section 0): a shipped entry keeps its number
forever, so a later addition takes the next free one. That is why the duplicate
`9.9.2` mattered — two different requirements answered to one citation, and a
reader following `NOTES.md` landed on the annotation rule instead of the CLI's
refusal contract.

The version rule is the same shape: a sentence that names "this document's
title" must name the version the title holds, or it is describing a release that
no longer exists.
"""

from __future__ import annotations

from pathlib import Path

from tools import spec_order

REPO = Path(__file__).resolve().parent.parent


def test_a_number_written_twice_is_a_finding():
    text = "# Specification v1.0.0\n\n- **9.9.2** one\n- **9.9.3** two\n- **9.9.2** three\n"
    title, entries, claims = spec_order.scan(text)
    assert title == "1.0.0"
    assert [number for _, number in entries] == ["9.9.2", "9.9.3", "9.9.2"]
    assert spec_order.duplicates(entries) == {"9.9.2": [3, 5]}
    assert claims == []


def test_a_title_claim_is_read_with_its_line():
    text = (
        "# Specification v0.5.0\n\nAll good.\n"
        "The version in this document's title is v0.4.0 here.\n"
    )
    _, _, claims = spec_order.scan(text)
    assert claims == [(4, "0.4.0", "0.5.0")]


def test_descending_numbers_are_listed_but_not_refused():
    text = "# Specification v1.0.0\n\n- **10.5** a\n- **10.3** b\n"
    _, entries, _ = spec_order.scan(text)
    assert spec_order.out_of_order(entries) == [("10.5", "10.3", 4)]


def test_the_checked_in_specification_holds():
    findings = spec_order.check(REPO / "SPECIFICATION.md")
    assert findings == []


def test_the_cli_reports_success_on_the_real_file(capsys):
    assert spec_order.main(["--check", "--path", str(REPO / "SPECIFICATION.md")]) == 0
    printed = capsys.readouterr().out
    assert "no duplicate numbers" in printed


def test_the_cli_reports_a_duplicate(tmp_path, capsys):
    page = tmp_path / "SPECIFICATION.md"
    page.write_text(
        "# Specification v1.0.0\n\n- **2.1** a\n- **2.1** b\n", encoding="utf-8"
    )
    assert spec_order.main(["--check", "--path", str(page)]) == 1
    assert "written 2 times" in capsys.readouterr().out
