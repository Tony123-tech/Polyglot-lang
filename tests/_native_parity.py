"""Backends a parity test may drive on this host.

A test that asserts "the python lane and the native lane agree" is honest only
where the native lane can run. On a host without `cargo` the honest answer is
to skip the case with a toolchain reason, not to fail with
`FileNotFoundError: 'cargo'` — the failure says nothing about the code and
everything about the host. `check_skips.py` classifies this reason as a
toolchain skip, so a cargo-less run reports a reviewed, not unexpected, skip.
"""

from __future__ import annotations

import shutil

import pytest


def parity_backends() -> tuple[str, ...]:
    """The backends this host can drive, skipping when the native one cannot."""
    if shutil.which("cargo") is None:
        pytest.skip("native parity needs cargo on PATH")
    return ("python", "native")
