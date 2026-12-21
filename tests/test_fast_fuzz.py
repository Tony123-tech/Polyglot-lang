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
    assert outcome.status == "both_refuse", outcome.status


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
