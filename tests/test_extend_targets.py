"""`#[extend]` on a struct, an enum and a scalar: the lanes agree with the reference.

The reference accepts an `impl` block on anything it can name, including an
enum and a scalar. The lanes used to disagree: an enum receiver was spelled
`Pl_Colour::Red_name` in C, and a scalar receiver was refused outright with
E002. Both now file the methods under one key per owner (`Pl_Colour_name`,
`Pl_i64_double`) and take `self` by the owner's own type, so the three shapes
compile and print what the reference prints.

The case where a method never names `self` is here too, because Zig rejects an
unused parameter and C does not: a method that ignores its receiver has to
still compile on both.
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
    "struct": (
        """
struct P { x: i64 }
#[extend]
impl P {
    fn get(self) -> i64 { self.x }
}
fn main() {
    let p = P { x: 4 };
    println(p.get());
}
""",
        "4\n",
    ),
    "enum": (
        """
enum Colour { Red, Green }
#[extend]
impl Colour {
    fn bump(self) -> i64 { 7 }
}
fn main() {
    let c = Colour::Red;
    println(c.bump());
    println(Colour::Green.bump());
}
""",
        "7\n7\n",
    ),
    "scalar": (
        """
#[extend]
impl i64 {
    fn double(self) -> i64 { self * 2 }
}
fn main() {
    let n = 3;
    println(n.double());
}
""",
        "6\n",
    ),
    "ignored-self": (
        """
#[extend]
impl i64 {
    fn answer(self) -> i64 { 42 }
}
fn main() {
    let n = 1;
    println(n.answer());
}
""",
        "42\n",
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
def test_the_reference_accepts_every_extend_target(tmp_path: Path, name: str) -> None:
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


def test_the_lanes_name_a_scalar_impl_by_its_spelling() -> None:
    """The mangling is the contract a reader greps for: `Pl_i64_double`."""
    text = CASES["scalar"][0].lstrip()
    for lane in ("c99", "zig"):
        emitted = driver.emit(driver.lower_text(text), lane)
        assert "Pl_i64_double" in emitted
        # An enum keeps its own name rather than the variant's path.
    emitted = driver.emit(driver.lower_text(CASES["enum"][0].lstrip()), "c99")
    assert "Pl_Colour_bump" in emitted
    assert "Pl_Colour::Red" not in emitted
