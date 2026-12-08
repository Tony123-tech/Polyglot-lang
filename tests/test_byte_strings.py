"""Byte string literals and include_bytes!, as vecs of byte values."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests._native_parity import parity_backends
from tests.test_interpolation import ROOT


def _program(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "main.poly"
    path.write_text("fn main() -> i64 {\n" + body + "\n}\n", encoding="utf-8")
    return path


def _run(path: Path, backend: str = "python") -> subprocess.CompletedProcess[str]:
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


def _check_output(path: Path, expected: list[str]) -> None:
    for backend in parity_backends():
        completed = _run(path, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        lines = [line for line in completed.stdout.splitlines() if line.strip()]
        assert lines[: len(expected)] == expected, (backend, completed.stdout)


def test_bytes_literal_indexes_to_codes(tmp_path: Path) -> None:
    path = _program(tmp_path, 'let bs = b"AB";\nprintln!("{} {}", bs[0], bs[1]);\n0')
    _check_output(path, ["65 66"])


def test_bytes_literal_counts_are_bytes(tmp_path: Path) -> None:
    path = _program(tmp_path, 'let bs = b"A\\n";\nprintln!("{}", bs.len());\n0')
    _check_output(path, ["2"])


def test_an_empty_literal_has_length_zero(tmp_path: Path) -> None:
    # An empty literal has no element to infer from, so the vec type is written.
    path = _program(tmp_path, 'let bs: Vec<i64> = b"";\nprintln!("{}", bs.len());\n0')
    _check_output(path, ["0"])


def test_non_ascii_is_encoded_as_utf8(tmp_path: Path) -> None:
    path = _program(tmp_path, 'let bs = b"é";\nprintln!("{} {}", bs[0], bs[1]);\n0')
    _check_output(path, ["195 169"])


def test_include_bytes_reads_every_byte(tmp_path: Path) -> None:
    data = tmp_path / "data.bin"
    data.write_bytes(b"AB\x00C")
    path = _program(
        tmp_path,
        f'let bs = include_bytes!("{data}");\n'
        'println!("{} {}", bs.len(), bs[2]);\n0',
    )
    _check_output(path, ["4 0"])


def test_include_bytes_names_the_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "absent.bin"
    path = _program(tmp_path, f'let bs = include_bytes!("{missing}");\n0')
    completed = _run(path)
    assert completed.returncode != 0
    assert "absent.bin" in completed.stdout + completed.stderr
