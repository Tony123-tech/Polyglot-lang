"""Bisect helper: find which commit introduced a new divergence or crash (item 47)."""

from __future__ import annotations

import subprocess
from pathlib import Path


def bisect(
    bad_commit: str, good_commit: str, test_cmd: str, cwd: Path | None = None
) -> str:
    cwd = cwd or Path(".")
    subprocess.run(
        ["git", "bisect", "start", bad_commit, good_commit],
        cwd=cwd,
        check=False,
    )
    subprocess.run(
        ["git", "bisect", "run", "sh", "-c", test_cmd],
        cwd=cwd,
        check=False,
    )
    out = subprocess.run(
        ["git", "bisect", "log"],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    subprocess.run(["git", "bisect", "reset"], cwd=cwd, check=False)
    return out.stdout
