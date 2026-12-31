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
    "timeout_ok": "7\n",
    "async_result": "Ok(3)\n",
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


SELECT_REFUSED_IN_PYTHON = {"select_first"}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_python_lane_matches_reference(name: str) -> None:
    path = CASES / f"{name}.poly"
    module = driver.lower_text(path.read_text(encoding="utf-8"))
    if name in SELECT_REFUSED_IN_PYTHON:
        with pytest.raises(NotLowered):
            PythonLane().emit(module)
        return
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


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_c99_lane_refuses_async(name: str) -> None:
    path = CASES / f"{name}.poly"
    module = driver.lower_text(path.read_text(encoding="utf-8"))
    with pytest.raises(NotLowered) as refusal:
        C99Lane().emit(module)
    assert refusal.value.lane == "c99"


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_zig_lane_refuses_async(name: str) -> None:
    path = CASES / f"{name}.poly"
    module = driver.lower_text(path.read_text(encoding="utf-8"))
    with pytest.raises(NotLowered) as refusal:
        ZigLane().emit(module)
    assert refusal.value.lane == "zig"
