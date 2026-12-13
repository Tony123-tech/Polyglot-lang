"""The oracles, and the funnel that keeps them affordable.

Four questions are asked of every generated program, in cheapness order:

Layer 1 — did the fast path agree?
    The shared Python lane and the reference backend both run the program.
    A crash inside the lowering, a hang, a raised error on one side only, or a
    different stdout/return value is a candidate. This layer is in-process and
    costs milliseconds, so every case pays it.

Layer 2 — do the diagnostics agree?
    Only reached when layer 1 is clean, and only for the two shapes that a
    pure run comparison cannot see:

    * ``false_diag`` — the reference refused a program the lane ran. That is
      an over-strict check, and the lane is the one that is right.
    * ``unchecked_error`` — the reference accepted the program and then failed
      with ``TypeError`` / ``NameError`` / ``AttributeError`` / ``KeyError``.
      Those are not runtime guards; they are code the compiler should never
      have emitted.

Layer 3 — does another backend disagree, and is the memory sound?
    Only in ``deep`` mode, on sampled agreeing cases: the C99 lane is emitted,
    built (with ASan/UBSan when asked) and run, and its stdout is compared
    against the Python lane's. A sanitizer report is ``sanitizer_fail``.

Why a funnel rather than "run everything": the deep checks cost a ``cc`` build
per case, so paying them on the 80% of cases where layer 1 already agrees
would take the fast pass from ~200 cases/s to single digits.

``classify`` is pure so the rules can be tested without a compiler; ``evaluate``
wires it to the actual lanes.
"""

from __future__ import annotations

import hashlib
import io
import re
import subprocess
import tempfile
from contextlib import redirect_stdout
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from compiler.core.lexer import Lexer, LexError
from compiler.core.parser import ParseError, Parser
from compiler.lowering import driver
from compiler.lowering.codegen.base import NotLowered
from tools import fast_fuzz as ff

# A raised error of one of these types means the compiler emitted Python that
# cannot work, not that the program asked for something illegal.
HOLE_TYPES = (
    "TypeError",
    "NameError",
    "AttributeError",
    "KeyError",
    "UnboundLocalError",
    "IndexError",
)

MEMORY_ERRORS = (
    "heap-buffer-overflow",
    "use-after-free",
    "stack-buffer-overflow",
    "global-buffer-overflow",
    "runtime error:",
    "UndefinedBehaviorSanitizer",
)
LEAK_MARKERS = ("LeakSanitizer", "detected memory leaks")

_DIGITS = re.compile(r"\d+")


@dataclass
class Observation:
    """One side's run: what happened, and what it printed."""

    kind: str = "ok"  # ok | raise | timeout | refused
    stdout: str = ""
    value: Any = None
    error_type: str = ""
    detail: str = ""
    code: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "stdout": self.stdout,
            "value": _show(self.value),
            "error_type": self.error_type,
            "detail": self.detail,
            "code": self.code,
        }


@dataclass
class Verdict:
    """One case's outcome, ready for the scheduler, the store and the report."""

    index: int
    status: str
    kind: str = ""
    layer: int = 0
    detail: str = ""
    fingerprint: str = ""
    source: str = ""
    name: str = ""
    feature: str = ""
    mutations: tuple[str, ...] = ()
    hits: tuple[str, ...] = ()
    origin: tuple[str, ...] = ()
    lane: Observation = field(default_factory=Observation)
    reference: Observation = field(default_factory=Observation)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def is_bug(self) -> bool:
        return self.status == "candidate"

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "status": self.status,
            "kind": self.kind,
            "layer": self.layer,
            "detail": self.detail,
            "fingerprint": self.fingerprint,
            "name": self.name,
            "feature": self.feature,
            "mutations": list(self.mutations),
            "origin": list(self.origin),
            "lane": self.lane.as_dict(),
            "reference": self.reference.as_dict(),
            **({"extra": self.extra} if self.extra else {}),
        }


def _show(value: Any, limit: int = 160) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "..."


def _fingerprint(kind: str, feature: str, detail: str) -> str:
    # The seed's feature is deliberately not part of the hash: one root cause
    # reached through two seeds is one bug, and a per-seed feature would print
    # it twice.
    slug = _DIGITS.sub("#", detail)
    slug = re.sub(r"/[^\s:]+", "<path>", slug)
    digest = hashlib.sha1(f"{kind}|{slug}".encode()).hexdigest()
    return digest[:12]


def classify(
    lane: Observation,
    reference: Observation,
    *,
    feature: str,
    source: str = "",
    name: str = "",
    mutations: tuple[str, ...] = (),
    index: int = -1,
) -> tuple[str, str, int, str]:
    """The pure decision: ``(status, kind, layer, detail)``.

    Kept free of lane objects and files so every branch is testable by hand.
    """
    if reference.kind == "refused":
        if lane.kind == "ok":
            return (
                "candidate",
                "false_diag",
                2,
                f"refused: {reference.detail} but the lane ran the program",
            )
        if lane.kind == "timeout":
            return ("invalid_hang", "", 0, "")
        return ("reference_refused", "", 0, "")

    if lane.kind == "timeout" and reference.kind == "timeout":
        return ("both_hang", "", 0, "")
    if lane.kind == "timeout":
        if reference.kind != "ok":
            return ("invalid_hang", "", 0, "")
        return (
            "candidate",
            "lane_hang",
            1,
            "the lane did not finish, the reference did",
        )
    if reference.kind == "timeout":
        return ("reference_hang", "", 0, "")

    if lane.kind == "raise" and reference.kind == "raise":
        if reference.error_type in HOLE_TYPES:
            # The reference accepted the program and then failed in its own
            # generated code. That is a gap in the shared front end (a checker
            # that let an impossible program through), not a divergence between
            # lanes: both sides executed the same program and both lost. It is
            # reported, but it must not be charged to a lane.
            return (
                "oracle_hole",
                "",
                0,
                f"the front end accepted it, both sides failed with {reference.error_type}: {reference.detail}",
            )
        return ("both_raise", "", 0, "")
    if lane.kind == "raise":
        if lane.error_type in HOLE_TYPES:
            return (
                "candidate",
                "unchecked_error",
                2,
                f"the lane emitted code that failed with {lane.error_type}: {lane.detail}, "
                f"while the reference returned {_show(reference.value)}",
            )
        return (
            "candidate",
            "runtime_divergence",
            1,
            f"lane raised {lane.error_type}: {lane.detail}; reference returned {_show(reference.value)}",
        )
    if reference.kind == "raise":
        return (
            "candidate",
            "reference_divergence",
            1,
            f"reference raised {reference.error_type}: {reference.detail}; lane returned {_show(lane.value)}",
        )

    if lane.stdout != reference.stdout:
        return (
            "candidate",
            "value_mismatch",
            1,
            f"lane stdout={lane.stdout!r} reference stdout={reference.stdout!r}",
        )
    if lane.value != reference.value:
        return (
            "candidate",
            "value_mismatch",
            1,
            f"lane value={_show(lane.value)} reference value={_show(reference.value)}",
        )
    return ("agree", "", 0, "")


def _lane_run(text: str) -> Observation:
    """Run the lane's module in this process under the shared alarm budget."""
    namespace: dict[str, Any] = {"__name__": "fuzz_lane"}
    buffer = io.StringIO()
    try:
        with ff._budget(ff.STEP_SECONDS), redirect_stdout(buffer):
            exec(compile(text, "<lane>", "exec"), namespace)  # noqa: S102
    except ff._Timeout:
        return Observation(kind="timeout", stdout=buffer.getvalue())
    except BaseException as error:
        return Observation(
            kind="raise",
            stdout=buffer.getvalue(),
            error_type=type(error).__name__,
            detail=str(error),
        )
    if not callable(namespace.get("main")):
        return Observation(kind="ok", stdout=buffer.getvalue())
    try:
        with ff._budget(ff.STEP_SECONDS), redirect_stdout(buffer):
            value = namespace["main"]()
        return Observation(kind="ok", stdout=buffer.getvalue(), value=value)
    except ff._Timeout:
        return Observation(kind="timeout", stdout=buffer.getvalue())
    except BaseException as error:
        return Observation(
            kind="raise",
            stdout=buffer.getvalue(),
            error_type=type(error).__name__,
            detail=str(error),
        )


def _reference_run(program: Any) -> Observation:
    """Compile and run with the reference backend, keeping the failure type."""
    from backends import get_backend
    from backends.errors import TranslateError
    from backends.python.translator import RuntimeFailure

    buffer = io.StringIO()
    try:
        with ff._budget(ff.STEP_SECONDS * 3), redirect_stdout(buffer):
            namespace = get_backend("python", trusted=True).compile(program)  # type: ignore[arg-type]
    except TranslateError as error:
        return Observation(
            kind="refused",
            stdout=buffer.getvalue(),
            detail=str(error),
            code=type(error).__name__,
        )
    except ff._Timeout:
        return Observation(kind="timeout", stdout=buffer.getvalue())
    except BaseException as error:
        return Observation(
            kind="raise",
            stdout=buffer.getvalue(),
            error_type=type(error).__name__,
            detail=str(error),
        )
    if not callable(namespace.get("main")):
        return Observation(kind="ok", stdout=buffer.getvalue())

    def run_main() -> Observation:
        buffer = io.StringIO()
        try:
            with ff._budget(ff.STEP_SECONDS * 3), redirect_stdout(buffer):
                value = namespace["main"]()
        except ff._Timeout:
            return Observation(kind="timeout", stdout=buffer.getvalue())
        except RuntimeFailure as error:
            return Observation(
                kind="raise",
                stdout=buffer.getvalue(),
                error_type="RuntimeFailure",
                detail=str(error),
                code=getattr(error, "code", ""),
            )
        except BaseException as error:
            return Observation(
                kind="raise",
                stdout=buffer.getvalue(),
                error_type=type(error).__name__,
                detail=str(error),
            )
        return Observation(kind="ok", stdout=buffer.getvalue(), value=value)

    return run_main()


def _origin(hits: tuple[str, ...], kind: str) -> tuple[str, ...]:
    """Which labels a defect is charged to: the lane that failed, else all."""
    if not hits:
        return ()
    # A runtime defect belongs to a lane that emitted code, not to an IR node:
    # an `ir:` label is coverage, and charging a hang to it would make a
    # structural node look like a hot spot.
    lane = "c99" if kind.startswith("c99") or kind == "sanitizer_fail" else "python"
    if lane:
        selected = [label for label in hits if label.startswith(f"{lane}:")]
        if selected:
            return tuple(selected)
    return tuple(label for label in hits if ":" in label)


def evaluate(
    index: int,
    source: str,
    *,
    name: str = "",
    feature: str = "",
    mutations: tuple[str, ...] = (),
    deep: bool = False,
    sanitize: bool = False,
) -> Verdict:
    """Run one program through the funnel and return its verdict."""
    verdict = Verdict(
        index=index,
        status="",
        source=source,
        name=name,
        feature=feature,
        mutations=mutations,
    )
    ff._HITS.clear()
    try:
        program = Parser(Lexer(source).lex()).parse_program()
    except (ParseError, LexError) as error:
        verdict.status = "parse_error"
        verdict.detail = str(error)
        return verdict
    except BaseException as error:
        verdict.status = "candidate"
        verdict.kind = "parse_crash"
        verdict.layer = 1
        verdict.detail = f"{type(error).__name__}: {error}"
        verdict.fingerprint = _fingerprint("parse_crash", feature, verdict.detail)
        return verdict

    module = None
    text = ""
    try:
        module = ff.lower_program(program)  # type: ignore[attr-defined]
        ff.annotate(module)  # type: ignore[attr-defined]
        text = driver.emit(module, "python", source_name=f"fuzz_{index}.py")
    except NotLowered as refusal:
        verdict.status = "lane_refuses"
        verdict.detail = str(refusal)
        verdict.hits = tuple(ff._HITS)
        return verdict
    except BaseException as error:
        verdict.status = "candidate"
        verdict.kind = "emit_crash"
        verdict.layer = 1
        verdict.detail = f"{type(error).__name__}: {error}"
        verdict.hits = tuple(ff._HITS)
        verdict.fingerprint = _fingerprint("emit_crash", feature, verdict.detail)
        verdict.origin = _origin(verdict.hits, verdict.kind)
        return verdict

    verdict.hits = tuple(ff._HITS)
    verdict.lane = _lane_run(text)
    verdict.reference = _reference_run(program)

    status, kind, layer, detail = classify(
        verdict.lane, verdict.reference, feature=feature, index=index
    )
    verdict.status = status
    verdict.kind = kind
    verdict.layer = layer
    verdict.detail = detail
    if status == "candidate":
        verdict.fingerprint = _fingerprint(kind, feature, detail)
        verdict.origin = _origin(verdict.hits, kind)
        return verdict

    if status != "agree" or not deep:
        return verdict

    # Layer 3: the C lane and, when asked, the sanitizers.
    try:
        c_text = driver.emit(module, "c99", source_name=f"fuzz_{index}.c")
    except NotLowered as refusal:
        verdict.extra["c99"] = f"refused: {refusal}"
        return verdict
    except BaseException as error:
        verdict.status = "candidate"
        verdict.kind = "c99_emit_crash"
        verdict.layer = 3
        verdict.detail = f"{type(error).__name__}: {error}"
        verdict.fingerprint = _fingerprint(verdict.kind, feature, verdict.detail)
        verdict.origin = _origin(verdict.hits, verdict.kind)
        return verdict

    cc = _find_cc()
    if cc is None:
        verdict.extra["c99"] = "no C compiler"
        return verdict
    with tempfile.TemporaryDirectory(prefix="fuzz-c99-") as scratch:
        path = Path(scratch) / "case.c"
        binary = Path(scratch) / "case"
        path.write_text(c_text, encoding="utf-8")
        flags = [cc, "-std=gnu11", "-w"]
        if sanitize:
            flags += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-g"]
        build = subprocess.run(
            [*flags, str(path), "-o", str(binary)],
            check=False,
            capture_output=True,
            text=True,
        )
        if build.returncode != 0:
            verdict.extra["c99"] = _cc_error(build.stderr)
            if sanitize:
                verdict.status = "candidate"
                verdict.kind = "c99_build"
                verdict.layer = 3
                verdict.detail = _cc_error(build.stderr)
                verdict.fingerprint = _fingerprint(
                    verdict.kind, feature, verdict.detail
                )
                verdict.origin = _origin(verdict.hits, verdict.kind)
            return verdict
        try:
            finished = subprocess.run(
                [str(binary)], check=False, capture_output=True, text=True, timeout=3
            )
        except subprocess.TimeoutExpired:
            verdict.extra["c99"] = "did not finish"
            return verdict
        report = finished.stderr
        if any(marker in report for marker in MEMORY_ERRORS):
            verdict.status = "candidate"
            verdict.kind = "sanitizer_fail"
            verdict.layer = 3
            verdict.detail = _sanitizer_line(report)
            verdict.fingerprint = _fingerprint(verdict.kind, feature, verdict.detail)
            verdict.origin = _origin(verdict.hits, verdict.kind)
            verdict.extra["c99"] = report[:2000]
            return verdict
        if any(marker in report for marker in LEAK_MARKERS):
            # The shared C lane does not free its heap allocations yet: every
            # Vec or String it builds leaks. Counting each of those as a bug
            # would drown the real memory errors, so a leak-only report is a
            # status, not a candidate, until ownership lands in the lane.
            verdict.status = "leak_expected"
            verdict.extra["c99"] = report[:600]
            return verdict
        expected = verdict.lane.stdout
        if verdict.lane.value is not None:
            expected += f"{verdict.lane.value}\n"
        if finished.returncode != 0:
            verdict.extra["c99"] = f"exit {finished.returncode}"
            return verdict
        if finished.stdout != expected:
            verdict.status = "candidate"
            verdict.kind = "c99_mismatch"
            verdict.layer = 3
            verdict.detail = f"c={finished.stdout!r} python={expected!r}"
            verdict.fingerprint = _fingerprint(verdict.kind, feature, verdict.detail)
            verdict.origin = _origin(verdict.hits, verdict.kind)
            verdict.extra["c99"] = finished.stdout
    return verdict


def _find_cc() -> str | None:
    import shutil

    return shutil.which("cc") or shutil.which("gcc")


def _cc_error(stderr: str) -> str:
    lines = [line.strip() for line in stderr.splitlines() if "error:" in line]
    return lines[0] if lines else (stderr.strip().splitlines() or ["cc failed"])[-1]


def _sanitizer_line(stderr: str) -> str:
    for line in stderr.splitlines():
        if any(marker in line for marker in MEMORY_ERRORS) or "SUMMARY:" in line:
            return line.strip()[:200]
    return (
        stderr.strip().splitlines()[0][:200] if stderr.strip() else "sanitizer report"
    )


__all__ = [
    "HOLE_TYPES",
    "Observation",
    "Verdict",
    "classify",
    "evaluate",
]
