"""`AtomicI64`/`AtomicBool` with `Ordering`, plus `Mutex` and `RwLock`.

Atomics give a scalar that is read and written as one operation. The ordering
token is accepted on every backend and carried through to the native atomic;
there is one thread, so it cannot reorder anything observable.

The locks give exclusive or shared access to one value. A conflicting acquire
reports the conflict rather than blocking, because the language has one thread.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

ATOMICS = """\
use std::sync::atomic::{AtomicI64, Ordering};

fn main() -> i64 {
    let counter = AtomicI64::new(0);
    counter.store(5, Ordering::SeqCst);
    println!("{}", counter.load(Ordering::SeqCst));
    println!("{}", counter.fetch_add(2, Ordering::SeqCst));
    println!("{}", counter.load(Ordering::Relaxed));
    println!("{}", counter.fetch_sub(4, Ordering::AcqRel));
    return 0;
}
"""

STATIC_ATOMIC = """\
use std::sync::atomic::{AtomicBool, AtomicI64, Ordering};

static COUNTER: AtomicI64 = AtomicI64::new(0);
static FLAG: AtomicBool = AtomicBool::new(true);

fn main() -> i64 {
    COUNTER.fetch_add(3, Ordering::SeqCst);
    FLAG.store(false, Ordering::Release);
    println!("{} {}", COUNTER.load(Ordering::Acquire), FLAG.load(Ordering::SeqCst));
    return 0;
}
"""

LOCKS = """\
fn main() -> i64 {
    let m = Mutex::new(1);
    *m.lock() = 7;
    println!("{}", *m.lock());
    let rw = RwLock::new(2);
    *rw.write() = 5;
    println!("{}", *rw.read());
    return 0;
}
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "a.poly"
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
def test_atomic_scalar_operations(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, ATOMICS, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:4] == ["5", "5", "7", "7"]


@pytest.mark.parametrize("backend", ["python", "native"])
def test_atomic_statics(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, STATIC_ATOMIC, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:1] == ["3 false"]


@pytest.mark.parametrize("backend", ["python", "native"])
def test_mutex_and_rwlock_guards(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, LOCKS, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:2] == ["7", "5"]
