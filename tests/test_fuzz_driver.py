"""The driver's schedule and its allow-list, without spawning a pool.

`run` is exercised by hand (it costs a real compiler pass); what is pinned here
is the two things that silently change what gets run: how deep-mode sampling
decides which cases pay for a C build, and whether the allow-list actually
matches on kind, feature and fingerprint together.
"""

from __future__ import annotations

import itertools

from tools import fuzz_driver, fuzz_state, fuzz_targets


def test_fast_mode_never_asks_for_a_deep_check():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    specs = fuzz_driver._specs(
        20, cache, [], fixed=None, deep=False, every=4, sanitize=True
    )
    assert all(spec[5] is False and spec[6] is False for spec in specs)


def test_deep_mode_samples_every_nth_case_and_sanitizes_only_when_asked():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    sampled = list(
        fuzz_driver._specs(40, cache, [], fixed=None, deep=True, every=8, sanitize=True)
    )
    assert [spec[5] for spec in sampled if spec[0] < 16] == [True] + [False] * 7 + [
        True
    ] + [False] * 7
    unsanitized = list(
        fuzz_driver._specs(8, cache, [], fixed=None, deep=True, every=8, sanitize=False)
    )
    assert unsanitized[0][5] is True and unsanitized[0][6] is False


def test_a_substring_target_restricts_the_stream_to_matching_seeds():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    fixed = fuzz_driver.resolve_target(cache, "vec", run=1)
    specs = list(
        itertools.islice(
            fuzz_driver._specs(
                6, cache, [], fixed=fixed, deep=False, every=1, sanitize=False
            ),
            6,
        )
    )
    expected = {
        "index_edge",
        "index_var",
        "vec_mut",
        "vec_option_mix",
        "vectors",
        "while_let",
    }
    assert {spec[2] for spec in specs} <= expected


def test_a_glob_target_selects_by_label_family():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    cache.targets["c99:expr_chain"] = fuzz_state.Target("c99:expr_chain")
    cache.targets["python:expr_chain"] = fuzz_state.Target("python:expr_chain")
    fixed = fuzz_driver.resolve_target(cache, "c99:*", run=1)
    assert fixed
    assert all(any("chain" in part for part in case.expects) for case in fixed)


def test_hot_uses_the_sample_gate_and_falls_back_when_empty():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    assert fuzz_driver.resolve_target(cache, "@hot", run=1) is None
    target = fuzz_state.Target(
        "python:expr_chain", state=fuzz_state.KNOWN_BUG, cases=100, bugs=2
    )
    cache.targets[target.key] = target
    fixed = fuzz_driver.resolve_target(cache, "@hot", run=1)
    assert fixed and all(
        any("chain" in part for part in case.expects) for case in fixed
    )


def test_a_scheduled_hot_round_only_runs_on_its_interval():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    assert fuzz_driver.scheduled_hot(cache, run=5, every=0) is None
    cache.targets["python:stmt_guard_bind"] = fuzz_state.Target(
        "python:stmt_guard_bind", state=fuzz_state.KNOWN_BUG, cases=900, bugs=3
    )
    assert fuzz_driver.scheduled_hot(cache, run=4, every=5) is None
    fixed = fuzz_driver.scheduled_hot(cache, run=5, every=5)
    assert fixed and all(
        "guard" in case.expects or "chain" in case.expects for case in fixed
    )


def test_a_scheduled_hot_round_falls_back_when_nothing_is_hot():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    cache.targets["python:expr_chain"] = fuzz_state.Target(
        "python:expr_chain", state=fuzz_state.COVERED, cases=900, bugs=0
    )
    assert fuzz_driver.scheduled_hot(cache, run=5, every=5) is None


def test_an_unknown_target_stops_the_run_instead_of_fuzzing_nothing():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    try:
        fuzz_driver.resolve_target(cache, "no-such-label", run=1)
    except SystemExit as exit_error:
        assert "no-such-label" in str(exit_error)
    else:  # pragma: no cover - the failure is the point
        raise AssertionError("an unknown target should stop the run")


def test_an_unknown_at_name_is_rejected():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    try:
        fuzz_driver.resolve_target(cache, "@everything", run=1)
    except SystemExit as exit_error:
        assert "@everything" in str(exit_error)
    else:  # pragma: no cover
        raise AssertionError("@everything should not be accepted")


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


def test_the_exception_seed_covers_the_python_only_labels():
    """The exception surface is a documented drift, but its branches exist."""
    from compiler.lowering import driver

    seed = next(item for item in fuzz_targets.SEEDS if item.name == "exception_defer")
    module = driver.lower_text(seed.source)
    assert driver.gaps(module) == {}
    assert driver.emit(module, "python", source_name="exception_defer.poly")
    for key in (
        "ir:ERaise",
        "ir:IError",
        "ir:SCatch",
        "ir:SDefer",
        "python:stmt_catch",
    ):
        assert any(part in key for part in seed.expects), key
