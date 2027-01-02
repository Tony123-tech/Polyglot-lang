"""Focused tests for the `tools.fuzz_parity.cli` front door."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tools.fuzz_parity import cli

pytestmark = pytest.mark.core_only


def test_smoke_cli_runs_the_real_oracle(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        cli, "generate", lambda seed, max_lines=30: "fn main() -> i64 { 1 }\n"
    )
    assert cli._main(["--smoke", "--seed", "0"]) == 0
    output = capsys.readouterr().out
    assert "smoke: 1 agree, 0 findings" in output


def test_smoke_cli_wires_feature_deep_and_sanitize(monkeypatch, capsys) -> None:
    calls: list[dict] = []

    def fake_evaluate(index, source, **kwargs):
        calls.append({"index": index, "source": source, **kwargs})
        return SimpleNamespace(status="agree")

    monkeypatch.setattr(cli, "generate", lambda seed, max_lines=30: "fn main() -> i64 { 0 }\n")
    monkeypatch.setattr(cli, "evaluate", fake_evaluate)
    assert (
        cli._main(
            [
                "--smoke",
                "--seed",
                "7",
                "--feature",
                "unit",
                "--deep",
                "--sanitize",
            ]
        )
        == 0
    )
    assert "smoke: 1 agree, 0 findings" in capsys.readouterr().out
    assert calls == [
        {
            "index": 7,
            "source": "fn main() -> i64 { 0 }\n",
            "name": "seed-7",
            "feature": "unit",
            "deep": True,
            "sanitize": True,
        }
    ]
