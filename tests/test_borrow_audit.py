"""BUG-01..05: constructor moves, loop headers, block shadowing, thread safety."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from backends.borrow_checker import _derived_copy_types, _extra_copy
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_f1_cli import _run_cli

TUPLE_MOVE = """\
fn main() -> i64 {
    let s = String::from("hi");
    let pair = (s, 1);
    println!("{}", s.len() as i64);
    0
}
"""

WHILE_CONDITION_DROP = """\
fn main() -> i64 {
    let s = String::from("hi");
    let mut n = 0;
    while s.len() > 0 {
        drop(s);
        n = n + 1;
    }
    n
}
"""

FOR_BINDING = """\
fn main() -> i64 {
    let v = vec![1, 2, 3];
    let mut total = 0;
    for x in v {
        total = total + x;
    }
    println!("{}", total);
    0
}
"""

SHADOW_AFTER_DROP = """\
fn main() -> i64 {
    let s = String::from("a");
    drop(s);
    {
        let s = String::from("b");
        println!("{}", s);
    }
    println!("{}", s.len() as i64);
    0
}
"""

OWN_PARAM_MOVE = """\
fn take(own s: String) -> i64 {
    let moved = s;
    println!("{}", s);
    0
}
fn main() -> i64 { take("x") }
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "case.poly"
    path.write_text(source, encoding="utf-8")
    return path


def _check(tmp_path: Path, source: str):
    # `check` runs the shared ownership pass once for every backend.
    return _run_cli("check", str(_write(tmp_path, source)))


def test_constructor_moves_its_operand(tmp_path: Path) -> None:
    result = _check(tmp_path, TUPLE_MOVE)
    assert result.returncode != 0, result.stdout
    assert "use of moved value: `s`" in result.stderr


def test_while_condition_is_read_on_every_iteration(tmp_path: Path) -> None:
    result = _check(tmp_path, WHILE_CONDITION_DROP)
    assert result.returncode != 0, result.stdout
    assert "use of dropped value: `s`" in result.stderr


@pytest.mark.parametrize("backend", ["python", "native"])
def test_for_binding_is_registered_and_runs(
    tmp_path: Path, backend: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if backend == "native":
        # The native program writes through the Rust extension's real stdout,
        # which in-process `redirect_stdout` cannot capture.
        monkeypatch.setenv("POLYGLOT_CLI_SUBPROCESS", "1")
    result = _run_cli("run", str(_write(tmp_path, FOR_BINDING)), "--backend", backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "6"


def test_inner_shadow_does_not_restore_a_dropped_outer(tmp_path: Path) -> None:
    result = _check(tmp_path, SHADOW_AFTER_DROP)
    assert result.returncode != 0, result.stdout
    assert "use of dropped value: `s`" in result.stderr


def test_own_parameter_is_owned(tmp_path: Path) -> None:
    result = _check(tmp_path, OWN_PARAM_MOVE)
    assert result.returncode != 0, result.stdout
    assert "use of moved value: `s`" in result.stderr


COPY_PROGRAM = """
#[derive(Copy)]
struct P { x: i64 }
fn main() -> i64 { let a = P { x: 1 }; let b = a; a.x + b.x }
"""

PLAIN_PROGRAM = """
struct Q { text: String }
fn main() -> i64 { let q = Q { text: String::from("x") }; 0 }
"""


def test_derived_copy_set_is_thread_local() -> None:
    # Two threads derive different Copy sets at the same time: with a module
    # global, the late writer would erase the first thread's set.
    left = _derived_copy_types(parse(lex(COPY_PROGRAM)))
    right = _derived_copy_types(parse(lex(PLAIN_PROGRAM)))
    assert left == frozenset({"P"})
    assert right == frozenset()

    barrier = threading.Barrier(2)
    results: dict[str, frozenset[str]] = {}
    errors: list[BaseException] = []

    def worker(name: str, program, expected: frozenset[str]) -> None:
        try:
            result = _derived_copy_types(parse(lex(program)))
            barrier.wait(timeout=10)
            assert result == expected
            assert _extra_copy() == expected
            results[name] = result
        except BaseException as exc:  # pragma: no cover - failure path
            errors.append(exc)
            barrier.abort()

    first = threading.Thread(target=worker, args=("a", COPY_PROGRAM, frozenset({"P"})))
    second = threading.Thread(target=worker, args=("b", PLAIN_PROGRAM, frozenset()))
    first.start()
    second.start()
    first.join(timeout=15)
    second.join(timeout=15)
    assert not errors, errors
