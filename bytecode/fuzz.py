"""The bytecode backend's side of the differential fuzz.

``tools/fast_fuzz.py`` already asks two questions about a generated program:
does the shared lane agree with the reference, and -- sampled -- does a second
emitter read the same IR into the same stdout.  This module answers the third
question on the same terms:

    what does the bytecode VM make of the same source?

Two rules shape the answer, and both exist to keep a report honest.

* A program outside the phase subset is ``skipped``, never a bug.  The backend
  refuses exactly those by name (``BytecodeUnsupportedError``), so the boundary
  is measured rather than guessed: the skip count shrinks as phases land, and a
  construct that is claimed but not implemented shows up as the other kinds.
* A disagreement is this lane's own result.  It never replaces the reference,
  and its labels go to their own ledger (``bytecode.trace.DEFAULT_CACHE``), so
  a ``bc:*`` label can never inflate another lane's coverage.

The run is bounded by instruction count, not wall clock: a VM that loops is a
deterministic ``budget_exceeded``, which is the one thing a fuzzer must not
leave to a timer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .backend import compile_source
from .trace import Trace
from .vm import BytecodeUnsupportedError, VMError

#: Instructions a fuzz sample may execute before the case is a budget question.
#: The VM's own default is larger, because a real program is not a mutation of a
#: seed: a fuzzed loop that runs longer than this is a divergence worth seeing,
#: not a program worth finishing.
DEFAULT_STEP_LIMIT = 200_000

#: Kinds `compare` can return, in the order a report should read them.
KINDS = (
    "agree",
    "skipped",
    "stdout_mismatch",
    "runtime_crash",
    "compile_crash",
    "budget_exceeded",
)


@dataclass
class Comparison:
    """One program's verdict from the bytecode side."""

    kind: str
    detail: str = ""
    stdout: str = ""
    #: What ``main`` returned, so the caller can compare it the way it compares
    #: the reference's value.  ``None`` for a void entry point, which is also
    #: what it is on the other lanes.
    value: Any = None
    #: The labels this case reached.  They are the bytecode backend's own, so
    #: the caller must keep them out of any shared hit set.
    hits: tuple[str, ...] = ()
    #: The phase the refusal came from, when the case was skipped.
    phase: str = ""

    @property
    def agrees(self) -> bool:
        return self.kind == "agree"

    @property
    def skipped(self) -> bool:
        return self.kind == "skipped"

    @property
    def is_bug(self) -> bool:
        """Whether a run of this kind is evidence against the backend."""
        return self.kind in {"stdout_mismatch", "runtime_crash", "compile_crash"}

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "detail": self.detail,
            "phase": self.phase,
            "labels": len(self.hits),
        }


def compare(
    source: str,
    expected: str,
    *,
    entry: str = "main",
    step_limit: int = DEFAULT_STEP_LIMIT,
    trace: Trace | None = None,
) -> Comparison:
    """Lower, run and compare one program; never raise for a program's fault.

    ``expected`` is exactly what the reference lane printed for the same source,
    already including the newline a returned value contributes (the caller
    builds it the same way it builds the C99 comparison's expectation).
    """
    trace = Trace() if trace is None else trace
    chunks: list[str] = []
    try:
        namespace = compile_source(
            source, stdout=chunks.append, trace=trace, step_limit=step_limit
        )
    except BytecodeUnsupportedError as refused:
        return Comparison(
            "skipped",
            str(refused),
            hits=tuple(trace.hits),
            phase=refused.phase,
        )
    except Exception as error:  # noqa: BLE001 - here a crash is a verdict
        # A refusal the backend does not name is not a subset boundary: nothing
        # told us this construct was out of scope, so it is a candidate.
        return Comparison(
            "compile_crash",
            f"{type(error).__name__}: {error}",
            hits=tuple(trace.hits),
        )

    run_entry = namespace.get(entry)
    if not callable(run_entry):
        return Comparison(
            "compile_crash",
            f"no {entry}() entry point in the program",
            hits=tuple(trace.hits),
        )

    try:
        value = run_entry()
    except VMError as error:
        if "step limit" in str(error):
            return Comparison(
                "budget_exceeded",
                str(error),
                stdout="".join(chunks),
                hits=tuple(trace.hits),
            )
        return Comparison(
            "runtime_crash",
            f"VMError: {error}",
            stdout="".join(chunks),
            hits=tuple(trace.hits),
        )
    except Exception as error:  # noqa: BLE001 - a raise inside the VM is a verdict
        return Comparison(
            "runtime_crash",
            f"{type(error).__name__}: {error}",
            stdout="".join(chunks),
            hits=tuple(trace.hits),
        )

    stdout = "".join(chunks)
    # A returned value is compared the way the driver compares the reference's:
    # it becomes the last line, so `fn main() -> i64 { 10 }` has to answer
    # "10\n" and not look like a silent mismatch.  `stdout` stays what the
    # program printed, because that is the field a report quotes next to the
    # reference's printed output; the answered text is only for the comparison.
    answered = stdout if value is None else stdout + f"{value}\n"
    if answered != expected:
        return Comparison(
            "stdout_mismatch",
            f"reference={expected!r} bytecode={answered!r}",
            stdout=stdout,
            value=value,
            hits=tuple(trace.hits),
        )
    return Comparison("agree", stdout=stdout, value=value, hits=tuple(trace.hits))
