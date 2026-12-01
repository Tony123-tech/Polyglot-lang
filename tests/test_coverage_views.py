"""Batch 31: coverage JSON/HTML views and stop-at-first-failure runs."""

from __future__ import annotations

import json
from pathlib import Path

from api.coverage import Coverage, render_html, to_json
from api.proptest import Case, run_cases
from tests.test_f1_cli import _run_cli

SOURCE = """#[test]
fn checks() -> i64 { helper() }
fn helper() -> i64 { 7 }
fn unused() -> i64 { 1 }
"""


def test_json_has_the_printed_numbers(tmp_path: Path) -> None:
    path = tmp_path / "cov.poly"
    path.write_text(SOURCE, encoding="utf-8")
    result = _run_cli("test", str(path), "--coverage", "--json")
    payload = json.loads(result.stdout)
    assert payload["covered"] == 2
    assert payload["total"] == 3
    assert payload["never"] == ["unused"]
    assert payload["unit"] == "function"


def test_html_is_a_standalone_page(tmp_path: Path) -> None:
    path = tmp_path / "cov.poly"
    path.write_text(SOURCE, encoding="utf-8")
    out = tmp_path / "coverage.html"
    result = _run_cli("test", str(path), "--coverage", "--html", "--out", str(out))
    assert result.returncode == 0
    assert out.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


def test_to_json_percent_is_rounded() -> None:
    payload = to_json(Coverage(total=3, called=["a", "b"], never=["c"], tests=1), "x")
    assert payload["percent"] == 66.7
    assert payload["called"] == ["a", "b"]


def test_render_html_escapes_nothing_unexpected() -> None:
    page = render_html(Coverage(total=1, called=["a"], never=[], tests=1), "x")
    assert "<li>a</li>" in page
    assert "1/1 functions" in page


def test_fail_fast_stops_after_the_first_failure() -> None:
    def boom(value: int) -> int:
        raise ValueError("boom")

    cases = [
        Case("boom", (1,), "boundary"),
        Case("boom", (2,), "boundary"),
        Case("boom", (3,), "boundary"),
    ]
    outcomes = run_cases({"boom": boom}, cases, {"boom": "i64"}, fail_fast=True)
    assert len(outcomes) == 1
    assert outcomes[0].status == "failed"
