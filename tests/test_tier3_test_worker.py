"""Tier 3, fifth slice: `polyglot test --timeout` and `--parallel`.

The property runner ran in-process, so a function containing a loop was skipped
rather than run: Python cannot interrupt a thread that is inside a `while`, and
a skip is honest where a hang is not. `--timeout` and `--parallel` need the same
missing worker — a process that can be killed — so they land together.

What is checked here:

* a shard that misses its deadline is killed, reported as a timeout, and the
  command exits non-zero instead of hanging;
* a looping function is skipped without a deadline and probed with one;
* `--parallel` prints exactly what a serial run prints, including the order of
  failures, because the merge restores each outcome's position;
* a source error still prints the checker's five-line diagnostic, because the
  parent compiles before it splits the work.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from api.proptest import plan, render
from api.proptest_runner import run_distributed
from backends import get_backend
from compiler.core.include_expander import load_program

ROOT = Path(__file__).resolve().parent.parent

SPINNING = """
fn total(n: i64) -> i64 {
    let mut i: i64 = 0;
    let mut s: i64 = 0;
    while i < n {
        s = s + i;
        i = i + 1;
    }
    s
}
"""

SMALL = """
fn add1(x: i64) -> i64 { x + 1 }
fn neg(x: i64) -> i64 { 0 - x }
fn tag(b: bool) -> String { if b { "yes" } else { "no" } }
fn echo(s: String) -> String { s }
"""

MIXED_FAIL = """
fn div(x: i64) -> i64 { 100 / x }
fn add(a: i64, b: i64) -> i64 { a + b }
"""

BROKEN = """
fn broken(x: i64) -> bool { x }
"""


def _write(tmp_path: Path, body: str) -> str:
    path = tmp_path / "probe.pg"
    path.write_text(body, encoding="utf-8")
    return str(path)


def _cli(argv: list[str]) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env.pop("POLYGLOT_CLI_SUBPROCESS", None)
    return subprocess.run(
        [sys.executable, "-m", "api.cli", *argv],
        check=False,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _serial_report(path: str):
    program = load_program(path)
    namespace = get_backend("python", trusted=True).compile(program)
    planned = plan(program)
    from api.proptest import Report, run_cases

    return Report(
        run_cases(namespace, planned.cases, planned.declared),
        planned.considered,
        planned.skipped,
    )


def test_a_looping_function_is_skipped_without_a_deadline(tmp_path):
    program = load_program(_write(tmp_path, SPINNING))

    planned = plan(program)

    assert planned.cases == []
    assert "loop" in planned.skipped["total"]


def test_a_deadline_makes_a_looping_function_probeable(tmp_path):
    program = load_program(_write(tmp_path, SPINNING))

    planned = plan(program, run_looping=True)

    assert planned.cases, "the loop should be probed when a worker can kill it"


def test_a_shard_that_misses_its_deadline_is_killed(tmp_path):
    path = _write(tmp_path, SPINNING)

    started = time.monotonic()
    run = run_distributed(path, timeout=1.0, parallel=1)
    elapsed = time.monotonic() - started

    assert run.timed_out == [0]
    assert run.failed is True
    assert elapsed < 30, f"the deadline did not stop the run ({elapsed:.1f}s)"


def test_timeout_exits_non_zero_and_says_so_on_the_cli(tmp_path):
    path = _write(tmp_path, SPINNING)

    result = _cli(["test", path, "--generate", "--timeout", "1"])

    assert result.returncode == 1
    assert "TIMEOUT shard 0" in result.stdout


def test_parallel_prints_what_serial_prints(tmp_path):
    path = _write(tmp_path, SMALL)

    distributed = run_distributed(path, timeout=None, parallel=4)
    serial = _serial_report(path)

    assert render(distributed.report) == render(serial)


def test_parallel_keeps_the_failure_order(tmp_path):
    path = _write(tmp_path, MIXED_FAIL)

    serial = _serial_report(path)
    distributed = run_distributed(path, timeout=None, parallel=3)

    assert [outcome.case for outcome in distributed.report.outcomes] == [
        outcome.case for outcome in serial.outcomes
    ]
    assert render(distributed.report) == render(serial)


def test_a_source_error_keeps_the_five_line_diagnostic(tmp_path):
    path = _write(tmp_path, BROKEN)

    result = _cli(["test", path, "--generate", "--parallel", "3"])

    assert result.returncode != 0
    assert "error[E001]" in result.stderr or "error[E001]" in result.stdout
    assert "CRASH" not in result.stdout
