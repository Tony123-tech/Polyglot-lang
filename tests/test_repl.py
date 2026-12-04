"""DX batch 2: the interactive session keeps its bindings and survives errors."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

from api.repl import ReplSession, repl_loop

ROOT = Path(__file__).resolve().parent.parent


def _session() -> tuple[ReplSession, list[str], list[str]]:
    out: list[str] = []
    err: list[str] = []
    return ReplSession(out=out.append, err=err.append), out, err


def _run_cli(*args: str, stdin_text: str = "") -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    pythonpath = str(ROOT)
    if env.get("PYTHONPATH"):
        pythonpath = pythonpath + os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = pythonpath
    return subprocess.run(
        [sys.executable, "-m", "api.cli", *args],
        cwd=str(ROOT),
        env=env,
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_binding_survives_to_the_next_line():
    session, out, _ = _session()
    assert session.feed("let x = 41;")
    assert session.feed("x + 1")
    assert out == ["42"]


def test_an_item_defined_on_one_line_is_callable_on_the_next():
    session, out, _ = _session()
    assert session.feed("fn add(a: i64, b: i64) -> i64 { a + b }")
    assert session.feed("add(2, 3)")
    assert out == ["5"]


def test_a_failing_line_prints_a_diagnostic_and_the_session_continues():
    session, out, err = _session()
    assert not session.feed("let y: i64 = 1 as usize;")
    assert err and "error[E001]" in err[0]
    assert "used after move" not in err[0]
    assert session.feed("let z = 7;")
    assert session.feed("z + 1")
    assert out == ["8"]


def test_the_reported_location_is_the_line_the_user_typed():
    session, _, err = _session()
    assert not session.feed("drop(")
    assert "line 1" in err[0]
    assert "at 1:" in err[0]


def test_statements_do_not_echo_a_value_but_expressions_do():
    session, out, _ = _session()
    assert session.feed("let x = 3;")
    assert out == []
    assert session.feed("x")
    assert out == ["3"]


def test_python_escape_spellings_are_refused():
    session, out, err = _session()
    for line in ['__import__("os")', 'eval("1 + 1")', "x.__class__"]:
        assert not session.feed(line), line
        assert "not available in the session" in err[-1], line
    assert out == []


def test_a_runtime_failure_stays_in_the_session():
    session, out, err = _session()
    assert session.feed("let v: Vec<i64> = vec![1, 2, 3];")
    assert not session.feed("v[7]")
    assert err and "runtime error" in err[-1]
    assert "[7] out of bounds" not in err[-1]
    assert session.feed("v[1]")
    assert out[-1] == "2"


def test_repl_loop_reads_until_eof():
    class _Input(io.StringIO):
        def isatty(self) -> bool:
            return False

    out = io.StringIO()
    code = repl_loop(stdin=_Input("let x = 1;\nx + 1\n"), stdout=out)
    assert code == 0
    assert out.getvalue().strip() == "2"


def test_repl_command_pipes_lines_and_exits_zero():
    result = _run_cli(
        "repl",
        stdin_text="let x = 41;\nx + 1\nlet bad: i64 = 1 as usize;\nfn add(a: i64, b: i64) -> i64 { a + b }\nadd(2, 3)\n",
    )
    assert result.returncode == 0
    assert "42" in result.stdout
    assert "5" in result.stdout
    assert "error[E001]" in result.stderr


@pytest.fixture(autouse=True)
def _english_diagnostics(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the English diagnostic block these tests assert (SPEC 8.23)."""
    monkeypatch.setenv("POLYGLOT_LANG", "en")
