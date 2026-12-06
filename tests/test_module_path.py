"""module_path! reports the compiling file's module name, per file."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests._native_parity import parity_backends
from tests.test_interpolation import ROOT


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


def _write_two_files(tmp_path: Path) -> Path:
    (tmp_path / "helper.poly").write_text(
        "pub fn where_am_i() -> String {\n    module_path!()\n}\n", encoding="utf-8"
    )
    main = tmp_path / "main.poly"
    main.write_text(
        'include!("helper.poly");\n\nfn main() -> i64 {\n'
        '    println!("{}", module_path!());\n'
        '    println!("{}", where_am_i());\n    0\n}\n',
        encoding="utf-8",
    )
    return main


def test_each_file_reports_its_own_stem(tmp_path: Path) -> None:
    main = _write_two_files(tmp_path)
    for backend in parity_backends():
        completed = _run(main, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        lines = [line for line in completed.stdout.splitlines() if line.strip()]
        assert lines[:2] == ["main", "helper"], (backend, completed.stdout)


def test_the_value_is_a_string(tmp_path: Path) -> None:
    main = tmp_path / "prog.poly"
    main.write_text(
        "fn main() -> i64 {\n    let name: String = module_path!();\n"
        '    println!("{}", name);\n    0\n}\n',
        encoding="utf-8",
    )
    completed = _run(main)
    assert completed.returncode == 0, completed.stderr
    assert "prog" in completed.stdout.splitlines()
