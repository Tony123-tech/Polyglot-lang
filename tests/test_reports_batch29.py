"""Batch 29: telemetry/timings/cache already share one reporting surface."""

from __future__ import annotations

import json

from tests.test_f1_cli import _run_cli


def test_sections_are_on_all_three_reports() -> None:
    for command in ("telemetry", "timings", "cache"):
        text = _run_cli(command, "--help").stdout
        for flag in ("--json", "--color", "--save-as", "--compare", "--section"):
            assert flag in text, (command, flag)


def test_timings_json_parses() -> None:
    result = _run_cli("timings", "--json")
    assert result.returncode == 0
    assert isinstance(json.loads(result.stdout), dict)
