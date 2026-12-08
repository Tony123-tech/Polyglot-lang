"""Inline arguments in format strings, and a precision both backends agree on."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests._native_parity import parity_backends

ROOT = Path(__file__).resolve().parent.parent


def _program(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "main.poly"
    path.write_text("fn main() -> i64 {\n" + body + "\n}\n", encoding="utf-8")
    return path


def _run(path: Path, backend: str) -> subprocess.CompletedProcess[str]:
    """Run the CLI in a fresh process so the program's own output is visible."""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env.pop("POLYGLOT_CLI_SUBPROCESS", None)
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path), "--backend", backend],
        check=False,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
    )


def _run_both(path: Path) -> list[str]:
    stdout: list[str] = []
    for backend in parity_backends():
        completed = _run(path, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        stdout.append(completed.stdout)
    return stdout


def test_a_named_hole_prints_the_value(tmp_path: Path) -> None:
    path = _program(tmp_path, 'let n = 4;\nprintln!("n = {n}");\n0')
    for output in _run_both(path):
        assert "n = 4" in output.splitlines()


def test_two_holes_take_their_own_names(tmp_path: Path) -> None:
    path = _program(tmp_path, 'let a = 1;\nlet b = 2;\nprintln!("{a},{b}");\n0')
    for output in _run_both(path):
        assert "1,2" in output.splitlines()


def test_a_precision_hole_matches_on_both_backends(tmp_path: Path) -> None:
    path = _program(tmp_path, 'let pi = 3.14159;\nprintln!("{pi:.2}");\n0')
    for output in _run_both(path):
        assert "3.14" in output.splitlines()


def test_escaped_braces_stay_escaped(tmp_path: Path) -> None:
    path = _program(tmp_path, 'let n = 4;\nprintln!("{{n}} = {n}");\n0')
    for output in _run_both(path):
        assert "{n} = 4" in output.splitlines()


def test_positional_holes_are_untouched(tmp_path: Path) -> None:
    path = _program(tmp_path, 'let n = 4;\nprintln!("{}", n);\n0')
    for output in _run_both(path):
        assert "4" in output.splitlines()


def test_a_brace_that_is_not_a_name_is_left_alone(tmp_path: Path) -> None:
    # The pass leaves it as text; Rust's formatter then rejects the spec, so
    # this check stays on the Python backend.
    path = _program(tmp_path, 'println!("{ }");\n0')
    completed = _run(path, "python")
    assert completed.returncode == 0, completed.stderr
    assert "{ }" in completed.stdout.splitlines()


def test_format_returns_the_string(tmp_path: Path) -> None:
    path = _program(
        tmp_path, 'let n = 7;\nlet s: String = format!("v{n}");\nprintln!("{}", s);\n0'
    )
    for output in _run_both(path):
        assert "v7" in output.splitlines()
