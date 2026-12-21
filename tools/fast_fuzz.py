"""Fast differential fuzz for the shared lowering lanes.

The oracle is the reference backend, not a second invocation of the compiler:
one parsed program goes down two paths in the same process —

* the shared IR, emitted by a lane and executed, and
* ``backends.python`` compiling the same AST and executing it.

Both run in-process with redirected stdout and a short alarm, so a case costs
milliseconds instead of a process spawn.  Every disagreement is a candidate:
the lane crashed, refused a program the reference accepted, raised where the
reference returned, or printed / returned something else.

Bugs are counted by fingerprint, not by case: one root cause hit ten thousand
times is one line in the report, which is what "how many bugs" has to mean for
the number to survive review.

``--c99-every N`` adds the second oracle: every Nth agreeing case is emitted
by the C99 lane, built with ``cc`` and run, and its stdout is compared with the
Python lane's.  Two lanes reading one IR make that comparison free of expected
files; the build is what costs, so the sampling is the budget knob.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import multiprocessing as mp
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from collections import Counter
from collections.abc import Iterable, Sequence
from contextlib import contextmanager, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from compiler.core.lexer import Lexer, LexError
from compiler.core.parser import ParseError, Parser
from compiler.lowering import driver
from compiler.lowering.codegen.base import NotLowered
from compiler.lowering.lower import lower_program
from compiler.lowering.types import annotate
from tools import fuzz_cache, fuzz_targets

REPO = Path(__file__).resolve().parent.parent
BUILD = REPO / "build" / "fuzz"
# One case's budget. 80 ms left a straggler behind on a loaded two-core box, and
# a straggler is reported as a hang: 250 ms costs nothing on a case that
# finishes in 3 ms and stops the false hang.
STEP_SECONDS = 0.25
# A lone timeout is a wall-clock verdict, so a worker the OS descheduled can
# miss the budget without the program looping. The case is re-run once with
# this budget before it counts as a hang.
RETRY_SECONDS = 3.0
# A timeout is only a hang if it survives a re-run with nothing else on the
# machine. The re-run happens once the worker pool has been torn down, so it is
# the one measurement in this harness that is not competing for a core.
VERIFY_SECONDS = 15.0
CHUNK = 64
PREFIXES = (
    "expr_",
    "stmt_",
    "item_",
    "pattern_",
    "block_",
    "branch_",
    "chain_",
    "payload_",
    "enum_",
    "vec_",
    "result_",
    "option_",
    "struct_",
    "function",
    "method",
    "const",
    "params",
    "value",
    "wrap",
    "printf",
    "c_type",
    "py_",
)
_HITS: set[str] = set()
_C99_EVERY = 0
_C99_DIR: Path | None = None


def _slug(text: str, limit: int = 120) -> str:
    """Normalise a signature so eight line numbers collapse into one bug."""
    text = text.replace(str(REPO), "<repo>")
    text = re.sub(r"[\w./\\-]*[/\\][\w./\\-]+", "<path>", text)
    text = re.sub(r"\b\d+\b", "<n>", text)
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text[:limit]


def _fingerprint(kind: str, feature: str, detail: str) -> str:
    digest = hashlib.sha1(f"{kind}|{feature}|{_slug(detail)}".encode()).hexdigest()
    return digest[:12]


def _instrument(base: type, prefix: tuple[str, ...]) -> None:
    """Record which lane methods ran, without changing what they return."""

    def record(label: str, function: Any) -> Any:
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            _HITS.add(label)
            return function(*args, **kwargs)

        wrapped.__name__ = getattr(function, "__name__", label)
        return wrapped

    lane_names = {value: key for key, value in driver.LANE_CLASSES.items()}
    classes = [base, *driver.LANE_CLASSES.values()]
    for cls in classes:
        label_lane = lane_names.get(cls, "base")
        for name, attribute in list(vars(cls).items()):
            if not callable(attribute) or not name.startswith(prefix):
                continue
            label = f"{label_lane}:{name}"
            if cls is base:
                label = f"base:{name}"
            setattr(cls, name, record(label, attribute))


def _instrument_ir() -> None:
    """Record which IR node classes the lowering actually constructs.

    The labels include one per IR class, but only lane methods used to be
    wrapped, so every ``ir:`` label stayed uncovered forever and counted
    against coverage. Wrapping the generated ``__init__`` makes a node
    construction the event that marks its class reached.
    """
    from compiler.lowering import ir as ir_module

    for name, node in list(vars(ir_module).items()):
        if not isinstance(node, type) or node.__module__ != ir_module.__name__:
            continue
        initialiser = node.__dict__.get("__init__")
        if not callable(initialiser) or getattr(initialiser, "_fuzz_label", ""):
            continue
        label = f"ir:{name}"

        def wrapped(
            self: Any,
            *args: Any,
            _fn: Any = initialiser,
            _label: str = label,
            **kwargs: Any,
        ) -> None:
            _HITS.add(_label)
            _fn(self, *args, **kwargs)

        wrapped._fuzz_label = label  # type: ignore[attr-defined]
        node.__init__ = wrapped  # type: ignore[method-assign]


class _Timeout(Exception):
    """The program ran past the per-case budget."""


def _alarm(_signum: int, _frame: Any) -> None:
    raise _Timeout("the program did not finish inside the per-case budget")


def _drain_alarm() -> None:
    """Consume a SIGALRM that fired just as the guarded block ended.

    Linux offers ``sigtimedwait``. macOS has ``setitimer`` but not that call,
    so there the pending signal is dropped by flipping the disposition to
    ``SIG_IGN``: the kernel discards a pending signal on delivery instead of
    queueing a Python-level callback.
    """
    if hasattr(signal, "sigtimedwait"):
        try:
            signal.sigtimedwait({signal.SIGALRM}, 0)
        except OSError:
            pass
        return
    previous = signal.signal(signal.SIGALRM, signal.SIG_IGN)
    try:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})
    finally:
        signal.signal(signal.SIGALRM, previous)


@contextmanager
def _budget(seconds: float) -> Iterable[None]:
    """Arm SIGALRM for this block and drain anything still pending afterwards.

    Without the drain a signal that fired just as the block ended is delivered
    on the next bytecode, which reads as a hang in the *following* case.
    """
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})
        yield
    finally:
        # This must run even if the alarm fires between ``setitimer`` and
        # ``yield``: an exception raised during context entry used to skip
        # the cleanup, leaving SIGALRM blocked for every later case in the
        # worker. From then on the timer was armed but never delivered, so a
        # genuinely infinite mutation ran forever instead of timing out.
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})
        signal.setitimer(signal.ITIMER_REAL, 0)
        _drain_alarm()
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})


@dataclass
class Outcome:
    """One case's verdict, small enough to send back over IPC."""

    index: int
    status: str
    kind: str = ""
    detail: str = ""
    fingerprint: str = ""
    source: str = ""
    name: str = ""
    feature: str = ""
    mutations: tuple[str, ...] = ()
    hits: str = ""


def _execute(
    text: str, *, run_main: bool, seconds: float = STEP_SECONDS
) -> dict[str, Any]:
    """Run generated Python under a short alarm, keeping program errors apart.

    ``kind`` is ``ok``, ``raise`` (the program itself failed) or ``timeout``;
    a failure here is a property of the program unless the reference disagrees.
    """
    namespace: dict[str, Any] = {"__name__": "fuzz_lane"}
    buffer = io.StringIO()
    try:
        with _budget(seconds), redirect_stdout(buffer):
            exec(compile(text, "<lane>", "exec"), namespace)  # noqa: S102
    except _Timeout:
        return {
            "kind": "timeout",
            "stdout": buffer.getvalue(),
            "value": None,
            "detail": "",
        }
    except BaseException as error:
        return {
            "kind": "raise",
            "stdout": buffer.getvalue(),
            "value": None,
            "detail": _describe(error),
        }
    if not (run_main and callable(namespace.get("main"))):
        return {"kind": "ok", "stdout": buffer.getvalue(), "value": None, "detail": ""}
    try:
        with _budget(seconds), redirect_stdout(buffer):
            value = namespace["main"]()
        return {"kind": "ok", "stdout": buffer.getvalue(), "value": value, "detail": ""}
    except _Timeout:
        return {
            "kind": "timeout",
            "stdout": buffer.getvalue(),
            "value": None,
            "detail": "",
        }
    except BaseException as error:
        return {
            "kind": "raise",
            "stdout": buffer.getvalue(),
            "value": None,
            "detail": _describe(error),
        }


def _reference(program: Any) -> dict[str, Any]:
    """Compile the same AST with the reference backend, then run ``main``.

    ``kind`` distinguishes a *verdict* (``refused``: a diagnostic the reference
    is right to raise), a program failure (``raise``), and infrastructure
    (``timeout``). Only the last two can be evidence against the lane.
    """
    from backends import get_backend
    from backends.errors import TranslateError
    from compiler.analysis.array_lengths import check_array_lengths
    from compiler.analysis.foundations_check import check_foundations
    from compiler.types.framework import typecheck_assignment_diagnostics

    checked = None
    try:
        # `polyglot run` builds its program through `_load_program`, which runs
        # these two passes before `_precheck_types`. An oracle that only runs
        # the inference pass therefore compiles programs `run` refuses, and a
        # unit condition -- E003 raised by `check_foundations` -- came back as a
        # reference `TypeError` with the lane blamed for agreeing with `run`.
        checked = check_array_lengths(program)
        check_foundations(checked)
    except Exception as error:  # a diagnostic, not a crash: the reference refuses
        return {
            "kind": "refused",
            "stdout": "",
            "value": None,
            "detail": _describe(error),
        }

    diagnostics = typecheck_assignment_diagnostics(checked or program)
    if diagnostics:
        # `run` refuses these before it translates (``api.cli._precheck_types``),
        # so the oracle has to refuse them too. Otherwise a program the language
        # rejects is scored as a reference crash and the lane looks wrong for
        # agreeing with the front end.
        first = diagnostics[0]
        return {
            "kind": "refused",
            "stdout": "",
            "value": None,
            "detail": f"E003: {first.message}",
        }

    buffer = io.StringIO()
    try:
        with _budget(STEP_SECONDS * 3), redirect_stdout(buffer):
            namespace = get_backend("python", trusted=True).compile(program)  # type: ignore[arg-type]
    except TranslateError as error:
        return {
            "kind": "refused",
            "stdout": buffer.getvalue(),
            "value": None,
            "detail": _describe(error),
        }
    except _Timeout:
        return {
            "kind": "timeout",
            "stdout": buffer.getvalue(),
            "value": None,
            "detail": "",
        }
    except BaseException as error:
        return {
            "kind": "raise",
            "stdout": buffer.getvalue(),
            "value": None,
            "detail": _describe(error),
        }
    if not callable(namespace.get("main")):
        return {"kind": "ok", "stdout": buffer.getvalue(), "value": None, "detail": ""}
    try:
        with _budget(STEP_SECONDS * 3), redirect_stdout(buffer):
            value = namespace["main"]()
        return {"kind": "ok", "stdout": buffer.getvalue(), "value": value, "detail": ""}
    except _Timeout:
        return {
            "kind": "timeout",
            "stdout": buffer.getvalue(),
            "value": None,
            "detail": "",
        }
    except BaseException as error:
        return {
            "kind": "raise",
            "stdout": buffer.getvalue(),
            "value": None,
            "detail": _describe(error),
        }


def _describe(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


def _show(value: Any, limit: int = 120) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "..."


def _run_case(spec: tuple[int, str, str, str, tuple[str, ...]]) -> Outcome:
    """Compare one program on both paths and classify the disagreement."""
    index = spec[0]
    try:
        return _run_case_body(spec)
    except _Timeout:
        return Outcome(index, "stray_timeout")


def _run_case_body(spec: tuple[int, str, str, str, tuple[str, ...]]) -> Outcome:
    index, source, name, feature, mutations = spec
    _HITS.clear()

    try:
        program = Parser(Lexer(source).lex()).parse_program()
    except (ParseError, LexError) as error:
        return Outcome(
            index, "parse_error", detail=str(error), name=name, feature=feature
        )
    except BaseException as error:  # a lexer crash is a real defect
        detail = f"{type(error).__name__}: {error}"
        return Outcome(
            index,
            "candidate",
            "parse_crash",
            detail,
            _fingerprint("parse_crash", feature, detail),
            source,
            name,
            feature,
            mutations,
        )

    try:
        module = lower_program(program)
        annotate(module)
    except BaseException as error:
        detail = f"{type(error).__name__}: {error}"
        return Outcome(
            index,
            "candidate",
            "lower_crash",
            detail,
            _fingerprint("lower_crash", feature, detail),
            source,
            name,
            feature,
            mutations,
        )

    gaps = driver.gaps(module)
    hits = set(_HITS)

    try:
        text = driver.emit(module, "python", source_name=f"fuzz_{index}.poly")
    except NotLowered as refusal:
        hits |= _HITS
        reference = _reference(program)
        if reference["kind"] != "ok":
            return Outcome(
                index, "both_refuse", hits=snapshot(hits), name=name, feature=feature
            )
        detail = str(refusal)
        return Outcome(
            index,
            "candidate",
            "lane_refuses",
            detail,
            _fingerprint("lane_refuses", feature, detail),
            source,
            name,
            feature,
            mutations,
        )
    except BaseException as error:
        detail = f"{type(error).__name__}: {error}"
        return Outcome(
            index,
            "candidate",
            "emit_crash",
            detail + "\n" + traceback.format_exc().splitlines()[-1],
            _fingerprint("emit_crash", feature, detail),
            source,
            name,
            feature,
            mutations,
        )
    hits |= _HITS

    lane = _execute(text, run_main=True)
    reference = _reference(program)

    if reference["kind"] == "refused":
        # The reference is a checker as well as a translator. A mutation that
        # breaks typing is refused there by design; the lane is not a checker.
        return Outcome(
            index, "reference_refused", hits=snapshot(hits), name=name, feature=feature
        )

    if lane["kind"] == "timeout" and reference["kind"] == "timeout":
        return Outcome(
            index, "both_hang", hits=snapshot(hits), name=name, feature=feature
        )
    if lane["kind"] == "timeout" and reference["kind"] != "ok":
        # The reference rejected this program at run time, so it was never
        # valid: the lane looping on invalid input is not a defect.
        return Outcome(
            index, "invalid_hang", hits=snapshot(hits), name=name, feature=feature
        )
    if lane["kind"] == "timeout":
        # The budget is wall clock: a worker the OS descheduled misses it
        # without the program looping. Re-run it here first, then again with the
        # pool stopped (`_confirm_hangs`); only a timeout with no competition
        # left is a hang. Six `lane_hang` reports on a two-core Mac were all
        # programs that finish in 3 ms, so this verdict is the last one to make.
        lane = _execute(text, run_main=True, seconds=RETRY_SECONDS)
    if lane["kind"] == "timeout":
        return Outcome(
            index,
            "suspect",
            "lane_hang",
            "python lane did not finish, the reference did",
            _fingerprint("lane_hang", feature, "hang"),
            source,
            name,
            feature,
            mutations,
        )
    if reference["kind"] == "timeout":
        return Outcome(
            index, "reference_hang", hits=snapshot(hits), name=name, feature=feature
        )

    if gaps:
        nodes = ",".join(sorted(gaps))
        return Outcome(
            index,
            "candidate",
            "ir_gap",
            f"IR gap on {nodes}",
            _fingerprint("ir_gap", feature, nodes),
            source,
            name,
            feature,
            mutations,
        )

    if lane["kind"] == "raise" and reference["kind"] == "raise":
        return Outcome(
            index, "both_raise", hits=snapshot(hits), name=name, feature=feature
        )

    if lane["kind"] == "raise" or reference["kind"] == "raise":
        detail = f"lane={lane['kind']}:{lane['detail']} reference={reference['kind']}:{reference['detail']}"
        return Outcome(
            index,
            "candidate",
            "runtime_divergence",
            detail,
            _fingerprint("runtime_divergence", feature, detail),
            source,
            name,
            feature,
            mutations,
        )

    if reference["stdout"] != lane["stdout"] or _show(reference["value"]) != _show(
        lane["value"]
    ):
        detail = (
            f"stdout ref={reference['stdout']!r} lane={lane['stdout']!r} "
            f"value ref={_show(reference['value'])} lane={_show(lane['value'])}"
        )
        return Outcome(
            index,
            "candidate",
            "stdout_mismatch",
            detail,
            _fingerprint("stdout_mismatch", feature, detail),
            source,
            name,
            feature,
            mutations,
        )
    return _maybe_c99(
        index,
        module,
        lane,
        Outcome(index, "agree", hits=snapshot(hits), name=name, feature=feature),
        source,
        name,
        feature,
        mutations,
    )


def _confirm_hangs(
    suspects: Sequence[Outcome], *, seconds: float = VERIFY_SECONDS
) -> list[Outcome]:
    """Decide the timeouts serially, with the worker pool already gone.

    The per-case budget is wall clock, so a worker the OS descheduled reports a
    timeout without the program looping. That is not hypothetical: a 50 000-case
    sweep on a two-core Mac reported six `lane_hang`s, and every one of those
    programs finishes in three milliseconds. A verdict that a machine cannot
    contradict is worth more than the seconds it costs, so the case is re-run
    here -- alone -- with a budget ten times the pool's.
    """
    verdicts: list[Outcome] = []
    for suspect in suspects:
        try:
            text = driver.emit(
                driver.lower_text(suspect.source),
                "python",
                source_name=f"fuzz_{suspect.index}.poly",
            )
        except BaseException as error:  # the lane refuses what it used to run
            verdicts.append(
                Outcome(
                    suspect.index,
                    "timeout_cleared",
                    detail=_describe(error),
                    name=suspect.name,
                    feature=suspect.feature,
                )
            )
            continue
        result = _execute(text, run_main=True, seconds=seconds)
        if result["kind"] == "timeout":
            verdicts.append(
                Outcome(
                    suspect.index,
                    "candidate",
                    "lane_hang",
                    suspect.detail,
                    suspect.fingerprint,
                    suspect.source,
                    suspect.name,
                    suspect.feature,
                    suspect.mutations,
                )
            )
        elif result["kind"] == "raise":
            # Emitted code the host rejects is a defect of its own -- an empty
            # suite used to be a SyntaxError -- so it must not be filed as a
            # cleared timeout and lost.
            verdicts.append(
                Outcome(
                    suspect.index,
                    "candidate",
                    "lane_crash",
                    result["detail"],
                    _fingerprint("lane_crash", suspect.feature, result["detail"]),
                    suspect.source,
                    suspect.name,
                    suspect.feature,
                    suspect.mutations,
                )
            )
        else:
            verdicts.append(
                Outcome(
                    suspect.index,
                    "timeout_cleared",
                    detail=f"finished in under {seconds:g}s with no competition",
                    name=suspect.name,
                    feature=suspect.feature,
                )
            )
    return verdicts


def _cc_error(stderr: str) -> str:
    """Pick the compiler's diagnosis, not the caret line under it."""
    lines = [line.strip() for line in stderr.splitlines() if "error:" in line]
    if lines:
        return lines[0]
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return lines[-1] if lines else "cc failed"


def _maybe_c99(
    index: int,
    module: Any,
    python_out: dict[str, Any],
    base: Outcome,
    source: str,
    name: str,
    feature: str,
    mutations: tuple[str, ...],
) -> Outcome:
    """Sample the C99 lane and report the first cross-lane disagreement.

    This is the second oracle: two lanes read the same IR, so a difference in
    stdout is a defect in one of them. It costs a ``cc`` build per case, which
    is why it is sampled by ``--c99-every`` and off by default.
    """
    cc = shutil.which("cc") or shutil.which("gcc")
    if not _C99_EVERY or index % _C99_EVERY or cc is None or _C99_DIR is None:
        return base
    if python_out["kind"] != "ok":
        return base
    _HITS.clear()
    try:
        text = driver.emit(module, "c99", source_name=f"fuzz_{index}.c")
    except NotLowered:
        return base
    except BaseException as error:
        detail = _describe(error) + "\n" + traceback.format_exc().splitlines()[-1]
        return Outcome(
            index,
            "candidate",
            "c99_emit_crash",
            detail,
            _fingerprint("c99_emit_crash", feature, detail),
            source,
            name,
            feature,
            mutations,
        )
    hits = snapshot(_HITS)

    def candidate(kind: str, detail: str) -> Outcome:
        return Outcome(
            index,
            "candidate",
            kind,
            detail,
            _fingerprint(kind, feature, detail),
            source,
            name,
            feature,
            mutations,
            hits=hits,
        )

    c_source = _C99_DIR / "case.c"
    binary = _C99_DIR / "case"
    c_source.write_text(text, encoding="utf-8")
    build = subprocess.run(
        [cc, "-std=gnu11", "-w", str(c_source), "-o", str(binary)],
        check=False,
        capture_output=True,
        text=True,
    )
    if build.returncode != 0:
        return candidate("c99_build", _cc_error(build.stderr))
    try:
        finished = subprocess.run(
            [str(binary)], check=False, capture_output=True, text=True, timeout=2
        )
    except subprocess.TimeoutExpired:
        return candidate("c99_hang", "the C program did not finish")
    expected = python_out["stdout"]
    if python_out["value"] is not None:
        expected += f"{python_out['value']}\n"
    if finished.returncode != 0:
        return candidate("c99_run", f"exit {finished.returncode}: {finished.stdout!r}")
    if finished.stdout != expected:
        return candidate("c99_mismatch", f"c={finished.stdout!r} python={expected!r}")
    return Outcome(index, "agree_c99", hits=hits, name=name, feature=feature)


def snapshot(hits: set[str]) -> str:
    """Pack a hit set for IPC; an empty string means "nothing new"."""
    return "\x1f".join(sorted(hits))


def _run_chunk(
    specs: Sequence[tuple[int, str, str, str, tuple[str, ...]]],
) -> list[Outcome]:
    return [_run_case(spec) for spec in specs]


def _init_worker(c99_every: int = 0) -> None:
    global _C99_EVERY
    _C99_EVERY = c99_every
    # Import the reference backend before the first alarm: an SIGALRM that
    # lands inside ``import asyncio`` leaves a half-initialised module in
    # sys.modules, and every later comparison then dies with a bogus NameError.
    global _C99_DIR

    from backends import get_backend

    get_backend("python", trusted=True)
    if c99_every and _C99_DIR is None:
        _C99_DIR = Path(tempfile.mkdtemp(prefix="fuzz-c99-"))
    _instrument(driver.LANE_CLASSES["python"].__mro__[-2], PREFIXES)
    _instrument_ir()
    signal.signal(signal.SIGALRM, _alarm)


@dataclass
class Budget:
    """How many cases and how long the run may take."""

    cases: int
    seconds: float


def _chunks(items: Iterable[Any], size: int) -> Iterable[list[Any]]:
    chunk: list[Any] = []
    for item in items:
        chunk.append(item)
        if len(chunk) >= size:
            yield chunk
            chunk = []
    if chunk:
        yield chunk


@dataclass
class Candidate:
    """One distinct fingerprint, with the first source that produced it."""

    kind: str
    fingerprint: str
    feature: str
    detail: str
    source: str
    name: str
    mutations: tuple[str, ...]
    index: int
    count: int = 1


class Report:
    """The run's counters, candidates and coverage movement."""

    def __init__(self) -> None:
        self.cases = 0
        self.statuses: Counter[str] = Counter()
        self.kinds: Counter[str] = Counter()
        self.candidates: dict[str, Candidate] = {}
        self.expected: Counter[str] = Counter()
        self.hits: set[str] = set()
        self.parse_errors: Counter[str] = Counter()
        self.elapsed = 0.0

    def add(self, outcome: Outcome) -> None:
        self.cases += 1
        self.statuses[outcome.status] += 1
        if outcome.status == "parse_error":
            self.parse_errors[_slug(outcome.detail, 60)] += 1
            return
        if outcome.status == "candidate":
            self.kinds[outcome.kind] += 1
            existing = self.candidates.get(outcome.fingerprint)
            if existing is None:
                self.candidates[outcome.fingerprint] = Candidate(
                    kind=outcome.kind,
                    fingerprint=outcome.fingerprint,
                    feature=outcome.feature,
                    detail=outcome.detail,
                    source=outcome.source,
                    name=outcome.name,
                    mutations=outcome.mutations,
                    index=outcome.index,
                )
            else:
                existing.count += 1

    def absorb_hits(self, packed: str) -> None:
        if packed:
            self.hits.update(packed.split("\x1f"))

    def expected_kinds(self, allow: dict[str, Any]) -> None:
        """Move candidates an allowlist calls known out of the bug count."""
        known = allow.get("expected", {})
        for fingerprint, candidate in list(self.candidates.items()):
            for kind, rules in known.items():
                if candidate.kind != kind:
                    continue
                features = rules.get("features")
                if features is None or candidate.feature in features:
                    candidate.detail = (
                        f"expected: {rules.get('reason', '')}; {candidate.detail}"
                    )
                    self.expected[kind] += 1
                    del self.candidates[fingerprint]
                    break

    @property
    def bugs(self) -> list[Candidate]:
        return sorted(self.candidates.values(), key=lambda item: item.fingerprint)

    def summary(self) -> str:
        rate = self.cases / self.elapsed if self.elapsed else 0.0
        lines = [
            f"cases {self.cases} in {self.elapsed:.1f}s ({rate:.0f}/s)",
            f"statuses: {', '.join(f'{k}={v}' for k, v in self.statuses.items())}",
            f"distinct bugs: {len(self.candidates)} (expected {sum(self.expected.values())})",
            f"kinds: {', '.join(f'{k}={v}' for k, v in self.kinds.items()) or 'none'}",
        ]
        return "\n".join(lines)


def _load_allow(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _write_artifacts(report: Report, directory: Path) -> Path:
    """Write one .poly per distinct bug plus an index and a readable report."""
    directory.mkdir(parents=True, exist_ok=True)
    candidates = directory / "candidates"
    candidates.mkdir(exist_ok=True)
    index: list[dict[str, Any]] = []
    for candidate in report.bugs:
        filename = f"{candidate.kind}_{candidate.fingerprint}.poly"
        (candidates / filename).write_text(candidate.source, encoding="utf-8")
        index.append(
            {
                "kind": candidate.kind,
                "fingerprint": candidate.fingerprint,
                "feature": candidate.feature,
                "name": candidate.name,
                "mutations": list(candidate.mutations),
                "index": candidate.index,
                "seen": candidate.count,
                "detail": candidate.detail,
                "file": str(candidates / filename),
            }
        )
    (directory / "index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
    lines = ["# Fast differential fuzz", "", report.summary(), "", "## Bugs", ""]
    for item in index:
        lines.append(
            f"- `{item['kind']}` {item['fingerprint']} ({item['feature']}, seen {item['seen']})"
        )
        lines.append(f"  - {item['detail']}")
        lines.append(f"  - `{item['file']}`")
    (directory / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return directory / "report.md"


def baseline(workers: int, artifacts: Path) -> int:
    """Run every untouched seed through both lanes and print a parity table."""
    _init_worker(1)
    rows = []
    for index, seed in enumerate(fuzz_targets.SEEDS):
        case = fuzz_targets.Case(
            seed=0,
            index=index,
            name=seed.name,
            feature=seed.feature,
            expects=seed.expects,
            source=seed.source,
            mutations=(),
        )
        outcome = _run_case(
            (index, case.source, case.name, case.feature, case.mutations)
        )
        status = outcome.status
        if outcome.kind:
            status = f"{outcome.status}:{outcome.kind}"
        rows.append(
            (
                seed.name,
                seed.feature,
                status,
                outcome.detail.splitlines()[0] if outcome.detail else "",
            )
        )
        if outcome.kind:
            artifacts.mkdir(parents=True, exist_ok=True)
            target = (
                artifacts / f"{outcome.kind}_{seed.name}_{outcome.fingerprint}.poly"
            )
            target.write_text(case.source, encoding="utf-8")
    width = max(len(row[0]) for row in rows)
    for name, feature, status, detail in rows:
        print(f"{name:<{width}}  {feature:<14}  {status:<26}  {detail[:80]}")
    bugs = sum(1 for row in rows if ":" in row[2])
    print(f"\n{bugs} of {len(rows)} seeds disagree")
    return 0


def run(
    *,
    cases: int,
    seconds: float,
    workers: int,
    seed: int,
    allow_path: Path,
    artifacts: Path,
    cache_path: Path,
    c99_every: int = 0,
) -> Report:
    """Run the budget, merging coverage and writing artifacts."""
    guide = fuzz_cache.load(cache_path, repo=REPO)
    weights = [
        float(guide.weight_for(seed_item.expects)) for seed_item in fuzz_targets.SEEDS
    ]
    started = time.perf_counter()
    report = Report()
    specs = (
        (case.index, case.source, case.name, case.feature, case.mutations)
        for case in fuzz_targets.iter_cases(seed, cases, weights)
    )
    deadline = started + seconds
    suspects: list[Outcome] = []
    pool = mp.Pool(
        processes=max(1, workers), initializer=_init_worker, initargs=(c99_every,)
    )
    try:
        for outcomes in pool.imap_unordered(
            _run_chunk, _chunks(specs, CHUNK), chunksize=1
        ):
            for outcome in outcomes:
                if outcome.status == "suspect":
                    suspects.append(outcome)
                    continue
                report.add(outcome)
                report.absorb_hits(outcome.hits)
            if time.perf_counter() >= deadline:
                break
    finally:
        pool.terminate()
        pool.join()
    for verdict in _confirm_hangs(suspects):
        report.add(verdict)
    report.elapsed = time.perf_counter() - started
    return report


def _main(argv: Sequence[str] | None = None) -> int:
    _init_worker()
    parser = argparse.ArgumentParser(
        prog="fast_fuzz",
        description="In-process differential fuzz for the shared lowering lanes.",
    )
    parser.add_argument("--seed", type=int, default=fuzz_targets.DEFAULT_SEED)
    parser.add_argument("--cases", type=int, default=50000)
    parser.add_argument("--seconds", type=float, default=300.0)
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 1)))
    parser.add_argument(
        "--allow", type=Path, default=REPO / "tools" / "fuzz_allow.json"
    )
    parser.add_argument("--artifacts", type=Path, default=BUILD)
    parser.add_argument(
        "--cache", type=Path, default=REPO / "build" / "fuzz" / "coverage.json"
    )
    parser.add_argument(
        "--c99-every",
        type=int,
        default=0,
        metavar="N",
        help="sample the C99 lane on every Nth agreeing case (0 = off)",
    )
    parser.add_argument(
        "--baseline",
        action="store_true",
        help="run the untouched seeds and print a parity table",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.baseline:
        return baseline(args.workers, Path(args.artifacts or BUILD / "baseline"))

    report = run(
        cases=args.cases,
        seconds=args.seconds,
        workers=args.workers,
        seed=args.seed,
        allow_path=args.allow,
        artifacts=args.artifacts,
        cache_path=args.cache,
        c99_every=args.c99_every,
    )
    allow = _load_allow(args.allow)
    report.expected_kinds(allow)
    report_path = _write_artifacts(report, args.artifacts)
    guide = fuzz_cache.load(args.cache, repo=REPO)
    fuzz_cache.merge_hits(guide, report.hits, report.cases)
    fuzz_cache.save(guide, args.cache)
    print(report.summary())
    print(
        f"coverage: {len(guide.hits)}/{len(guide.targets)} labels reached ({guide.coverage():.0%})"
    )
    print(f"artifacts: {report_path}")
    if args.json:
        print(
            json.dumps({"bugs": [item.__dict__ for item in report.bugs]}, default=str)
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
