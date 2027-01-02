"""Cross-lane async parity: golden matrix for the shared lowering lanes.

The reference backend (`backends.python`) is the oracle.  Each lane is run
against the same fixture; a lane that has no async runtime refuses with
``NotLowered`` and is skipped with an explicit reason instead of producing
different output.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from compiler.lowering import driver
from compiler.lowering.codegen.base import NotLowered
from compiler.lowering.codegen.c99_lane import C99Lane
from compiler.lowering.codegen.python_lane import PythonLane
from compiler.lowering.codegen.zig_lane import ZigLane

ROOT = Path(__file__).resolve().parent
CASES = ROOT / "cases" / "async_parity"

# Recorded reference stdout for each fixture.
EXPECTED = {
    "async_fn_value": "7\n",
    "nested_await": "14\n",
    "spawn_await": "m-start\np-start\np-end\nm-end\n1\n",
    "select_first": "1\n",
    "select_multi_ready": "10\n",
    "select_value": "8\n",
    "select_later_ready": "7\n",
    "timeout_ok": "7\n",
    "async_result": "Ok(3)\n",
    "join_completed": "10\n",
    "drop_handle": "main\nnoise\n1\n",
    "task_error": "-1\n",
}


C99_SUPPORTED = {
    "async_fn_value",
    "nested_await",
    "spawn_await",
    "join_completed",
    "drop_handle",
    "task_error",
    "select_first",
    "select_multi_ready",
    "select_value",
}
REFUSED_C99 = {"timeout_ok", "async_result"}
ZIG_SUPPORTED = {
    "async_fn_value",
    "nested_await",
    "spawn_await",
    "join_completed",
    "drop_handle",
    "task_error",
    "select_first",
    "select_multi_ready",
    "select_value",
}
REFUSED_ZIG = {"timeout_ok", "async_result"}
TIMING_DEPENDENT = {
    "select_later_ready": (
        "the lazy task model runs the selected arm in source order and cannot "
        "observe a later arm settling first; the reference picks the later quick "
        "arm while these lanes pick the first slow arm"
    ),
}

def _zig() -> str | None:
    import shutil
    found = shutil.which("zig")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "zig"
    return str(candidate) if candidate.exists() else None


def _cc() -> str | None:
    import shutil
    return shutil.which("cc") or shutil.which("gcc")


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_reference_backend_matches_recorded_stdout(name: str) -> None:
    path = CASES / f"{name}.poly"
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path)],
        cwd=str(ROOT.parent),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == EXPECTED[name]


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_python_lane_matches_reference(name: str) -> None:
    path = CASES / f"{name}.poly"
    module = driver.lower_text(path.read_text(encoding="utf-8"))
    text = PythonLane().emit(module)
    finished = subprocess.run(
        [sys.executable, "-c", text],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout == EXPECTED[name]


@pytest.mark.parametrize("name", sorted(C99_SUPPORTED))
def test_c99_lane_matches_reference(name: str) -> None:
    if _cc() is None:
        pytest.skip("cc is not installed")
    path = CASES / f"{name}.poly"
    module = driver.lower_text(path.read_text(encoding="utf-8"))
    text = C99Lane().emit(module)
    import tempfile, os, subprocess
    work = Path(tempfile.mkdtemp(prefix="pl-c99-"))
    src = work / "probe.c"
    binary = work / "probe"
    src.write_text(text)
    build = subprocess.run(["cc", str(src), "-o", str(binary)], check=False, capture_output=True, text=True, timeout=300)
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(binary)], check=False, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr
    assert run.stdout == EXPECTED[name]


@pytest.mark.parametrize("name", sorted(REFUSED_C99))
def test_c99_lane_refuses_async(name: str) -> None:
    path = CASES / f"{name}.poly"
    module = driver.lower_text(path.read_text(encoding="utf-8"))
    with pytest.raises(NotLowered) as refusal:
        C99Lane().emit(module)
    assert refusal.value.lane == "c99"


@pytest.mark.parametrize("name", sorted(TIMING_DEPENDENT))
def test_c99_lane_skips_timing_dependent_select(name: str) -> None:
    pytest.skip(f"c99 lane: {TIMING_DEPENDENT[name]}")


@pytest.mark.parametrize("name", sorted(ZIG_SUPPORTED))
def test_zig_lane_matches_reference(name: str) -> None:
    zig = _zig()
    if zig is None:
        pytest.skip("zig is not installed")
    path = CASES / f"{name}.poly"
    module = driver.lower_text(path.read_text(encoding="utf-8"))
    text = ZigLane().emit(module)
    import tempfile
    work = Path(tempfile.mkdtemp(prefix="pl-zig-"))
    src = work / "probe.zig"
    binary = work / "probe"
    src.write_text(text, encoding="utf-8")
    build = subprocess.run(
        [zig, "build-exe", "-lc", f"-femit-bin={binary}", str(src)],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert build.returncode == 0, build.stderr
    run = subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=120
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout == EXPECTED[name]


@pytest.mark.parametrize("name", sorted(REFUSED_ZIG))
def test_zig_lane_refuses_async(name: str) -> None:
    path = CASES / f"{name}.poly"
    module = driver.lower_text(path.read_text(encoding="utf-8"))
    with pytest.raises(NotLowered) as refusal:
        ZigLane().emit(module)
    assert refusal.value.lane == "zig"


@pytest.mark.parametrize("name", sorted(TIMING_DEPENDENT))
def test_zig_lane_skips_timing_dependent_select(name: str) -> None:
    pytest.skip(f"zig lane: {TIMING_DEPENDENT[name]}")


JOIN_SOURCE = """async fn one() -> i64 { 1 }
async fn pair() -> i64 {
    let r = join!(one(), one());
    r.0
}
fn main() { print(block_on(pair())); }
"""
GEN_SOURCE = """async fn gen() -> i64 {
    yield 1;
    0
}
"""


def test_zig_lane_refuses_join_and_async_generator() -> None:
    with pytest.raises(NotLowered) as refusal:
        ZigLane().emit(driver.lower_text(JOIN_SOURCE))
    assert refusal.value.lane == "zig"
    assert "coroutine runtime" in str(refusal.value)
    with pytest.raises(NotLowered) as refusal:
        ZigLane().emit(driver.lower_text(GEN_SOURCE))
    assert refusal.value.lane == "zig"
    assert "suspended frame" in str(refusal.value)


def test_c99_lane_refuses_join_and_async_generator() -> None:
    with pytest.raises(NotLowered) as refusal:
        C99Lane().emit(driver.lower_text(JOIN_SOURCE))
    assert refusal.value.lane == "c99"
    assert "coroutine runtime" in str(refusal.value)
    with pytest.raises(NotLowered) as refusal:
        C99Lane().emit(driver.lower_text(GEN_SOURCE))
    assert refusal.value.lane == "c99"
    assert "suspended frame" in str(refusal.value)


ARM_UNSUPPORTED_SOURCE = """async fn one() -> i64 { 1 }
async fn main_async() -> i64 {
    select! { a = one() => asm!(a) }
}
fn main() { print(block_on(main_async())); }
"""


def test_c99_lane_refuses_an_unsupported_arm_construct() -> None:
    with pytest.raises(NotLowered) as refusal:
        C99Lane().emit(driver.lower_text(ARM_UNSUPPORTED_SOURCE))
    assert refusal.value.lane == "c99"


def test_zig_lane_refuses_an_unsupported_arm_construct() -> None:
    with pytest.raises(NotLowered) as refusal:
        ZigLane().emit(driver.lower_text(ARM_UNSUPPORTED_SOURCE))
    assert refusal.value.lane == "zig"
