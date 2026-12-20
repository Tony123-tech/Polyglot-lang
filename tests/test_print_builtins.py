"""`print` is a language builtin, not a library function."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PROGRAM = """fn main() -> i64 {
    print(1, 2, 3);
    print(1, 2, 3, sep = " | ", end = "!");
    print(true, false);
    print("x", "y", sep = "-");
    print(1.0, 1.5);
    let x = 3;
    print("x = {x}");
    eprint("err", 7);
    0
}
"""


def _run(tmp_path: Path, backend: str, source: str) -> subprocess.CompletedProcess[str]:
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


def test_print_values_and_separators(tmp_path: Path) -> None:
    expected = "1 2 3\n1 | 2 | 3!true false\nx-y\n1 1.5\nx = 3\n0\n"
    for backend in ("python", "native"):
        completed = _run(tmp_path, backend, PROGRAM)
        assert completed.returncode == 0, (backend, completed.stderr)
        assert completed.stdout == expected, (backend, completed.stdout)
        assert completed.stderr == "err 7\n", (backend, completed.stderr)


def test_print_scalar_subset_on_c99_and_wasm(tmp_path: Path) -> None:
    source = """fn main() -> i64 {
    print(1, 2, 3, sep = " | ", end = "!");
    print(true, false);
    print("x", "y", sep = "-");
    print(1.0, 1.5);
    let x = 3;
    print("x = {x}");
    0
}
"""
    expected = "1 | 2 | 3!true false\nx-y\n1 1.5\nx = 3\n0\n"
    for backend in ("c99", "wasm"):
        completed = _run(tmp_path, backend, source)
        assert completed.returncode == 0, (backend, completed.stderr)
        assert completed.stdout == expected, (backend, completed.stdout)


def test_print_debug_borrows_and_shows_structure(tmp_path: Path) -> None:
    source = """fn main() -> i64 {
    let v = vec![1, 2];
    print(v);
    print_debug(v);
    0
}
"""
    for backend in ("python", "native"):
        completed = _run(tmp_path, backend, source)
        assert completed.returncode == 0, (backend, completed.stderr)
        assert completed.stdout == "[1, 2]\n[1, 2]\n0\n", (backend, completed.stdout)


def test_unknown_named_argument_is_rejected(tmp_path: Path) -> None:
    source = 'fn main() -> i64 { print(1, colour = "red"); 0 }\n'
    for backend in ("python", "native"):
        completed = _run(tmp_path, backend, source)
        assert completed.returncode != 0
        assert "colour" in (completed.stdout + completed.stderr)
