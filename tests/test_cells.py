"""`RefCell<T>`, `UnsafeCell<T>` and `ManuallyDrop<T>`.

The first two give a value interior mutability: `RefCell` checks the borrow at
runtime, `UnsafeCell` does not. `ManuallyDrop` keeps a destructor from running
until `take` gives the value back.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

CELL = """\
fn main() -> i64 {
    let c = RefCell::new(1);
    *c.borrow_mut() = 7;
    println!("{}", *c.borrow());
    let u = UnsafeCell::new(3);
    *u.get() = 9;
    println!("{}", *u.get());
    return 0;
}
"""

CONFLICT = """\
fn main() -> i64 {
    let c = RefCell::new(1);
    let g = c.borrow_mut();
    let g2 = c.borrow();
    println!("{}", *g);
    return 0;
}
"""

MANUAL = """\
struct Res { id: i64 }

impl Res {
    fn drop(&mut self) {
        println!("bye {}", self.id);
    }
}

fn main() -> i64 {
    let leaked = ManuallyDrop::new(Res { id: 2 });
    let mut taken = ManuallyDrop::new(Res { id: 1 });
    let value = taken.take();
    return 0;
}
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "c.poly"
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
def test_cells_read_and_write_in_place(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, CELL, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:2] == ["7", "9"]


@pytest.mark.parametrize("backend", ["python", "native"])
def test_refcell_rejects_a_conflicting_borrow(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, CONFLICT, backend)
    assert result.returncode != 0, result.stdout
    assert "already mutably borrowed" in result.stderr


@pytest.mark.parametrize("backend", ["python", "native"])
def test_manually_drop_suppresses_and_take_returns(
    tmp_path: Path, backend: str
) -> None:
    result = _run(tmp_path, MANUAL, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:2] == ["bye 1", "0"]


ALIASED = """\
fn main() -> i64 {
    let u = UnsafeCell::new(1);
    let mut first = u.get();
    let second = u.get();
    *first = 5;
    println!("{}", *second);
    return 0;
}
"""


@pytest.mark.parametrize("backend", ["python", "native"])
def test_unsafe_cell_allows_two_live_guards(tmp_path: Path, backend: str) -> None:
    # `UnsafeCell::get` is unchecked in Rust: two guards may alias one slot.
    result = _run(tmp_path, ALIASED, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "5"
