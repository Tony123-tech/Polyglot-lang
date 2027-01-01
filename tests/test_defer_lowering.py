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

from compiler.lowering import driver
from compiler.lowering.codegen.python_lane import PythonLane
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

BLOCK_DEFER = """\
fn main() -> i64 {
    defer { println!("d"); }
    3
}
"""

BLOCK_ERRDEFER_NORMAL = """\
fn main() -> i64 {
    errdefer { println!("failed"); }
    0
}
"""

BLOCK_ERRDEFER_PROPAGATE = """\
fn h(x: i64) -> Result<i64, String> {
    if x > 0 { Ok(x) } else { Err("neg") }
}
fn g(x: i64) -> Result<i64, String> {
    errdefer { println!("failed"); }
    let v = h(x)?;
    Ok(v)
}
fn main() -> i64 { g(-1); 0 }
"""

BLOCK_ERRDEFER_ERR_RETURN = """\
fn g() -> Result<i64, String> {
    errdefer { println!("failed"); }
    Err("bad")
}
fn main() -> i64 { g(); 0 }
"""

NESTED_ERRDEFER_INERT = """\
fn g() -> Result<i64, String> {
    if true {
        errdefer { println!("nested"); }
    }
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

#: Block-bodied markers: `errdefer` fires on an error exit only, once, and a
#: marker a nested block owns is inert -- the reference answers nothing for it
#: because that block is gone by the time the function returns its Err. The IR
#: lane used to emit the body in the suite (so it ran on a clean return too) and
#: keep the frame twice (so it ran twice), which `fuzz_targets.errdefer_stmt`
#: found. name -> (source, stdout both the reference and the IR lane print).
BLOCK_BODY_CASES = {
    "block_defer": (BLOCK_DEFER, "d\n3"),
    "block_errdefer_normal": (BLOCK_ERRDEFER_NORMAL, "0"),
    "block_errdefer_propagate": (BLOCK_ERRDEFER_PROPAGATE, "failed\n0"),
    "block_errdefer_err_return": (BLOCK_ERRDEFER_ERR_RETURN, "failed\n0"),
    "nested_errdefer_inert": (NESTED_ERRDEFER_INERT, "0"),
}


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


def _ir_lane(source: str, tmp_path: Path) -> str:
    """Run the program the shared IR emits for the Python lane."""
    path = tmp_path / "lane.py"
    path.write_text(PythonLane().emit(lower_text(source)), encoding="utf-8")
    finished = subprocess.run(
        [sys.executable, str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert finished.returncode == 0, finished.stderr
    return finished.stdout.strip()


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


TRY_DEFER = '''\
fn h(x: i64) -> Result<i64, String> {
    if x > 0 { Ok(x) } else { Err("neg") }
}
fn g(x: i64) -> Result<i64, String> {
    defer println("defer");
    let v = h(x)?;
    Ok(v + 1)
}
fn main() -> i64 { g(-1); 0 }
'''


def _c99_run(source: str, tmp_path: Path, name: str) -> str:
    emitted = driver.emit(lower_text(source), "c99")
    path = tmp_path / f"{name}.c"
    binary = tmp_path / name
    path.write_text(emitted, encoding="utf-8")
    build = subprocess.run(
        ["cc", "-std=gnu11", str(path), "-o", str(binary)],
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert build.returncode == 0, build.stderr
    finished = subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=120
    )
    assert finished.returncode == 0, finished.stderr
    return finished.stdout.strip()


@pytest.mark.skipif(
    shutil.which("cc") is None and shutil.which("gcc") is None,
    reason="no C compiler on PATH",
)
@pytest.mark.parametrize("name", sorted(ZIG_CASES))
def test_the_c99_lane_runs_defer_exit_paths(tmp_path: Path, name: str) -> None:
    source, expected = REFERENCE_CASES[name]
    assert _c99_run(source, tmp_path, f"c99_{name}") == expected


@pytest.mark.skipif(
    shutil.which("cc") is None and shutil.which("gcc") is None,
    reason="no C compiler on PATH",
)
def test_the_c99_lane_runs_defer_on_question_mark(tmp_path: Path) -> None:
    assert _c99_run(TRY_DEFER, tmp_path, "c99_try_defer") == "defer\n0"


@pytest.mark.skipif(
    shutil.which("cc") is None and shutil.which("gcc") is None,
    reason="no C compiler on PATH",
)
@pytest.mark.parametrize("name", ["try_exit", "err_return_exit"])
def test_the_c99_lane_runs_errdefer_on_result_exits(tmp_path: Path, name: str) -> None:
    source, expected = REFERENCE_CASES[name]
    assert _c99_run(source, tmp_path, f"c99_err_{name}") == expected


@pytest.mark.skipif(
    shutil.which("cc") is None and shutil.which("gcc") is None,
    reason="no C compiler on PATH",
)
@pytest.mark.parametrize("name", sorted(BLOCK_BODY_CASES))
def test_the_c99_lane_runs_block_errdefer(tmp_path: Path, name: str) -> None:
    source, expected = BLOCK_BODY_CASES[name]
    assert _c99_run(source, tmp_path, f"c99_block_{name}") == expected


@pytest.mark.parametrize("name", sorted(BLOCK_BODY_CASES))
def test_block_bodied_errdefer_matches_the_reference(tmp_path: Path, name: str) -> None:
    """`errdefer { .. }` runs on error exits only, once, whatever its body shape.

    The body being a block is what used to break the IR lane: the marker was
    emitted in the suite as well (a clean `return 0` printed it) and the frame
    holding it was duplicated by the block's own save/restore (so the handler
    printed it twice). Both sides are asserted, so a lane that drifts away from
    the reference goes red instead of quietly redefining the semantics.
    """
    source, expected = BLOCK_BODY_CASES[name]
    assert _reference(tmp_path, source, name) == expected
    assert _ir_lane(source, tmp_path) == expected
