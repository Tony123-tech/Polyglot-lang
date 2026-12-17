"""Test environment normalisation.

`rustup` installs cargo under `~/.cargo/bin`, but a non-login shell often does
not put that directory on PATH. The native tests then skip with "cargo not
found" even though the toolchain is present. Prepending the rustup directory
when cargo is not already on PATH makes the skip mean "no toolchain", not
"toolchain installed somewhere the shell did not look".
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path


def _ensure_rustup_cargo_on_path() -> None:
    if shutil.which("cargo") is not None:
        return
    cargo = Path.home() / ".cargo" / "bin" / "cargo"
    if not cargo.is_file():
        return
    os.environ["PATH"] = f"{cargo.parent}{os.pathsep}{os.environ.get('PATH', '')}"


_ensure_rustup_cargo_on_path()
