"""Say whether the work is finished, in one command.

The script runs the gates a tranche has to pass, in the order that fails
fastest, and prints one line per gate followed by a verdict:

    ruff format --check
    ruff check
    pylint -E
    python tools/check_docs_sync.py
    python tools/lint_docs.py
    pytest -q
    pytest -q -m slow

It never writes to the repository.  The verdict is green only when every gate
exited 0 *and* the worktree is clean, so a forgotten file cannot be reported as
finished work.  ``--fast`` skips the slow suite; ``--json`` prints one object
for a caller.

Usage:

    python tools/finish.py
    python tools/finish.py --fast
    python tools/finish.py --json
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

Gate = tuple[str, list[str]]

GATES: tuple[Gate, ...] = (
    ("format", [sys.executable, "-m", "ruff", "format", "--check", "."]),
    ("lint", [sys.executable, "-m", "ruff", "check", "."]),
    # Errors and fatals only: the classes ruff's pyflakes half cannot see in
    # code that resolves symbols at run time. See pyproject's [tool.pylint.main].
    ("errors", [sys.executable, "-m", "pylint", "-E", "."]),
    ("docs-sync", [sys.executable, "tools/check_docs_sync.py"]),
    ("docs-lint", [sys.executable, "tools/lint_docs.py"]),
    # Translations beside their source: fingerprint, heading skeleton, links.
    # Cheap (four files of regex), so it sits before the test suite.
    ("md-i18n", [sys.executable, "tools/md_i18n.py", "--check"]),
    ("tests", [sys.executable, "tools/check_skips.py"]),
)

SLOW_GATE: Gate = (
    "tests-slow",
    [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-m",
        "slow and not jit and not integration",
    ],
)

Runner = Callable[[Sequence[str]], tuple[int, str]]


@dataclass
class GateResult:
    name: str
    returncode: int
    output: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def summary(self) -> str:
        """The one line worth keeping from a pytest run, else the exit code."""
        counts = pytest_counts(self.output) if self.name.startswith("tests") else None
        if counts is not None:
            return f"{counts} ({self.name})"
        return f"exit {self.returncode} ({self.name})"


@dataclass
class Report:
    results: list[GateResult] = field(default_factory=list)
    worktree: list[str] = field(default_factory=list)
    head: str = ""

    @property
    def green(self) -> bool:
        return all(result.ok for result in self.results) and not self.worktree


_PYTEST_COUNTS = re.compile(r"(\d+ passed(?:, \d+ skipped|, \d+ deselected)*)")


def pytest_counts(output: str) -> str | None:
    """Return the pytest tally line, or None when the output has none."""
    matches = _PYTEST_COUNTS.findall(output)
    return matches[-1] if matches else None


def default_runner(argv: Sequence[str]) -> tuple[int, str]:
    completed = subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.returncode, completed.stdout + completed.stderr


def _git(worktree: bool) -> tuple[int, str]:
    argv = (
        ["git", "status", "--short"]
        if worktree
        else ["git", "log", "-1", "--format=%h %s"]
    )
    completed = subprocess.run(argv, capture_output=True, text=True, check=False)
    return completed.returncode, completed.stdout + completed.stderr


def run_gates(runner: Runner, *, fast: bool = False) -> list[GateResult]:
    gates = GATES if fast else (*GATES, SLOW_GATE)
    return [GateResult(name, *runner(argv)) for name, argv in gates]


def build_report(
    runner: Runner,
    *,
    fast: bool = False,
    git: Callable[[bool], tuple[int, str]] | None = None,
) -> Report:
    reader = _git if git is None else git
    report = Report(results=run_gates(runner, fast=fast))
    _, status = reader(True)
    report.worktree = [line for line in status.splitlines() if line.strip()]
    _, head = reader(False)
    report.head = head.strip().splitlines()[0] if head.strip() else ""
    return report


def render(report: Report) -> str:
    lines = []
    for result in report.results:
        mark = "ok  " if result.ok else "FAIL"
        lines.append(f"{mark} {result.name:<10} {result.summary()}")
    if report.worktree:
        lines.append(f"FAIL worktree   {len(report.worktree)} path(s) not committed")
        lines.extend(f"     {path}" for path in report.worktree[:10])
    else:
        lines.append("ok   worktree   clean")
    if report.head:
        lines.append(f"     head       {report.head}")
    verdict = (
        'GREEN — hand over and reply "ok" in the chat to continue.'
        if report.green
        else "RED — fix the failing gate before calling this finished."
    )
    lines.append(f"VERDICT: {verdict}")
    return "\n".join(lines)


def as_json(report: Report) -> str:
    return json.dumps(
        {
            "green": report.green,
            "head": report.head,
            "worktree": report.worktree,
            "gates": [
                {
                    "name": result.name,
                    "ok": result.ok,
                    "returncode": result.returncode,
                    "summary": result.summary(),
                }
                for result in report.results
            ],
        },
        indent=2,
    )


def main(argv: Sequence[str] | None = None, runner: Runner = default_runner) -> int:
    parser = argparse.ArgumentParser(
        description="Run the finishing gates and print a verdict.",
    )
    parser.add_argument(
        "--fast",
        action="store_true",
        help="skip the slow suite",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print one object instead of the report",
    )
    args = parser.parse_args(argv)
    report = build_report(runner, fast=args.fast)
    print(as_json(report) if args.json else render(report))
    return 0 if report.green else 1


if __name__ == "__main__":
    raise SystemExit(main())
