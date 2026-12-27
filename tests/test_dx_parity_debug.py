"""Batch 3 parity and debugging: parity, code lens, assert_type, beginner mode, debug."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from api.beginner import explain
from api.cli import load_program
from api.codelens import caller_tests_counts, lenses, resolve_lens
from api.debugger import Debugger, replay_trace
from api.lsp import ServerState, handle_request
from api.parity import Outcome, capture, compare
from api.parity import render as render_parity
from backends import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _run_cli(*args: str):
    from tests.test_f1_cli import _run_cli as helper

    return helper(*args)


def _namespace(source: str, tmp_path: Path) -> dict:
    file = tmp_path / "p.poly"
    file.write_text(source, encoding="utf-8")
    return get_backend("python", trusted=True).compile(load_program(str(file)))


# -- parity ---------------------------------------------------------------


def test_parity_reports_agreement():
    left = Outcome("python", "7\n", 0, result=7)
    right = Outcome("native", "7\n", 0, result=7)
    report = compare(left, right)
    assert report.ok
    assert "agree" in render_parity(report)[1]


def test_parity_reports_each_differing_field():
    left = Outcome("python", "7\n", 0, result=7)
    right = Outcome("native", "8\n", 1, error_code="E002", result=8)
    report = compare(left, right)
    fields = {mismatch.field for mismatch in report.mismatches}
    assert fields == {"stdout", "exit status", "error code", "main() value"}
    text = "\n".join(render_parity(report))
    assert "stdout: python='7\\n' native='8\\n'" in text


def test_parity_explains_a_one_sided_error_code():
    left = Outcome("python", "", 0)
    right = Outcome("native", "", 1, error_code="E003", error_text="unsupported")
    text = "\n".join(render_parity(compare(left, right)))
    assert "does not support this" in text


def test_capture_turns_a_failure_into_an_outcome():
    def boom() -> int:
        raise RuntimeError("bad")

    outcome = capture("python", boom)
    assert outcome.exit_status == 1
    assert outcome.error_text == "bad"


def test_parity_without_the_native_toolchain_is_unavailable_not_a_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    program = load_program(_write(tmp_path, "fn main() -> i64 { 7 }\n"))

    def unavailable_native(_program):
        return Outcome(
            "native",
            "",
            0,
            unavailable="NativeBackendError: rustc is not installed",
        )

    monkeypatch.setattr("api.parity.run_native", unavailable_native)
    from api.parity import run_native

    native = run_native(program)
    report = compare(Outcome("python", "7\n", 0), native)
    text = "\n".join(render_parity(report))
    assert "unavailable" in text and "not a mismatch" in text


@pytest.mark.slow
def test_parity_command_runs_both_backends(tmp_path: Path):
    file = Path(_write(tmp_path, "fn main() -> i64 { 7 }\n"))
    result = _run_cli("parity", str(file))
    assert result.returncode == 0
    assert "agree" in result.stdout or "unavailable" in result.stdout


def _write(tmp_path: Path, source: str) -> str:
    file = tmp_path / "p.poly"
    file.write_text(source, encoding="utf-8")
    return str(file)


# -- code lens ------------------------------------------------------------

LENS_SOURCE = """\
#[test]
fn test_add() -> i64 { assert_eq(add(1, 2), 3); 0 }

fn add(a: i64, b: i64) -> i64 { a + b }

fn main() -> i64 { add(2, 3) }
"""


def test_callers_and_tests_are_counted_per_function():
    counts = caller_tests_counts(parse(lex(LENS_SOURCE)))
    assert counts["add"] == (2, 1)
    assert counts["main"] == (0, 0)


def test_lenses_are_emitted_above_the_function_name():
    items = lenses(LENS_SOURCE)
    ranges = {(lens["data"]["function"], lens["data"]["kind"]) for lens in items}
    assert ("add", "callers") in ranges and ("add", "tests") in ranges
    first = items[0]["range"]
    assert first["start"]["line"] == 1 and first["end"]["character"] == len("test_add")


def test_resolve_fills_the_title():
    lens = {
        "range": {
            "start": {"line": 0, "character": 0},
            "end": {"line": 0, "character": 3},
        },
        "data": {"function": "f", "kind": "callers", "count": 3},
    }
    resolved = resolve_lens(lens)
    assert resolved["command"]["title"] == "3 callers"
    assert "data" not in resolved


def test_singular_titles():
    assert (
        resolve_lens({"data": {"kind": "tests", "count": 1}, "range": {}})["command"][
            "title"
        ]
        == "1 test"
    )


def test_lsp_serves_code_lens_and_resolve():
    state = ServerState()
    state.documents["file:///a.poly"] = LENS_SOURCE
    items = handle_request(
        state, "textDocument/codeLens", {"textDocument": {"uri": "file:///a.poly"}}
    )
    assert items and all("data" in item for item in items)
    resolved = handle_request(state, "codeLens/resolve", {"codeLens": items[1]})
    assert resolved["command"]["title"].endswith(("caller", "callers", "test", "tests"))


def test_initialize_declares_the_code_lens_provider():
    caps = handle_request(ServerState(), "initialize", {})["capabilities"]
    assert caps["codeLensProvider"] == {"resolveProvider": True}


# -- assert_type ----------------------------------------------------------


def test_assert_type_accepts_a_matching_type(tmp_path: Path):
    _namespace(
        "fn main() -> i64 { let x: i64 = 1; assert_type::<i64>(x); x }\n", tmp_path
    )


def test_assert_type_rejects_a_mismatch(tmp_path: Path):
    from backends.python.translator import TypeAssertionError

    with pytest.raises(TypeAssertionError) as caught:
        _namespace(
            "fn main() -> i64 { let x: i64 = 1; assert_type::<f64>(x); x }\n", tmp_path
        )
    error = caught.value
    assert error.code == "E001"
    assert (error.source_type, error.expected_type) == ("i64", "f64")
    assert "type assertion failed" in error.format()


def test_assert_type_needs_a_type_argument(tmp_path: Path):
    from backends.python.translator import TypeAssertionError

    with pytest.raises(TypeAssertionError):
        _namespace("fn main() -> i64 { let x: i64 = 1; assert_type(x); x }\n", tmp_path)


def test_assert_type_produces_no_runtime_value(tmp_path: Path):
    namespace = _namespace(
        "fn main() -> i64 { let x: i64 = 1; assert_type::<i64>(x); x }\n", tmp_path
    )
    assert namespace["main"]() == 1


# -- beginner -------------------------------------------------------------


def test_beginner_explains_e001_with_both_types():
    class Fake(Exception):
        code = "E001"
        source_type = "i64"
        expected_type = "f64"

    lines = explain(Fake())
    assert "plain:" in lines[0]
    assert "`as`" in lines[0]
    assert "i64 where f64 was expected" in lines[1]


def test_beginner_has_a_termination_specific_text():
    class Fake(Exception):
        code = "E002"

        def __str__(self) -> str:
            return "error[E002]: termination could not be proved"

    assert "could not prove" in explain(Fake())[0]


def test_beginner_falls_back_honestly():
    class Fake(Exception):
        code = "E099"

    lines = explain(Fake())
    assert "no plain-language text" in lines[0]


def test_check_beginner_prints_plain_text_after_the_block(tmp_path: Path):
    file = Path(
        _write(
            tmp_path, "fn main() -> i64 { let x: i64 = 1; assert_type::<f64>(x); x }\n"
        )
    )
    plain = _run_cli("check", str(file))
    beginner = _run_cli("check", str(file), "--beginner")
    assert plain.returncode == 1 and beginner.returncode == 1
    assert "plain:" not in plain.stderr
    assert beginner.stderr.index("plain:") > beginner.stderr.index("error[")


def test_check_without_beginner_is_unchanged(tmp_path: Path):
    file = Path(_write(tmp_path, "fn main() -> i64 { 1 }\n"))
    result = _run_cli("check", str(file))
    assert result.returncode == 0 and result.stderr == ""


# -- debugger -------------------------------------------------------------

DEBUG_SOURCE = """\
fn score(base: i64) -> i64 {
    let mut total: i64 = base;
    total = total + 5;
    total
}

fn main() -> i64 { score(1) }
"""


def test_debugger_stops_at_a_breakpoint_and_reads_locals(tmp_path: Path):
    namespace = _namespace(DEBUG_SOURCE, tmp_path)
    out = io.StringIO()
    debugger = Debugger(
        namespace, ["locals", "print base", "continue"], out, breakpoints=["score"]
    )
    assert debugger.run() == 0
    text = out.getvalue()
    assert "stopped in `score`" in text
    assert "base = 1" in text
    assert "program finished; 1 stop(s)" in text


def test_debugger_reports_an_unknown_local(tmp_path: Path):
    namespace = _namespace(DEBUG_SOURCE, tmp_path)
    out = io.StringIO()
    Debugger(namespace, ["print ghost", "continue"], out, breakpoints=["score"]).run()
    assert "`ghost` is not a local here" in out.getvalue()


def test_debugger_quit_ends_the_program(tmp_path: Path):
    namespace = _namespace(DEBUG_SOURCE, tmp_path)
    out = io.StringIO()
    debugger = Debugger(namespace, ["quit"], out, breakpoints=["main"])
    assert debugger.run() == 1
    assert "quitting" in out.getvalue()


def test_debugger_step_stops_at_the_next_call(tmp_path: Path):
    namespace = _namespace(DEBUG_SOURCE, tmp_path)
    out = io.StringIO()
    debugger = Debugger(namespace, ["step", "continue"], out, breakpoints=["main"])
    debugger.run()
    text = out.getvalue()
    assert "stopped in `main`" in text and "stopped in `score`" in text


def test_debugger_without_main_reports_it(tmp_path: Path):
    namespace = _namespace("fn helper(a: i64) -> i64 { a }\n", tmp_path)
    out = io.StringIO()
    assert Debugger(namespace, [], out).run() == 1
    assert "no `main` to run" in out.getvalue()


def test_debugger_text_states_the_function_level_limit(tmp_path: Path):
    namespace = _namespace(DEBUG_SOURCE, tmp_path)
    out = io.StringIO()
    Debugger(namespace, ["continue"], out, breakpoints=["score"]).run()
    assert "carries no source lines" in out.getvalue()


def test_debug_command_reads_a_script_file(tmp_path: Path):
    file = Path(_write(tmp_path, DEBUG_SOURCE))
    commands = tmp_path / "cmds.txt"
    commands.write_text("locals\ncontinue\n", encoding="utf-8")
    result = _run_cli(
        "debug", str(file), "--break", "score", "--commands", str(commands)
    )
    assert result.returncode == 0
    assert "base = 1" in result.stdout


def test_replay_redacts_sensitive_trace_arguments(tmp_path: Path):
    trace = tmp_path / "trace.jsonl"
    trace.write_text(
        json.dumps(
            {
                "event": "call",
                "function": "login",
                "args": {"password": "hunter2", "user": "ada"},
            }
        )
        + "\n"
        + json.dumps(
            {"event": "watch", "name": "api_token", "value": "zZ9secret"}
        )
        + "\n",
        encoding="utf-8",
    )
    lines = replay_trace(trace, io.StringIO())
    text = "\n".join(lines)
    assert "password=<redacted>" in lines[0]
    assert "user='ada'" in lines[0]
    assert "hunter2" not in text
    assert "api_token = <redacted>" in lines[1]
    assert "zZ9secret" not in text
