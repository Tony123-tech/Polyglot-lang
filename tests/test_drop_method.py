"""A user `fn drop(&mut self)` runs when the value leaves scope.

Both backends call the same method: native through `impl Drop`, Python through
`__del__`. An explicit `drop(x)` runs it once, and a by-value argument runs it
when the callee returns, so ownership reads the same on both sides.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

TWO_VALUES = """\
struct P { x: i64 }

impl P {
    fn drop(&mut self) { println!("bye {}", self.x); }
}

fn main() -> i64 {
    let a = P { x: 1 };
    let b = P { x: 2 };
    println!("made");
    return 0;
}
"""

EXPLICIT = """\
struct P { x: i64 }

impl P {
    fn drop(&mut self) { println!("bye {}", self.x); }
}

fn main() -> i64 {
    let a = P { x: 1 };
    drop(a);
    println!("after");
    return 0;
}
"""

BY_VALUE = """\
struct P { x: i64 }

impl P {
    fn drop(&mut self) { println!("bye {}", self.x); }
}

fn take(p: P) -> i64 { return p.x; }

fn main() -> i64 {
    let a = P { x: 2 };
    println!("took {}", take(a));
    println!("after");
    return 0;
}
"""

COPY_AND_DROP = """\
#[derive(Copy, Clone)]
struct P { x: i64 }

impl P {
    fn drop(&mut self) { println!("bye"); }
}

fn main() -> i64 { return 0; }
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
def test_scope_exit_runs_each_drop_in_reverse(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, TWO_VALUES, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:3] == ["made", "bye 2", "bye 1"]


@pytest.mark.parametrize("backend", ["python", "native"])
def test_explicit_drop_runs_once_and_now(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, EXPLICIT, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:3] == ["bye 1", "after", "0"]


@pytest.mark.parametrize("backend", ["python", "native"])
def test_a_by_value_argument_drops_inside_the_callee(
    tmp_path: Path, backend: str
) -> None:
    result = _run(tmp_path, BY_VALUE, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:4] == ["bye 2", "took 2", "after", "0"]


@pytest.mark.parametrize("backend", ["python", "native"])
def test_copy_and_drop_together_are_rejected(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, COPY_AND_DROP, backend)
    assert result.returncode != 0
    assert "a type with a drop method cannot derive Copy" in result.stderr
