"""The funnel's rules, tested without a compiler wherever possible.

`classify` is pure, so every branch that decides "bug or not" is pinned here:
a lane that hangs where the reference finishes, a reference that refuses what
the lane ran, a reference that accepts and then dies in its own emitted code
(the front end's hole, not the lane's), and a genuine value disagreement.
"""

from __future__ import annotations

from tools import fast_fuzz, fuzz_oracles, fuzz_targets


def observe(kind="ok", stdout="", value=None, error_type="", detail=""):
    return fuzz_oracles.Observation(
        kind=kind, stdout=stdout, value=value, error_type=error_type, detail=detail
    )


def test_identical_runs_agree():
    assert (
        fuzz_oracles.classify(
            observe(stdout="3\n", value=3), observe(stdout="3\n", value=3), feature="f"
        )[0]
        == "agree"
    )


def test_different_stdout_is_a_value_mismatch_at_layer_one():
    status, kind, layer, detail = fuzz_oracles.classify(
        observe(stdout="3\n", value=3), observe(stdout="4\n", value=4), feature="f"
    )
    assert (status, kind, layer) == ("candidate", "value_mismatch", 1)
    assert "3" in detail and "4" in detail


def test_lane_timeout_where_the_reference_finishes_is_a_bug():
    status, kind, layer, _ = fuzz_oracles.classify(
        observe(kind="timeout"), observe(value=1), feature="f"
    )
    assert (status, kind, layer) == ("candidate", "lane_hang", 1)


def test_both_timing_out_is_not_a_bug():
    assert (
        fuzz_oracles.classify(
            observe(kind="timeout"), observe(kind="timeout"), feature="f"
        )[0]
        == "both_hang"
    )


def test_a_reference_refusal_that_the_lane_ran_is_a_false_diagnosis():
    status, kind, layer, detail = fuzz_oracles.classify(
        observe(value=1),
        observe(kind="refused", detail="E003 unsupported"),
        feature="exception",
    )
    assert (status, kind, layer) == ("candidate", "false_diag", 2)
    assert "E003" in detail


def test_a_refusal_both_sides_respect_is_not_a_bug():
    assert (
        fuzz_oracles.classify(
            observe(kind="raise"), observe(kind="refused", detail="E003"), feature="f"
        )[0]
        == "reference_refused"
    )


def test_a_lane_emitting_broken_python_is_a_candidate():
    status, kind, layer, detail = fuzz_oracles.classify(
        observe(kind="raise", error_type="TypeError", detail="bad call"),
        observe(value=2),
        feature="f",
    )
    assert (status, kind, layer) == ("candidate", "unchecked_error", 2)
    assert "bad call" in detail


def test_both_sides_dying_in_generated_code_is_the_front_ends_hole():
    status, kind, _, detail = fuzz_oracles.classify(
        observe(kind="raise", error_type="TypeError", detail="x"),
        observe(kind="raise", error_type="TypeError", detail="y"),
        feature="f",
    )
    assert status == "oracle_hole" and kind == ""
    assert "front end" in detail


def test_a_runtime_guard_on_both_sides_stays_a_plain_both_raise():
    assert (
        fuzz_oracles.classify(
            observe(kind="raise", error_type="RuntimeFailure", detail="E002"),
            observe(kind="raise", error_type="RuntimeFailure", detail="E002"),
            feature="f",
        )[0]
        == "both_raise"
    )


def test_origin_charges_the_failing_lane_when_it_is_known():
    hits = ("python:expr_chain", "c99:chain_body", "ir:PLit")
    assert fuzz_oracles._origin(hits, "value_mismatch") == ("python:expr_chain",)
    assert fuzz_oracles._origin(hits, "c99_mismatch") == ("c99:chain_body",)
    assert fuzz_oracles._origin(("ir:PLit",), "value_mismatch") == ("ir:PLit",)
    assert fuzz_oracles._origin((), "value_mismatch") == ()


def test_a_seed_evaluates_to_agree_through_the_real_lanes():
    fast_fuzz._init_worker(0)
    seed = fuzz_targets.SEEDS[0]
    verdict = fuzz_oracles.evaluate(
        0, seed.source, name=seed.name, feature=seed.feature
    )
    assert verdict.status == "agree"
    assert verdict.lane.stdout == verdict.reference.stdout


def test_the_conversion_seeds_agree_through_the_real_lanes():
    """A conversion of an unwrapped value is a case both sides can run."""
    fast_fuzz._init_worker(0)
    for name in (
        "conversion_after_unwrap",
        "result_conversion_guard",
        "string_conversion_round_trip",
    ):
        seed = next(item for item in fuzz_targets.SEEDS if item.name == name)
        verdict = fuzz_oracles.evaluate(
            0, seed.source, name=seed.name, feature=seed.feature
        )
        assert verdict.status == "agree", f"{name}: {verdict.status} {verdict.detail}"


def test_a_program_the_cli_refuses_never_becomes_a_divergence():
    """`int()` of a wrapper is refused before any lane sees it.

    The fuzzer found this shape as a `reference_divergence`: the reference
    answered a host `TypeError` while the lane carried the wrapper through. The
    refusal is the checker's (2.4.16), so the oracle has to apply the same gate
    the CLI does instead of comparing a program `run` would not run.
    """
    fast_fuzz._init_worker(0)
    verdict = fuzz_oracles.evaluate(
        0,
        "fn main() {\n    let a: Option<i64> = Some(1);\n    println(int(a));\n}\n",
        name="conversion_wrapper",
        feature="conversion",
    )
    assert verdict.status == "refused_by_front_end"
    assert "int()" in verdict.detail


def test_garbage_fails_to_parse_rather_than_pretending_to_be_a_bug():
    verdict = fuzz_oracles.evaluate(0, "fn main( {")
    assert verdict.status == "parse_error"


def test_a_fingerprint_is_stable_across_numbers_and_paths():
    first = fuzz_oracles._fingerprint(
        "value_mismatch", "f", "lane stdout='3' at /tmp/a.py:7"
    )
    second = fuzz_oracles._fingerprint(
        "value_mismatch", "f", "lane stdout='9' at /tmp/b.py:8"
    )
    assert first == second
    assert fuzz_oracles._fingerprint("lane_hang", "f", "x") != first


def test_an_emit_only_lane_credits_its_labels_and_nothing_else():
    """Asking c99 to lower a program is coverage, not a comparison.

    An explore run never builds or runs c99, so `c99:*` labels used to be
    unreachable no matter how many cases the campaign spent. Emitting the
    program in the same worker reaches them, and the labels it reached must
    stay out of the verified set: nothing ran, so nothing agreed.
    """
    fast_fuzz._init_worker(0)
    seed = fuzz_targets.SEEDS[0]
    plain = fuzz_oracles.evaluate(0, seed.source, name=seed.name)
    emitted = fuzz_oracles.evaluate(0, seed.source, name=seed.name, emit_lanes=("c99",))
    assert emitted.status == plain.status
    assert emitted.extra["emit"] == ["c99: ok"]
    assert emitted.emit_hits, "c99 lowering of a whole program must touch something"
    assert {label.split(":", 1)[0] for label in emitted.emit_hits} == {"c99"}
    assert set(emitted.hits) - set(plain.hits) == set(emitted.emit_hits)


def test_a_boundary_refusal_is_not_a_divergence():
    """`len()` returns `usize` where the signature says `i64`.

    The reference backend refuses that boundary with E001, and `polyglot check`
    prints the same code and exits. The shared lane is laxer there, so before
    this the case read as `reference_divergence`: a bug report for a program
    the CLI already rejects.
    """
    fast_fuzz._init_worker(0)
    verdict = fuzz_oracles.evaluate(
        0, "fn main() -> i64 { let v: Vec<i64> = Vec::new(); v.len() }"
    )
    assert verdict.status == "refused_by_front_end"
    assert "E001" in verdict.detail


def test_an_unknown_emit_lane_is_recorded_not_raised():
    """A lane name the driver does not know must not crash the case."""
    fast_fuzz._init_worker(0)
    seed = fuzz_targets.SEEDS[0]
    plain = fuzz_oracles.evaluate(0, seed.source, name=seed.name)
    asked = fuzz_oracles.evaluate(0, seed.source, name=seed.name, emit_lanes=("nope",))
    assert asked.status == plain.status
    assert asked.extra["emit"][0].startswith("nope: ")
    assert asked.emit_hits == ()


def test_the_c_compiler_is_not_sanitized_unless_asked(tmp_path, monkeypatch):
    """A plain C build must stay a plain C build.

    `_cc_build` appended `-fsanitize=address,undefined` on its own, so every
    build was sanitized — including the `-O2` comparison in `_opt_run`, whose
    LeakSanitizer exit code on the lane's known leaks ended the comparison
    before it ran.
    """
    monkeypatch.setattr(fuzz_oracles, "_cc_cache_dir", lambda: tmp_path)
    seen: list[list[str]] = []

    def fake_run(argv, **kwargs):
        seen.append(list(argv))

        class Done:
            returncode = 1
            stderr = "error: deliberate"

        return Done()

    monkeypatch.setattr(fuzz_oracles.subprocess, "run", fake_run)
    fuzz_oracles._cc_build(
        ["cc", "-std=gnu11", "-w", "-O2"], "int main(void){return 0;}"
    )
    assert seen, "the compiler was never invoked"
    assert not any("-fsanitize=address,undefined" in arg for arg in seen[0])


def test_sanitize_asks_the_compiler_for_the_sanitizers(tmp_path, monkeypatch):
    monkeypatch.setattr(fuzz_oracles, "_cc_cache_dir", lambda: tmp_path)
    seen: list[list[str]] = []

    def fake_run(argv, **kwargs):
        seen.append(list(argv))

        class Done:
            returncode = 1
            stderr = "error: deliberate"

        return Done()

    monkeypatch.setattr(fuzz_oracles.subprocess, "run", fake_run)
    fuzz_oracles._cc_build(
        ["cc", "-std=gnu11", "-w"], "int main(void){return 0;}", sanitize=True
    )
    assert "-fsanitize=address,undefined" in seen[0]
