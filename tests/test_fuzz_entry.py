"""`tools/fuzz.py` is a router, and the routing is the whole contract.

The campaign notes say `--explore`, the driver says `--mode explore`, and the
saved-case flags belong to a different file. A caller who types the first form
must reach the same run as the second, and a `--mode` written by hand must not
be overridden by a shorthand sitting next to it.
"""

from __future__ import annotations

from tools import fuzz


def test_explore_is_the_drivers_mode_word():
    driver_args, mode = fuzz._split(["--explore", "--seconds", "60"])
    assert mode == "explore"
    assert driver_args == ["--mode", "explore", "--seconds", "60"]


def test_an_explicit_mode_wins_over_the_shorthand():
    driver_args, mode = fuzz._split(["--explore", "--mode", "deep"])
    assert mode is None
    assert driver_args == ["--mode", "deep"]


def test_a_plain_sweep_passes_through_untouched():
    driver_args, mode = fuzz._split(["--cases", "100", "--workers", "2"])
    assert mode is None
    assert driver_args == ["--cases", "100", "--workers", "2"]
