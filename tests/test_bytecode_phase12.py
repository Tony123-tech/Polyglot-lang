"""The bytecode lane in the differential fuzz.

Phase 12 wires the seventh backend into ``tools/fast_fuzz.py`` as a third
opinion, and the four claims below are what make that wiring trustworthy:

* a program it cannot model is *skipped*, and the skip names the phase -- the
  backend's subset boundary is measured, never reported as a bug;
* a real disagreement is reported as this lane's own candidate, with the
  reference untouched and the detail carrying both stdout strings;
* a VM that loops is a deterministic ``budget_exceeded``, because a fuzzer must
  not decide a hang with a wall clock;
* its ``bc:*`` labels never enter the shared hit set; they are saved to that
  backend's own ledger, so the per-lane coverage comparison cannot be flattered
  by a label only this backend can reach.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from bytecode.fuzz import DEFAULT_STEP_LIMIT, compare
from tools import fast_fuzz, fuzz_oracles, fuzz_targets

REPO = Path(__file__).resolve().parent.parent

AGREES = 'fn main() -> i64 {\n    print(3);\n    5\n}\n'
SKIPPED = 'fn main() -> i64 {\n    print(1, 2);\n    0\n}\n'
FLOAT = 'fn main() -> i64 {\n    let x: f32 = 1.5;\n    x as i64\n}\n'
LOOPS = 'fn main() -> i64 {\n    let mut i = 0;\n    while i < 10 { i = i + 1; }\n    i\n}\n'


def test_an_agreeing_program_says_agree() -> None:
    # The expectation is what the reference lane printed *plus* the line its
    # returned value becomes: `main` returns 5 here, so it ends in "5\n".
    result = compare(AGREES, "3\n5\n")
    assert result.kind == "agree", result.detail
    assert result.agrees and not result.is_bug
    assert result.value == 5
    assert result.stdout == "3\n", "stdout is what was printed, not the answer"


def test_a_different_stdout_is_a_mismatch_that_quotes_both() -> None:
    result = compare(AGREES, "4\n5\n")
    assert result.kind == "stdout_mismatch"
    assert result.is_bug
    assert "reference='4\\n5\\n'" in result.detail
    assert "bytecode='3\\n5\\n'" in result.detail


def test_a_program_outside_the_subset_is_skipped_not_a_bug() -> None:
    for source in (SKIPPED, FLOAT):
        result = compare(source, "")
        assert result.skipped, result.kind
        assert not result.is_bug
        assert "unsupported by bytecode backend (phase " in result.detail
        assert result.phase.startswith("phase ")


def test_the_skip_names_the_phase_the_case_is_graded_against() -> None:
    from bytecode.vm import PHASE

    result = compare(SKIPPED, "")
    assert result.phase == PHASE


def test_a_loop_is_a_budget_verdict_and_not_a_timer() -> None:
    result = compare(LOOPS, "", step_limit=10)
    assert result.kind == "budget_exceeded", result.detail
    # The instruction count, not elapsed time: the same source with the default
    # budget finishes, so the verdict is a fact about the budget it was given.
    assert "step limit 10" in result.detail
    assert compare(LOOPS, "10\n").agrees


def test_a_source_that_does_not_lower_is_a_compile_crash() -> None:
    result = compare("fn main() -> i64 { 1 + }\n", "")
    assert result.kind == "compile_crash", result.kind
    assert result.is_bug


def test_a_comparison_carries_the_labels_it_reached() -> None:
    result = compare(AGREES, "3\n5\n")
    assert result.hits, "a running case has to report its labels"
    assert all(label.startswith("bc:") for label in result.hits)
    assert DEFAULT_STEP_LIMIT >= 10_000


def test_the_sample_is_off_until_it_is_asked_for(monkeypatch) -> None:
    """Off by default, and off means no work: the campaign pays nothing."""
    fast_fuzz._init_worker(0, 0)
    called: list[str] = []
    monkeypatch.setattr(
        "bytecode.fuzz.compare", lambda *a, **k: called.append("x") or compare(*a, **k)
    )
    base = fast_fuzz.Outcome(0, "agree")
    same = fast_fuzz._maybe_bytecode(
        0, AGREES, {"kind": "ok", "stdout": "3\n", "value": 5}, base,
        name="n", feature="f", mutations=(),
    )
    assert same is base
    assert not called


def test_a_sampled_agreeing_case_keeps_its_status_and_gains_a_verdict(monkeypatch) -> None:
    fast_fuzz._init_worker(0, 1)
    base = fast_fuzz.Outcome(0, "agree", hits="lr:EMethod")
    outcome = fast_fuzz._maybe_bytecode(
        0,
        AGREES,
        {"kind": "ok", "stdout": "3\n", "value": 5},
        base,
        name="n",
        feature="f",
        mutations=(),
    )
    assert outcome.status == "agree"
    assert outcome.bytecode is not None and outcome.bytecode["kind"] == "agree"
    assert outcome.bytecode_hits.startswith("bc:")
    # The shared hit string is untouched: `bc:` never rides along with it.
    assert "bc:" not in outcome.hits


def test_a_sampled_case_outside_the_subset_is_counted_not_blamed(monkeypatch) -> None:
    fast_fuzz._init_worker(0, 1)
    base = fast_fuzz.Outcome(0, "agree")
    outcome = fast_fuzz._maybe_bytecode(
        0, SKIPPED, {"kind": "ok", "stdout": "", "value": 0}, base,
        name="n", feature="f", mutations=(),
    )
    assert outcome.status == "bytecode_skipped"
    assert not outcome.fingerprint, "a skip is not a candidate"
    assert outcome.bytecode is not None and outcome.bytecode["kind"] == "skipped"


def test_a_disagreeing_case_becomes_a_candidate_with_both_sides() -> None:
    fast_fuzz._init_worker(0, 1)
    base = fast_fuzz.Outcome(0, "agree")
    outcome = fast_fuzz._maybe_bytecode(
        0, AGREES, {"kind": "ok", "stdout": "4\n", "value": 5}, base,
        name="n", feature="f", mutations=(),
    )
    assert outcome.status == "candidate"
    assert outcome.kind == "bytecode_stdout_mismatch"
    assert outcome.fingerprint == fast_fuzz._fingerprint(
        "bytecode_stdout_mismatch", "f", outcome.detail
    )
    assert outcome.reference["stdout"] == "4\n"
    assert outcome.lane["stdout"] == "3\n"


def test_the_report_keeps_bytecode_labels_out_of_the_shared_hits() -> None:
    report = fast_fuzz.Report()
    report.add(fast_fuzz.Outcome(0, "agree", hits="lr:EMethod"))
    report.absorb_hits("lr:EMethod")
    report.absorb_bytecode(
        fast_fuzz.Outcome(
            0, "agree", bytecode={"kind": "agree"}, bytecode_hits="bc:value:int\x1fbc:arith"
        )
    )
    assert report.hits == {"lr:EMethod"}
    assert report.bytecode_hits == {"bc:value:int", "bc:arith"}
    assert report.bytecode["agree"] == 1
    assert "bytecode: 1 sampled" in report.summary()


def test_the_ledger_is_that_backends_own_file(tmp_path, monkeypatch) -> None:
    path = tmp_path / "coverage-bytecode.json"
    monkeypatch.setattr(fast_fuzz, "BYTECODE_CACHE", path)
    report = fast_fuzz.Report()
    report.absorb_bytecode(
        fast_fuzz.Outcome(
            0, "agree", bytecode={"kind": "agree"}, bytecode_hits="bc:arith"
        )
    )
    line = fast_fuzz.save_bytecode_ledger(report)
    assert str(path) in line
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["targets"], "the ledger writes the target list it grades against"
    assert "bc:arith" in saved["hits"]
    assert saved["coverage"] > 0
    # A report with no samples writes nothing at all.
    assert fast_fuzz.save_bytecode_ledger(fast_fuzz.Report()) == ""


def test_the_oracle_path_asks_the_same_question(monkeypatch) -> None:
    """`fuzz_oracles.evaluate(bytecode=True)` is the corpus entry point."""
    verdict = fuzz_oracles.evaluate(0, AGREES, name="case", feature="corpus", bytecode=True)
    assert verdict.status == "agree", verdict.detail
    assert verdict.extra["bytecode"]["kind"] == "agree"
    assert verdict.extra["bytecode_hits"]
    assert not any(label.startswith("bc:") for label in verdict.hits), (
        "bc:* labels belong to the bytecode ledger, not the shared hit set"
    )


def test_the_oracle_path_counts_a_skip_without_failing_the_case() -> None:
    """The corpus entry point keeps the verdict a skip did not change."""
    verdict = fuzz_oracles.evaluate(
        0, SKIPPED, name="case", feature="corpus", bytecode=True
    )
    assert verdict.status == "agree", verdict.detail
    assert verdict.extra["bytecode"]["kind"] == "skipped"
    assert verdict.extra["bytecode"]["phase"].startswith("phase ")
    assert not verdict.is_bug


@pytest.mark.slow
def test_the_driver_samples_the_vm_on_a_run(monkeypatch) -> None:
    """One seed through the real `_run_case`, with sampling on."""
    fast_fuzz._init_worker(0, 1)
    seed = next(item for item in fuzz_targets.SEEDS if item.name == "surface")
    outcome = fast_fuzz._run_case((0, seed.source, seed.name, seed.feature, ()))
    assert outcome.status in {"agree", "bytecode_skipped"}, outcome.detail
    assert outcome.bytecode is not None
    assert outcome.bytecode["kind"] in {"agree", "skipped"}


def test_the_cli_campaign_reports_the_bytecode_lane(tmp_path) -> None:
    """The flag exists, it runs, and the run says what it sampled.

    A corpus of two programs is used instead of a campaign: the generated cases
    depend on the seed and the coverage weights, and a smoke test that only
    sometimes reaches an in-subset program would be a coin flip.
    """
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "a.poly").write_text(AGREES, encoding="utf-8")
    (corpus / "b.poly").write_text(LOOPS, encoding="utf-8")
    ledger = tmp_path / "coverage-bytecode.json"
    done = subprocess.run(
        [
            sys.executable,
            str(REPO / "tools" / "fast_fuzz.py"),
            "--corpus-dir",
            str(corpus),
            "--bytecode-every",
            "1",
            "--bytecode-cache",
            str(ledger),
            "--artifacts",
            str(tmp_path / "artifacts"),
            "--cache",
            str(tmp_path / "coverage.json"),
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    assert "bytecode: 2 sampled (agree=2)" in done.stdout, done.stdout[-1500:]
    saved = json.loads(ledger.read_text(encoding="utf-8"))
    assert "bc:return" in saved["hits"], "a program that ran has to leave labels"
    assert saved["coverage"] > 0
