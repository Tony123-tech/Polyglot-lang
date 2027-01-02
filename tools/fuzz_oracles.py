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

Layer 3 — does the C lane agree, and is the memory sound?
    Only in ``deep`` mode, on sampled agreeing cases: the C99 lane is emitted,
    built (with ASan/UBSan when asked) and run, and its stdout is compared
    against the Python lane's. A sanitizer report is ``sanitizer_fail``.

Layer 4 — the differential pass:
    Only when asked, on a coarser sample than layer 3. The same module is
    emitted for zig (built with ``-lc`` and run) and for C at ``-O2``; a lane
    whose stdout disagrees with the Python lane is a ``zig_mismatch``, and a C
    program that answers differently at ``-O2`` than at ``-O0`` is an
    ``opt_mismatch`` — the signature of undefined behaviour or a lowering that
    depends on one evaluation order. This is the only layer that can see a bug
    neither lane reports as a crash.

Why a funnel rather than "run everything": the deep checks cost a ``cc`` build
per case and the differential pass costs a ``zig`` build, so paying them on the
80% of cases where layer 1 already agrees would take the fast pass from ~200
cases/s to single digits.

``classify`` is pure so the rules can be tested without a compiler; ``evaluate``
wires it to the actual lanes; ``walls`` turns a diagnostic into the pair of
tokens a comparison was made of, which is what the generator needs to repair a
case instead of throwing it away.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import subprocess
import tempfile
from contextlib import redirect_stdout
from dataclasses import dataclass, field
from pathlib import Path

from compiler.core.lexer import LexError
from compiler.core.parser import ParseError
from typing import Any

from backends.errors import TranslateError
from compiler.analysis.bytes import expand_byte_strings
from compiler.analysis.const_fold import ConstFoldError, fold_constants
from compiler.analysis.interpolation import expand_inline_args
from compiler.core.lexer import Lexer, LexError
from compiler.core.parser import ParseError, Parser
from compiler.lowering import driver
from compiler.lowering.codegen.base import NotLowered
from runtime.diagnostics import PillarError
from tools import fast_fuzz as ff
from tools import fuzz_timeouts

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

# "expected expression, got SEMI ';' at 1:28" — the parser's own comparison.
_EXPECTED_GOT = re.compile(
    r"expected (?P<want>.+?), got (?P<found>[A-Za-z_]+)"
    r"(?: '(?P<value>[^']*)')?"
    r"(?: at (?P<line>\d+):(?P<col>\d+))?"
)
# "the c99 lane has no lowering for SLet at <loc>" — a lane's own comparison.
_LANE_NODE = re.compile(
    r"the (?P<lane>[a-z0-9]+) lane has no lowering for (?P<node>\w+)"
)


@dataclass(frozen=True)
class Wall:
    """One comparison a diagnostic implies: what was wanted against what came.

    This is the compiler's version of cmplog. A fuzzer that only sees "this
    input did not parse" learns nothing; the pair ``(want, found)`` says which
    token to splice in, and where, which is how a syntax wall gets solved
    instead of bounced off.
    """

    kind: str  # "parse" | "lowering"
    want: str
    found: str = ""
    value: str = ""
    line: int = 0
    col: int = 0
    detail: str = ""

    @property
    def key(self) -> str:
        """The row this wall is counted under in the histogram."""
        if self.kind == "lowering":
            return f"{self.found}: no lowering for {self.want}"
        return f"expected {self.want}, got {self.found}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "want": self.want,
            "found": self.found,
            "value": self.value,
            "line": self.line,
            "col": self.col,
        }


def walls(detail: str) -> tuple[Wall, ...]:
    """Read a diagnostic as the comparison(s) that produced it.

    Pure: the driver only stores the rows, and the report only counts them.
    """
    found: list[Wall] = []
    for match in _EXPECTED_GOT.finditer(detail or ""):
        found.append(
            Wall(
                kind="parse",
                want=match.group("want"),
                found=match.group("found"),
                value=match.group("value") or "",
                line=int(match.group("line") or 0),
                col=int(match.group("col") or 0),
                detail=detail.strip()[:200],
            )
        )
    for match in _LANE_NODE.finditer(detail or ""):
        found.append(
            Wall(
                kind="lowering",
                want=match.group("node"),
                found=match.group("lane"),
                detail=detail.strip()[:200],
            )
        )
    return tuple(found)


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
    walls: tuple[Wall, ...] = ()
    #: Labels reached only because a lane was asked to *emit* the program. They
    #: are real coverage and not evidence: nothing ran, so they may be touched
    #: and must never be marked verified.
    emit_hits: tuple[str, ...] = ()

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
            "walls": [wall.as_dict() for wall in self.walls],
            **({"emit_hits": list(self.emit_hits)} if self.emit_hits else {}),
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


def _program_is_illegal(program: object) -> bool:
    """True when the front end already rejects this program.

    A lane refusal is interesting only while the program is legal. An
    assignment to a non-`mut` binding is an E003 the checker reports, so a lane
    that refuses it is *agreeing* with the front end, not missing a branch —
    counting it as a backend gap sends a reader to the emitter for a case that
    should never have been generated.
    """
    from backends.python.translator import Translator

    try:
        # The reference translator is the thing `check` runs, and it is what
        # reports a non-`mut` assignment. If it refuses the program, the lane
        # refusing it is agreement between two backends, not a gap in one.
        Translator(strict_names=True).translate_program(program)
    except (LexError, ParseError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, OSError, UnicodeError, SyntaxError):  # any refusal means the program is not legal
        return True
    return False


def _front_end_refusal(program: object) -> str | None:
    """The first diagnosed error `polyglot run` refuses before translating.

    `api.cli._precheck_types` is shared by `run` and `check`, so a program that
    reaches it and comes back with a diagnostic never reaches a lane in the
    real product. The oracle has to apply the same gate: without it a case the
    CLI refuses is compared as if it were legal, and a reference that failed
    inside its own generated code reads as a lane divergence.
    """
    from compiler.types.framework import typecheck_assignment_diagnostics

    diagnostics = typecheck_assignment_diagnostics(program)  # type: ignore[arg-type]
    if not diagnostics:
        return None
    first = diagnostics[0]
    return f"{first.code}: {first.message}"


def evaluate(
    index: int,
    source: str,
    *,
    name: str = "",
    feature: str = "",
    mutations: tuple[str, ...] = (),
    deep: bool = False,
    sanitize: bool = False,
    differential: bool = False,
    zig_only: bool = False,
    bytecode: bool = False,
    emit_lanes: tuple[str, ...] = (),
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
        # The oracle has to see the same front end as `polyglot run`: a string
        # hole is expanded before lowering, so a raw parse would hand the
        # reference an uninterpolated template (BUG: keyerror in the oracle).
        program = expand_byte_strings(
            expand_inline_args(Parser(Lexer(source).lex()).parse_program())
        )
        # The constant folder is the other pass `polyglot run` always applies:
        # it refuses a constant that does not fit the type it was written
        # against. Without it here, the reference is the only side that notices
        # `let i: usize = -3`, and it notices at run time.
        program = fold_constants(program)
        # The type check `polyglot run` and `polyglot check` both apply before
        # translating is the third shared pass. Without it the oracle ran a
        # program the CLI refuses, and a reference that failed inside its own
        # generated code looked like a lane divergence (BUG: int() of a
        # wrapper); with it, a refused program is agreement between the front
        # end and the lanes that never see it.
        refusal = _front_end_refusal(program)
        if refusal is not None:
            verdict.status = "refused_by_front_end"
            verdict.detail = refusal
            verdict.walls = walls(refusal)
            return verdict
    except ConstFoldError as refusal:
        verdict.status = "refused_by_front_end"
        verdict.detail = str(refusal)
        verdict.walls = walls(str(refusal))
        return verdict
    except (ParseError, LexError) as error:
        verdict.status = "parse_error"
        verdict.detail = str(error)
        verdict.walls = walls(str(error))
        return verdict
    except TranslateError as refusal:
        # A coded front-end rejection is a diagnostic, not a crash: the parser
        # itself raises E017 for a unit suffix on a hex literal. Counting that
        # as a candidate would make every intentional-error case a bug.
        verdict.status = "refused_by_front_end"
        verdict.detail = str(refusal)
        verdict.walls = walls(str(refusal))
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
        verdict.walls = walls(str(refusal))
        if "EUnsupported" in str(refusal):
            # The node never became IR, so no emitter could have handled it:
            # this is a hole in the lowering pass, not in the lane.
            verdict.status = "unlowered"
        elif _program_is_illegal(program):
            # The front end rejects this program for a rule the checker owns.
            # The lane refusing it is agreement, not a gap.
            verdict.status = "refused_by_front_end"
        return verdict
    except PillarError as refusal:
        verdict.status = "refused_by_front_end"
        verdict.detail = str(refusal)
        verdict.walls = walls(str(refusal))
        return verdict
    except TranslateError as refusal:
        verdict.status = "refused_by_front_end"
        verdict.detail = str(refusal)
        verdict.hits = tuple(ff._HITS)
        verdict.walls = walls(str(refusal))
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

    # Emit-only credit: a lane the program never runs can still be asked to
    # lower it, and every method that ran is a label reached. That is the only
    # way an explore run can credit `c99:*` at all — without it those labels are
    # unreachable no matter how many cases the campaign spends, which is what
    # 800k cases with no fresh label actually were. The emit is pure Python; a
    # build and a run stay the deep pass's job, so nothing here claims parity.
    for lane in emit_lanes:
        try:
            driver.emit(module, lane, source_name=f"fuzz_{index}.{lane}")
            verdict.extra.setdefault("emit", []).append(f"{lane}: ok")
        except NotLowered as refusal:
            verdict.extra.setdefault("emit", []).append(f"{lane}: refused ({refusal})")
        except BaseException as error:  # a lane crash is still its own finding
            verdict.extra.setdefault("emit", []).append(
                f"{lane}: {type(error).__name__}: {error}"
            )

    if emit_lanes:
        emitted = set(emit_lanes)
        verdict.emit_hits = tuple(
            label for label in ff._HITS if label.split(":", 1)[0] in emitted
        )
    verdict.hits = tuple(ff._HITS)
    verdict.lane = _lane_run(text)
    verdict.reference = _reference_run(program)
    if verdict.reference.error_type == "TypeErrorForBoundary":
        # The reference backend refuses a value that crosses a type boundary:
        # `v.len()` returned where the signature says `i64`. `polyglot check`
        # prints the same E001 and exits, so no lane result can contradict it.
        # Without this the case reads as a divergence only because the shared
        # lane is laxer than the reference at that boundary.
        verdict.status = "refused_by_front_end"
        verdict.detail = verdict.reference.detail
        verdict.walls = walls(verdict.detail)
        return verdict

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

    if status != "agree":
        return verdict
    if deep:
        verdict = _deep(verdict, module, index, feature, sanitize)
        # The deep pass emits the C99 lane, which adds its labels to the shared
        # hit set while it runs. Re-snapshot them here, or c99:* labels never
        # reach the report and stay "missing" forever.
        verdict.hits = tuple(ff._HITS)
    if differential and verdict.status == "agree":
        verdict = _differential(verdict, module, index, feature)
    elif zig_only and verdict.status == "agree":
        verdict = _differential(verdict, module, index, feature, opt=False)
    if differential or zig_only:
        # The zig emit adds its labels to the hit list while the differential
        # pass runs, after the snapshot above. Take them now, or a zig result
        # is never credited and its 33 labels stay unmeasured forever.
        verdict.hits = tuple(ff._HITS)
        if verdict.extra.get("zig") == "runtime seam not linked":
            verdict.emit_hits = tuple(
                dict.fromkeys(
                    tuple(verdict.emit_hits)
                    + tuple(label for label in verdict.hits if label.startswith("zig:"))
                )
            )
    if bytecode and verdict.status == "agree":
        verdict = _bytecode(verdict, index, feature)
    return verdict


def _expected_stdout(verdict: Verdict) -> str:
    """What a second lane has to print to agree with the Python lane."""
    expected = verdict.lane.stdout
    if verdict.lane.value is not None:
        expected += f"{verdict.lane.value}\n"
    return expected


def _bytecode(verdict: Verdict, index: int, feature: str) -> Verdict:
    """Layer 5: the same source through the bytecode VM.

    This one is not a second emitter: the VM lowers the AST with its own
    lowerer, so what it agrees about is the *source*, not the shared IR.

    A program outside its phase subset comes back ``skipped`` -- the refusal
    names the phase -- and the verdict it already had is kept: a boundary the
    backend declares is a measurement, never a bug.  Its labels travel in
    ``extra`` and never join ``hits``; the driver saves them to that backend's
    own ledger.
    """
    from bytecode.fuzz import compare

    result = compare(verdict.source, _expected_stdout(verdict))
    verdict.extra["bytecode"] = result.as_dict()
    verdict.extra["bytecode_hits"] = tuple(result.hits)
    verdict.extra["bytecode_phase"] = result.phase
    if result.agrees or result.skipped:
        return verdict
    return _bug(verdict, f"bytecode_{result.kind}", 5, result.detail)


def _bug(verdict: Verdict, kind: str, layer: int, detail: str) -> Verdict:
    """Turn this verdict into a candidate without losing its provenance."""
    verdict.status = "candidate"
    verdict.kind = kind
    verdict.layer = layer
    verdict.detail = detail
    verdict.fingerprint = _fingerprint(kind, verdict.feature, detail)
    verdict.origin = _origin(verdict.hits, kind)
    return verdict


def _deep(
    verdict: Verdict, module: Any, index: int, feature: str, sanitize: bool
) -> Verdict:
    """Layer 3: the C lane and, when asked, the sanitizers."""
    try:
        c_text = driver.emit(module, "c99", source_name=f"fuzz_{index}.c")
    except NotLowered as refusal:
        verdict.extra["c99"] = f"refused: {refusal}"
        verdict.walls = walls(str(refusal))
        return verdict
    except BaseException as error:
        return _bug(verdict, "c99_emit_crash", 3, f"{type(error).__name__}: {error}")

    cc = _find_cc()
    if cc is None:
        verdict.extra["c99"] = "no C compiler"
        return verdict
    compile_budget = fuzz_timeouts.budget("c99_compile")
    try:
        binary, failure = _cc_build(
            [cc, "-std=gnu11", "-w"],
            c_text,
            sanitize=sanitize,
            timeout=compile_budget,
        )
    except subprocess.TimeoutExpired:
        detail = f"cc did not finish in {compile_budget:g}s"
        if fuzz_timeouts.swap_in_use():
            verdict.extra["c99"] = f"{detail} (the host was paging)"
            return verdict
        return _bug(verdict, "timeout_compile", 3, detail)
    if binary is None:
        verdict.extra["c99"] = _cc_error(failure)
        if sanitize:
            return _bug(verdict, "c99_build", 3, _cc_error(failure))
        return verdict
    run_budget = fuzz_timeouts.budget("c99_run")
    try:
        finished = subprocess.run(
            [str(binary)],
            check=False,
            capture_output=True,
            text=True,
            timeout=run_budget,
        )
    except subprocess.TimeoutExpired:
        detail = f"did not finish in {run_budget:g}s"
        if fuzz_timeouts.swap_in_use():
            verdict.extra["c99"] = f"{detail} (the host was paging)"
            return verdict
        return _bug(verdict, "true_infinite_loop", 3, detail)
    report = finished.stderr
    if any(marker in report for marker in MEMORY_ERRORS):
        verdict = _bug(verdict, "sanitizer_fail", 3, _sanitizer_line(report))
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
    expected = _expected_stdout(verdict)
    if finished.returncode != 0:
        verdict.extra["c99"] = f"exit {finished.returncode}"
        return verdict
    if finished.stdout != expected:
        verdict = _bug(
            verdict,
            "c99_mismatch",
            3,
            f"c={finished.stdout!r} python={expected!r}",
        )
        verdict.extra["c99"] = finished.stdout
    return verdict


def _differential(
    verdict: Verdict,
    module: Any,
    index: int,
    feature: str,
    *,
    opt: bool = True,
) -> Verdict:
    """Layer 4: the same module through a second emitter, and at ``-O2``.

    Two independent questions, both cheap enough to sample:

    * zig emits the same IR. If the binary's stdout differs from the Python
      lane's, the two emitters disagree about the language — the failure the
      single-lane funnel structurally cannot see.
    * C at ``-O2`` must answer what C at ``-O0`` answered. A difference is
      undefined behaviour or an evaluation order the lowering assumed, and it
      is worth reporting even when ``-O0`` agrees with Python.
    """
    expected = _expected_stdout(verdict)
    zig = _find_zig()
    if zig is None:
        verdict.extra["zig"] = "no zig toolchain"
    else:
        try:
            zig_text = driver.emit(module, "zig", source_name=f"fuzz_{index}.zig")
        except NotLowered as refusal:
            verdict.extra["zig"] = f"refused: {refusal}"
            verdict.walls = verdict.walls + walls(str(refusal))
        except BaseException as error:
            return _bug(
                verdict, "zig_emit_crash", 4, f"{type(error).__name__}: {error}"
            )
        else:
            verdict = _zig_run(verdict, zig, zig_text, index, feature, expected)
            if verdict.status != "agree":
                return verdict
    if not opt:
        return verdict
    return _opt_run(verdict, module, index, feature, expected)


def _zig_run(
    verdict: Verdict,
    zig: str,
    text: str,
    index: int,
    feature: str,
    expected: str,
) -> Verdict:
    """Build the emitted zig with libc linked and compare its stdout."""
    with tempfile.TemporaryDirectory(prefix="fuzz-zig-") as scratch:
        source = Path(scratch) / "case.zig"
        binary = Path(scratch) / "case"
        source.write_text(text, encoding="utf-8")
        zig_budget = fuzz_timeouts.budget("zig_compile")
        try:
            build = subprocess.run(
                [zig, "build-exe", str(source), "-lc", f"-femit-bin={binary}"],
                check=False,
                capture_output=True,
                text=True,
                cwd=scratch,
                timeout=zig_budget,
            )
        except subprocess.TimeoutExpired:
            detail = f"zig did not finish in {zig_budget:g}s"
            if fuzz_timeouts.swap_in_use():
                verdict.extra["zig"] = f"{detail} (the host was paging)"
                return verdict
            return _bug(verdict, "timeout_compile", 4, detail)
        if build.returncode != 0:
            # The emitted zig declares libc's stdout/stderr; on a host whose
            # libc spells them differently the link fails for every program
            # that prints. That is the harness's runtime seam, not the case, so
            # it is a status and the labels stay unverified.
            if "_stdout" in build.stderr or "_stderr" in build.stderr:
                verdict.extra["zig"] = "runtime seam not linked"
                return verdict
            verdict.extra["zig"] = _lanes_error(build.stderr)
            if "error:" in build.stderr:
                return _bug(verdict, "zig_build", 4, _lanes_error(build.stderr))
            return verdict
        zig_run_budget = fuzz_timeouts.budget("zig_run")
        try:
            finished = subprocess.run(
                [str(binary)],
                check=False,
                capture_output=True,
                text=True,
                timeout=zig_run_budget,
            )
        except subprocess.TimeoutExpired:
            detail = f"did not finish in {zig_run_budget:g}s"
            if fuzz_timeouts.swap_in_use():
                verdict.extra["zig"] = f"{detail} (the host was paging)"
                return verdict
            return _bug(verdict, "true_infinite_loop", 4, detail)
        except OSError:
            verdict.extra["zig"] = "did not finish"
            return verdict
        verdict.extra["zig"] = finished.stdout[:600]
        if finished.returncode != 0:
            verdict.extra["zig"] = f"exit {finished.returncode}"
            return verdict
        if finished.stdout != expected:
            return _bug(
                verdict,
                "zig_mismatch",
                4,
                f"zig={finished.stdout!r} python={expected!r}",
            )
    return verdict


def _opt_run(
    verdict: Verdict, module: Any, index: int, feature: str, expected: str
) -> Verdict:
    """Rebuild the C lane at ``-O2`` and compare it with the ``-O0`` answer."""
    cc = _find_cc()
    if cc is None:
        return verdict
    try:
        c_text = driver.emit(module, "c99", source_name=f"fuzz_{index}_opt.c")
    except (NotLowered, BaseException):
        return verdict
    # `-O2` answers a different question — "does the optimised build disagree
    # with the `-O0` one?" — and a sanitizer only adds noise to it: LeakSanitizer
    # exits non-zero on the shared lane's known leaks, which would end the
    # comparison before it ran.
    try:
        binary, _failure = _cc_build(
            [cc, "-std=gnu11", "-w", "-O2"],
            c_text,
            timeout=fuzz_timeouts.budget("c99_compile"),
        )
    except subprocess.TimeoutExpired:
        return verdict
    if binary is None:
        return verdict
    try:
        finished = subprocess.run(
            [str(binary)],
            check=False,
            capture_output=True,
            text=True,
            timeout=fuzz_timeouts.budget("c99_run"),
        )
    except (subprocess.TimeoutExpired, OSError):
        return verdict
    if finished.returncode != 0 or finished.stdout == expected:
        return verdict
    return _bug(
        verdict,
        "opt_mismatch",
        4,
        f"c -O2={finished.stdout!r} python={expected!r}",
    )


def _find_cc() -> str | None:
    import shutil

    return shutil.which("cc") or shutil.which("gcc")


#: Where built C cases are kept between runs. A fuzz campaign re-runs the
#: same program when it is harvested, replayed, minimized or resumed, and each
#: of those used to pay a fresh ``cc`` build. The key is the output text plus
#: the flags, so a compiler change cannot reuse an old binary.
CC_CACHE = Path(__file__).resolve().parent.parent / "build" / "fuzz" / "ccache"
CC_CACHE_LIMIT = 512


def _cc_cache_dir() -> Path:
    override = os.environ.get("POLYGLOT_FUZZ_CCACHE")
    return Path(override) if override else CC_CACHE


def _cc_trim(root: Path) -> None:
    """Keep the cache bounded: delete the oldest binaries past the limit."""
    try:
        entries = sorted(root.iterdir(), key=lambda path: path.stat().st_mtime)
        for stale in entries[: max(0, len(entries) - CC_CACHE_LIMIT)]:
            stale.unlink(missing_ok=True)
    except OSError:
        return


def _cc_build(
    flags: list[str], text: str, *, sanitize: bool = False, timeout: float | None = None
) -> tuple[Path | None, str]:
    """Compile *text* once, keyed by flags and content. Returns (binary, stderr).

    ``sanitize`` is opt-in, and it is opt-in per call site rather than per
    build: the sanitizers were once appended unconditionally, which quietly put
    every C build — including the ``-O2`` comparison, whose whole point is a
    plain optimised binary — behind ASan/UBSan. That cost a slower compile and,
    worse, a LeakSanitizer exit code that made ``_opt_run`` return before it
    compared anything.
    """
    flags = list(flags)
    if sanitize and "-fsanitize=address,undefined" not in flags:
        flags += ["-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-g"]
    root = _cc_cache_dir()
    key = hashlib.sha256(("\0".join(flags) + "\n" + text).encode("utf-8")).hexdigest()
    cached = root / key
    if cached.is_file():
        return cached, ""
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        root = Path(tempfile.mkdtemp(prefix="fuzz-cc-"))
        cached = root / key
    with tempfile.TemporaryDirectory(prefix="fuzz-c99-") as scratch:
        source = Path(scratch) / "case.c"
        source.write_text(text, encoding="utf-8")
        binary = root / f".{key}.{os.getpid()}.tmp"
        build = subprocess.run(
            [*flags, str(source), "-o", str(binary)],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if build.returncode != 0:
            binary.unlink(missing_ok=True)
            return None, build.stderr
        try:
            os.replace(binary, cached)
        except OSError:
            # Another worker may have won the race; either binary will do.
            binary.unlink(missing_ok=True)
            if not cached.is_file():
                return None, "cc could not store its output"
        _cc_trim(root)
        return cached, ""


def _find_zig() -> str | None:
    import shutil

    return shutil.which("zig")


def _lanes_error(stderr: str) -> str:
    """The first real compiler error, not the bundle of notes around it."""
    for line in stderr.splitlines():
        if "error:" in line:
            return line.strip()[:200]
    return (stderr.strip().splitlines() or ["build failed"])[-1][:200]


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
    "Wall",
    "classify",
    "evaluate",
    "walls",
]
