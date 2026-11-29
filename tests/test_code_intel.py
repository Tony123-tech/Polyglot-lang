"""Batch 1 code intelligence: lint, hoist, why, rename."""

from __future__ import annotations

from pathlib import Path

import pytest

from api.hoist import apply_hoists, find_hoists
from api.lint import (
    function_costs,
    inline_hints,
    lint,
    render,
    uncalled_functions,
    unused_bindings,
)
from api.refactor import RenameRefused, rename_project, rename_text
from api.why import build_trace
from api.why import render as render_trace
from backends.python.translator import Translator
from compiler.core.lexer import lex
from compiler.core.parser import parse

ROOT = Path(__file__).resolve().parent.parent

LINT_SOURCE = """\
fn helper(a: i64) -> i64 { a + 1 }

fn never_called(a: i64) -> i64 { a }

fn main() -> i64 {
    let unused_one = 3;
    helper(1) + helper(2)
}
"""

HOIST_SOURCE = """\
fn main() -> i64 {
    let scale: i64 = 3;
    let mut total: i64 = 0;
    for i in 0..5 {
        let bump: i64 = scale + 1;
        total = total + bump + i;
    }
    total
}
"""


def _run_cli(*args: str):
    from tests.test_f1_cli import _run_cli as helper

    return helper(*args)


# -- lint -----------------------------------------------------------------


def test_lint_reports_the_three_warning_kinds():
    warnings = lint(parse(lex(LINT_SOURCE)))
    kinds = [warning.kind for warning in warnings]
    assert "dead-code" in kinds and "inline-hint" in kinds
    text = "\n".join(render(warnings))
    assert "`unused_one` is never read" in text
    assert "`never_called` is never called" in text
    assert "`helper` is 4 AST nodes and called 2 times" in text


def test_lint_is_quiet_on_a_clean_program():
    source = """\
fn main() -> i64 {
    let used = 1;
    used
}
"""
    assert lint(parse(lex(source))) == []


def test_a_recursive_function_is_still_dead_when_nothing_else_calls_it():
    source = """\
fn loop_forever(n: i64) -> i64 { loop_forever(n) }

fn main() -> i64 { 0 }
"""
    warnings = [
        w
        for w in uncalled_functions(parse(lex(source)))
        if w.message.count("loop_forever")
    ]
    assert warnings, "self-recursion must not count as a caller"


def test_pub_and_no_mangle_functions_are_not_reported():
    source = """\
pub fn exported(a: i64) -> i64 { a }

#[no_mangle]
fn external(a: i64) -> i64 { a }

fn main() -> i64 { 0 }
"""
    assert uncalled_functions(parse(lex(source))) == []


def test_bindings_starting_with_underscore_are_intentional():
    source = """\
fn main() -> i64 { let _ignored = 1; 0 }
"""
    assert unused_bindings(parse(lex(source))) == []


def test_inline_hint_respects_an_existing_attribute():
    source = """\
#[inline]
fn small(a: i64) -> i64 { a + 1 }

fn main() -> i64 { small(1) + small(2) }
"""
    assert inline_hints(parse(lex(source))) == []


def test_function_cost_is_the_node_count():
    source = "fn tiny(a: i64) -> i64 { a }\n"
    assert function_costs(parse(lex(source))) == {"tiny": 2}


def test_lint_command_exits_zero_and_prints_on_stderr(tmp_path: Path):
    file = tmp_path / "lint.poly"
    file.write_text(LINT_SOURCE, encoding="utf-8")
    result = _run_cli("lint", str(file))
    assert result.returncode == 0
    assert "warning:" in result.stderr


# -- hoist ----------------------------------------------------------------


def test_hoist_finds_an_invariant_binding():
    hoists = find_hoists(parse(lex(HOIST_SOURCE)), HOIST_SOURCE)
    assert [hoist.name for hoist in hoists] == ["bump"]
    assert hoists[0].loop_line == 4


def test_hoist_ignores_the_loop_variable_and_mutated_names():
    source = """\
fn main() -> i64 {
    let mut total: i64 = 0;
    for i in 0..5 {
        let depends: i64 = i + 1;
        let from_state: i64 = total + 1;
        total = total + depends + from_state;
    }
    total
}
"""
    assert find_hoists(parse(lex(source)), source) == []


def test_hoist_apply_preserves_the_result(tmp_path: Path):
    original = tmp_path / "before.poly"
    original.write_text(HOIST_SOURCE, encoding="utf-8")
    before = _run_cli("run", str(original))
    hoisted = tmp_path / "after.poly"
    source = HOIST_SOURCE.replace("fn main", "fn main", 1)
    hoisted.write_text(
        apply_hoists(source, find_hoists(parse(lex(source)), source)), encoding="utf-8"
    )
    after = _run_cli("run", str(hoisted))
    assert before.stdout == after.stdout
    assert "let bump: i64 = scale + 1;\n    for i in 0..5" in hoisted.read_text(
        encoding="utf-8"
    )


def test_hoist_check_exits_one_when_a_hoist_exists(tmp_path: Path):
    file = tmp_path / "hoist.poly"
    file.write_text(HOIST_SOURCE, encoding="utf-8")
    assert _run_cli("hoist", str(file), "--check").returncode == 1
    assert _run_cli("hoist", str(file)).returncode == 0
    assert "let bump" in file.read_text(encoding="utf-8")


# -- why ------------------------------------------------------------------


def test_why_reconstructs_the_annotation_and_the_cast():
    source = "fn main() -> i64 {\n    let x: i64 = 1 as usize;\n    x\n}\n"
    program = parse(lex(source))
    with pytest.raises(Exception) as caught:
        Translator().translate_program(program)
    text = "\n".join(render_trace(build_trace(program, caught.value)))
    assert "`x` is declared `i64` on line 2" in text
    assert "`as` cast to `usize`" in text
    assert "do not unify" in text
    assert "does not" in text and "record" in text


def test_why_command_reports_non_type_errors_without_a_trace(tmp_path: Path):
    file = tmp_path / "bad.poly"
    file.write_text(
        "fn take(s: String) -> i64 { s.len() as i64 }\n"
        'fn main() -> i64 { let text = String::from("hi"); take(text); text.len() as i64 }\n',
        encoding="utf-8",
    )
    result = _run_cli("why", str(file))
    assert result.returncode == 1
    assert "only E001 has a reconstructed type trace" in result.stderr


# -- rename ---------------------------------------------------------------


def test_rename_text_replaces_identifiers_but_not_comments_or_strings():
    source = "fn main() -> i64 {\n    // bump stays in this comment\n    let bump = 1;\n    bump + 1\n}\n"
    rewritten, count = rename_text(source, "bump", "step")
    assert count == 2
    assert "// bump stays" in rewritten
    assert "let step = 1" in rewritten


def test_rename_refuses_a_keyword():
    with pytest.raises(RenameRefused):
        rename_text("fn main() -> i64 { 0 }\n", "fn", "def")


def test_rename_refuses_a_collision_without_force():
    source = "fn main() -> i64 { let a = 1; let b = 2; a + b }\n"
    with pytest.raises(RenameRefused):
        rename_text(source, "a", "b")
    rewritten, count = rename_text(source, "a", "b", force=True)
    assert count == 2 and "let b = 1" in rewritten


def test_rename_project_covers_types_and_fields(tmp_path: Path):
    (tmp_path / "p.poly").write_text(
        "struct Point { x: i64 }\nfn main() -> i64 { let p = Point { x: 1 }; p.x }\n",
        encoding="utf-8",
    )
    result = rename_project(tmp_path, "Point", "Location")
    assert result.files == {"p.poly": 2}
    text = (tmp_path / "p.poly").read_text(encoding="utf-8")
    assert "struct Location" in text and "Location {" in text


def test_rename_check_leaves_files_untouched(tmp_path: Path):
    file = tmp_path / "a.poly"
    file.write_text(HOIST_SOURCE, encoding="utf-8")
    result = _run_cli("rename", "bump", "step", "--root", str(tmp_path), "--check")
    assert result.returncode == 0
    assert "would rename 2 occurrence" in result.stdout
    assert "bump" in file.read_text(encoding="utf-8")


def test_rename_command_writes_and_the_result_still_runs(tmp_path: Path):
    file = tmp_path / "a.poly"
    file.write_text(HOIST_SOURCE, encoding="utf-8")
    assert _run_cli("rename", "bump", "step", "--root", str(tmp_path)).returncode == 0
    assert "step" in file.read_text(encoding="utf-8")
    assert _run_cli("run", str(file)).stdout.strip() == "30"


def test_rename_command_refuses_a_missing_name(tmp_path: Path):
    (tmp_path / "a.poly").write_text("fn main() -> i64 { 0 }\n", encoding="utf-8")
    result = _run_cli("rename", "ghost", "spirit", "--root", str(tmp_path))
    assert result.returncode == 1
    assert "does not appear" in result.stderr


def test_rename_does_not_touch_other_projects(tmp_path: Path):
    keep = tmp_path / "keep"
    keep.mkdir()
    (keep / "keep.poly").write_text("fn main() -> i64 { 0 }\n", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.poly").write_text(HOIST_SOURCE, encoding="utf-8")
    rename_project(work, "bump", "step")
    assert (keep / "keep.poly").read_text(
        encoding="utf-8"
    ) == "fn main() -> i64 { 0 }\n"
    assert "bump" not in (work / "a.poly").read_text(encoding="utf-8")
