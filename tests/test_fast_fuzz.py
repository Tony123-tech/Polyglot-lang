"""The fast fuzzer must not lie about what it found.

Three questions are pinned here, because each of them silently ruins a run:

* every seed is a program the front end accepts (an invalid seed spends the
  whole budget on `parse_error`);
* every generated case is still grammatical (a mutation that breaks the
  grammar is a wasted sample, not a bug);
* the cache answers "what changed" — a hash move rebuilds the labels, a label
  that survives keeps its hits, and a label that appears for the first time
  arrives uncovered.

The lane agreement itself is checked through the driver's own `_run_case`, so
the test fails when the oracle is wired wrong rather than when a lane changes.
"""

from __future__ import annotations

import json

import pytest

from compiler.core.lexer import Lexer
from compiler.core.parser import Parser
from tools import fast_fuzz, fuzz_cache, fuzz_targets


def parses(source: str) -> bool:
    """Whether the front end accepts *source*."""
    try:
        Parser(Lexer(source).lex()).parse_program()
    except Exception:
        return False
    return True


def test_every_seed_parses() -> None:
    rejected = [seed.name for seed in fuzz_targets.SEEDS if not parses(seed.source)]
    assert not rejected, f"seeds the front end rejects: {rejected}"


def test_seed_names_are_unique() -> None:
    names = [seed.name for seed in fuzz_targets.SEEDS]
    assert len(names) == len(set(names))


def test_generated_cases_are_grammatical() -> None:
    for index in range(120):
        case = fuzz_targets.generate_case(1, index)
        assert parses(case.source), (
            f"{case.name} #{index} did not parse: {case.mutations}"
        )


def test_generation_is_deterministic() -> None:
    first = fuzz_targets.generate_case(7, 42)
    second = fuzz_targets.generate_case(7, 42)
    assert first == second


def test_generation_varies_with_the_index() -> None:
    sources = {fuzz_targets.generate_case(3, index).source for index in range(20)}
    assert len(sources) > 10


def test_untouched_seeds_are_reachable() -> None:
    """One case in ten is the seed itself, so baseline defects keep being sampled."""
    bare = [fuzz_targets.generate_case(9, index) for index in range(200)]
    assert any(not case.mutations for case in bare)


def test_report_dedupes_one_fingerprint() -> None:
    report = fast_fuzz.Report()
    for index in range(3):
        report.add(
            fast_fuzz.Outcome(
                index,
                "candidate",
                "c99_build",
                "error: redefinition of 'x'",
                fast_fuzz._fingerprint(
                    "c99_build", "names", "error: redefinition of 'x'"
                ),
                "fn main() -> i64 { 1 }",
                "shadowing",
                "names",
                (),
            )
        )
    assert len(report.candidates) == 1
    assert report.kinds["c99_build"] == 3


def test_source_hash_moves_when_the_lowering_moves(tmp_path) -> None:
    package = tmp_path / "compiler" / "lowering"
    package.mkdir(parents=True)
    (package / "ir.py").write_text("class SLet:\n    pass\n", encoding="utf-8")
    before = fuzz_cache.source_hash(tmp_path)
    (package / "ir.py").write_text(
        "class SLet:\n    pass\n\nclass SWhile:\n    pass\n", encoding="utf-8"
    )
    assert fuzz_cache.source_hash(tmp_path) != before


def test_cache_rebuild_keeps_surviving_hits(tmp_path) -> None:
    package = tmp_path / "compiler" / "lowering"
    (package / "codegen").mkdir(parents=True)
    (package / "ir.py").write_text("class SLet:\n    pass\n", encoding="utf-8")
    (package / "codegen" / "python_lane.py").write_text(
        "class PythonLane:\n    def stmt_let(self):\n        pass\n", encoding="utf-8"
    )
    cache = tmp_path / "coverage.json"
    guide = fuzz_cache.load(cache, repo=tmp_path)
    fuzz_cache.merge_hits(guide, {"ir:SLet", "python:stmt_let"}, cases=4)
    fuzz_cache.save(guide, cache)

    # A new method appears: the hash moves, the old hits are not thrown away,
    # and the new label is uncovered.
    (package / "codegen" / "python_lane.py").write_text(
        "class PythonLane:\n    def stmt_let(self):\n        pass\n\n"
        "    def expr_chain(self):\n        pass\n",
        encoding="utf-8",
    )
    rebuilt = fuzz_cache.load(cache, repo=tmp_path)
    assert rebuilt.rebuilds >= 1
    assert "ir:SLet" in rebuilt.hits
    assert "python:stmt_let" in rebuilt.hits
    assert "python:expr_chain" not in rebuilt.hits
    assert "python:expr_chain" in rebuilt.uncovered


def test_discover_targets_reads_the_ir_and_the_lanes(tmp_path) -> None:
    package = tmp_path / "compiler" / "lowering"
    (package / "codegen").mkdir(parents=True)
    (package / "ir.py").write_text("class SLet:\n    pass\n", encoding="utf-8")
    (package / "codegen" / "c99_lane.py").write_text(
        "class C99Lane:\n    def expr_chain(self):\n        pass\n\n    def helper(self):\n        pass\n",
        encoding="utf-8",
    )
    labels = fuzz_cache.discover_targets(tmp_path)
    assert "ir:SLet" in labels
    assert "c99:expr_chain" in labels
    assert "c99:helper" not in labels


def test_weight_prefers_an_uncovered_feature() -> None:
    guide = fuzz_cache.Guide(
        targets=["python:expr_chain", "python:stmt_let"],
        hits=["python:stmt_let"],
    )
    assert guide.weight_for(("chain",)) > guide.weight_for(("let",))


def test_allow_list_moves_known_drifts_out_of_the_count() -> None:
    report = fast_fuzz.Report()
    report.add(
        fast_fuzz.Outcome(
            0,
            "candidate",
            "lane_refuses",
            "exception surface",
            fast_fuzz._fingerprint("lane_refuses", "exception", "exception surface"),
            "fn main() -> i64 { 1 }",
            "defers",
            "exception",
            (),
        )
    )
    report.expected_kinds({"expected": {"lane_refuses": {"features": ["exception"]}}})
    assert not report.bugs
    assert report.expected["lane_refuses"] == 1


@pytest.mark.slow
def test_the_lane_agrees_with_the_reference_on_a_seed() -> None:
    """One seed, both oracles: a wiring mistake fails here, not in a 50 k run."""
    fast_fuzz._init_worker(0)
    seed = next(item for item in fuzz_targets.SEEDS if item.name == "surface")
    outcome = fast_fuzz._run_case((0, seed.source, seed.name, seed.feature, ()))
    assert outcome.status == "agree", outcome.detail
    assert json.dumps(outcome.hits) is not None


def test_a_program_the_front_end_refuses_is_not_a_reference_crash() -> None:
    """The oracle refuses what `run` refuses, before it translates.

    A unit-valued `while` condition is `E003`; the reference emitter used to
    lower it to `int(None)` and the case was reported as a reference crash with
    the lane blamed for the disagreement.
    """
    fast_fuzz._init_worker(0)
    source = (
        "fn main() -> i64 {\n"
        "    let mut t = 0;\n"
        "    while if 99 > 100 { t = t + 1; }\n"
        "    { t }\n"
        "}\n"
    )
    outcome = fast_fuzz._run_case((0, source, "unit_while", "control_flow", ()))
    # The condition slot now refuses the program while lowering, so no lane is
    # asked: one refusal replaces the old "both sides refused" pair.
    assert outcome.status == "front_end_refused", outcome.status


def test_a_lane_timeout_is_reconfirmed_before_it_counts(monkeypatch) -> None:
    """A preempted worker must not read as a hang.

    The per-case budget is wall clock, so a worker the OS descheduled misses it
    with the program looping. The case is re-run once with a generous budget;
    only a second timeout is `lane_hang`.
    """
    fast_fuzz._init_worker(0)
    seed = next(item for item in fuzz_targets.SEEDS if item.name == "surface")
    real = fast_fuzz._execute
    calls: list[float] = []

    def flaky(text: str, *, run_main: bool, seconds: float = fast_fuzz.STEP_SECONDS):
        calls.append(seconds)
        if len(calls) == 1:
            return {"kind": "timeout", "stdout": "", "value": None, "detail": ""}
        return real(text, run_main=run_main, seconds=seconds)

    monkeypatch.setattr(fast_fuzz, "_execute", flaky)
    outcome = fast_fuzz._run_case((0, seed.source, seed.name, seed.feature, ()))
    assert calls[1] == fast_fuzz.RETRY_SECONDS
    assert outcome.status == "agree", outcome.detail


def test_both_timing_out_skips_the_retry(monkeypatch) -> None:
    """`both_hang` is not a bug, so it must not spend the generous budget.

    Only a lane timeout the reference does not share can be a defect, and only
    that case pays for the re-run.
    """
    fast_fuzz._init_worker(0)
    source = "fn main() -> i64 {\n    loop { }\n    0\n}\n"
    calls: list[float] = []

    def stuck(text: str, *, run_main: bool, seconds: float = fast_fuzz.STEP_SECONDS):
        calls.append(seconds)
        return {"kind": "timeout", "stdout": "", "value": None, "detail": ""}

    monkeypatch.setattr(fast_fuzz, "_execute", stuck)
    outcome = fast_fuzz._run_case((0, source, "loop_forever", "control_flow", ()))
    assert calls == [fast_fuzz.STEP_SECONDS], "no retry when both sides hang"
    assert outcome.status == "both_hang", outcome.status


def _suspect(source: str, *, name: str = "probe", feature: str = "control_flow"):
    return fast_fuzz.Outcome(
        0,
        "suspect",
        "lane_hang",
        "did not finish",
        "deadbeef",
        source,
        name,
        feature,
        (),
    )


def test_a_timeout_alone_is_cleared_once_the_pool_is_gone() -> None:
    """The budget is wall clock, so a preempted worker misses it while looping.

    The pool is torn down before this runs, so nothing competes for the cores
    and the same case finishes at once -- which means the timeout was the
    harness, not the program.
    """
    verdicts = fast_fuzz._confirm_hangs(
        [
            _suspect(
                "fn main() -> i64 {\n    let mut n = 0;\n    n = n + 1;\n    n\n}\n"
            )
        ],
        seconds=15.0,
    )
    assert [item.status for item in verdicts] == ["timeout_cleared"], verdicts


def test_a_program_that_really_loops_stays_a_hang(monkeypatch) -> None:
    """A second timeout, with nothing else on the machine, is a real hang.

    The re-run is what makes the verdict trustworthy, so it has to keep the
    timeout when the program itself never finishes.
    """
    monkeypatch.setattr(
        fast_fuzz,
        "_execute",
        lambda text, *, run_main, seconds: {
            "kind": "timeout",
            "stdout": "",
            "value": None,
            "detail": "",
        },
    )
    verdicts = fast_fuzz._confirm_hangs(
        [_suspect("fn main() -> i64 {\n    loop { }\n    0\n}\n")], seconds=0.5
    )
    assert [item.status for item in verdicts] == ["candidate"], verdicts
    assert verdicts[0].kind == "lane_hang"


def test_emitted_code_the_host_rejects_is_a_crash_not_a_cleared_timeout(
    monkeypatch,
) -> None:
    """A `SyntaxError` out of the lane is a defect, so it must not be dropped.

    An empty block body used to emit `if (x > 0):` with nothing under it, and
    `exec` raised `IndentationError`; the re-run saw "not a timeout" and filed
    the case as cleared. That is how a real emitter bug stays invisible.
    """
    monkeypatch.setattr(
        fast_fuzz,
        "_execute",
        lambda text, *, run_main, seconds: {
            "kind": "raise",
            "stdout": "",
            "value": None,
            "detail": "IndentationError: expected an indented block",
        },
    )
    verdicts = fast_fuzz._confirm_hangs([_suspect("fn main() -> i64 { 1 }\n")])
    assert [item.status for item in verdicts] == ["candidate"], verdicts
    assert verdicts[0].kind == "lane_crash"
    assert "IndentationError" in verdicts[0].detail


def test_the_oracle_refuses_a_unit_condition_before_translating() -> None:
    """`run` rejects a unit-valued condition as `E003`; so must the oracle.

    The reference used to lower it to `int(None)` and report the TypeError as a
    divergence with the lane blamed, which buried the front-end diagnostic.
    """
    fast_fuzz._init_worker(0)
    source = (
        "fn main() -> i64 {\n"
        "    let mut t = 0;\n"
        "    while if 99 > 100 { t = t + 1; }\n"
        "    { t }\n"
        "}\n"
    )
    program = fast_fuzz.Parser(fast_fuzz.Lexer(source).lex()).parse_program()
    outcome = fast_fuzz._reference(program)
    assert outcome["kind"] == "refused", outcome


# ---------------------------------------------------------------------------
# Keeping a case, shrinking it, and replaying it
# ---------------------------------------------------------------------------


def _report_with_bug(source: str, feature: str = "option") -> fast_fuzz.Report:
    outcome = fast_fuzz.Outcome(
        7,
        "candidate",
        "runtime_divergence",
        "lane=raise:TypeError: boom reference=ok:",
        "deadbeefcafe",
        source,
        "probe",
        feature,
        ("numbers",),
        "unused-hits",
        lane={
            "kind": "raise",
            "detail": "TypeError: boom",
            "stdout": "",
            "value": None,
        },
        reference={"kind": "ok", "detail": "", "stdout": "7\n", "value": 7},
    )
    report = fast_fuzz.Report()
    report.host = {"cpus": 2, "workers": 2, "load": 0.5}
    report.add(outcome)
    return report


def test_a_candidate_is_kept_as_a_directory_that_explains_itself(
    tmp_path, monkeypatch
) -> None:
    """The report named files a rerun then overwrote, so findings vanished."""
    monkeypatch.setattr(fast_fuzz.fuzz_state, "compiler_hash", lambda repo: "c0ffee")
    monkeypatch.setattr(fast_fuzz.fuzz_state, "targets_hash", lambda repo: "beef")
    report = _report_with_bug("fn main() -> i64 {\n    7\n}\n")
    fast_fuzz._write_artifacts(report, tmp_path)

    case = tmp_path / "cases" / "runtime_divergence_deadbeefcafe"
    manifest = json.loads((case / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["fingerprint"] == "deadbeefcafe"
    assert manifest["kind"] == "runtime_divergence"
    assert manifest["compiler_hash"] == "c0ffee"
    assert manifest["seed"] == "probe"
    assert "boom" in (case / "lane.log").read_text(encoding="utf-8")
    assert "7" in (case / "reference.log").read_text(encoding="utf-8")
    script = case / "reproduce.sh"
    assert script.exists() and script.stat().st_mode & 0o111
    assert "source.poly" in script.read_text(encoding="utf-8")
    # The flat copy stays for reading; the directory is what makes it rerunnable.
    assert (tmp_path / "candidates" / "runtime_divergence_deadbeefcafe.poly").exists()

    index = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert index["host"]["cpus"] == 2
    assert index["bugs"][0]["case"].endswith("runtime_divergence_deadbeefcafe")
    assert index["bugs"][0]["reduced"] is False
    report_text = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "reproduce.sh" in report_text


def test_minimizing_keeps_a_smaller_program_only_when_it_still_fails(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(fast_fuzz.fuzz_state, "compiler_hash", lambda repo: "c")
    monkeypatch.setattr(fast_fuzz.fuzz_state, "targets_hash", lambda repo: "t")
    source = "fn main() -> i64 {\n    let a: i64 = 1;\n    a + 2\n}\n"
    monkeypatch.setattr(
        fast_fuzz, "_still_fails", lambda text, feature, fingerprint: True
    )
    report = _report_with_bug(source)
    fast_fuzz._write_artifacts(report, tmp_path, minimize=True)
    case = tmp_path / "cases" / "runtime_divergence_deadbeefcafe"
    assert (case / "minimized.poly").exists()
    assert len((case / "minimized.poly").read_text()) <= len(source)


def test_minimizing_declines_when_the_shrunk_program_stops_failing(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(fast_fuzz.fuzz_state, "compiler_hash", lambda repo: "c")
    monkeypatch.setattr(fast_fuzz.fuzz_state, "targets_hash", lambda repo: "t")
    monkeypatch.setattr(
        fast_fuzz, "_still_fails", lambda text, feature, fingerprint: False
    )
    report = _report_with_bug("fn main() -> i64 {\n    7\n}\n")
    fast_fuzz._write_artifacts(report, tmp_path, minimize=True)
    case = tmp_path / "cases" / "runtime_divergence_deadbeefcafe"
    assert not (case / "minimized.poly").exists()


def test_replay_reports_a_case_that_still_fails_and_one_that_was_fixed(
    tmp_path, monkeypatch
) -> None:
    kept = tmp_path / "cases" / "runtime_divergence_deadbeefcafe"
    kept.mkdir(parents=True)
    (kept / "source.poly").write_text(
        "fn main() -> i64 {\n    7\n}\n", encoding="utf-8"
    )

    calls: list[str] = []

    def fake_run_case(spec):
        calls.append(spec[1])
        if "0" in spec[1]:
            return fast_fuzz.Outcome(0, "agree")
        return fast_fuzz.Outcome(
            0, "candidate", "runtime_divergence", "still", "deadbeefcafe", spec[1]
        )

    monkeypatch.setattr(fast_fuzz, "_run_case_body", fake_run_case)
    assert fast_fuzz.replay(tmp_path) == 1

    (kept / "source.poly").write_text(
        "fn main() -> i64 {\n    0\n}\n", encoding="utf-8"
    )
    assert fast_fuzz.replay(tmp_path) == 0
    assert len(calls) == 2


def test_replay_refuses_a_directory_with_no_cases(tmp_path, capsys) -> None:
    assert fast_fuzz.replay(tmp_path) == 1
    assert "no cases" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Two failures are only a bug when the classes differ
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lane_detail", "reference_detail", "expected"),
    [
        # The reference rejected the program: `error[E003]` is a refusal, and a
        # lane that also refused agrees about an invalid program.
        (
            "AttributeError: 'map' is not a method on int",
            "OptionalChainMemberError: error[E003]: `map` is not a method on int",
            "reference_refused",
        ),
        # Same class, different wording: the message is prose.
        (
            "ZeroDivisionError: division by zero",
            "RuntimeFailure: division by zero",
            "both_raise",
        ),
        (
            "IndexError: list index out of range",
            "RuntimeFailure: index 9 out of bounds for length 3",
            "both_raise",
        ),
        # The wrapper alone names no contract, so there is nothing to dispute.
        (
            "AttributeError: 'x' is not a method on int",
            "OptionalChainMemberError: rejected",
            "both_raise",
        ),
        # Two specific classes that differ is the one case worth a candidate.
        ("TypeError: bad", "RuntimeFailure: ValueError: bad", None),
        ("KeyError: 'x'", "RuntimeFailure: IndexError: nope", None),
    ],
)
def test_two_failures_are_compared_by_exception_class(
    lane_detail: str, reference_detail: str, expected: str | None
) -> None:
    assert fast_fuzz._panic_verdict(lane_detail, reference_detail) == expected


@pytest.mark.parametrize(
    ("seconds", "keep_going", "expected"),
    [
        # No flag, no budget: the five-minute default still bounds the run.
        (None, False, fast_fuzz.DEFAULT_SECONDS),
        # `--keep-going` alone: only `--cases` ends the run.
        (None, True, None),
        # An explicit budget always wins, so a bounded run stays bounded.
        (30.0, False, 30.0),
        (30.0, True, 30.0),
    ],
)
def test_keep_going_drops_only_the_default_budget(
    seconds: float | None, keep_going: bool, expected: float | None
) -> None:
    """A 100000-case run that ended at 5760 cases was stopped by a 300 s
    default nobody asked for; `--keep-going` makes `--cases` the only limit."""
    assert fast_fuzz.resolve_budget(seconds, keep_going) == expected


def test_a_run_without_a_budget_finishes_every_case_it_was_given(tmp_path) -> None:
    """`seconds=None` means no deadline; the loop still ends on the count."""
    report = fast_fuzz.run(
        cases=4,
        seconds=None,
        workers=1,
        seed=1,
        allow_path=fast_fuzz.REPO / "tools" / "fuzz_allow.json",
        artifacts=tmp_path,
        cache_path=tmp_path / "coverage.json",
    )
    assert report.cases == 4


SEED_LABEL_CASES = (
    (
        "item_syntax",
        ("ir:IUse", "ir:IMod", "ir:ITypeAlias", "ir:IImport"),
    ),
    # `ir:IUnion` is *not* here: the Python lane refuses a C-style union by name
    # ("a C-style union has no Python representation"), so the node never
    # reaches the IR and no seed can cover its label.  The seed stays, in
    # `SEED_LANE_REFUSALS`, to pin that the refusal stays named.
    ("await_async", ("ir:EAwait",)),
    ("try_block", ("ir:EUnsupported",)),
    (
        "pattern_forms",
        (
            "ir:PBind",
            "ir:PBox",
            "ir:PMacro",
            "ir:PRef",
            "ir:PRest",
            "ir:PSlice",
        ),
    ),
    # `errdefer_stmt` used to sit in `SEED_KNOWN_DEFECTS`: the lane printed a
    # block-bodied `errdefer` on a clean return and twice on an error exit. The
    # marker is suite-skipped and function-scoped now, so its label is credited.
    ("errdefer_stmt", ("ir:SErrDefer",)),
    ("local_item", ("ir:SItem",)),
    # `defers` is the only seed that reaches the exception/defer IR labels that
    # no fuzz run credits on its own: they only appear behind `raise`/`catch`/
    # `defer`, which the random mutator rarely assembles.
    ("defers", ("ir:ERaise", "ir:IError", "ir:SCatch", "ir:SDefer")),
)


#: Seeds whose IR label the front end now makes unreachable, with the reason.
#: Recorded rather than deleted: the label is still in the target list, and the
#: next reader deserves to know why nothing reaches it.
SEED_LANE_REFUSALS = {
    "union_item": "ir:IUnion",
}


#: Seeds whose label the lane is simply wrong about today, with what it does.
#: These assert the *current* wrong answer, so the day the defect is fixed the
#: test goes red and the seed moves back into `SEED_LABEL_CASES` above.  Pinned
#: rather than allowlisted: an allowlist entry would take the bug out of the
#: count, and this one is real.  Empty today -- `errdefer_stmt` was the one
#: entry, and its fix is what moved it back up.
SEED_KNOWN_DEFECTS: dict[str, tuple[str, str]] = {}


def test_targeted_seeds_reach_their_missing_ir_labels() -> None:
    """Each syntax seed covers the IR labels that no run had reached."""
    fast_fuzz._init_worker(0)
    for name, expected in SEED_LABEL_CASES:
        seed = fuzz_targets.seed_for(name)
        outcome = fast_fuzz._run_case((0, seed.source, seed.name, seed.feature, ()))
        hits = set(outcome.hits.split("\x1f")) if outcome.hits else set()
        assert set(expected) <= hits, f"{name} missed {set(expected) - hits}"
        assert outcome.status != "candidate", f"{name}: {outcome.kind} {outcome.detail}"


def test_a_refused_seed_still_refuses_by_name() -> None:
    """A label no seed can reach is a capability, and it stays attested.

    The Python lane refuses a C-style union before lowering, so `ir:IUnion` is
    unreachable by construction.  What the seed can still prove is that the
    refusal is named: replacing it with a lowering error would be a regression
    this test is here to catch.
    """
    fast_fuzz._init_worker(0)
    for name, label in SEED_LANE_REFUSALS.items():
        seed = fuzz_targets.seed_for(name)
        outcome = fast_fuzz._run_case((0, seed.source, seed.name, seed.feature, ()))
        assert outcome.kind == "lane_refuses", f"{name}: {outcome.kind} {outcome.detail}"
        assert label.split(":")[-1] in outcome.detail, outcome.detail
        hits = set(outcome.hits.split("\x1f")) if outcome.hits else set()
        assert label not in hits, "the label is unreachable, not reached"


def test_a_seed_with_a_known_defect_stays_red_until_it_is_fixed() -> None:
    """The defect is pinned, not allowlisted: a fix has to wake this up.

    Nothing is pinned today; the loop stays so the next defect has a home that
    asserts the *wrong* answer instead of hiding it in an allowlist.
    """
    fast_fuzz._init_worker(0)
    for name, (label, wrong) in SEED_KNOWN_DEFECTS.items():
        seed = fuzz_targets.seed_for(name)
        outcome = fast_fuzz._run_case((0, seed.source, seed.name, seed.feature, ()))
        assert outcome.status == "candidate", (
            f"{name} now agrees -- {wrong} was fixed: move this seed back into "
            f"SEED_LABEL_CASES so {label} is credited again"
        )
        assert outcome.kind == "stdout_mismatch", outcome.kind
        assert "failed" in outcome.detail, outcome.detail


def _smoke_argv(tmp_path) -> list[str]:
    return [
        "--cases",
        "1",
        "--seconds",
        "1",
        "--workers",
        "1",
        "--artifacts",
        str(tmp_path),
        "--cache",
        str(tmp_path / "coverage.json"),
    ]


def test_a_gate_on_bugs_ignores_a_lead_no_replay_has_re_proved(
    tmp_path, monkeypatch, capsys
) -> None:
    """A sweep sees one host on one afternoon; that is not a verdict.

    `--fail-on-bugs` used to go red on any candidate, which is what a swapping
    laptop turned into 3195 red runs. It now asks the campaign page whether a
    replay re-proved the fingerprint, and `--fail-on-suspects` is the strict
    gate for a human who wants every lead to show up.
    """
    report = _report_with_bug("fn main() -> i64 {\n    7\n}\n", feature="smoke")
    monkeypatch.setattr(fast_fuzz, "run", lambda **kwargs: report)
    monkeypatch.setattr(
        fast_fuzz, "_write_artifacts", lambda *args, **kwargs: tmp_path / "report.md"
    )
    argv = _smoke_argv(tmp_path)
    assert fast_fuzz._main([*argv, "--fail-on-bugs"]) == 0
    assert fast_fuzz._main(argv) == 0
    assert fast_fuzz._main([*argv, "--fail-on-suspects"]) == 1
    # Called a suspect, not a bug: a campaign is a list of leads, and only a
    # replay turns one into a verdict.
    assert "distinct suspects: 1" in capsys.readouterr().out


def test_a_suspect_a_replay_confirmed_does_fail_the_gate(
    tmp_path, monkeypatch, capsys
) -> None:
    """The one status a gate may call a bug is the one a replay wrote."""
    report = _report_with_bug("fn main() -> i64 {\n    7\n}\n", feature="smoke")
    monkeypatch.setattr(fast_fuzz, "run", lambda **kwargs: report)
    monkeypatch.setattr(
        fast_fuzz, "_write_artifacts", lambda *args, **kwargs: tmp_path / "report.md"
    )
    page = tmp_path / "history.json"
    page.write_text(
        json.dumps({"schema": 3, "bugs": {"deadbeefcafe": {"status": "confirmed"}}}),
        encoding="utf-8",
    )
    assert fast_fuzz._main([*_smoke_argv(tmp_path), "--fail-on-bugs"]) == 0
    argv = [*_smoke_argv(tmp_path), "--fail-on-bugs", "--report", str(page)]
    assert fast_fuzz._main(argv) == 1
    assert "already confirmed by a replay" in capsys.readouterr().out


def test_a_bounded_run_still_reports_progress(tmp_path, monkeypatch, capsys) -> None:
    """An hour-long run with `--seconds 3600` must not be a silent screen.

    The progress line used to be gated on `deadline is None`, so exactly the
    runs long enough to need it — a timed hour, not an unbounded count — said
    nothing at all until the summary.
    """
    monkeypatch.setattr(fast_fuzz, "PROGRESS_SECONDS", 0.0)
    report = fast_fuzz.run(
        cases=4,
        seconds=600.0,
        workers=1,
        seed=1,
        allow_path=fast_fuzz.REPO / "tools" / "fuzz_allow.json",
        artifacts=tmp_path,
        cache_path=tmp_path / "coverage.json",
    )
    err = capsys.readouterr().err
    assert report.cases == 4
    assert "progress:" in err
    assert "s left" in err


def test_the_c_compile_and_the_c_run_are_two_budgets(monkeypatch) -> None:
    """A compile timeout must not be filed as a hang, nor the reverse.

    The two are different measurements with different clocks: `cc` on a cold
    cache needs a second, the binary it produces needs milliseconds. Folding
    both into `c99_hang` is what made a 50 000-case sweep on a swapping laptop
    report 3195 bugs.
    """
    fast_fuzz._init_worker(1)
    source = "fn main() -> i64 {\n    7\n}\n"
    module = fast_fuzz.driver.lower_text(source)
    base = fast_fuzz.Outcome(0, "agree", name="probe", feature="smoke")

    real = fast_fuzz.subprocess.run

    def time_out_at(call: int):
        calls = {"n": 0}

        def fake(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == call:
                raise fast_fuzz.subprocess.TimeoutExpired(cmd="x", timeout=1)
            return real(*args, **kwargs)

        return fake

    monkeypatch.setattr(fast_fuzz.subprocess, "run", time_out_at(1))
    compiled = fast_fuzz._maybe_c99(
        0, module, {"kind": "ok"}, base, source, "probe", "smoke", ()
    )
    assert compiled.status == "suspect", compiled
    assert compiled.suspect_lane == "c99_compile", compiled.suspect_lane

    monkeypatch.setattr(fast_fuzz.subprocess, "run", time_out_at(2))
    ran = fast_fuzz._maybe_c99(
        0, module, {"kind": "ok"}, base, source, "probe", "smoke", ()
    )
    assert ran.status == "suspect", ran
    assert ran.suspect_lane == "c99_run", ran.suspect_lane


def test_a_real_c_loop_is_only_a_bug_after_its_own_second_run(monkeypatch) -> None:
    """A C timeout earns its label from the re-run, not from the pool."""
    monkeypatch.setitem(
        fast_fuzz.fuzz_timeouts.LANES,
        "c99_run",
        fast_fuzz.fuzz_timeouts.Lane(floor=0.2, ceiling=0.2, kind="true_infinite_loop"),
    )
    suspect = fast_fuzz.Outcome(
        0,
        "suspect",
        "c99_run",
        "the C program did not finish in 2s",
        "deadbeef",
        "fn main() -> i64 {\n    loop { }\n    0\n}\n",
        "loop_forever",
        "control_flow",
        (),
        suspect_lane="c99_run",
    )
    monkeypatch.setattr(fast_fuzz.fuzz_timeouts, "swap_in_use", lambda *a, **k: False)
    verdicts = fast_fuzz._confirm_hangs([suspect])
    assert [item.status for item in verdicts] == ["candidate"], verdicts
    assert verdicts[0].kind == "true_infinite_loop", verdicts[0].kind


def test_a_c_that_finishes_on_its_second_run_is_cleared(monkeypatch) -> None:
    """The same program, alone, finishes: the timeout was the host."""
    monkeypatch.setattr(fast_fuzz.fuzz_timeouts, "swap_in_use", lambda *a, **k: False)
    suspect = fast_fuzz.Outcome(
        0,
        "suspect",
        "c99_run",
        "the C program did not finish in 2s",
        "deadbeef",
        "fn main() -> i64 {\n    96\n}\n",
        "probe",
        "smoke",
        (),
        suspect_lane="c99_run",
    )
    verdicts = fast_fuzz._confirm_hangs([suspect])
    assert [item.status for item in verdicts] == ["timeout_cleared"], verdicts


def test_a_cleared_timeout_blames_the_swap_when_the_host_was_paging(
    monkeypatch,
) -> None:
    """Cleared-for-a-reason and cleared-by-luck are different rows.

    The 8 GB Mac was at 3.4 GB of 4 GB swap when it produced the false bugs;
    naming that in the report is what tells the next reader to replay instead
    of filing.
    """
    monkeypatch.setattr(fast_fuzz.fuzz_timeouts, "swap_in_use", lambda *a, **k: True)
    verdicts = fast_fuzz._confirm_hangs([_suspect("fn main() -> i64 { 1 }\n")])
    assert [item.status for item in verdicts] == ["timeout_swap"], verdicts


def test_the_report_calls_them_suspects_and_names_the_paging(monkeypatch) -> None:
    """A campaign is a list of leads; the wording has to say so."""
    monkeypatch.setattr(fast_fuzz.fuzz_timeouts, "swap_in_use", lambda *a, **k: True)
    monkeypatch.setattr(fast_fuzz.fuzz_timeouts, "swap_fraction", lambda: 0.85)
    report = _report_with_bug("fn main() -> i64 {\n    7\n}\n")
    summary = report.summary()
    assert "distinct suspects: 1" in summary, summary
    assert "replay" in summary, summary
    assert "paging" in summary, summary
