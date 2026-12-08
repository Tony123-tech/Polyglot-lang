"""Option::Some / Option::None spelled as paths agree on both lowerings."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests._native_parity import parity_backends
from tests.test_interpolation import ROOT


def _run(body: str, tmp_path: Path, backend: str) -> subprocess.CompletedProcess[str]:
    program = tmp_path / "main.poly"
    program.write_text(body, encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env.pop("POLYGLOT_CLI_SUBPROCESS", None)
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(program), "--backend", backend],
        check=False,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
    )


def _expect(body: str, tmp_path: Path, expected: list[str]) -> None:
    for backend in parity_backends():
        completed = _run(body, tmp_path, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        lines = [line for line in completed.stdout.splitlines() if line.strip()]
        assert lines[: len(expected)] == expected, (backend, completed.stdout)


def test_some_in_return_position(tmp_path: Path) -> None:
    _expect(
        "fn make() -> Option<i64> {\n    Option::Some(7)\n}\n\n"
        "fn main() -> i64 {\n    match make() {\n"
        '        Option::Some(v) => println!("{}", v),\n'
        '        Option::None => println!("none"),\n'
        "    }\n    0\n}\n",
        tmp_path,
        ["7"],
    )


def test_none_in_return_position(tmp_path: Path) -> None:
    _expect(
        "fn empty() -> Option<i64> {\n    Option::None\n}\n\n"
        "fn main() -> i64 {\n    match empty() {\n"
        '        Option::Some(v) => println!("{}", v),\n'
        '        Option::None => println!("none"),\n'
        "    }\n    0\n}\n",
        tmp_path,
        ["none"],
    )


def test_some_bound_to_a_let(tmp_path: Path) -> None:
    _expect(
        "fn main() -> i64 {\n    let value = Option::Some(4);\n"
        "    match value {\n"
        '        Option::Some(v) => println!("{}", v),\n'
        '        Option::None => println!("none"),\n'
        "    }\n    0\n}\n",
        tmp_path,
        ["4"],
    )
