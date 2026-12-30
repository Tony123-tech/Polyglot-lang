"""Coverage-label templates, bias, streaming and missing-case generation."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

from tools import (
    fast_fuzz,
    fuzz_cache,
    fuzz_corpus,
    fuzz_engines,
    fuzz_targets,
    fuzz_templates,
)


def test_every_discovered_label_has_a_template() -> None:
    targets = fuzz_cache.discover_targets(Path("."))
    missing = [label for label in targets if not fuzz_templates.template_for(label)]
    assert not missing, missing
    assert set(fuzz_templates.LABEL_TEMPLATES) == set(targets)


def test_every_template_parses() -> None:
    rejected = [
        label
        for label, source in fuzz_templates.LABEL_TEMPLATES.items()
        if fuzz_targets.parse_error(source)
    ]
    assert not rejected, rejected


def test_template_cli_prints_the_source(capsys) -> None:
    code = fast_fuzz._main(["--template-for", "python:expr_if", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["label"] == "python:expr_if"
    assert payload["source"].strip()
    assert fuzz_targets.parse_error(payload["source"]) == ""
    assert fast_fuzz._main(["--template-for", "nonesuch:label"]) == 1


def test_bias_grammar_duplicates_missing_alternatives() -> None:
    grammar = Path("tools/fuzz_grammar/PolyglotStmts.g4").read_text(encoding="utf-8")
    biased, applied = fuzz_engines.bias_grammar(
        grammar, ["python:expr_if", "c99:expr_match", "python:expr_while_let"]
    )
    assert applied["ifStmt"] >= 1
    assert applied["optionMatch"] >= 1
    assert applied["whileLetStmt"] >= 1
    assert biased != grammar
    assert biased.count("ifStmt") > grammar.count("ifStmt")
    unchanged, none = fuzz_engines.bias_grammar(grammar, [])
    assert unchanged == grammar and none == {}


def test_harvest_dedupes_identical_content(tmp_path) -> None:
    repo = tmp_path / "repo"
    source = "fn main() -> i64 {\n    0\n}\n"
    first = fuzz_corpus.harvest(repo, source, "one")
    second = fuzz_corpus.harvest(repo, source, "two")
    assert first == second
    kept = sorted(fuzz_corpus.corpus_dir(repo).glob("*.poly"))
    assert len(kept) == 1


def test_memory_helpers_suggest_low_worker_counts() -> None:
    assert fast_fuzz.suggest_workers(cpus=8, available_mb=2048) == 1
    assert fast_fuzz.suggest_workers(cpus=8, available_mb=6000) == 2
    assert fast_fuzz.suggest_workers(cpus=8, available_mb=32768) == 8
    warning = fast_fuzz.memory_warning(8, available_mb=2048)
    assert warning is not None and "--workers 1" in warning
    assert fast_fuzz.memory_warning(1, available_mb=2048) is not None


def test_iter_corpus_files_yields_each_poly(tmp_path) -> None:
    (tmp_path / "a.poly").write_text("fn main() -> i64 { 0 }\n", encoding="utf-8")
    (tmp_path / "b.poly").write_text("fn main() -> i64 { 1 }\n", encoding="utf-8")
    (tmp_path / "skip.txt").write_text("x", encoding="utf-8")
    found = sorted(path.name for path in fast_fuzz.iter_corpus_files(tmp_path))
    assert found == ["a.poly", "b.poly"]


def test_allow_rules_match_codes_regex_and_expiry() -> None:
    candidate = SimpleNamespace(
        feature="exception",
        fingerprint="abc123",
        detail="error[E014]: `?.` on a non-Option subject",
    )
    matches = fast_fuzz.Report._rule_matches
    assert matches({"codes": ["E014"]}, candidate)
    assert matches({"codes": ["non-Option"]}, candidate)
    assert matches({"regex": [r"E\d+"]}, candidate)
    assert matches({"regexes": r"non-Option"}, candidate)
    assert not matches({"codes": ["DeferStmt"]}, candidate)
    assert not matches({"expiry": "2000-01-01"}, candidate)
    assert matches({"expiry": "2999-01-01"}, candidate)


def test_instrument_ir_credits_ir_base_classes() -> None:
    fast_fuzz._init_worker(0)
    fast_fuzz._HITS.clear()
    from compiler.lowering import ir

    ir.SLet()
    assert {"ir:SLet", "ir:Stmt", "ir:Node"} <= fast_fuzz._HITS


def test_single_coverage_explains_a_missing_target(tmp_path, capsys) -> None:
    sample = tmp_path / "plain.poly"
    sample.write_text("fn main() -> i64 {\n    1\n}\n", encoding="utf-8")
    code = fast_fuzz.single_coverage(sample, expect_labels=("python:expr_if",))
    out = capsys.readouterr().out
    assert code == 1
    assert "missing expected label: python:expr_if" in out
    assert "hint:" in out


def test_single_coverage_reports_a_hit(tmp_path, capsys) -> None:
    sample = tmp_path / "if.poly"
    sample.write_text(
        "fn main() -> i64 {\n    if 1 > 0 { 2 } else { 3 }\n}\n",
        encoding="utf-8",
    )
    code = fast_fuzz.single_coverage(sample, expect_labels=("python:expr_if",))
    out = capsys.readouterr().out
    assert code == 0
    assert "hit expected label: python:expr_if" in out


def test_generate_missing_cases_writes_only_valid_samples(tmp_path, capsys) -> None:
    class _Guide:
        targets: ClassVar[list[str]] = ["python:expr_binary", "ir:Expr"]
        hits: ClassVar[list[str]] = []
        # A real `Guide` carries the counters a run is folded into. The stub
        # needs them now that the wrap templates let the generator reach a
        # label: without them `merge_hits` fails on the stub rather than on
        # anything the generator did.
        cases: ClassVar[int] = 0
        runs: ClassVar[int] = 0

        @property
        def uncovered(self):
            return list(self.targets)

    original_load = fast_fuzz.fuzz_cache.load
    fast_fuzz.fuzz_cache.load = lambda *args, **kwargs: _Guide()  # type: ignore[assignment]
    try:
        code = fast_fuzz.generate_missing_cases(
            cache_path=tmp_path / "coverage.json",
            output_dir=tmp_path / "corpus",
            quiet=False,
        )
    finally:
        fast_fuzz.fuzz_cache.load = original_load
    out = capsys.readouterr().out
    assert code == 0, out
    written = sorted((tmp_path / "corpus").glob("*.poly"))
    assert written
    for path in written:
        assert fuzz_targets.parse_error(path.read_text(encoding="utf-8")) == ""
    assert "invalid=" in out
