"""The language `Iterator` trait drives `for` on both mandatory backends."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests._native_parity import parity_backends
from tests.test_interpolation import ROOT

COUNTER_SOURCE = """
trait Iterator {
    fn next(&mut self) -> Option<i64>;
}

struct Counter {
    n: i64,
}

impl Counter {
    fn new(n: i64) -> Counter {
        Counter { n: n }
    }
}

impl Iterator for Counter {
    fn next(&mut self) -> Option<i64> {
        if self.n > 0 {
            let value = self.n;
            self.n = self.n - 1;
            Option::Some(value)
        } else {
            Option::None
        }
    }
}

fn main() -> i64 {
    let mut counter = Counter::new(3);
    let mut total = 0;
    for value in counter {
        println!("v={}", value);
        total = total + value;
    }
    println!("total={}", total);
    0
}
"""

VEC_LOOP = """
fn main() -> i64 {
    let values = vec![1, 2, 3];
    let mut total = 0;
    for value in values {
        total = total + value;
    }
    println!("total={}", total);
    0
}
"""

VEC_AFTER = """
fn main() -> i64 {
    let values = vec![1, 2, 3];
    for value in values {
        println!("{}", value);
    }
    println!("len={}", values.len());
    0
}
"""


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


def _outputs(body: str, tmp_path: Path) -> dict[str, list[str]]:
    seen: dict[str, list[str]] = {}
    for backend in parity_backends():
        completed = _run(body, tmp_path, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        seen[backend] = [line for line in completed.stdout.splitlines() if line.strip()]
    return seen


def test_iterator_trait_drives_for(tmp_path: Path) -> None:
    seen = _outputs(COUNTER_SOURCE, tmp_path)
    assert seen["python"][:4] == ["v=3", "v=2", "v=1", "total=6"]
    assert seen["native"][:4] == ["v=3", "v=2", "v=1", "total=6"]


def test_iterator_loop_parity(tmp_path: Path) -> None:
    seen = _outputs(COUNTER_SOURCE, tmp_path)
    assert seen["python"] == seen["native"]


def test_vec_for_consumes(tmp_path: Path) -> None:
    for backend in parity_backends():
        completed = _run(VEC_AFTER, tmp_path, backend)
        assert completed.returncode != 0, backend
        assert "E009" in completed.stderr, (backend, completed.stderr)


def test_vec_for_iterates(tmp_path: Path) -> None:
    seen = _outputs(VEC_LOOP, tmp_path)
    assert seen["python"][:1] == ["total=6"]
    assert seen["native"][:1] == ["total=6"]
