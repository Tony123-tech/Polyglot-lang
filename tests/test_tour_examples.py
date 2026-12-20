"""Every snippet in docs/tour.md stays runnable."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOUR = ROOT / "examples" / "tour"


def _run(name: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env.pop("POLYGLOT_CLI_SUBPROCESS", None)
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(TOUR / name)],
        check=False,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("hello.poly", "hello from polyglot\n1 | hello | true\n"),
        ("values.poly", "polyglot counted to 3\n"),
        ("maybe.poly", "found 42\n"),
        ("try_result.poly", "42\n"),
        ("total.poly", "total = 14\n"),
    ],
)
def test_tour_program_prints_what_the_page_promises(
    name: str, expected: str, tmp_path: Path
) -> None:
    completed = _run(name, tmp_path)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == expected


def test_tour_gui_writes_a_ppm(tmp_path: Path) -> None:
    completed = _run("gui.poly", tmp_path)
    assert completed.returncode == 0, completed.stderr
    image = tmp_path / "hello.ppm"
    assert image.exists()
    header = image.read_text(encoding="ascii").splitlines()[:2]
    assert header == ["P3", "320 160"]
