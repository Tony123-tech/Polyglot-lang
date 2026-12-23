"""Rename as a splice that proves itself.

The interesting cases here are the refusals and the second walk: a rename that
only edits text is easy, and a rename that edits the wrong text passes every
test that only checks the output looked renamed.
"""

from __future__ import annotations

import pytest

from compiler.analysis.rename import plan, rename_at_offset

TWO_FUNCTIONS = """fn a() -> i64 {
    let x: i64 = 1;
    x + 1
}

fn b() -> i64 {
    let x: i64 = 2;
    x + 2
}
"""


def test_plan_edits_only_the_binding_under_the_position() -> None:
    outcome = plan(TWO_FUNCTIONS, 2, 9, "total")

    assert outcome.ok
    assert outcome.text is not None
    assert "let total: i64 = 1;" in outcome.text
    assert "let x: i64 = 2;" in outcome.text
    assert outcome.text.count("total") == 2


def test_plan_reports_one_line_per_edit() -> None:
    outcome = plan(TWO_FUNCTIONS, 2, 9, "total")

    assert outcome.diff_lines(TWO_FUNCTIONS) == ["2: x -> total", "3: x -> total"]


def test_a_rename_onto_a_name_in_the_same_scope_is_refused() -> None:
    text = """fn main() -> i64 {
    let x: i64 = 1;
    let y: i64 = x + 1;
    x + y
}
"""
    outcome = plan(text, 2, 9, "y")

    assert not outcome.ok
    assert "already bound" in outcome.problems[0]
    assert outcome.text is None


def test_an_item_is_refused_because_path_uses_are_out_of_reach() -> None:
    outcome = plan(TWO_FUNCTIONS, 1, 4, "renamed")

    assert not outcome.ok
    assert "Path" in outcome.problems[0]


def test_a_position_that_is_not_a_binding_is_refused() -> None:
    outcome = plan(TWO_FUNCTIONS, 1, 8, "renamed")

    assert not outcome.ok
    assert "nothing at" in outcome.problems[0]


def test_a_non_identifier_is_refused_before_parsing() -> None:
    outcome = plan(TWO_FUNCTIONS, 2, 9, "1bad")

    assert not outcome.ok
    assert "not an identifier" in outcome.problems[0]


def test_renaming_by_offset_agrees_with_renaming_by_position() -> None:
    offset = TWO_FUNCTIONS.index("x + 1")
    by_offset = rename_at_offset(TWO_FUNCTIONS, offset, "total")
    by_position = plan(TWO_FUNCTIONS, 3, 5, "total")

    assert by_offset.text == by_position.text


def test_the_result_is_re_walked_and_must_keep_one_binding() -> None:
    """The check the whole module exists for: same bindings, one name changed."""
    outcome = plan(TWO_FUNCTIONS, 2, 9, "total")

    assert outcome.ok
    assert outcome.binding is not None
    assert outcome.binding.kind == "local"
    assert len(outcome.edits) == 2


def test_a_parameter_renames_its_uses_in_the_body() -> None:
    text = """fn add(left: i64, right: i64) -> i64 {
    left + right
}

fn main() -> i64 {
    add(1, 2)
}
"""
    outcome = plan(text, 1, 8, "lhs")

    assert outcome.ok
    assert outcome.text is not None
    assert "fn add(lhs: i64, right: i64)" in outcome.text
    assert "lhs + right" in outcome.text


@pytest.mark.parametrize("new_name", ["total", "renamed_1"])
def test_a_rename_never_touches_a_string_literal(new_name: str) -> None:
    text = """fn main() -> i64 {
    let x: i64 = 1;
    println!("x");
    x
}
"""
    outcome = plan(text, 2, 9, new_name)

    assert outcome.ok
    assert '"x"' in outcome.text


def test_the_cli_prints_edits_and_writes_nothing_without_apply(
    tmp_path, capsys
) -> None:
    from api.cli import main

    path = tmp_path / "prog.poly"
    path.write_text(TWO_FUNCTIONS, encoding="utf-8")

    code = main(["refactor", str(path), "--rename", "x=total", "--at", "2:9"])

    assert code == 0
    assert "2: x -> total" in capsys.readouterr().out
    assert path.read_text(encoding="utf-8") == TWO_FUNCTIONS


def test_the_cli_writes_the_file_with_apply(tmp_path, capsys) -> None:
    from api.cli import main

    path = tmp_path / "prog.poly"
    path.write_text(TWO_FUNCTIONS, encoding="utf-8")

    code = main(
        ["refactor", str(path), "--rename", "x=total", "--at", "2:9", "--apply"]
    )

    assert code == 0
    text = path.read_text(encoding="utf-8")
    assert "let total: i64 = 1;" in text
    assert "let x: i64 = 2;" in text
    assert "renamed" in capsys.readouterr().out


def test_the_cli_refuses_when_the_position_names_something_else(
    tmp_path, capsys
) -> None:
    from api.cli import main

    path = tmp_path / "prog.poly"
    path.write_text(TWO_FUNCTIONS, encoding="utf-8")

    code = main(["refactor", str(path), "--rename", "nope=total", "--at", "2:9"])

    assert code == 2
    assert "not `nope`" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == TWO_FUNCTIONS
