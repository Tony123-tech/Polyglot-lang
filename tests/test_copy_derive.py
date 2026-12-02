"""`#[derive(Copy)]` is a move-checker fact, not a comment.

A struct that derives `Copy` may only hold scalar fields. Once it does, the
move checker stops treating a binding of that type as moved, and both backends
copy the value: Rust derives `Copy`, Python copies at the binding and at
function entry so mutating one copy never reaches the other.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

COPY_THEN_MUTATE = """\
#[derive(Copy, Clone)]
struct P { x: i64 }

fn main() -> i64 {
    let a = P { x: 1 };
    let mut b = a;
    b.x = 7;
    println!("{} {}", a.x, b.x);
    return 0;
}
"""

COPY_SURVIVES_MOVE = """\
#[derive(Copy, Clone)]
struct P { x: i64 }

fn take(p: P) -> i64 { return p.x; }

fn main() -> i64 {
    let a = P { x: 1 };
    let b = a;
    drop(a);
    println!("{} {} {}", take(a), take(b), a.x);
    return 0;
}
"""

COPY_PARAM_IS_LOCAL = """\
#[derive(Copy, Clone)]
struct P { x: i64 }

fn bump(mut p: P) -> i64 {
    p.x = 9;
    return p.x;
}

fn main() -> i64 {
    let a = P { x: 1 };
    println!("{} {}", bump(a), a.x);
    return 0;
}
"""

OWNED_FIELD = """\
#[derive(Copy)]
struct Bad { text: String }

fn main() -> i64 {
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
def test_a_copy_is_independent(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, COPY_THEN_MUTATE, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "1 7"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_a_copy_survives_a_move_and_a_drop(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, COPY_SURVIVES_MOVE, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "1 1 1"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_a_by_value_parameter_is_local(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, COPY_PARAM_IS_LOCAL, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "9 1"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_copy_with_an_owned_field_is_rejected(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, OWNED_FIELD, backend)
    assert result.returncode != 0
    assert "#[derive(Copy)] requires every field to be Copy" in result.stderr
    assert "`text` is String" in result.stderr


NESTED_AND_EMPTY = """\
#[derive(Copy)]
struct Outer { inner: Inner }

#[derive(Copy)]
struct Marker {}

#[derive(Copy)]
struct Inner { x: i64 }

fn main() -> i64 {
    let a = Outer { inner: Inner { x: 1 } };
    let b = a;
    let m = Marker {};
    let n = m;
    println!("{}", a.inner.x + b.inner.x);
    return 0;
}
"""


@pytest.mark.parametrize("backend", ["python", "native"])
def test_nested_and_empty_copy_structs(tmp_path: Path, backend: str) -> None:
    # A Copy struct may hold another Copy struct declared later in the file,
    # and an empty struct is Copy too.
    result = _run(tmp_path, NESTED_AND_EMPTY, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "2"
