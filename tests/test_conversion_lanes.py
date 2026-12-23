"""`int()` and `float()` on a number: both lanes print what the reference prints.

The reference spells the conversions as Python builtins, so they ran there and
were emitted as calls to a function C and Zig do not have — the C output was
`(int(n) + 1)` where `n` was a `long long`, which does not compile. The lanes
now emit a cast chosen by the argument's kind, and the seed `conversion_after_
unwrap` is what found it.

A string argument is a parse rather than a cast: the reference reaches Python's
own `int()` / `float()`, which skip surrounding space, want at least one digit
and refuse anything after it. Both lanes carry a helper with those rules and
the reference's own sentence when the text is not a number.

The last case pins the spelling of a float at the magnitude boundaries, where
`%g` and Python disagree: `250.0` used to print as `2.5e+02`, `1000000.0` as
`1e+06`.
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
    "int-of-string": (
        """
fn main() {
    println!("{}", int("42"));
}
""",
        "42\n",
    ),
    "int-of-padded-string": (
        """
fn main() {
    println!("{}", int("  -7  "));
}
""",
        "-7\n",
    ),
    "float-of-string": (
        """
fn main() {
    println!("{}", float("3.75"));
}
""",
        "3.75\n",
    ),
    "float-of-exponent-string": (
        """
fn main() {
    println!("{}", float("2.5e2"));
}
""",
        "250.0\n",
    ),
    "int-of-float-string": (
        """
fn main() {
    println!("{}", int(float("9.9")));
}
""",
        "9\n",
    ),
    "float-spellings-of-magnitude": (
        """
fn main() {
    println!("{}", 250.0);
    println!("{}", 1000000.0);
    println!("{}", 0.0001);
    println!("{}", 0.00001);
    println!("{}", 1e16);
}
""",
        "250.0\n1000000.0\n0.0001\n1e-05\n1e+16\n",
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


REFUSALS: dict[str, tuple[str, str]] = {
    "int-of-garbage": (
        'int("abc")',
        "error: invalid literal for int() with base 10: 'abc'",
    ),
    "int-of-empty": ('int("")', "error: invalid literal for int() with base 10: ''"),
    "int-of-trailing-text": (
        'int("12x")',
        "error: invalid literal for int() with base 10: '12x'",
    ),
    "float-of-garbage": (
        'float("abc")',
        "error: could not convert string to float: 'abc'",
    ),
}


def _refusal_program(tmp_path: Path, body: str) -> Path:
    source = tmp_path / "refusal.poly"
    source.write_text(
        f'fn main() {{\n    println!("{{}}", {body});\n}}\n', encoding="utf-8"
    )
    return source


@pytest.mark.parametrize("lane", ["c99", "zig"])
@pytest.mark.parametrize("name", sorted(REFUSALS))
def test_a_string_that_is_not_a_number_is_refused_at_run_time(
    tmp_path: Path, lane: str, name: str
) -> None:
    """Both lanes say what the reference says, and stop the program."""
    body, message = REFUSALS[name]
    reference = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(_refusal_program(tmp_path, body))],
        cwd=str(ROOT.parent),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert reference.returncode == 1
    assert reference.stderr.splitlines()[0].strip() == message

    text = driver.emit(
        driver.lower_text(_refusal_program(tmp_path, body).read_text(encoding="utf-8")),
        lane,
    )
    directory = tmp_path / "build"
    directory.mkdir(exist_ok=True)
    if lane == "c99":
        compiler = shutil.which("cc") or shutil.which("gcc")
        if compiler is None:
            pytest.skip("no C compiler on this machine")
        source_file = directory / "refusal.c"
        binary = directory / "refusal-c99"
        source_file.write_text(text, encoding="utf-8")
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
                str(source_file),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
    else:
        zig = shutil.which("zig")
        if zig is None:
            pytest.skip("no zig on this machine")
        source_file = directory / "refusal.zig"
        binary = directory / "refusal-zig"
        source_file.write_text(text, encoding="utf-8")
        build = subprocess.run(
            [zig, "build-exe", "-lc", f"-femit-bin={binary}", str(source_file)],
            check=False,
            capture_output=True,
            text=True,
            timeout=300,
        )
    assert build.returncode == 0, build.stderr
    done = subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 1
    assert done.stderr.splitlines()[0].strip() == message
