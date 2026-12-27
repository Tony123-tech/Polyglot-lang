"""DX batch 2: doctor, bench, watch, and the tutorial scaffold."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from api.bench import measure, report
from api.doctor import doctor_report, inspect_tools
from api.watch import watch

ROOT = Path(__file__).resolve().parent.parent


def _run(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    pythonpath = str(ROOT)
    if env.get("PYTHONPATH"):
        pythonpath = pythonpath + os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = pythonpath
    return subprocess.run(
        [sys.executable, "-m", "api.cli", *args],
        cwd=str(cwd or ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


# -- doctor ---------------------------------------------------------------


def test_doctor_lists_every_tool_with_a_version_or_not_found():
    rows = inspect_tools()
    assert [name for name, _lane, _version in rows] == [
        "python",
        "cargo",
        "rustc",
        "zig",
        "wasmtime",
        "cc",
        "valgrind",
    ]
    assert all(lane for _name, lane, _version in rows)


def test_doctor_stays_available_when_only_python_exists(monkeypatch):
    from api import doctor

    monkeypatch.setattr(
        doctor.shutil,
        "which",
        lambda command: command if command == sys.executable else None,
    )
    lines, ok = doctor_report()
    assert ok
    text = "\n".join(lines)
    assert "python lane: available" in text
    assert "cargo" in text and "not found" in text


def test_doctor_command_exits_zero():
    result = _run("doctor")
    assert result.returncode == 0, result.stderr
    assert "polyglot doctor" in result.stdout
    assert "python lane: available" in result.stdout


# -- bench ----------------------------------------------------------------


def test_bench_measures_the_four_stages():
    samples = measure(rounds=1)
    assert [sample.name for sample in samples] == [
        "lex",
        "lex+parse",
        "lex+parse+translate",
        "compile+run",
    ]
    assert all(sample.time_ns >= 0 for sample in samples)


def test_bench_report_says_it_is_informational():
    lines = report(measure(rounds=1), rounds=1)
    text = "\n".join(lines)
    assert "informational" in text
    assert "median" in text
    assert "ms" in text


def test_bench_command_exits_zero():
    result = _run("bench", "--rounds", "1")
    assert result.returncode == 0, result.stderr
    assert "informational" in result.stdout


# -- watch ----------------------------------------------------------------


def test_watch_runs_again_when_the_file_changes(tmp_path: Path):
    path = tmp_path / "w.poly"
    path.write_text("fn main() -> i64 { 1 }\n", encoding="utf-8")
    stop = threading.Event()
    runs: list[int] = []

    def run_once() -> None:
        runs.append(len(runs))

    sleeps: list[int] = []

    def sleep(_interval: float) -> None:
        sleeps.append(1)
        if len(sleeps) == 1:
            path.write_text("fn main() -> i64 { 2 }\n", encoding="utf-8")
            stamp = path.stat()
            os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1_000_000))
        else:
            stop.set()

    result = watch(path, run_once, interval=0.01, sleep=sleep, stop=stop)
    assert result.runs == 2
    assert runs == [0, 1]
    assert not result.interrupted


def test_watch_reports_a_missing_file(tmp_path: Path):
    result = watch(tmp_path / "nope.poly", lambda: None, interval=0.01)
    assert result.missing
    assert result.runs == 0


def test_ctrl_c_leaves_the_loop_cleanly(tmp_path: Path):
    path = tmp_path / "w.poly"
    path.write_text("fn main() -> i64 { 1 }\n", encoding="utf-8")

    def interrupted() -> None:
        raise KeyboardInterrupt

    result = watch(path, interrupted, interval=0.01)
    assert result.interrupted


# -- tutorial -------------------------------------------------------------


def test_new_tutorial_keeps_main_runnable_and_names_the_broken_line(tmp_path: Path):
    project = tmp_path / "demo"
    result = _run("new", str(project), "--tutorial")
    assert result.returncode == 0, result.stderr
    assert (project / "TUTORIAL.md").exists()
    exercise = project / "exercises" / "cast.poly"
    assert exercise.exists()
    tutorial = (project / "TUTORIAL.md").read_text(encoding="utf-8")
    assert "line 5" in tutorial
    assert "exercises/cast.poly" in tutorial

    run = _run("run", str(project / "main.poly"))
    assert run.returncode == 0, run.stderr
    assert "hello, world" in run.stdout

    broken = _run("check", str(exercise))
    assert broken.returncode == 1
    assert "error[E001]" in broken.stderr
    assert "at: line 5" in broken.stderr

    fixed = _run("fix", str(exercise))
    assert fixed.returncode == 0, fixed.stderr
    assert _run("check", str(exercise)).returncode == 0


def test_new_without_tutorial_writes_only_the_starter(tmp_path: Path):
    project = tmp_path / "plain"
    assert _run("new", str(project)).returncode == 0
    assert not (project / "TUTORIAL.md").exists()
    assert not (project / "exercises").exists()


@pytest.mark.parametrize("flag", ["--tutorial"])
def test_tutorial_flag_is_documented_in_help(flag: str):
    assert flag in _run("new", "--help").stdout


def test_doctor_json_masks_environment_values(monkeypatch, capsys):
    import json

    from api.cli import main

    monkeypatch.setenv("HTTP_PROXY", "http://user:supersecret@proxy.test:8080")
    monkeypatch.setenv("SSL_CERT_FILE", "/home/private/ca.pem")
    assert main(["doctor", "--json"]) == 0
    output = capsys.readouterr().out
    assert "supersecret" not in output
    assert "/home/private" not in output
    payload = json.loads(output)
    environment = payload["environment"]
    assert environment["proxy"]["HTTP_PROXY"] == "<redacted>"
    assert environment["ssl_cert_file"] is True
