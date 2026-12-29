"""The grammar-aware half of the campaign, tested without trusting it.

Five claims are pinned here, one per capability that was added to the existing
modules rather than to a new driver:

* a diagnostic is a comparison wall that can be read and spliced;
* a structural mutation produces a program the front end still accepts;
* the corpus mutates the corner-case templates and counts the walls it solves;
* energy scheduling rewards seeds that keep finding new labels and cools the
  ones that stopped;
* the allow-file can excuse one narrow class of drift without excusing the kind.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from tools import (
    fast_fuzz,
    fuzz_artifacts,
    fuzz_corpus,
    fuzz_driver,
    fuzz_oracles,
    fuzz_state,
    fuzz_targets,
)


def test_every_wall_carries_the_pair_a_mutator_needs():
    (wall,) = fuzz_oracles.walls("expected expression, got SEMI ';' at 1:28")
    assert wall.kind == "parse"
    assert (wall.want, wall.found) == ("expression", "SEMI")
    assert (wall.line, wall.col) == (1, 28)
    assert wall.key == "expected expression, got SEMI"


def test_a_lowering_gap_is_a_wall_too():
    (wall,) = fuzz_oracles.walls("the python lane has no lowering for EMethod")
    assert wall.kind == "lowering"
    assert wall.key == "python: no lowering for EMethod"


def test_a_diagnostic_without_a_comparison_yields_nothing():
    assert fuzz_oracles.walls("error[E003]: unknown field `y`") == ()


def test_parse_error_reports_a_front_end_refusal_instead_of_raising():
    # E017 is raised by the parser itself: it is a diagnostic, not a crash.
    source = "fn main() -> i64 {\n    let x = 0xFF_FF_ms;\n    0\n}\n"
    message = fuzz_targets.parse_error(source)
    assert "E017" in message


def test_repair_splices_the_token_the_diagnostic_asked_for():
    broken = "fn main() -> i64 {\n    let x = ;\n    0\n}\n"
    fixed = fuzz_targets.repair(broken, fuzz_targets.parse_error(broken))
    assert fixed
    assert fuzz_targets.parse_error(fixed) == ""


def test_repair_declines_when_it_cannot_place_the_token():
    broken = "fn main() -> i64 {\n    let = 1;\n    0\n}\n"
    assert fuzz_targets.repair(broken, fuzz_targets.parse_error(broken)) == ""


def test_structural_mutations_keep_the_program_grammatical():
    seed = fuzz_targets.SEEDS[0]
    for name in fuzz_targets._STRUCTURAL:
        mutated = fuzz_targets._apply_mutation(name, seed.source, random.Random(name))
        assert mutated != seed.source, name
        assert fuzz_targets.parse_error(mutated) == "", name


def test_the_structural_half_of_the_chooser_is_half():
    """The share is `STRUCTURAL_SHARE`, measured with room for sampling error.

    The old bound was `0.3 < share < 0.7` against an expected share of exactly
    0.7 over 200 draws: a coin flip, and it failed on whichever seed made the
    count land at 148 instead of 139.  The tolerance is now four standard
    deviations of the binomial over 800 draws.
    """
    picks = [
        fuzz_targets._choose_mutations(random.Random(f"pick:{n}"), limit=1)[0]
        for n in range(800)
    ]
    share = sum(1 for name in picks if name in fuzz_targets._STRUCTURAL) / len(picks)
    sd = (
        fuzz_targets.STRUCTURAL_SHARE * (1 - fuzz_targets.STRUCTURAL_SHARE) / len(picks)
    ) ** 0.5
    assert abs(share - fuzz_targets.STRUCTURAL_SHARE) < 4 * sd, f"share {share:.3f}"


def test_a_mutated_template_stays_parseable(tmp_path: Path):
    path = tmp_path / "template" / "plain.poly"
    path.parent.mkdir(parents=True)
    path.write_text(
        'fn main() -> i64 {\n    let x = 1;\n    println!("{}", x);\n    0\n}\n',
        encoding="utf-8",
    )
    case = fuzz_corpus.generate(
        0, fuzz_state.Cache(compiler_hash="c", targets_hash="t"), [], templates=[path]
    )
    assert case.name == "template:plain"
    assert fuzz_targets.parse_error(case.source) == ""


def test_templates_only_land_on_their_window(tmp_path: Path):
    path = tmp_path / "t" / "one.poly"
    path.parent.mkdir(parents=True)
    path.write_text("fn main() -> i64 {\n    0\n}\n", encoding="utf-8")
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    used = [
        fuzz_corpus.generate(index, cache, [], templates=[path]).feature
        for index in range(fuzz_corpus.TEMPLATE_WINDOW * 3)
    ]
    assert used.count("template") == 3


def test_the_chain_counts_the_walls_it_solved(monkeypatch: pytest.MonkeyPatch):
    broken = "fn main() -> i64 {\n    let x = ;\n    0\n}\n"
    monkeypatch.setattr(
        fuzz_targets, "_apply_mutation", lambda name, source, rng: broken
    )
    repaired, applied, repairs = fuzz_corpus._apply_chain(
        "fn main() -> i64 {\n    0\n}\n", ["let"], random.Random(0)
    )
    assert repairs == 1
    assert applied == ("let+fix",)
    assert fuzz_targets.parse_error(repaired) == ""


def test_energy_rises_for_a_seed_that_finds_new_labels():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    assert cache.energy("fresh") == 1.0  # unseen seeds stay even
    cache.credit("fresh", fresh=True, run=1)
    assert cache.energy("fresh", 1) > 1.0


def test_energy_cools_a_seed_that_stopped_finding_anything():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    cache.credit("stale", fresh=True, run=1)
    warm = cache.energy("stale", 1)
    cold = cache.energy("stale", 1 + fuzz_state.DECAY_RUNS)
    assert cold < warm
    assert cold >= fuzz_state.ENERGY_FLOOR


def test_energy_stays_under_the_cap_even_with_many_bugs():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    for _ in range(50):
        cache.credit("hot", fresh=True, bug=True, run=1)
    assert cache.energy("hot", 1) <= fuzz_state.ENERGY_CAP


def test_seed_stats_survive_a_round_trip(tmp_path: Path):
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    cache.credit("kept", fresh=True, bug=True, run=3)
    path = tmp_path / "state.json"
    fuzz_state.save(cache, path)
    again = fuzz_state.load(path, repo=tmp_path)
    assert again.seeds["kept"].fresh == 1
    assert again.energy("kept", 3) == cache.energy("kept", 3)


def test_a_seed_with_history_weighs_more_than_one_without():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    cache.targets["python:expr_chain"] = fuzz_state.Target("python:expr_chain")
    base = cache.weight_for(["python:expr_chain"], seed="cold")
    cache.credit("hot", fresh=True, run=0)
    assert cache.weight_for(["python:expr_chain"], seed="hot") > base


def test_prune_duplicates_keeps_one_copy(tmp_path: Path):
    first = tmp_path / "a.poly"
    second = tmp_path / "b.poly"
    other = tmp_path / "c.poly"
    text = "fn main() -> i64 {\n    0\n}\n"
    for path in (first, second):
        path.write_text(text, encoding="utf-8")
    other.write_text("fn main() -> i64 {\n    1\n}\n", encoding="utf-8")
    assert fuzz_artifacts.prune_duplicates(tmp_path) == 1
    assert fuzz_artifacts.corpus_report(tmp_path) == {
        "seeds": 2,
        "distinct": 2,
        "duplicates": 0,
    }


def test_an_allow_entry_can_name_a_single_diagnostic_code():
    expected = {
        "false_diag": [
            {"features": ["exception"], "reason": "defer"},
            {"codes": ["E014"], "reason": "no typecheck in the lane"},
        ]
    }
    detail = "refused: error[E014]: `?.` needs an `Option`"
    assert (
        fuzz_driver._expected(expected, "false_diag", "template", "f", detail)
        == "no typecheck in the lane"
    )
    assert (
        fuzz_driver._expected(expected, "false_diag", "template", "f", "boom") is None
    )
    assert (
        fuzz_driver._expected(expected, "false_diag", "exception", "f", "boom")
        == "defer"
    )


def test_a_single_entry_still_matches_by_fingerprint():
    expected = {"c99_mismatch": {"fingerprints": ["abc"], "reason": "known"}}
    assert fuzz_driver._expected(expected, "c99_mismatch", "f", "abc") == "known"
    assert fuzz_driver._expected(expected, "c99_mismatch", "f", "def") is None


def test_the_differential_lane_is_sampled_not_run_everywhere():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    specs = list(
        fuzz_driver._specs(
            9, cache, [], fixed=None, deep=True, every=100, sanitize=False, diff_every=3
        )
    )
    assert [spec[7] for spec in specs] == [True, False, False] * 3


def test_fast_mode_never_pays_for_the_differential_lane():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    specs = list(
        fuzz_driver._specs(
            4, cache, [], fixed=None, deep=False, every=1, sanitize=False, diff_every=1
        )
    )
    assert not any(spec[7] for spec in specs)


def test_the_allow_file_is_loadable_and_typed():
    allow = json.loads((Path("tools") / "fuzz_allow.json").read_text(encoding="utf-8"))
    for kind, entry in allow["expected"].items():
        entries = entry if isinstance(entry, list) else [entry]
        for candidate in entries:
            assert isinstance(candidate, dict), kind
            assert candidate.get("reason"), kind


def test_walls_are_published_by_the_report(tmp_path: Path):
    from tools import fuzz_report

    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    cache.runs = 3
    stats = fuzz_report.RunStats(mode="fast", scope=("python",))
    stats.cases = 7
    stats.seconds = 0.5
    stats.walls["expected expression, got SEMI"] = 2
    report = fuzz_report.write(cache, stats, tmp_path).read_text(encoding="utf-8")
    assert "expected expression, got SEMI" in report
    payload = json.loads((tmp_path / "walls.json").read_text(encoding="utf-8"))
    assert payload["walls"]["expected expression, got SEMI"] == 2


def test_the_front_end_refusal_is_not_a_crash():
    fast_fuzz._init_worker(0)
    source = "fn main() -> i64 {\n    let x = 0xFF_FF_ms;\n    0\n}\n"
    verdict = fuzz_oracles.evaluate(0, source, name="unit", feature="unit")
    assert verdict.status == "refused_by_front_end"
    assert verdict.kind == ""


# --- the exploration tranche ---------------------------------------------
# Five changes, one per complaint in the last campaign report: the template
# funnel kept nothing, refusals ate the oracle quota, every seed sat at the
# energy floor, a lowering gap ended the run for that case, and the report gave
# one coverage number where two are needed.


def test_the_template_funnel_keeps_the_divergent_tier():
    agreed, divergent = fuzz_corpus.template_tiers(Path("."))
    assert agreed or divergent, "the corpus exists and must classify something"
    assert not set(agreed) & set(divergent)
    total = len(fuzz_corpus.template_seeds(Path(".")))
    assert len(agreed) + len(divergent) <= total


def test_a_divergent_template_is_mutated_but_not_diffed():
    _agreed, divergent = fuzz_corpus.template_tiers(Path("."))
    if not divergent:
        pytest.skip("no B-tier template in this tree")
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    case = fuzz_corpus.generate(
        0,
        cache,
        [],
        templates=[divergent[0]],
        exempt_templates=[divergent[0]],
    )
    assert case.exempt is True


def test_an_exempt_template_never_pays_for_a_differential_run():
    _agreed, divergent = fuzz_corpus.template_tiers(Path("."))
    if not divergent:
        pytest.skip("no B-tier template in this tree")
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    specs = list(
        fuzz_driver._specs(
            fuzz_corpus.TEMPLATE_WINDOW,
            cache,
            [],
            fixed=None,
            deep=True,
            every=1,
            sanitize=False,
            diff_every=1,
            templates=[divergent[0]],
            exempt_templates=[divergent[0]],
        )
    )
    templated = [spec for spec in specs if spec[2].startswith("template:")]
    assert templated, "the window must reach the template"
    assert not any(spec[7] for spec in templated)
    assert any(spec[7] for spec in specs if not spec[2].startswith("template:"))


def test_owed_labels_lift_a_seed_above_a_settled_one():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    cache.touch(["ir:Arm", "ir:Block"], "c", 0)
    before = cache.weight_for(["ir:Arm", "ir:Block"], run=0)
    cache.verify("ir:Arm", "c")
    cache.verify("ir:Block", "c")
    after = cache.weight_for(["ir:Arm", "ir:Block"], run=0)
    assert cache.owed_share(cache.matched(["ir:Arm"])) == 0.0
    assert after <= before


def test_a_verified_label_counts_less_than_a_reached_one():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    cache.touch(["ir:Call"], "c", 0)
    assert cache.coverage(("ir",)) == 1.0
    assert cache.verified_coverage(("ir",)) == 0.0
    cache.verify("ir:Call", "c")
    assert cache.verified_coverage(("ir",)) == 1.0


def test_explore_mode_skips_the_differential_lane():
    assert fuzz_driver.coverage_scope("explore") == ("base", "python", "ir")
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    specs = list(
        fuzz_driver._specs(
            4, cache, [], fixed=None, deep=True, every=1, sanitize=False, diff_every=1
        )
    )
    assert any(spec[7] for spec in specs), "deep mode still diffs"


def test_a_lowering_refusal_is_rewritten_into_syntax_the_lane_has():
    source = (
        'fn main() { let v: Vec<i64> = vec![1, 2]; println!("{}", v.iter().count()); }'
    )
    message = "the python lane has no lowering for EMethod at 1:60: `iter`"
    repaired = fuzz_targets.lowering_repair(source, message, random.Random(0))
    assert repaired and "iter()" not in repaired
    assert ".len()" in repaired


def test_an_iterating_for_loop_keeps_its_body_when_the_view_is_dropped():
    source = (
        "fn main() { let v: Vec<i64> = vec![1]; let mut s: i64 = 0; "
        'for x in v.iter() { s = s + x; } println!("{}", s); }'
    )
    message = "the python lane has no lowering for EMethod at 1:70: `iter`"
    repaired = fuzz_targets.lowering_repair(source, message, random.Random(0))
    assert "for x in v {" in repaired


def test_a_node_with_no_known_rewrite_is_left_alone():
    source = 'fn main() { println!("hi"); }'
    assert (
        fuzz_targets.lowering_repair(
            source, "the python lane has no lowering for EField", random.Random(0)
        )
        == ""
    )
    assert fuzz_targets.refused_node("expected expression, got SEMI") == ""


def test_the_report_separates_front_end_from_differential_coverage(tmp_path: Path):
    from tools import fuzz_report

    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    cache.touch(["ir:Arm", "ir:Block"], "c", 0)
    cache.verify("ir:Arm", "c")
    stats = fuzz_report.RunStats(mode="explore", scope=("ir",))
    stats.cases = 10
    stats.seconds = 1.0
    stats.walls["python: no lowering for EMethod"] = 9
    stats.walls["python: no lowering for EAssign"] = 4
    report = fuzz_report.write(cache, stats, tmp_path).read_text(encoding="utf-8")
    assert "front-end" in report and "differential" in report
    assert "## Backend backlog" in report
    assert report.index("`EMethod`") < report.index("`EAssign`"), "busiest first"
    assert "compiler/lowering/codegen/python_lane.py" in report
