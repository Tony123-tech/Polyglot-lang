"""Tests for the new fuzz helper modules."""

from __future__ import annotations

from pathlib import Path

from tools import (
    fuzz_bisect,
    fuzz_ci,
    fuzz_corpus_tools,
    fuzz_html_report,
    fuzz_inspect,
    fuzz_issue_template,
    fuzz_plugins,
    fuzz_trend,
)
from tools.fast_fuzz import collect_labels_for_source


def test_collect_labels_for_source() -> None:
    src = "fn main() { let x = 1 + 2; print(x); }"
    labels = collect_labels_for_source(src)
    assert "ir:EBinary" in labels
    assert "ir:SLet" in labels


def test_fuzz_inspect_runs(tmp_path: Path, capsys) -> None:
    p = tmp_path / "s.poly"
    p.write_text("fn main() { let x = 1; print(x); }", encoding="utf-8")
    rc = fuzz_inspect.inspect(p)
    assert rc == 0
    out = capsys.readouterr().out
    assert "labels hit" in out


def test_html_report() -> None:
    cov = {
        "targets": ["ir:Node", "ir:Expr"],
        "hits": ["ir:Node"],
        "covered": 1,
        "total": 2,
    }
    doc = fuzz_html_report.render(cov, [], out=None)
    assert "<html" in doc
    assert "ir:Node" in doc


def test_corpus_tools() -> None:
    texts = ["fn main() {}\n", "fn   main()   {}"]
    deduped = fuzz_corpus_tools.semantic_dedup(texts)
    assert len(deduped) == 1
    assert fuzz_corpus_tools.priority_score({"a"}, {"a", "b"}) == 1
    meta = fuzz_corpus_tools.seed_metadata(Path("x.poly"), "origin", ["ir:Node"], True)
    assert meta["minimized"] is True


def test_plugins() -> None:
    class M:
        def mutate(self, s):
            return s + "//m"

    fuzz_plugins.register("mutator", M())
    out = fuzz_plugins.run_mutators("x")
    assert any("m" in r for r in out)


def test_issue_template() -> None:
    cand = {
        "fingerprint": "abc",
        "kind": "lane_refuses",
        "detail": "boom",
        "source": "fn main(){}",
        "replay": "cmd",
    }
    md = fuzz_issue_template.render(cand)
    assert "abc" in md
    assert "boom" in md


def test_trend() -> None:
    snaps = [{"timestamp": "t1", "covered": 1, "total": 2, "coverage": 0.5}]
    out = fuzz_trend.trend(snaps)
    assert "covered" in out
    assert "t1" in out


def test_bisect_signature() -> None:
    # just ensure callable
    assert callable(fuzz_bisect.bisect)


def test_ci_signature() -> None:
    assert callable(fuzz_ci.smoke)
    assert callable(fuzz_ci.nightly)
