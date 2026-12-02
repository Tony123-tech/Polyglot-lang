"""Batch 29: `bench --iterations/--warmup/--profile/--compare`."""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.test_f1_cli import _run_cli


def test_iterations_is_an_alias_for_rounds() -> None:
    result = _run_cli("bench", "--iterations", "2", "--json")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["rounds"] == 2


def test_warmup_runs_are_discarded_and_reported() -> None:
    result = _run_cli("bench", "--rounds", "1", "--warmup", "2", "--json")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["warmup"] == 2
    assert payload["rounds"] == 1
    human = _run_cli("bench", "--rounds", "1", "--warmup", "2")
    assert "2 warm-up run(s) discarded" in human.stdout


def test_negative_warmup_is_refused() -> None:
    result = _run_cli("bench", "--rounds", "1", "--warmup", "-1")
    assert result.returncode == 2
    assert "--warmup must not be negative" in result.stderr


def test_profile_prints_program_hotspots() -> None:
    result = _run_cli("bench", "--rounds", "1", "--profile")
    assert result.returncode == 0, result.stderr
    assert "hotspots: program functions only" in result.stdout
    assert "fib" in result.stdout


def test_compare_reads_a_previous_json_file(tmp_path: Path) -> None:
    baseline = tmp_path / "base.json"
    baseline.write_text(
        json.dumps(
            {
                "rounds": 1,
                "samples": [
                    {"name": "lex", "median_ms": 1.0},
                    {"name": "compile+run", "median_ms": 2.0},
                ],
            }
        ),
        encoding="utf-8",
    )
    result = _run_cli("bench", "--rounds", "1", "--compare", str(baseline))
    assert result.returncode == 0, result.stderr
    assert "bench compare against" in result.stdout
    assert "baseline ms" in result.stdout
    assert re.search(r"\d+\.\d\dx", result.stdout) is not None
    assert "a ratio between two runs is a hint, not a verdict" in result.stdout


def test_compare_with_a_missing_file_is_an_error(tmp_path: Path) -> None:
    result = _run_cli(
        "bench", "--rounds", "1", "--compare", str(tmp_path / "nope.json")
    )
    assert result.returncode == 2
    assert "cannot read baseline" in result.stderr
