"""Vec adapters agree on both lowerings, and filter no longer rejects its closure."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests._native_parity import parity_backends
from tests.test_interpolation import ROOT


def _run(body: str, tmp_path: Path, backend: str) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "main.poly"
    path.write_text("fn main() -> i64 {\n" + body + "\n}\n", encoding="utf-8")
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


def _expect(body: str, tmp_path: Path, expected: list[str]) -> None:
    for backend in parity_backends():
        completed = _run(body, tmp_path, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        lines = [line for line in completed.stdout.splitlines() if line.strip()]
        assert lines[: len(expected)] == expected, (backend, completed.stdout)


def test_filter_keeps_matching_values(tmp_path: Path) -> None:
    _expect(
        "let v = vec![1, 2, 3, 4];\n"
        "let kept = v.filter(|x| x > 2);\n"
        'println!("{}", kept.len());\n0',
        tmp_path,
        ["2"],
    )


def test_take_while_stops_at_the_first_false(tmp_path: Path) -> None:
    _expect(
        "let v = vec![1, 2, 9, 4];\n"
        "let kept = v.take_while(|x| x < 3);\n"
        'println!("{}", kept.len());\n0',
        tmp_path,
        ["2"],
    )


def test_skip_while_drops_the_leading_run(tmp_path: Path) -> None:
    _expect(
        "let v = vec![1, 2, 9, 4];\n"
        "let kept = v.skip_while(|x| x < 3);\n"
        'println!("{}", kept.len());\n0',
        tmp_path,
        ["2"],
    )


def test_collect_copies_the_values(tmp_path: Path) -> None:
    _expect(
        "let v = vec![1, 2, 3];\n"
        "let copy = v.collect();\n"
        'println!("{} {}", copy.len(), copy[2]);\n0',
        tmp_path,
        ["3 3"],
    )


def test_enumerate_pairs_the_index(tmp_path: Path) -> None:
    _expect(
        "let v = vec![7, 8];\n"
        "let indexed = v.enumerate();\n"
        'println!("{}", indexed.len());\n0',
        tmp_path,
        ["2"],
    )


def test_zip_stops_at_the_shorter_side(tmp_path: Path) -> None:
    _expect(
        "let a = vec![1, 2, 3];\n"
        "let b = vec![10, 20];\n"
        "let pairs = a.zip(b);\n"
        'println!("{}", pairs.len());\n0',
        tmp_path,
        ["2"],
    )


def test_chain_concatenates(tmp_path: Path) -> None:
    _expect(
        "let a = vec![1, 2];\n"
        "let b = vec![3, 4];\n"
        "let all = a.chain(b);\n"
        'println!("{}", all.len());\n0',
        tmp_path,
        ["4"],
    )


def test_a_chain_of_adapters_composes(tmp_path: Path) -> None:
    _expect(
        "let v = vec![1, 2, 3, 4, 5];\n"
        "let out = v.skip_while(|x| x < 2).take_while(|x| x < 5);\n"
        'println!("{}", out.len());\n0',
        tmp_path,
        ["3"],
    )


def test_iter_skip_drops_from_an_iterator(tmp_path: Path) -> None:
    _expect(
        "let v = vec![1, 2, 3, 4, 5];\n"
        "for x in v.iter().skip(3) {\n"
        '    println!("{}", x);\n'
        "}\n0",
        tmp_path,
        ["4", "5"],
    )


def test_iter_rev_walks_backwards(tmp_path: Path) -> None:
    _expect(
        "let v = vec![1, 2, 3];\n"
        "for x in v.iter().rev() {\n"
        '    println!("{}", x);\n'
        "}\n0",
        tmp_path,
        ["3", "2", "1"],
    )
