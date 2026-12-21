"""`return` renders at the function's declared type, in every lane.

A tail expression inherits the function's return type from its position, but a
`return` does not: nothing in `return Err(x)` or `return None` says what the
payload type is. Both non-Python lanes used to render those without the context,
and both then failed on programs the reference accepts:

* C99 asked for `_pl_res_unknown_err`, a helper no prelude defines, so the
  compiler rejected a `Result<i64, i64>` function with "incompatible types";
* Zig had no payload type at all and refused with "no settled type for Result
  value".

Both cases are the same defect, so they share a file: the return type has to
reach `value()` or the lane cannot spell an early return.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from compiler.lowering import driver

ROOT = Path(__file__).resolve().parent.parent

#: Early `return Err(..)` from a `Result` function, plus a tail `Ok(..)`.
RESULT_EARLY = """fn narrow(n: i64) -> Result<i64, i64> {
    if n > 10 { return Err(0 - n); }
    Ok(n)
}

fn twice(n: i64) -> Result<i64, i64> {
    let v: i64 = narrow(n)?;
    Ok(v * 2)
}

fn main() -> i64 {
    let good: Result<i64, i64> = twice(4);
    let bad: Result<i64, i64> = twice(40);
    good.unwrap_or(0) + bad.unwrap_or(5)
}
"""

#: Early `return None` from an `Option` function.
OPTION_EARLY = """fn find(n: i64) -> Option<i64> {
    if n > 3 { return None; }
    Some(n + 1)
}

fn main() -> i64 {
    let hit: Option<i64> = find(1);
    let miss: Option<i64> = find(9);
    hit.unwrap_or(0) + miss.unwrap_or(2)
}
"""

PROGRAMS = {"result_early": RESULT_EARLY, "option_early": OPTION_EARLY}

#: What the reference prints: `8 + 5` for the Result program (the `?` propagates
#: the `Err` and `unwrap_or(5)` supplies the fallback), `2 + 2` for the Option one.
EXPECTED = {"result_early": "13", "option_early": "4"}


def _module(source: str):
    return driver.lower_text(source)


def _reference(source: str, tmp_path: Path) -> str:
    path = tmp_path / "main.poly"
    path.write_text(source, encoding="utf-8")
    finished = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path)],
        cwd=str(ROOT),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert finished.returncode == 0, finished.stderr
    return finished.stdout


def _cc() -> str | None:
    return shutil.which("cc") or shutil.which("gcc")


def _zig() -> str | None:
    found = shutil.which("zig")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "zig"
    return str(candidate) if candidate.exists() else None


@pytest.mark.parametrize("name", sorted(PROGRAMS))
def test_the_reference_accepts_the_programs(name: str, tmp_path: Path) -> None:
    assert _reference(PROGRAMS[name], tmp_path).strip() == EXPECTED[name]


@pytest.mark.parametrize("name", sorted(PROGRAMS))
def test_the_python_lane_matches_the_reference(name: str, tmp_path: Path) -> None:
    text = driver.emit(_module(PROGRAMS[name]), "python", source_name=f"{name}.poly")
    finished = subprocess.run(
        [sys.executable, "-c", text],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout == _reference(PROGRAMS[name], tmp_path)


@pytest.mark.parametrize("name", sorted(PROGRAMS))
def test_the_c99_lane_names_a_payload_it_can_define(name: str) -> None:
    """The emitted text must not ask for a helper the prelude does not write."""
    text = driver.emit(_module(PROGRAMS[name]), "c99", source_name=f"{name}.poly")
    assert "unknown" not in text
    assert "_pl_res_i64_err" in text or "_PlOpt_i64" in text


@pytest.mark.parametrize("name", sorted(PROGRAMS))
def test_the_c99_lane_compiles_and_matches_the_reference(
    name: str, tmp_path: Path
) -> None:
    compiler = _cc()
    if compiler is None:
        pytest.skip("no C compiler on this machine")
    source = tmp_path / f"{name}.c"
    binary = tmp_path / name
    source.write_text(
        driver.emit(_module(PROGRAMS[name]), "c99", source_name=f"{name}.poly"),
        encoding="utf-8",
    )
    build = subprocess.run(
        [
            compiler,
            "-std=gnu11",
            "-Wall",
            "-Werror",
            "-Wno-unused-function",
            "-Wno-unused-variable",
            "-o",
            str(binary),
            str(source),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert build.returncode == 0, build.stderr
    finished = subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=120
    )
    assert finished.returncode == 0
    assert finished.stdout == _reference(PROGRAMS[name], tmp_path)


@pytest.mark.parametrize("name", sorted(PROGRAMS))
def test_the_zig_lane_names_a_payload_it_can_define(name: str) -> None:
    text = driver.emit(_module(PROGRAMS[name]), "zig", source_name=f"{name}.poly")
    assert "unknown" not in text


@pytest.mark.parametrize("name", sorted(PROGRAMS))
def test_the_zig_lane_compiles_and_matches_the_reference(
    name: str, tmp_path: Path
) -> None:
    zig = _zig()
    if zig is None:
        pytest.skip("no zig on this machine")
    source = tmp_path / f"{name}.zig"
    binary = tmp_path / name
    source.write_text(
        driver.emit(_module(PROGRAMS[name]), "zig", source_name=f"{name}.poly"),
        encoding="utf-8",
    )
    build = subprocess.run(
        [zig, "build-exe", "-lc", f"-femit-bin={binary}", str(source)],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert build.returncode == 0, build.stderr.decode() if build.stderr else ""
    finished = subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=120
    )
    assert finished.returncode == 0
    assert finished.stdout == _reference(PROGRAMS[name], tmp_path)


def test_a_combinator_argument_is_passed_through_not_wrapped(tmp_path: Path) -> None:
    """`Option::map` takes the callable itself, so the lane must not wrap it.

    `map(lambda _pl_v: <closure>)` returns the closure instead of calling it, so
    `Some(4).map(|x| x * 2)` yielded a function and the later `+` raised
    `TypeError`. The prelude's `_pl_Opt.map` already calls what it is given.
    """
    program = """fn main() -> i64 {
    let a: Option<i64> = Some(4);
    let b: Option<i64> = None;
    let doubled: Option<i64> = a.map(|x: i64| x * 2);
    let made: Option<i64> = b.map(|x: i64| x * 2);
    let fallback: i64 = None.unwrap_or_else(|| 99);
    doubled.unwrap_or(0) + made.unwrap_or(3) + fallback
}
"""
    text = driver.emit(_module(program), "python", source_name="map.poly")
    assert ".map(lambda _pl_v" not in text
    assert ".unwrap_or_else(lambda" not in text
    finished = subprocess.run(
        [sys.executable, "-c", text],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout == _reference(program, tmp_path)
