"""`int()` and `float()` on a number: both lanes print what the reference prints.

The reference spells the conversions as Python builtins, so they ran there and
were emitted as calls to a function C and Zig do not have — the C output was
`(int(n) + 1)` where `n` was a `long long`, which does not compile. The lanes
now emit a cast chosen by the argument's kind, and the seed `conversion_after_
unwrap` is what found it.

A string argument is still refused on both lanes: parsing digits is a runtime
helper neither lane carries, and a cast of a `str` would not compile either.
That is recorded in `docs/skipped-items.md` rather than pretended here.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from compiler.lowering import driver

ROOT = Path(__file__).resolve().parent

CASES: dict[str, tuple[str, str]] = {
    "int-of-integer": (
        """
fn main() {
    let n = 41;
    println!("{}", int(n) + 1);
}
""",
        "42\n",
    ),
    "float-of-integer": (
        """
fn main() {
    let n = 41;
    let f = float(n) / 2.0;
    println!("{}", f);
}
""",
        "20.5\n",
    ),
    "int-of-float": (
        """
fn main() {
    let g = 3.7;
    println!("{}", int(g));
}
""",
        "3\n",
    ),
    "float-of-float": (
        """
fn main() {
    let g = 2.5;
    println!("{}", float(g));
}
""",
        "2.5\n",
    ),
    "conversions-in-one-expression": (
        """
fn main() {
    let a = 7;
    let b = 2;
    println!("{} {}", int(float(a) / float(b)), float(a) + float(b));
}
""",
        "3 9.0\n",
    ),
}


def _program(tmp_path: Path, name: str) -> Path:
    source = tmp_path / f"{name}.poly"
    source.write_text(CASES[name][0].lstrip(), encoding="utf-8")
    return source


def _reference(tmp_path: Path, name: str) -> str:
    source = _program(tmp_path, name)
    done = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(source)],
        cwd=str(ROOT.parent),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_reference_converts(tmp_path: Path, name: str) -> None:
    assert _reference(tmp_path, name) == CASES[name][1]


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_c99_lane_matches_the_reference(tmp_path: Path, name: str) -> None:
    compiler = shutil.which("cc") or shutil.which("gcc")
    if compiler is None:
        pytest.skip("no C compiler on this machine")
    expected = _reference(tmp_path, name)
    source = _program(tmp_path, name)
    text = driver.emit(driver.lower_text(source.read_text(encoding="utf-8")), "c99")
    c_file = tmp_path / f"{name}.c"
    binary = tmp_path / f"{name}-c99"
    c_file.write_text(text, encoding="utf-8")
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
            str(c_file),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert build.returncode == 0, build.stderr
    done = subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0
    assert done.stdout == expected


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_zig_lane_matches_the_reference(tmp_path: Path, name: str) -> None:
    zig = shutil.which("zig")
    if zig is None:
        pytest.skip("no zig on this machine")
    expected = _reference(tmp_path, name)
    source = _program(tmp_path, name)
    text = driver.emit(driver.lower_text(source.read_text(encoding="utf-8")), "zig")
    zig_file = tmp_path / f"{name}.zig"
    binary = tmp_path / f"{name}-zig"
    zig_file.write_text(text, encoding="utf-8")
    build = subprocess.run(
        [zig, "build-exe", "-lc", f"-femit-bin={binary}", str(zig_file)],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert build.returncode == 0, build.stderr
    done = subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0
    assert done.stdout == expected


@pytest.mark.parametrize("lane", ["c99", "zig"])
def test_a_string_is_refused_rather_than_emitted_as_a_cast(lane: str) -> None:
    """`int("42")` has no lane form yet; refusing beats emitting broken code."""
    text = driver.lower_text('fn main() {\n    println!("{}", int("42"));\n}\n')
    with pytest.raises(Exception) as caught:
        driver.emit(text, lane)
    assert "string" in str(caught.value)
