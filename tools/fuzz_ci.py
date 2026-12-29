"""CI smoke and nightly fuzz helpers (items 45, 46)."""

from __future__ import annotations

import subprocess
from pathlib import Path


def smoke(root: Path = Path(".")) -> int:
    # Item 45: fixed smoke corpus run
    return subprocess.run(
        [
            "python",
            "tools/fast_fuzz.py",
            "--corpus-dir",
            "build/fuzz/seeds",
            "--cases",
            "100",
        ],
        cwd=root,
        check=False,
    ).returncode


def nightly(root: Path = Path(".")) -> int:
    # Item 46: long differential fuzz
    return subprocess.run(
        ["python", "tools/fast_fuzz.py", "--keep-going", "--seconds", "3600"],
        cwd=root,
        check=False,
    ).returncode
