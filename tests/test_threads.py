"""`thread::spawn` runs a closure on a real thread; `Barrier` makes threads meet.

Both backends start a real thread: native uses `std::thread`, Python uses
`threading.Thread`. The closure is sent by move, and `join` returns the value
instead of a `Result`.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

SPAWN = """\
fn main() -> i64 {
    let x = 5;
    let h = thread::spawn(|| x * 2);
    println!("{}", h.join());
    let g = thread::spawn(|| "hi");
    println!("{}", g.join());
    return 0;
}
"""

BARRIER = """\
fn main() -> i64 {
    let b = Arc::new(Barrier::new(2));
    let other = b.clone();
    let h = thread::spawn(|| other.wait());
    b.wait();
    h.join();
    println!("ok");
    return 0;
}
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "t.poly"
    path.write_text(source, encoding="utf-8")
    return path


def _run(tmp_path: Path, source: str, backend: str):
    previous = os.environ.get("POLYGLOT_CLI_SUBPROCESS")
    if backend == "native":
        os.environ["POLYGLOT_CLI_SUBPROCESS"] = "1"
    try:
        return _run_cli("run", str(_write(tmp_path, source)), "--backend", backend)
    finally:
        if backend == "native":
            if previous is None:
                del os.environ["POLYGLOT_CLI_SUBPROCESS"]
            else:
                os.environ["POLYGLOT_CLI_SUBPROCESS"] = previous


@pytest.mark.parametrize("backend", ["python", "native"])
def test_spawn_joins_with_a_value(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, SPAWN, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:2] == ["10", "hi"]


@pytest.mark.parametrize("backend", ["python", "native"])
def test_barrier_waits_for_every_thread(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, BARRIER, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:1] == ["ok"]
