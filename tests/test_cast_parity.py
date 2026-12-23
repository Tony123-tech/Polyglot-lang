"""`expr as usize` is the one cast the reference range-checks.

`-3 as usize` is refused at run time with
`value -3 does not fit in usize (target width 64-bit)`, while the other integer
casts wrap. A plain C or Zig cast would wrap this one too and print
`18446744073709551613`, so both lanes now emit a checked helper and refuse with
the same sentence and exit status. The positive direction is pinned as well:
the check must not turn a legal cast into a failure.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from compiler.lowering import driver

ROOT = Path(__file__).resolve().parent

NEGATIVE = """
fn main() {
    let n = -3;
    let u = n as usize;
    println(u);
}
"""

POSITIVE = """
fn main() {
    let n = 3;
    let u = n as usize;
    println(u);
}
"""

WRAPPING = """
fn main() {
    let n = -3;
    let b = n as u8;
    println(b);
}
"""


def _write(tmp_path: Path, name: str, source: str) -> Path:
    path = tmp_path / f"{name}.poly"
    path.write_text(source.lstrip(), encoding="utf-8")
    return path


def _reference(path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path)],
        cwd=str(ROOT.parent),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_the_reference_refuses_a_negative_usize(tmp_path: Path) -> None:
    done = _reference(_write(tmp_path, "neg", NEGATIVE))
    assert done.returncode == 1
    assert "does not fit in usize" in done.stderr


def test_the_reference_wraps_the_other_integer_casts(tmp_path: Path) -> None:
    """`as u8` is not range-checked: -3 lands on 253."""
    done = _reference(_write(tmp_path, "wrap", WRAPPING))
    assert done.returncode == 0
    assert done.stdout.strip() == "253"


def _emit(tmp_path: Path, source: str, lane: str, suffix: str) -> Path:
    text = driver.emit(driver.lower_text(source.lstrip()), lane)
    out = tmp_path / f"prog.{suffix}"
    out.write_text(text, encoding="utf-8")
    return out


@pytest.mark.parametrize("source", [NEGATIVE], ids=["negative"])
def test_the_c99_lane_refuses_the_cast_the_reference_refuses(
    tmp_path: Path, source: str
) -> None:
    compiler = shutil.which("cc") or shutil.which("gcc")
    if compiler is None:
        pytest.skip("no C compiler on this machine")
    source_file = _emit(tmp_path, source, "c99", "c")
    binary = tmp_path / "a.out"
    build = subprocess.run(
        [
            compiler,
            "-std=gnu11",
            "-Wno-unused-function",
            "-o",
            str(binary),
            str(source_file),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert build.returncode == 0, build.stderr
    done = subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 1
    assert "does not fit in usize" in done.stderr
    assert done.stdout == ""


def test_the_c99_lane_leaves_a_legal_cast_alone(tmp_path: Path) -> None:
    compiler = shutil.which("cc") or shutil.which("gcc")
    if compiler is None:
        pytest.skip("no C compiler on this machine")
    source_file = _emit(tmp_path, POSITIVE, "c99", "c")
    binary = tmp_path / "a.out"
    build = subprocess.run(
        [
            compiler,
            "-std=gnu11",
            "-Wno-unused-function",
            "-o",
            str(binary),
            str(source_file),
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
    assert done.stdout.strip() == "3"


@pytest.mark.parametrize("source", [NEGATIVE], ids=["negative"])
def test_the_zig_lane_refuses_the_cast_the_reference_refuses(
    tmp_path: Path, source: str
) -> None:
    zig = shutil.which("zig")
    if zig is None:
        pytest.skip("no zig on this machine")
    source_file = _emit(tmp_path, source, "zig", "zig")
    binary = tmp_path / "prog"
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
    assert "does not fit in usize" in done.stderr


def test_the_zig_lane_leaves_a_legal_cast_alone(tmp_path: Path) -> None:
    zig = shutil.which("zig")
    if zig is None:
        pytest.skip("no zig on this machine")
    source_file = _emit(tmp_path, POSITIVE, "zig", "zig")
    binary = tmp_path / "prog"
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
    assert done.returncode == 0
    assert done.stdout.strip() == "3"
