"""The cross-backend matrix keeps its promises on the lanes this host can build.

`tools/matrix_runner.py` is the gate; these tests are the canary that the gate
itself is wired: the python lane is the golden set, and `c99` and `zig` are
compared against it on the cases whose toolchains exist here.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "tools" / "matrix_runner.py"


def _run_matrix(*extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(RUNNER), *extra],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=300,
        check=False,
    )


@pytest.mark.slow
def test_math_case_agrees_on_the_lanes_with_toolchains():
    lanes = [
        lane for lane, tool in (("c99", "cc"), ("zig", "zig")) if shutil.which(tool)
    ]
    if not lanes:
        pytest.skip("no c99 or zig toolchain on this host")
    args = ["--case", "math", "--strict"]
    for lane in lanes:
        args += ["--backend", lane]
    completed = _run_matrix(*args)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "agree" in completed.stdout
    for lane in lanes:
        assert f"math         {lane}     agree" in completed.stdout


@pytest.mark.slow
def test_an_unavailable_lane_is_reported_not_passed():
    """A lane whose toolchain is missing is named; it never counts as agreement."""
    if shutil.which("zig") is None:
        pytest.skip("zig is not on PATH")
    completed = _run_matrix("--case", "math", "--backend", "native")
    # native has no cargo here: unavailable, not a silent pass.
    assert completed.returncode in (0, 2)
    assert (
        "unavailable" in completed.stdout or "no lane beyond python" in completed.stderr
    )
