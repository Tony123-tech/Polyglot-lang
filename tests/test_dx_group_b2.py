"""Group B batch 2: incremental plan, project lint, refactor suggestions,
terminal level, parity HTML report."""

from __future__ import annotations

from pathlib import Path

from api.game import find, play
from api.incremental import hashes, plan, render
from api.lint_project import render as render_project
from api.lint_project import scan
from api.parity import Mismatch, Outcome, ParityReport
from api.parity_report import build
from api.refactor_suggest import render as render_suggestions
from api.refactor_suggest import suggest
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_f1_cli import _run_cli


def _program(source: str):
    return parse(lex(source))


# -- item 56: incremental plan ------------------------------------------


def test_unchanged_functions_hash_the_same():
    a = _program(
        "fn add(a: i64, b: i64) -> i64 { a + b }\nfn main() -> i64 { add(1, 2) }\n"
    )
    b = _program(
        "fn add(a: i64, b: i64) -> i64 { a + b }\nfn main() -> i64 { add(3, 4) }\n"
    )
    assert hashes(a)["add"] == hashes(b)["add"]
    assert hashes(a)["main"] != hashes(b)["main"]


def test_changed_callee_marks_its_callers_affected():
    a = _program(
        "fn add(a: i64, b: i64) -> i64 { a + b }\nfn main() -> i64 { add(1, 2) }\n"
    )
    b = _program(
        "fn add(a: i64, b: i64) -> i64 { a - b }\nfn main() -> i64 { add(1, 2) }\n"
    )
    result = plan(a, b)
    assert result["changed"] == ["add"]
    assert "main" in result["affected"]


def test_plan_is_advisory_about_whole_program_checking():
    result = plan(
        _program("fn main() -> i64 { 0 }\n"), _program("fn main() -> i64 { 0 }\n")
    )
    assert "changed: none" in "\n".join(render(result))
    assert "advisory" in "\n".join(render(result))


def test_lsp_skips_republishing_when_only_positions_change():
    from api.lsp import ServerState, drain_notifications, handle_request

    text = "fn main() -> i64 { 0 }\n"
    state = ServerState()
    handle_request(
        state,
        "textDocument/didOpen",
        {"textDocument": {"uri": "file:///a.poly", "text": text}},
    )
    drain_notifications(state)
    handle_request(
        state,
        "textDocument/didChange",
        {"textDocument": {"uri": "file:///a.poly"}, "contentChanges": [{"text": text}]},
    )
    assert drain_notifications(state) == []


# -- item 58: project lint ---------------------------------------------


def test_cross_file_lint_uses_the_union_of_calls(tmp_path: Path):
    (tmp_path / "a.poly").write_text(
        "fn used() -> i64 { 1 }\nfn never() -> i64 { 2 }\nfn main() -> i64 { used() }\n",
        encoding="utf-8",
    )
    (tmp_path / "b.poly").write_text("fn helper() -> i64 { 3 }\n", encoding="utf-8")
    report = scan(tmp_path)
    messages = [entry.warning.message for entry in report.entries]
    assert any("never" in message for message in messages)
    assert any("helper" in message for message in messages)
    assert not any("used" in message for message in messages)


def test_cross_file_lint_reports_unparseable_files_without_crashing(tmp_path: Path):
    (tmp_path / "bad.poly").write_text("fn broken( -> i64 { 0 }\n", encoding="utf-8")
    report = scan(tmp_path)
    assert report.unreadable
    assert "skipped" in "\n".join(render_project(report))


def test_cross_file_cli_prints_paths(tmp_path: Path):
    (tmp_path / "a.poly").write_text("fn orphan() -> i64 { 0 }\n", encoding="utf-8")
    result = _run_cli("lint", str(tmp_path), "--cross-file")
    assert result.returncode == 0
    assert "orphan" in result.stderr


# -- item 59: refactor suggestions -------------------------------------

LOOP_SOURCE = """\
fn sum(xs: Vec<i64>) -> i64 {
    let mut i: i64 = 0;
    let mut total: i64 = 0;
    while i < xs.len() as i64 {
        total = total + xs[i as usize];
        i = i + 1;
    }
    total
}
"""


def test_while_index_loop_suggests_for():
    suggestions = suggest(_program(LOOP_SOURCE))
    assert [item.kind for item in suggestions] == ["loop-to-for"]
    assert "for" in suggestions[0].message


def test_duplicate_statement_pairs_suggest_extraction():
    source = """\
fn twice() -> i64 { f(1); g(2); f(1); g(2); 0 }
"""
    suggestions = suggest(_program(source))
    assert any(item.kind == "extract-function" for item in suggestions)


def test_suggestions_say_nothing_was_rewritten():
    text = "\n".join(render_suggestions(suggest(_program(LOOP_SOURCE))))
    assert "nothing was rewritten" in text


def test_refactor_cli_is_read_only(tmp_path: Path):
    file = tmp_path / "sum.poly"
    file.write_text(LOOP_SOURCE, encoding="utf-8")
    before = file.read_text(encoding="utf-8")
    result = _run_cli("refactor", str(file))
    assert result.returncode == 0
    assert file.read_text(encoding="utf-8") == before
    assert "loop-to-for" in result.stdout


# -- item 60: terminal level --------------------------------------------


def test_correct_choice_passes_and_the_compiler_agrees():
    lines: list[str] = []
    passed = play(find(1), iter(["1"]), out=lines.append)
    assert passed
    assert any("both the answer and the compiler agree" in line for line in lines)


def test_wrong_choice_fails():
    lines: list[str] = []
    assert not play(find(1), iter(["2"]), out=lines.append)
    assert any(
        "compiler accepts it" in line or "compiler rejects" in line for line in lines
    )


def test_unknown_level_is_a_usage_error():
    result = _run_cli("game", "--level", "99")
    assert result.returncode == 2


def test_level_list_needs_no_terminal():
    result = _run_cli("game", "--list")
    assert result.returncode == 0
    assert "width mismatch" in result.stdout


# -- item 62: parity HTML report ---------------------------------------


def _report(mismatches: list[Mismatch]) -> ParityReport:
    return ParityReport(
        Outcome("python", "3\n", 0, None, "", 3),
        Outcome("native", "4\n", 0, None, "", 4),
        mismatches,
    )


def test_report_shows_both_outcomes_and_the_mismatch():
    page = build(_report([Mismatch("stdout", "3\n", "4\n")]), "main.poly")
    assert "python" in page and "native" in page
    assert "stdout" in page
    assert "mismatch" in page


def test_report_escapes_stdout():
    report = ParityReport(
        Outcome("python", "<script>", 0),
        Outcome("native", "ok", 0),
        [Mismatch("stdout", "<script>", "ok")],
    )
    page = build(report)
    assert "&lt;script&gt;" in page
    assert "<script>" not in page


def test_unavailable_report_is_not_a_failure():
    report = ParityReport(
        Outcome("python", "", 0),
        Outcome("native", "", 0, unavailable="toolchain missing"),
        [],
    )
    page = build(report)
    assert "unavailable" in page
    assert "nothing was compared" in page
