"""`#[derive(Debug, Clone, PartialEq)]` is honoured on both backends."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

TRIO = """\
#[derive(Debug, Clone, PartialEq)]
struct Point {
    x: i64,
    label: String,
}

fn main() -> i64 {
    let a = Point { x: 1, label: "p" };
    let b = Point { x: 1, label: "p" };
    let c = Point { x: 2, label: "p" };
    println!("{}", a == b);
    println!("{}", a == c);
    return 0;
}
"""

CLONE = """\
#[derive(Debug, Clone, PartialEq)]
struct Cell {
    value: i64,
}

fn main() -> i64 {
    let a = Cell { value: 1 };
    let mut b = a.clone();
    b.value = 5;
    println!("{}", a.value);
    println!("{}", b.value);
    println!("{}", a == b);
    return 0;
}
"""

DEBUG = """\
#[derive(Debug)]
struct Inner {
    text: String,
}

#[derive(Debug)]
struct Outer {
    id: i64,
    inner: Inner,
}

fn main() -> i64 {
    let value = Outer { id: 3, inner: Inner { text: "q" } };
    println!("{:?}", value);
    return 0;
}
"""

UNSUPPORTED = """\
#[derive(Display)]
struct Q {
    x: i64,
}

fn main() -> i64 {
    return 0;
}
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "d.poly"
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
def test_derived_partial_eq_compares_fields(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, TRIO, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:2] == ["true", "false"]


@pytest.mark.parametrize("backend", ["python", "native"])
def test_derived_clone_is_independent(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, CLONE, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:3] == ["1", "5", "false"]


@pytest.mark.parametrize("backend", ["python", "native"])
def test_derived_debug_matches_rust_shape(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, DEBUG, backend)
    assert result.returncode == 0, result.stderr
    assert (
        result.stdout.splitlines()[0] == 'Outer { id: 3, inner: Inner { text: "q" } }'
    )


def test_an_unsupported_derive_names_the_trait(tmp_path: Path) -> None:
    result = _run(tmp_path, UNSUPPORTED, "python")
    assert result.returncode != 0
    assert "unsupported: Display" in result.stderr
