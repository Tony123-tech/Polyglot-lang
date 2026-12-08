"""The cross-backend diagnostic runner has to stay at zero mismatches.

`make cross-consistency` is the gate; this test keeps it honest in the suite.
Every case fails during checking, before cargo runs, so it works on a host
without a Rust toolchain too: the native lane still computes the same
diagnostic the Python lane does.
"""

from __future__ import annotations

import json
from pathlib import Path

from tools.cross_consistency import CASES, main

ROOT = Path(__file__).resolve().parent.parent


def test_every_backend_reports_the_same_diagnostic() -> None:
    assert main([]) == 0


def test_the_case_list_states_what_it_covers() -> None:
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    assert len(cases) >= 8
    for case in cases:
        assert case["name"]
        assert "fn " in case["source"]
    documented = [case for case in cases if case.get("divergence")]
    # Exactly one documented capability gap today: `box` patterns parse on the
    # Python lane and are rejected by the native lane (E007).
    assert len(documented) == 1
