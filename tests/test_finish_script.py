"""The finishing script reports a verdict, not an opinion."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from tools import finish
from tools.finish import GATES, main, pytest_counts, render, run_gates


@pytest.fixture(autouse=True)
def _clean_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    """The verdict also reads git; tests pin a clean worktree."""

    monkeypatch.setattr(
        finish,
        "_git",
        lambda worktree: (0, "") if worktree else (0, "05aaab4 guard\n"),
    )


def _runner(returncodes: dict[str, int] | None = None) -> object:
    codes = returncodes or {}

    def run(argv: Sequence[str]) -> tuple[int, str]:
        joined = " ".join(argv)
        for key, code in codes.items():
            if key in joined:
                return code, "boom"
        if "-m slow" in joined:
            return 0, "711 passed, 4 skipped in 74.65s"
        if "check_skips" in joined or "pytest" in joined:
            return 0, "4121 passed, 0 skipped in 401.62s"
        return 0, "ok"

    return run


def test_the_error_gate_is_pylint_errors_only() -> None:
    names = [name for name, _ in GATES]
    assert names.index("errors") == names.index("lint") + 1
    assert dict(GATES)["errors"][1:] == ["-m", "pylint", "-E", "."]


def test_every_list_of_gates_names_the_error_gate() -> None:
    # A gate the scripts and CI disagree about is the gate that goes red on main.
    root = Path(__file__).resolve().parents[1]
    recipe = next(
        line
        for line in (root / "Makefile").read_text().splitlines()
        if line.startswith("check:")
    )
    assert "lint-errors" in recipe
    assert "pylint -E ." in (root / ".github" / "workflows" / "ci.yml").read_text()


def test_the_linter_is_not_switched_off_in_configuration() -> None:
    # A repository-wide disable list is a policy nobody executes: if a class of
    # message is not wanted, the reason belongs in deferred-pylint.md, not here.
    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
    region = text.split("[tool.pylint", 1)[1].split("\n[tool.ruff]", 1)[0]
    settings = "\n".join(
        line for line in region.splitlines() if not line.lstrip().startswith("#")
    )
    assert "disable" not in settings
    assert "enable" not in settings


def test_counts_are_read_from_the_pytest_output() -> None:
    assert (
        pytest_counts("3679 passed, 90 skipped in 187.83s") == "3679 passed, 90 skipped"
    )
    assert pytest_counts("no tests ran") is None


def test_a_tally_in_another_gate_is_not_mistaken_for_a_test_run() -> None:
    # docs-sync prints the recorded slow baseline; that is not this run's tally.
    from tools.finish import GateResult

    result = GateResult(
        "docs-sync", 0, "docs-sync: baselines agree (658 passed, 3564 deselected)"
    )
    assert result.summary() == "exit 0 (docs-sync)"
    count = GateResult("tests", 0, "3686 passed, 90 skipped in 186.88s")
    assert count.summary() == "3686 passed, 90 skipped (tests)"


def test_green_report_names_the_head_and_the_counts(
    capsys: pytest.CaptureFixture[str],
) -> None:
    status = main([], runner=_runner())  # type: ignore[arg-type]
    printed = capsys.readouterr().out
    assert status == 0
    assert "GREEN" in printed
    assert 'reply "ok"' in printed
    assert "4121 passed, 0 skipped" in printed


def test_a_failing_gate_turns_the_verdict_red(
    capsys: pytest.CaptureFixture[str],
) -> None:
    status = main([], runner=_runner({"ruff check": 1}))  # type: ignore[arg-type]
    printed = capsys.readouterr().out
    assert status == 1
    assert "RED" in printed
    assert "FAIL lint" in printed


def test_an_uncommitted_path_turns_the_verdict_red(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        finish,
        "_git",
        lambda worktree: (0, " M api/cli.py\n") if worktree else (0, "05aaab4 guard\n"),
    )
    status = main([], runner=_runner())  # type: ignore[arg-type]
    printed = capsys.readouterr().out
    assert status == 1
    assert "RED" in printed
    assert "api/cli.py" in printed


def test_fast_mode_skips_the_slow_gate() -> None:
    assert len(run_gates(_runner(), fast=True)) == len(GATES)  # type: ignore[arg-type]
    assert len(run_gates(_runner(), fast=False)) == len(GATES) + 1  # type: ignore[arg-type]


def test_json_mode_is_one_object(capsys: pytest.CaptureFixture[str]) -> None:
    status = main(["--json"], runner=_runner())  # type: ignore[arg-type]
    payload = json.loads(capsys.readouterr().out)
    assert status == 0
    assert payload["green"] is True
    assert next(gate["name"] for gate in payload["gates"]) == "format"


def test_render_lists_every_gate() -> None:
    from tools.finish import Report

    report = Report(results=run_gates(_runner(), fast=True))  # type: ignore[arg-type]
    text = render(report)
    for name, _argv in GATES:
        assert name in text
