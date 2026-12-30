"""`defer` and `errdefer`: the reference lane and the Zig lane.

The IR lane already lowered both to `try`/`finally`; the reference translator
refused `DeferStmt` and the Zig lane refused it too. Both lower it now, and the
cases below pin the exit paths the promise names: fall-through, `return`,
`break`, `?`, and a written-out `return Err(..)`.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from compiler.lowering.codegen.zig_lane import ZigLane
from compiler.lowering.driver import lower_text

# -- programs ---------------------------------------------------------------

BLOCK_EXIT = """\
fn main() -> i64 {
    let mut n = 0;
    {
        defer n = n + 1;
    }
    println(n);
    n
}
"""

RETURN_EXIT = """\
fn f() -> i64 {
    defer println("cleanup");
    return 7;
}
fn main() -> i64 { f() }
"""

BREAK_EXIT = """\
fn main() -> i64 {
    let mut total = 0;
    for i in 0..3 {
        defer total = total + 10;
        if i == 1 { break; }
    }
    total
}
"""

TRY_EXIT = """\
fn h(x: i64) -> Result<i64, String> {
    if x > 0 { Ok(x) } else { Err("neg") }
}
fn g(x: i64) -> Result<i64, String> {
    defer println("defer");
    errdefer println("errdefer");
    let v = h(x)?;
    Ok(v + 1)
}
fn main() -> i64 {
    g(-1);
    0
}
"""

ERR_RETURN_EXIT = """\
fn g() -> Result<i64, String> {
    defer println("defer");
    errdefer println("errdefer");
    Err("bad")
}
fn main() -> i64 { g(); 0 }
"""

#: name -> (source, stdout the reference lane prints)
REFERENCE_CASES = {
    "block_exit": (BLOCK_EXIT, "1\n1"),
    "return_exit": (RETURN_EXIT, "cleanup\n7"),
    "break_exit": (BREAK_EXIT, "20"),
    "try_exit": (TRY_EXIT, "errdefer\ndefer\n0"),
    "err_return_exit": (ERR_RETURN_EXIT, "errdefer\ndefer\n0"),
}

#: The three programs the Zig lane also runs: it has `defer`, no `errdefer`.
ZIG_CASES = ("block_exit", "return_exit", "break_exit")


def _reference(tmp_path: Path, source: str, name: str) -> str:
    path = tmp_path / f"{name}.poly"
    path.write_text(source, encoding="utf-8")
    finished = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert finished.returncode == 0, finished.stderr
    return finished.stdout.strip()


def _zig_source(source: str) -> str:
    return ZigLane().emit(lower_text(source))


@pytest.mark.parametrize("name", sorted(REFERENCE_CASES))
def test_the_reference_lane_runs_every_exit_path(tmp_path: Path, name: str) -> None:
    source, expected = REFERENCE_CASES[name]
    assert _reference(tmp_path, source, name) == expected


@pytest.mark.parametrize("name", sorted(ZIG_CASES))
def test_the_zig_lane_emits_zig_defer(name: str) -> None:
    source, _expected = REFERENCE_CASES[name]
    emitted = _zig_source(source)
    assert "defer " in emitted


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig is not installed")
@pytest.mark.parametrize("name", sorted(ZIG_CASES))
def test_the_zig_lane_agrees_with_the_reference(tmp_path: Path, name: str) -> None:
    source, expected = REFERENCE_CASES[name]
    emitted = _zig_source(source)
    path = tmp_path / f"{name}.zig"
    path.write_text(emitted, encoding="utf-8")
    finished = subprocess.run(
        ["zig", "run", "-lc", str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.strip() == expected
