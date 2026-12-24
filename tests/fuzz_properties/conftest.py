"""Hypothesis profiles for the property suite in this directory.

Two profiles, because the suite is run two ways:

* ``default`` is what a plain ``pytest`` run uses.  It is deliberately cheap —
  a couple of dozen examples per property — so the properties are part of the
  inner loop and not a nightly chore.
* ``fuzz`` is what ``tools/fuzz_engines.py hypothesis`` asks for: many more
  examples, no deadline (a property here compiles a program, which costs tens
  of milliseconds and occasionally a second), and the example database turned
  on so a known failure is retried first.

The database lives under ``build/`` like every other fuzz artifact, which keeps
``git status`` clean and makes ``make clean`` the reset button.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

hypothesis = pytest.importorskip("hypothesis")

from hypothesis import HealthCheck, settings
from hypothesis.database import DirectoryBasedExampleDatabase

REPO = Path(__file__).resolve().parents[2]
DATABASE = REPO / "build" / "fuzz" / "hypothesis-examples"

EXAMPLES = int(os.environ.get("POLYGLOT_FUZZ_EXAMPLES", "25"))

settings.register_profile(
    "default",
    max_examples=EXAMPLES,
    deadline=None,
    database=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
)
settings.register_profile(
    "fuzz",
    max_examples=max(EXAMPLES, 500),
    deadline=None,
    database=DirectoryBasedExampleDatabase(DATABASE),
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
)
settings.load_profile(os.environ.get("POLYGLOT_HYPOTHESIS_PROFILE", "default"))


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "fuzz_property: a Hypothesis property that asserts two lanes agree",
    )
