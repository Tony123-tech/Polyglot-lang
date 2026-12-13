"""The driver's schedule and its allow-list, without spawning a pool.

`run` is exercised by hand (it costs a real compiler pass); what is pinned here
is the two things that silently change what gets run: how deep-mode sampling
decides which cases pay for a C build, and whether the allow-list actually
matches on kind, feature and fingerprint together.
"""

from __future__ import annotations

import itertools

from tools import fuzz_driver, fuzz_state


def test_fast_mode_never_asks_for_a_deep_check():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    specs = fuzz_driver._specs(
        20, cache, [], deep=False, every=4, target=None, sanitize=True
    )
    assert all(spec[5] is False and spec[6] is False for spec in specs)


def test_deep_mode_samples_every_nth_case_and_sanitizes_only_when_asked():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    sampled = list(
        fuzz_driver._specs(
            40, cache, [], deep=True, every=8, target=None, sanitize=True
        )
    )
    assert [spec[5] for spec in sampled if spec[0] < 16] == [True] + [False] * 7 + [
        True
    ] + [False] * 7
    unsanitized = list(
        fuzz_driver._specs(
            8, cache, [], deep=True, every=8, target=None, sanitize=False
        )
    )
    assert unsanitized[0][5] is True and unsanitized[0][6] is False


def test_a_target_restricts_the_stream_to_matching_seeds():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    specs = list(
        itertools.islice(
            fuzz_driver._specs(
                6, cache, [], deep=False, every=1, target="vec", sanitize=False
            ),
            6,
        )
    )
    expected = {"index_edge", "index_var", "vec_mut", "vectors", "while_let"}
    assert {spec[2] for spec in specs} <= expected


def test_an_unknown_target_stops_the_run_instead_of_fuzzing_nothing():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    try:
        list(
            fuzz_driver._specs(
                1,
                cache,
                [],
                deep=False,
                every=1,
                target="no-such-label",
                sanitize=False,
            )
        )
    except SystemExit as exit_error:
        assert "no-such-label" in str(exit_error)
    else:  # pragma: no cover - the failure is the point
        raise AssertionError("an unknown target should stop the run")


def test_the_allow_list_matches_kind_and_feature():
    allow = {
        "false_diag": {"features": ["exception"], "reason": "defer hole"},
    }
    assert fuzz_driver._expected(allow, "false_diag", "exception", "fp") == "defer hole"
    assert fuzz_driver._expected(allow, "false_diag", "vectors", "fp") is None
    assert fuzz_driver._expected(allow, "value_mismatch", "exception", "fp") is None


def test_the_allow_list_can_pin_a_known_fingerprint():
    allow = {
        "c99_mismatch": {
            "features": ["control_flow"],
            "fingerprints": ["8d570a492468"],
            "reason": "known OPEN semantic",
        }
    }
    assert fuzz_driver._expected(allow, "c99_mismatch", "control_flow", "8d570a492468")
    assert fuzz_driver._expected(allow, "c99_mismatch", "control_flow", "other") is None
