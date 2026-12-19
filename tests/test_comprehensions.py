"""List and dictionary comprehensions lower to iterator pipelines.

Both lanes must agree: the python lane evaluates the desugared Vec chain, the
native lane compiles the same chain into Rust iterators.
"""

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


def test_list_comprehension_filters_before_mapping(tmp_path: Path) -> None:
    _expect(
        "fn main() -> i64 {\n"
        "let xs = vec![1, 2, 3, 4];\n"
        "let ys = [x * 2 for x in xs.clone() if x > 2];\n"
        'println!("{} {}", ys.len(), ys[0]);\n'
        "0\n}\n",
        tmp_path,
        ["2 6"],
    )


def test_list_comprehension_nests_and_converts(tmp_path: Path) -> None:
    _expect(
        "fn main() -> i64 {\n"
        "let xs = vec![1, 2, 3, 4];\n"
        "let zs = [(x + y) for x in xs.clone() for y in vec![10, 20] if y == 20];\n"
        'println!("{} {}", zs.len(), zs[0]);\n'
        "let ss = [x.to_string() for x in xs];\n"
        'println!("{}", ss.len());\n'
        "0\n}\n",
        tmp_path,
        ["4 21", "4"],
    )


def test_dictionary_comprehension_builds_a_map(tmp_path: Path) -> None:
    _expect(
        'include!("std:prelude");\n'
        "fn main() -> i64 {\n"
        "let xs = vec![1, 2, 3];\n"
        "let m = {x.to_string() => x * 2 for x in xs};\n"
        'println!("{}", m.len());\n'
        'println!("{}", m.get("2").unwrap_or(-1));\n'
        'let words = vec!["a", "bb"];\n'
        "let lens = {w => w.len() for w in words};\n"
        'println!("{}", lens.len());\n'
        "0\n}\n",
        tmp_path,
        ["3", "4", "2"],
    )
