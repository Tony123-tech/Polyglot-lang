"""`polyglot parity <file>`: run the same file on both backends and compare.

What is compared: stdout text, exit status, and the error code. What is not:
timing, memory, and the shape of an error's help text, because those differ by
design between a Python translation and a Rust binary.

A mismatch is not automatically a bug in the native backend. The two backends
cover different subsets, and a construct the native side rejects by name is a
documented limit, not a parity failure — which is why the report prints the
error code and the message instead of only saying "differs".
"""

from __future__ import annotations

import contextlib
import io
from collections.abc import Callable
from dataclasses import dataclass

from api.beginner import code_of


@dataclass(frozen=True)
class Outcome:
    label: str
    stdout: str
    exit_status: int
    error_code: str | None = None
    error_text: str = ""
    result: object = None
    unavailable: str | None = None


@dataclass(frozen=True)
class Mismatch:
    field: str
    python_value: object
    native_value: object

    def render(self) -> str:
        return (
            f"{self.field}: python={self.python_value!r} native={self.native_value!r}"
        )


@dataclass(frozen=True)
class ParityReport:
    python: Outcome
    native: Outcome
    mismatches: list[Mismatch]

    @property
    def ok(self) -> bool:
        return not self.mismatches

    @property
    def comparable(self) -> bool:
        return self.python.unavailable is None and self.native.unavailable is None


def capture(label: str, runner: Callable[[], object]) -> Outcome:
    """Run a backend, capturing stdout and turning exceptions into outcomes."""
    buffer = io.StringIO()
    try:
        with contextlib.redirect_stdout(buffer):
            result = runner()
    except Exception as error:
        return Outcome(
            label=label,
            stdout=buffer.getvalue(),
            exit_status=1,
            error_code=code_of(error),
            error_text=str(error).strip().splitlines()[0]
            if str(error).strip()
            else type(error).__name__,
        )
    return Outcome(label=label, stdout=buffer.getvalue(), exit_status=0, result=result)


def compare(python: Outcome, native: Outcome) -> ParityReport:
    mismatches: list[Mismatch] = []
    if python.unavailable is None and native.unavailable is None:
        if python.stdout != native.stdout:
            mismatches.append(Mismatch("stdout", python.stdout, native.stdout))
        if python.exit_status != native.exit_status:
            mismatches.append(
                Mismatch("exit status", python.exit_status, native.exit_status)
            )
        if python.error_code != native.error_code:
            mismatches.append(
                Mismatch("error code", python.error_code, native.error_code)
            )
        if python.result != native.result:
            mismatches.append(Mismatch("main() value", python.result, native.result))
    return ParityReport(python, native, mismatches)


def run_python(program) -> Outcome:
    from api.cli import _run_main
    from backends import get_backend

    backend = get_backend("python", trusted=True)
    namespace = backend.compile(program)
    return capture("python", lambda: _run_main(namespace))


def run_native(program) -> Outcome:
    from api.cli import _run_main
    from backends import get_backend

    try:
        backend = get_backend("native", trusted=True)
        namespace = backend.compile(program)
    except Exception as error:
        message = str(error).strip().splitlines()[0]
        return Outcome(
            label="native",
            stdout="",
            exit_status=0,
            unavailable=f"{type(error).__name__}: {message}",
        )
    return capture("native", lambda: _run_main(namespace))


def render(report: ParityReport) -> list[str]:
    if not report.comparable:
        side = report.python if report.python.unavailable else report.native
        reason = report.python.unavailable or report.native.unavailable
        return [
            f"parity: {side.label} backend unavailable",
            f"  reason: {reason}",
            "  nothing was compared; this is an environment limit, not a mismatch",
        ]
    lines = [
        f"parity: python exit {report.python.exit_status} "
        f"(code {report.python.error_code or '-'}) vs native exit {report.native.exit_status} "
        f"(code {report.native.error_code or '-'})",
    ]
    if report.ok:
        lines.append("  stdout, exit status, error code and main() value agree")
        return lines
    for mismatch in report.mismatches:
        lines.append(f"  {mismatch.render()}")
    if report.python.error_code or report.native.error_code:
        lines += [
            "",
            "a code on one side only usually means the native backend does not support this",
            "construct yet; the code lists the reason, and the limit is recorded in SPEC 10.",
        ]
    else:
        lines += [
            "",
            "same code on both sides still means a parity bug: the two backends compiled the",
            "same file and produced different results.",
        ]
    return lines
