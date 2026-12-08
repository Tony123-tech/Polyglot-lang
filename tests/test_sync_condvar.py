"""`Condvar` pairs with `Mutex`: `wait` gives the lock back, `notify` wakes.

The notification is sticky. A `notify_one`/`notify_all` that arrives before any
thread waits is kept, and the next `wait` returns without parking; that keeps
`wait` from losing a wake-up when the notifier runs first, and it is the
behaviour both thread-capable backends implement (SPEC 10.257).

`Condvar` needs a thread model, so the two research backends refuse it by name
instead of failing inside a compiler they do not run.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from backends.python.translator import TranslateError
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_f1_cli import _run_cli

STICKY = """\
fn main() -> i64 {
    let m = Arc::new(Mutex::new(1));
    let cv = Condvar::new();
    cv.notify_one();
    let mut g = cv.wait(m.lock());
    *g = 8;
    println!("{}", *g + 1);
    return 0;
}
"""

PARKED = """\
fn main() -> i64 {
    let m = Arc::new(Mutex::new(9));
    let cv = Arc::new(Condvar::new());
    let cv2 = cv.clone();
    let h = thread::spawn(|| cv2.notify_all());
    let g = cv.wait(m.lock());
    println!("{}", *g);
    h.join();
    return 0;
}
"""

GUARD_RETURNS = """\
fn main() -> i64 {
    let m = Arc::new(Mutex::new(3));
    let cv = Arc::new(Condvar::new());
    cv.notify_one();
    let mut g = cv.wait(m.lock());
    *g = *g * 2;
    println!("{}", *g);
    return 0;
}
"""

WRONG_ARGUMENT = """\
fn main() -> i64 {
    let cv = Condvar::new();
    cv.wait(1);
    return 0;
}
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "cv.poly"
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
def test_a_notification_before_the_wait_is_not_lost(
    tmp_path: Path, backend: str
) -> None:
    result = _run(tmp_path, STICKY, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "9"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_wait_parks_until_the_other_thread_notifies(
    tmp_path: Path, backend: str
) -> None:
    result = _run(tmp_path, PARKED, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "9"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_wait_hands_the_lock_back(tmp_path: Path, backend: str) -> None:
    """The guard that `wait` returns still owns the mutex, so writing works."""
    result = _run(tmp_path, GUARD_RETURNS, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "6"


def test_wait_needs_a_mutex_guard(tmp_path: Path) -> None:
    result = _run(tmp_path, WRONG_ARGUMENT, "python")
    assert result.returncode != 0
    assert "Condvar::wait needs a Mutex guard" in result.stderr


def test_condvar_new_takes_no_arguments() -> None:
    from backends.python.translator import translate_rust

    source = "fn main() -> i64 { let cv = Condvar::new(1); 0 }"
    with pytest.raises(TranslateError, match=r"`Condvar::new` takes no arguments"):
        translate_rust(parse(lex(source)))


def test_a_notify_without_a_wait_leaves_the_counter_set() -> None:
    from backends.python.translator import _Condvar, _Mutex, _MutexGuard

    condvar = _Condvar()
    condvar.notify_all()
    mutex = _Mutex(5)
    guard = condvar.wait(mutex.lock())
    assert isinstance(guard, _MutexGuard)
    assert guard.get() == 5
    # The notification was consumed: the next wait would park, so the counter
    # must be back at zero.
    assert condvar._pending == 0


@pytest.mark.parametrize("backend", ["c99", "zig", "wasm"])
def test_the_thread_layer_backends_refuse_condvar_by_name(
    backend: str, tmp_path: Path
) -> None:
    source = "fn main() -> i64 { let cv = Condvar::new(); 0 }"
    path = tmp_path / f"cv-{backend}.poly"
    path.write_text(source, encoding="utf-8")
    result = _run_cli("run", str(path), "--backend", backend)
    assert result.returncode != 0
    assert "Condvar" in result.stderr
    assert "thread model" in result.stderr or "not supported" in result.stderr
