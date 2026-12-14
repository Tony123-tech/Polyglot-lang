"""Post-run triage: prove the fingerprint, then reduce without fuzz budget."""

from __future__ import annotations

import json
from types import SimpleNamespace

from tools import fuzz_driver, fuzz_oracles, fuzz_triage


def test_minimize_reuses_the_case_feature_and_sanitizer(monkeypatch):
    seen: list[dict] = []

    def fake_evaluate(_index, _source, **kwargs):
        seen.append(kwargs)
        return SimpleNamespace(fingerprint="fp")

    monkeypatch.setattr(fuzz_oracles, "evaluate", fake_evaluate)
    fuzz_driver._minimize(
        "fn main() { 1 }",
        "fp",
        deep=True,
        attempts=4,
        feature="units",
        sanitize=True,
    )
    assert seen
    assert all(call["feature"] == "units" for call in seen)
    assert all(call["sanitize"] is True for call in seen)


def test_triage_reduces_and_records_a_case(tmp_path, monkeypatch):
    case = tmp_path / "cases" / "candidate_fp"
    case.mkdir(parents=True)
    source = "fn main() -> i64 { 1 + 2 }\n"
    (case / "source.poly").write_text(source, encoding="utf-8")
    (case / "manifest.json").write_text(
        json.dumps(
            {
                "fingerprint": "fp",
                "kind": "c99_mismatch",
                "status": "candidate",
                "layer": 2,
                "detail": "values differ",
                "seed": "int_math",
                "feature": "math",
                "index": 7,
                "mutations": [],
                "compiler_hash": "h",
                "targets_hash": "t",
                "run": 1,
                "deep": True,
                "sanitize": False,
                "origin": [],
                "extra": {},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        fuzz_oracles,
        "evaluate",
        lambda *_a, **_k: SimpleNamespace(fingerprint="fp", status="candidate"),
    )
    monkeypatch.setattr(
        fuzz_driver,
        "_minimize",
        lambda _source, _fp, **_kwargs: "fn main() -> i64 { 0 }\n",
    )

    result = fuzz_triage.triage(
        case,
        attempts=10,
        force_deep=False,
        force_sanitize=False,
    )
    assert result["status"] == "reduced"
    assert (case / "minimized.poly").read_text(encoding="utf-8").startswith("fn main")
    manifest = json.loads((case / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["minimized"] is True
    assert manifest["minimized_fingerprint"] == "fp"
