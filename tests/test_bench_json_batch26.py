"""Batch 26: `bench --json` reports medians without claiming a comparison."""

from __future__ import annotations

import json

from tests.test_f1_cli import _run_cli


def test_bench_json_lists_the_stages() -> None:
    result = _run_cli("bench", "--rounds", "1", "--json")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["rounds"] == 1
    names = [sample["name"] for sample in payload["samples"]]
    assert names == ["lex", "lex+parse", "lex+parse+translate", "compile+run"]
    assert all(sample["median_ms"] >= 0 for sample in payload["samples"])
