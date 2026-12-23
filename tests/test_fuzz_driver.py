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


def test_emit_sampling_is_independent_of_the_deep_sample():
    """Explore runs must be able to ask for emit credit without a build."""
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    specs = list(
        fuzz_driver._specs(
            6,
            cache,
            [],
            fixed=None,
            deep=False,
            every=4,
            sanitize=False,
            emit_every=2,
            emit_lanes=("c99",),
        )
    )
    assert [spec[8] for spec in specs] == [
        ("c99",),
        (),
        ("c99",),
        (),
        ("c99",),
        (),
    ]
    assert all(spec[5] is False for spec in specs)


def test_an_emit_sample_yields_the_deep_sample_slot():
    """One case must not pay for a C build and an emit pass at once."""
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    specs = list(
        fuzz_driver._specs(
            6,
            cache,
            [],
            fixed=None,
            deep=True,
            every=4,
            sanitize=False,
            emit_every=2,
            emit_lanes=("c99",),
        )
    )
    assert [spec[5] for spec in specs] == [True, False, False, False, True, False]
    assert [spec[8] for spec in specs] == [(), (), ("c99",), (), (), ()]
    assert not any(spec[5] and spec[8] for spec in specs)


def test_a_new_harvested_seed_outweighs_a_cooled_one(tmp_path):
    """The first pick of a harvest must be able to beat an old favourite."""
    from pathlib import Path

    from tools import fuzz_corpus

    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    old = Path(tmp_path) / "old.poly"
    new = Path(tmp_path) / "new.poly"
    old.write_text("fn main() -> i64 { 0 }", encoding="utf-8")
    new.write_text("fn main() -> i64 { 1 }", encoding="utf-8")
    key = f"harvested:{old.stem}"
    cache.seeds[key] = fuzz_state.SeedStat(key=key, picks=4)
    picked = fuzz_corpus.harvested_weights(cache, [old, new])
    assert picked[1] == fuzz_corpus.HARVEST_NEWCOMER
    assert picked[0] >= fuzz_corpus.HARVEST_FLOOR
    assert picked[1] > picked[0]


def test_the_weighted_wheel_visits_every_seed_and_is_repeatable(tmp_path):
    """Stride-based, so a heavy seed dominates without starving the rest."""
    from pathlib import Path

    from tools import fuzz_corpus

    paths = [Path(tmp_path) / f"{name}.poly" for name in ("a", "b", "c")]
    for path in paths:
        path.write_text("fn main() -> i64 { 0 }", encoding="utf-8")
    wheel = [10.0, 1.0, 1.0]
    picks = [fuzz_corpus.pick_harvested(paths, wheel, slot) for slot in range(24)]
    assert set(picks) == set(paths)
    assert picks.count(paths[0]) > picks.count(paths[2])
    assert picks == [fuzz_corpus.pick_harvested(paths, wheel, s) for s in range(24)]


def test_uncovered_and_pending_targets_read_the_store():
    from tools import fuzz_corpus

    keys = [
        key
        for key in fuzz_state.discover(fuzz_driver.REPO)
        if fuzz_corpus.by_labels(fuzz_driver.REPO, [key])
    ][:2]
    assert len(keys) == 2, "the seed table must reach at least two labels"
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    for key in keys:
        cache.targets[key] = fuzz_state.Target(key)
    cache.touch([keys[0]], "c", run=1)  # pending_revalidate

    uncovered = fuzz_driver.resolve_target(cache, "@uncovered", run=1)
    pending = fuzz_driver.resolve_target(cache, "@pending", run=1)
    assert cache.uncovered() == [keys[1]]
    assert cache.pending() == [keys[0]]
    assert uncovered is not None
    assert pending is not None


def test_an_unknown_at_target_names_the_known_ones():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    try:
        fuzz_driver.resolve_target(cache, "@nope", run=1)
    except SystemExit as error:
        assert "@uncovered" in str(error)
        assert "@pending" in str(error)
    else:  # pragma: no cover - the refusal is the point
        raise AssertionError("unknown @target was accepted")


def test_zig_joins_the_scope_only_when_it_is_asked_for():
    assert "zig" not in fuzz_driver.run_scope("fast")
    assert "zig" not in fuzz_driver.run_scope("deep")
    assert "zig" in fuzz_driver.run_scope("deep", differential_every=5)
    assert "zig" in fuzz_driver.run_scope("explore", emit_lanes=("zig",))


def test_differential_every_samples_the_zig_half_alone():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    specs = list(
        fuzz_driver._specs(
            8,
            cache,
            [],
            fixed=None,
            deep=True,
            every=100,
            sanitize=False,
            differential_every=2,
        )
    )
    assert [spec[9] for spec in specs] == [True, False, True, False] * 2
    assert all(spec[7] is False for spec in specs)


def test_the_allow_audit_finds_stale_excuses(tmp_path):
    import json

    path = tmp_path / "allow.json"
    path.write_text(
        json.dumps(
            {
                "expected": {
                    "not_a_kind": {"features": ["option"], "reason": "typo"},
                    "value_mismatch": [
                        {"features": ["renamed_feature"], "reason": "old name"},
                        {
                            "fingerprints": ["deadbeef"],
                            "reason": "a case nobody kept",
                        },
                        {
                            "features": ["option"],
                            "reason": "expired",
                            "expires": "2000-01-01",
                        },
                    ],
                }
            }
        ),
        encoding="utf-8",
    )
    assert (
        fuzz_driver.audit_allow(path, tmp_path / "artifacts", tmp_path / "h.json") == 1
    )
    assert (
        fuzz_driver.audit_allow(
            tmp_path / "missing.json", tmp_path / "artifacts", tmp_path / "h.json"
        )
        == 1
    )


def test_the_allow_audit_accepts_a_live_entry(tmp_path):
    import json

    feature = fuzz_targets.SEEDS[0].feature
    path = tmp_path / "allow.json"
    path.write_text(
        json.dumps(
            {
                "expected": {
                    "value_mismatch": [{"features": [feature], "reason": "known"}],
                }
            }
        ),
        encoding="utf-8",
    )
    assert fuzz_driver.audit_allow(path, tmp_path / "a", tmp_path / "h.json") == 0
