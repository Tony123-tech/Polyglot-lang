"""std:path and std:time are opt-in modules carried by both parity lanes."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests._native_parity import parity_backends
from tests.test_interpolation import ROOT


def _run(source: str, tmp_path: Path, backend: str) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "main.poly"
    path.write_text(source, encoding="utf-8")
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


def _expect(source: str, tmp_path: Path, expected: list[str]) -> None:
    for backend in parity_backends():
        completed = _run(source, tmp_path, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        lines = [line for line in completed.stdout.splitlines() if line.strip()]
        assert lines[: len(expected)] == expected, (backend, completed.stdout)


def test_path_helpers_cover_posix_and_windows_spellings(tmp_path: Path) -> None:
    _expect(
        'include!("std:path");\n'
        "fn main() -> i64 {\n"
        'println!("{}", join_path(vec!["a".to_string(), "b".to_string(), "c".to_string()]));\n'
        'println!("{}", extension("a/b/c.txt".to_string()));\n'
        'println!("{}", stem("a/b/c.txt".to_string()));\n'
        'println!("{}", normalize("./a//b/../c".to_string()));\n'
        'println!("{}", normalize("C:\\\\Users\\\\a\\\\..\\\\b".to_string()));\n'
        'println!("{}", is_absolute("C:\\\\Users".to_string()));\n'
        'println!("{}", is_absolute("C:foo".to_string()));\n'
        'println!("{}", with_extension("notes.txt".to_string(), "md".to_string()));\n'
        'println!("{}", parent("a/b/c".to_string()).unwrap_or("none".to_string()));\n'
        "0\n}\n",
        tmp_path,
        [
            "a/b/c",
            "txt",
            "c",
            "a/c",
            "C:/Users/b",
            "true",
            "false",
            "notes.md",
            "a/b",
        ],
    )


def test_time_module_formats_and_reads_the_clock(tmp_path: Path) -> None:
    _expect(
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let start = now_ms();\n"
        "sleep_blocking_ms(5);\n"
        "let gap = elapsed_ms(start);\n"
        'println!("{}", gap >= 4);\n'
        "let d = duration_secs(3725);\n"
        'println!("{}", format_duration(d));\n'
        'println!("{}", duration_ms(1500).as_secs());\n'
        "0\n}\n",
        tmp_path,
        ["true", "1h 2m 5s 0ms", "1"],
    )
