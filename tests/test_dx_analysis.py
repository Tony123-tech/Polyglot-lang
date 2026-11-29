"""Batch 2 profiling and analysis: profile, diff, test --generate, migrate."""

from __future__ import annotations

from pathlib import Path

import pytest

from api.astdiff import diff_programs
from api.astdiff import render as render_diff
from api.cli import load_program
from api.migrate import migrate, plan, render_rules
from api.migrate import render as render_migration
from api.profile import profile
from api.profile import render as render_profile
from api.proptest import BOUNDARIES, cases_for, generate, skip_reason
from api.proptest import render as render_test
from backends import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse

PROFILE_SOURCE = """\
fn add(a: i64, b: i64) -> i64 { a + b }
fn mul(a: i64, b: i64) -> i64 { a * b }
fn main() -> i64 {
    let mut total: i64 = 0;
    for i in 0..50 {
        total = total + add(i, mul(i, 2));
    }
    total
}
"""


def _run_cli(*args: str):
    from tests.test_f1_cli import _run_cli as helper

    return helper(*args)


def _namespace(source: str, tmp_path: Path) -> tuple[object, object]:
    file = tmp_path / "p.poly"
    file.write_text(source, encoding="utf-8")
    return load_program(str(file)), get_backend("python", trusted=True)


# -- profile --------------------------------------------------------------


def test_profile_separates_program_functions_from_runtime_helpers(tmp_path: Path):
    program, backend = _namespace(PROFILE_SOURCE, tmp_path)
    run = profile(program, backend)
    names = {entry.name for entry in run.program_entries}
    assert {"main", "add", "mul"} <= names
    assert all(entry.label == "program" for entry in run.program_entries)
    assert any(not entry.program for entry in run.entries)


def test_profile_total_time_is_at_least_self_time(tmp_path: Path):
    program, backend = _namespace(PROFILE_SOURCE, tmp_path)
    run = profile(program, backend)
    for entry in run.entries:
        assert entry.cumtime + 1e-9 >= entry.tottime
    assert run.result == sum(i + i * 2 for i in range(50))


def test_profile_text_states_what_it_does_not_measure(tmp_path: Path):
    program, backend = _namespace(PROFILE_SOURCE, tmp_path)
    text = "\n".join(render_profile(profile(program, backend)))
    assert "Instrumentation overhead" in text
    assert "not a benchmark" in text
    assert "main() = " in text


def test_profile_without_main_prints_no_result_line(tmp_path: Path):
    program, backend = _namespace("fn helper(a: i64) -> i64 { a }\n", tmp_path)
    text = "\n".join(render_profile(profile(program, backend)))
    assert "main() =" not in text


def test_profile_command_prints_a_table(tmp_path: Path):
    file = tmp_path / "p.poly"
    file.write_text(PROFILE_SOURCE, encoding="utf-8")
    result = _run_cli("profile", str(file), "--limit", "5")
    assert result.returncode == 0
    assert "self ms" in result.stdout and "program" in result.stdout


# -- diff -----------------------------------------------------------------


def test_diff_ignores_comments_and_formatting(tmp_path: Path):
    a = parse(lex("fn main() -> i64 {\n    // one\n    1\n}\n"))
    b = parse(lex("// two\nfn main() -> i64 { 1 }\n"))
    assert diff_programs(a, b) == []
    assert "no semantic changes" in render_diff(diff_programs(a, b))[0]


def test_diff_reports_signature_type_and_field_changes(tmp_path: Path):
    old = parse(
        lex(
            "struct P { x: i64, y: i64 }\nfn f(p: P) -> i64 { p.x }\nfn gone() -> i64 { 0 }\n"
        )
    )
    new = parse(
        lex(
            "struct P { x: i64 }\nfn f(p: P) -> f64 { p.x as f64 }\nconst K: i64 = 1;\n"
        )
    )
    text = "\n".join(render_diff(diff_programs(old, new)))
    assert "function `f`: return type i64 -> f64" in text
    assert "function `gone`: removed" in text
    assert "field/variant `y` removed" in text
    assert "function `f`: body changed" in text
    assert "constant `K`: added" in text


def test_diff_reports_enum_variant_shape(tmp_path: Path):
    old = parse(lex("enum E { A(i64), B }\n"))
    new = parse(lex("enum E { A(i64), B(i64), C }\n"))
    text = "\n".join(render_diff(diff_programs(old, new)))
    assert "field/variant `B` unit -> i64" in text
    assert "field/variant `C` added (`unit`)" in text


def test_diff_output_carries_no_source_lines(tmp_path: Path):
    old = parse(lex("fn main() -> i64 {\n    1\n}\n"))
    new = parse(lex("fn main() -> i64 {\n    1 + 2\n}\n"))
    text = "\n".join(render_diff(diff_programs(old, new)))
    assert "line " not in text
    assert "body changed" in text


def test_diff_command_reads_two_files(tmp_path: Path):
    before = tmp_path / "a.poly"
    after = tmp_path / "b.poly"
    before.write_text("fn main() -> i64 { 1 }\n", encoding="utf-8")
    after.write_text("fn main() -> i64 { 2 }\n", encoding="utf-8")
    result = _run_cli("diff", str(before), str(after))
    assert result.returncode == 0
    assert "body changed" in result.stdout


# -- test --generate ------------------------------------------------------


def test_boundary_table_contains_the_extremes():
    assert 0 in BOUNDARIES["i64"]
    assert 2**63 - 1 in BOUNDARIES["i64"]
    assert -(2**63) in BOUNDARIES["i64"]
    assert "" in BOUNDARIES["String"]


def test_cases_vary_one_parameter_at_a_time():
    program = parse(lex("fn add(a: i64, b: i64) -> i64 { a + b }\n"))
    fn = program.items[0]
    cases = cases_for(fn)
    assert cases[0].args == (0, 0)
    assert all(case.args[0] == 0 or case.args[1] == 0 for case in cases[1:])
    assert any(case.args[0] == 2**63 - 1 for case in cases)


def test_non_boundary_parameter_type_is_skipped():
    program = parse(lex("fn f(v: Vec<i64>) -> i64 { 0 }\n"))
    assert skip_reason(program.items[0]) is not None


def test_loop_and_recursion_are_skipped_not_timed():
    loop_fn = parse(
        lex("fn f(n: i64) -> i64 { let mut i = 0; while i < n { i = i + 1; } i }\n")
    ).items[0]
    recursive = parse(lex("fn f(n: i64) -> i64 { f(n) }\n")).items[0]
    assert "loop" in (skip_reason(loop_fn) or "")
    assert "recursive" in (skip_reason(recursive) or "")


def test_generated_cases_pass_for_a_simple_function(tmp_path: Path):
    program, backend = _namespace("fn add(a: i64, b: i64) -> i64 { a + b }\n", tmp_path)
    report = generate(program, backend.compile(program))
    assert report.passed and not report.failed
    assert "add" in report.considered


def test_a_case_that_raises_is_a_failure(tmp_path: Path):
    program, backend = _namespace("fn div(n: i64) -> i64 { 10 / n }\n", tmp_path)
    report = generate(program, backend.compile(program))
    assert report.failed >= 1
    text = "\n".join(render_test(report))
    assert "FAIL div(0)" in text and "raised" in text


def test_generated_run_does_not_claim_an_oracle(tmp_path: Path):
    file = tmp_path / "p.poly"
    file.write_text("fn add(a: i64, b: i64) -> i64 { a + b }\n", encoding="utf-8")
    result = _run_cli("test", str(file), "--generate")
    assert result.returncode == 0
    assert "do not check correctness" in result.stdout


def test_test_without_generate_refuses(tmp_path: Path):
    file = tmp_path / "p.poly"
    file.write_text("fn add(a: i64, b: i64) -> i64 { a + b }\n", encoding="utf-8")
    result = _run_cli("test", str(file))
    assert result.returncode == 2
    assert "--generate" in result.stderr


# -- migrate --------------------------------------------------------------

MIGRATE_SOURCE = """\
fn score(base: i64) -> i64 {
    let mut bonus: i64 = 5;
    let mut total: i64 = base;
    total = total + bonus;
    total
}

fn main() -> i64 { score(1) }
"""


def test_migrate_drops_only_the_unassigned_mut():
    migration = migrate(MIGRATE_SOURCE)
    assert migration.counts == {"unnecessary-mut": 1}
    assert "let bonus: i64 = 5;" in migration.changed_source
    assert "let mut total: i64 = base;" in migration.changed_source


def test_migrate_result_still_runs(tmp_path: Path):
    before = tmp_path / "before.poly"
    before.write_text(MIGRATE_SOURCE, encoding="utf-8")
    expected = _run_cli("run", str(before)).stdout
    after = tmp_path / "after.poly"
    migration = migrate(MIGRATE_SOURCE)
    after.write_text(migration.changed_source, encoding="utf-8")
    assert _run_cli("run", str(after)).stdout == expected


def test_migrate_is_idempotent():
    first = migrate(MIGRATE_SOURCE)
    second = migrate(first.changed_source)
    assert second.total == 0
    assert second.changed_source is None


def test_migrate_handles_an_inline_let():
    migration = migrate("fn f() -> i64 { let mut x: i64 = 1; x }\n")
    assert "let x: i64 = 1;" in migration.changed_source


def test_migrate_plan_respects_the_version_range():
    assert [rule.id for rule in plan("0.4", "0.5")] == ["unnecessary-mut"]
    assert plan("0.3", "0.4") == []
    with pytest.raises(ValueError):
        plan("0.5", "0.4")
    with pytest.raises(ValueError):
        plan("0.4", "0.5", only="no-such-rule")


def test_migrate_lists_its_rules():
    text = "\n".join(render_rules())
    assert "unnecessary-mut" in text
    assert "deliberately small" in text


def test_migrate_check_reports_without_writing(tmp_path: Path):
    file = tmp_path / "m.poly"
    file.write_text(MIGRATE_SOURCE, encoding="utf-8")
    result = _run_cli("migrate", str(file), "--check")
    assert result.returncode == 1
    assert "pending" in result.stdout
    assert "let mut bonus" in file.read_text(encoding="utf-8")


def test_migrate_writes_when_asked(tmp_path: Path):
    file = tmp_path / "m.poly"
    file.write_text(MIGRATE_SOURCE, encoding="utf-8")
    result = _run_cli("migrate", str(file))
    assert result.returncode == 0
    assert "written" in result.stdout
    assert "let bonus" in file.read_text(encoding="utf-8")
    assert _run_cli("migrate", str(file), "--check").returncode == 0


def test_migrate_dry_run_prints_without_writing(tmp_path: Path):
    file = tmp_path / "m.poly"
    file.write_text(MIGRATE_SOURCE, encoding="utf-8")
    result = _run_cli("migrate", str(file), "--dry-run")
    assert result.returncode == 0
    assert "pending" in result.stdout
    assert "let mut bonus" in file.read_text(encoding="utf-8")


def test_migrate_text_names_the_version_pair():
    text = "\n".join(render_migration(migrate(MIGRATE_SOURCE), "m.poly"))
    assert "m.poly: 0.4 -> 0.5" in text
    assert "rule `unnecessary-mut`: 1 declaration(s)" in text
