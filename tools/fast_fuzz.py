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
import datetime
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
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# When this file runs as a script, Python names the module ``__main__``, but
# the rest of the toolchain imports it as ``tools.fast_fuzz``. Without this
# alias the two names point at different module objects, so the label
# instrumentation writes to one ``_HITS`` set while ``fuzz_oracles`` reads
# another, and coverage stays at zero. Registering ``__main__`` under its
# canonical name keeps every reference on the same module (and the same set).
if __name__ == "__main__":
    sys.modules.setdefault("tools.fast_fuzz", sys.modules[__name__])
    sys.modules.setdefault("fast_fuzz", sys.modules[__name__])

from compiler.analysis.const_fold import ConstFoldError, fold_constants
from compiler.analysis.interpolation import expand_inline_args
from compiler.core.include_expander import IncludeError, expand_includes
from compiler.core.lexer import Lexer, LexError
from compiler.core.parser import ParseError, Parser
from compiler.lowering import driver
from compiler.lowering.codegen.base import NotLowered
from compiler.lowering.lower import lower_program
from compiler.lowering.types import annotate
from runtime.diagnostics import PillarError
from tools import (
    fuzz_artifacts,
    fuzz_cache,
    fuzz_corpus,
    fuzz_engines,
    fuzz_history,
    fuzz_state,
    fuzz_targets,
    fuzz_templates,
    fuzz_timeouts,
)

REPO = Path(__file__).resolve().parent.parent
BUILD = REPO / "build" / "fuzz"

#: Below this much available memory a worker pool competes with the OS for
#: pages, which turns fast cases into false hang reports on an 8 GB laptop.
LOW_MEMORY_MB = 4096
#: A low-memory host should keep one worker; this is the friendly ceiling.
LOW_MEMORY_WORKERS = 1


def available_memory_mb() -> int | None:
    """Best-effort available memory in MB, or ``None`` when unknown."""
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                parts = line.split()
                if len(parts) >= 2:
                    return int(parts[1]) // 1024
    except (OSError, ValueError):
        pass
    try:
        pages = os.sysconf("SC_AVPHYS_PAGES")
        size = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and size > 0:
            return int(pages * size // (1024 * 1024))
    except (OSError, ValueError, AttributeError):
        pass
    return None


def suggest_workers(cpus: int | None = None, available_mb: int | None = None) -> int:
    """Pick a worker count that does not thrash a small laptop."""
    cores = max(1, cpus or os.cpu_count() or 1)
    available = available_memory_mb() if available_mb is None else available_mb
    if available is None:
        return cores
    if available < LOW_MEMORY_MB:
        return LOW_MEMORY_WORKERS
    if available < LOW_MEMORY_MB * 2:
        return min(2, cores)
    return min(cores, max(1, available // 2048))


def memory_warning(workers: int, available_mb: int | None = None) -> str | None:
    """Return a one-line warning when this machine is low on memory."""
    available = available_memory_mb() if available_mb is None else available_mb
    if available is None:
        return None
    suggested = suggest_workers(available_mb=available)
    if available < LOW_MEMORY_MB:
        return (
            f"memory: only {available} MB available; use --workers {suggested} "
            "on this host to avoid swap-induced false hangs"
        )
    if workers > suggested:
        return (
            f"memory: {available} MB available suggests --workers {suggested} "
            f"(asked for {workers})"
        )
    return None


def _warn_memory(workers: int) -> None:
    warning = memory_warning(workers)
    if warning:
        print(warning, file=sys.stderr)


# One case's budget. 80 ms left a straggler behind on a loaded two-core box, and
# a straggler is reported as a hang: 250 ms costs nothing on a case that
# finishes in 3 ms and stops the false hang.
STEP_SECONDS = 0.25
# What a run without `--seconds` may spend before it stops. `--keep-going`
# drops this budget: the case count then decides when the run ends.
DEFAULT_SECONDS = 300.0
# An unbounded run can last an hour, so it reports where it is on stderr; a
# bounded run prints nothing extra, which is what every existing caller sees.
PROGRESS_SECONDS = 30.0
# A lone timeout is a wall-clock verdict, so a worker the OS descheduled can
# miss the budget without the program looping. The case is re-run once with
# this budget before it counts as a hang.
RETRY_SECONDS = 3.0
# A timeout is only a hang if it survives a re-run with nothing else on the
# machine. The re-run happens once the worker pool has been torn down, so it is
# the one measurement in this harness that is not competing for a core.
VERIFY_SECONDS = 15.0
# A candidate is only worth reading if it is small, so a new one can be shrunk
# while its fingerprint holds. Off by default: it costs a run per attempt.
MINIMIZE_ATTEMPTS = 120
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
_IR_LABELS: set[str] = set()
_C99_EVERY = 0
_C99_DIR: Path | None = None
#: Sample the bytecode VM on one case in this many. The VM is the seventh
#: backend and lowers the AST on its own, so it is a third opinion and not a
#: second emitter reading the same IR: what it agrees about is the source.
_BYTECODE_EVERY = 0
#: Where the bytecode lane's labels live. They are that backend's own
#: (`bc:*`), so they are saved to their own file and never merged into the
#: shared ledger the other lanes compete over.
BYTECODE_CACHE = BUILD / "coverage-bytecode.json"
#: Per-lane moving averages of how long a normal case takes, loaded once per
#: worker. The budgets in `fuzz_timeouts` scale off these, so a host that is
#: uniformly slow raises its own clock instead of reporting a hang per case.
_LANE_BASELINES: dict[str, float] = {}
#: One timing sample in this many C runs is written down. Every run would put a
#: line per case on disk, and the average does not need that many: the counter is
#: per worker, so a small sweep of 300 cases has to reach it at all.
_TIMING_EVERY = 16
_timing_count = 0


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
        _IR_LABELS.add(f"ir:{name}")
        initialiser = node.__dict__.get("__init__")
        if not callable(initialiser) or getattr(initialiser, "_fuzz_label", ""):
            continue
        label = f"ir:{name}"

        def wrapped(
            self: Any,
            *args: Any,
            _fn: Any = initialiser,
            _label: str = label,
            _node_name: str = node.__name__,
            **kwargs: Any,
        ) -> None:
            _HITS.add(_label)
            # Credit every IR base class too: constructing a subclass reaches
            # its ancestors, so `ir:Node`/`ir:Expr`/... are covered whenever any
            # node of that family is built.
            for base in type(self).__mro__:
                base_label = f"ir:{base.__name__}"
                if base.__name__ != _node_name and base_label in _IR_LABELS:
                    _HITS.add(base_label)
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
    lane: dict[str, Any] | None = None
    reference: dict[str, Any] | None = None
    #: Which lane timed out, when the status is `suspect`. The re-run needs to
    #: know: a Python lane re-runs as Python, a C timeout has to be re-emitted,
    #: rebuilt and re-run as C. Left empty for every other status.
    suspect_lane: str = ""
    #: What the bytecode VM made of the same source, when it was sampled. Its
    #: labels never join `hits`: `bc:*` belongs to that backend alone.
    bytecode: dict[str, Any] | None = None
    bytecode_hits: str = ""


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


# Classes the reference wraps a real failure in; the real one is named inside.
_WRAPPER_CLASSES = {"RuntimeFailure", "OptionalChainMemberError"}
_DIAGNOSTIC = re.compile(r"error\[E\d+\]")


def _specific(detail: str) -> set[str]:
    """The exception classes in *detail*, minus the wrappers this project adds."""
    return _error_classes(detail) - _WRAPPER_CLASSES


def _panic_verdict(lane_detail: str, reference_detail: str) -> str | None:
    """How to read two failures, or `None` when they genuinely disagree.

    A disagreement needs evidence, so it takes two specific classes that differ.
    Three cases are agreement, not a bug: the reference rejected the program
    outright (its diagnostic code says so, so this is a refusal rather than a
    crash), either side named only a wrapper class, or the two named a shared
    class -- the message is prose, and the two hosts word it differently.
    """
    if _DIAGNOSTIC.search(reference_detail):
        return "reference_refused"
    lane_classes = _specific(lane_detail)
    reference_classes = _specific(reference_detail)
    if not lane_classes or not reference_classes or lane_classes & reference_classes:
        return "both_raise"
    return None


_ERROR_CLASS = re.compile(r"\b([A-Z][A-Za-z]*(?:Error|Failure|Exception))\b")


def _error_classes(detail: str) -> set[str]:
    """Every exception class named in `_describe`'s text.

    The reference wraps what it reports -- `RuntimeFailure: ZeroDivisionError:
    ...`, `OptionalChainMemberError: AttributeError: ...` -- while the lane hands
    back the bare class. Comparing first tokens would call every wrapped failure
    a disagreement, so this collects the classes named anywhere and lets the two
    sides intersect.
    """
    return set(_ERROR_CLASS.findall(detail))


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
        _parsed = Parser(Lexer(source).lex()).parse_program()
        try:
            _parsed = expand_includes(_parsed, Path("fuzz.poly").resolve())
        except (IncludeError, OSError, UnicodeError, ValueError):  # noqa: S110
            pass
        program = expand_inline_args(_parsed)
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
        # `polyglot run` folds constants before any lane sees the program, and
        # the folder is where a constant that does not fit its declared type is
        # refused. Without it here a case is kept that both sides would have
        # rejected at the front door.
        program = fold_constants(program)
    except ConstFoldError as refusal:
        return Outcome(
            index, "front_end_refused", detail=str(refusal), name=name, feature=feature
        )

    try:
        module = lower_program(program)
        annotate(module)
    except PillarError as refusal:
        # A coded front-end refusal (a condition that is not a bool, say): the
        # program never reached a lane, so it is not a lowering crash.
        return Outcome(
            index,
            "front_end_refused",
            detail=str(refusal),
            name=name,
            feature=feature,
        )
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

    lane_started = time.perf_counter()
    lane = _execute(text, run_main=True)
    lane_seconds = time.perf_counter() - lane_started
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
            suspect_lane="python",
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
        verdict = _panic_verdict(lane["detail"], reference["detail"])
        if verdict is not None:
            return Outcome(
                index,
                verdict,
                hits=snapshot(hits),
                name=name,
                feature=feature,
                lane=lane,
                reference=reference,
            )
        lane_classes = _specific(lane["detail"])
        reference_classes = _specific(reference["detail"])
        detail = (
            f"lane raised {_name(lane_classes)}, reference raised "
            f"{_name(reference_classes)}: {lane['detail']} / {reference['detail']}"
        )
        return Outcome(
            index,
            "candidate",
            "panic_mismatch",
            detail,
            _fingerprint("panic_mismatch", feature, detail),
            source,
            name,
            feature,
            mutations,
            lane=lane,
            reference=reference,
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
            lane=lane,
            reference=reference,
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
            lane=lane,
            reference=reference,
        )
    agreed = _maybe_c99(
        index,
        module,
        lane,
        Outcome(index, "agree", hits=snapshot(hits), name=name, feature=feature),
        source,
        name,
        feature,
        mutations,
        observed=lane_seconds,
    )
    if agreed.status not in {"agree", "agree_c99"}:
        # The bytecode sample is only a third opinion: two lanes already
        # disagree, and a third answer would blur which pair is wrong.
        return agreed
    return _maybe_bytecode(
        index,
        source,
        reference,
        agreed,
        name=name,
        feature=feature,
        mutations=mutations,
    )


def _sample_timing(lane_name: str, seconds: float) -> None:
    """Write one in `_TIMING_EVERY` normal runs down for the next campaign."""
    global _timing_count
    _timing_count += 1
    if _timing_count % _TIMING_EVERY:
        return
    fuzz_timeouts.record_sample(BUILD, lane_name, seconds)


def _suspect_c99(
    index: int,
    lane_name: str,
    detail: str,
    source: str,
    name: str,
    feature: str,
    mutations: tuple[str, ...],
    hits: str,
) -> Outcome:
    """A C99 timeout is a question for `_confirm_hangs`, not a candidate."""
    return Outcome(
        index,
        "suspect",
        lane_name,
        detail,
        _fingerprint(lane_name, feature, "hang"),
        source,
        name,
        feature,
        mutations,
        hits=hits,
        suspect_lane=lane_name,
    )


def _cleared(suspect: Outcome, detail: str) -> Outcome:
    """A timeout that did not survive its own re-run.

    `timeout_swap` when the host was paging -- the timeout is then a fact about
    the machine and worth counting, because it is what turns a good sweep into
    a page of false bugs -- and `timeout_cleared` when it was merely busy.
    """
    status = "timeout_swap" if fuzz_timeouts.swap_in_use() else "timeout_cleared"
    return Outcome(
        suspect.index,
        status,
        detail=detail,
        name=suspect.name,
        feature=suspect.feature,
    )


def _confirm_c99(suspect: Outcome) -> Outcome:
    """Re-emit, rebuild and re-run one C timeout, alone, at the lane ceiling.

    The pool is gone by the time this runs, so a second timeout is the program
    and not the host. The two lanes keep their own verdicts: a compiler that
    never returned is `timeout_compile`, a binary that never finished is
    `true_infinite_loop`.
    """
    try:
        module = driver.lower_text(suspect.source)
    except BaseException as error:  # the lane refuses what it used to run
        return _cleared(suspect, f"the lane now refuses it: {_describe(error)}")
    try:
        text = driver.emit(module, "c99", source_name=f"fuzz_{suspect.index}.c")
    except NotLowered as refusal:
        return _cleared(suspect, f"the lane now refuses it: {refusal}")
    except BaseException as error:
        return Outcome(
            suspect.index,
            "candidate",
            "c99_emit_crash",
            f"{type(error).__name__}: {error}",
            _fingerprint("c99_emit_crash", suspect.feature, str(error)),
            suspect.source,
            suspect.name,
            suspect.feature,
            suspect.mutations,
        )
    cc = shutil.which("cc") or shutil.which("gcc")
    if cc is None:
        return _cleared(suspect, "no C compiler to confirm the timeout with")
    policy = fuzz_timeouts.lane
    with tempfile.TemporaryDirectory(prefix="fuzz-confirm-") as scratch:
        c_source = Path(scratch) / "case.c"
        binary = Path(scratch) / "case"
        c_source.write_text(text, encoding="utf-8")
        try:
            build = subprocess.run(
                [cc, "-std=gnu11", "-w", str(c_source), "-o", str(binary)],
                check=False,
                capture_output=True,
                text=True,
                timeout=policy("c99_compile").ceiling,
            )
        except subprocess.TimeoutExpired:
            return Outcome(
                suspect.index,
                "candidate",
                "timeout_compile",
                f"cc exceeded {policy('c99_compile').ceiling:g}s with nothing else running",
                _fingerprint("timeout_compile", suspect.feature, "cc"),
                suspect.source,
                suspect.name,
                suspect.feature,
                suspect.mutations,
            )
        if build.returncode != 0:
            return Outcome(
                suspect.index,
                "candidate",
                "c99_build",
                _cc_error(build.stderr),
                _fingerprint("c99_build", suspect.feature, _cc_error(build.stderr)),
                suspect.source,
                suspect.name,
                suspect.feature,
                suspect.mutations,
            )
        try:
            finished = subprocess.run(
                [str(binary)],
                check=False,
                capture_output=True,
                text=True,
                timeout=policy("c99_run").ceiling,
            )
        except subprocess.TimeoutExpired:
            return Outcome(
                suspect.index,
                "candidate",
                "true_infinite_loop",
                f"the C program exceeded {policy('c99_run').ceiling:g}s with nothing else running",
                _fingerprint("true_infinite_loop", suspect.feature, "c99"),
                suspect.source,
                suspect.name,
                suspect.feature,
                suspect.mutations,
            )
    return _cleared(
        suspect,
        f"finished in under {policy('c99_run').ceiling:g}s with no competition "
        f"(exit {finished.returncode})",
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
        if suspect.suspect_lane.startswith("c99"):
            verdicts.append(_confirm_c99(suspect))
            continue
        try:
            text = driver.emit(
                driver.lower_text(suspect.source),
                "python",
                source_name=f"fuzz_{suspect.index}.poly",
            )
        except BaseException as error:  # the lane refuses what it used to run
            verdicts.append(
                _cleared(suspect, f"the lane now refuses it: {_describe(error)}")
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
                _cleared(suspect, f"finished in under {seconds:g}s with no competition")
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
    *,
    observed: float = 0.0,
) -> Outcome:
    """Sample the C99 lane and report the first cross-lane disagreement.

    This is the second oracle: two lanes read the same IR, so a difference in
    stdout is a defect in one of them. It costs a ``cc`` build per case, which
    is why it is sampled by ``--c99-every`` and off by default.

    The compile and the run are two different measurements with two different
    budgets, and neither timeout is a verdict: a timeout here is a ``suspect``
    that ``_confirm_hangs`` re-runs alone, because 3195 `c99_hang` candidates on
    one swapping laptop all replayed as `agree`.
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
    compile_budget = fuzz_timeouts.budget(
        "c99_compile", baseline=_LANE_BASELINES.get("c99_compile")
    )
    try:
        build = subprocess.run(
            [cc, "-std=gnu11", "-w", str(c_source), "-o", str(binary)],
            check=False,
            capture_output=True,
            text=True,
            timeout=compile_budget,
        )
    except subprocess.TimeoutExpired:
        return _suspect_c99(
            index,
            "c99_compile",
            f"cc did not finish in {compile_budget:g}s",
            source,
            name,
            feature,
            mutations,
            hits,
        )
    if build.returncode != 0:
        return candidate("c99_build", _cc_error(build.stderr))
    run_budget = fuzz_timeouts.budget(
        "c99_run",
        observed=observed,
        baseline=_LANE_BASELINES.get("c99_run"),
    )
    started = time.perf_counter()
    try:
        finished = subprocess.run(
            [str(binary)],
            check=False,
            capture_output=True,
            text=True,
            timeout=run_budget,
        )
    except subprocess.TimeoutExpired:
        return _suspect_c99(
            index,
            "c99_run",
            f"the C program did not finish in {run_budget:g}s",
            source,
            name,
            feature,
            mutations,
            hits,
        )
    _sample_timing("c99_run", time.perf_counter() - started)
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


def _maybe_bytecode(
    index: int,
    source: str,
    python_out: dict[str, Any],
    base: Outcome,
    *,
    name: str,
    feature: str,
    mutations: tuple[str, ...],
) -> Outcome:
    """Sample the bytecode VM and report its own disagreement.

    The third opinion, and a different question from the C99 sample: that one
    asks whether a second emitter reads the same IR the same way, this one
    whether a different backend reads the same *source* the same way.

    A program the VM declines by name is `bytecode_skipped`. That is a boundary,
    not a defect: the refusal carries the phase, so the count measures the
    subset instead of burying it in false bugs. A VM that prints or raises
    something else is a candidate against this backend, with the reference left
    untouched in the report.
    """
    if not _BYTECODE_EVERY or index % _BYTECODE_EVERY:
        return base
    if python_out["kind"] != "ok":
        return base
    from bytecode.fuzz import compare

    expected = python_out["stdout"]
    if python_out["value"] is not None:
        expected += f"{python_out['value']}\n"
    result = compare(source, expected)
    hits = snapshot(set(result.hits))
    if result.agrees:
        return replace(base, bytecode=result.as_dict(), bytecode_hits=hits)
    if result.skipped:
        return replace(
            base,
            status="bytecode_skipped",
            bytecode=result.as_dict(),
            bytecode_hits=hits,
        )
    detail = f"{result.detail}"
    return Outcome(
        index,
        "candidate",
        f"bytecode_{result.kind}",
        detail,
        _fingerprint(f"bytecode_{result.kind}", feature, detail),
        source,
        name,
        feature,
        mutations,
        lane={
            "kind": "ok" if result.kind == "stdout_mismatch" else "raise",
            "stdout": result.stdout,
            "value": result.value,
            "detail": result.detail,
        },
        reference={
            "kind": "ok",
            "stdout": python_out["stdout"],
            "value": python_out["value"],
        },
        bytecode=result.as_dict(),
        bytecode_hits=hits,
    )


def _run_chunk(
    specs: Sequence[tuple[int, str, str, str, tuple[str, ...]]],
) -> list[Outcome]:
    return [_run_case(spec) for spec in specs]


def save_bytecode_ledger(report: Report, path: Path | None = None) -> str:
    """Save the bytecode lane's labels to that backend's own ledger.

    The shared cache measures the other lanes against one another, so a `bc:*`
    label must never land there: a label that only the seventh backend can reach
    would look like coverage the per-lane comparison earned.  The hits are
    written to ``BYTECODE_CACHE`` -- the same file ``python -m bytecode.trace``
    reads -- and reported as this backend's numbers alone.
    """
    if not report.bytecode_hits:
        return ""
    from bytecode.trace import TARGETS, Ledger

    ledger = Ledger(path if path is not None else BYTECODE_CACHE).load()
    ledger.absorb(report.bytecode_hits)
    path = ledger.save()
    covered = len(ledger.hits & set(TARGETS))
    return (
        f"bytecode coverage: {covered}/{len(TARGETS)} labels reached "
        f"(saved to {path})"
    )


def _init_worker(c99_every: int = 0, bytecode_every: int = 0) -> None:
    global _C99_EVERY, _BYTECODE_EVERY, _LANE_BASELINES
    _C99_EVERY = c99_every
    _BYTECODE_EVERY = bytecode_every
    # Read once per worker: the budgets are built from the last campaign's
    # timings, and a worker that re-read them per case would reload the file
    # 50 000 times for a number that does not change mid-run.
    _LANE_BASELINES = fuzz_timeouts.baselines(BUILD)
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
    if bytecode_every:
        # The same reason as the reference import above: the VM pulls in a
        # lowerer and a heap, and an alarm that landed inside that import would
        # leave a half-built module behind for every later sample.
        import bytecode.fuzz  # noqa: F401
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
    lane: dict[str, Any] | None = None
    reference: dict[str, Any] | None = None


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
        self.host: dict[str, Any] = {}
        #: What the bytecode samples came back with, by kind, and the labels
        #: they reached. Both are kept out of `statuses`/`hits`: a `bc:*` label
        #: is this backend's coverage and must not count toward another lane's.
        self.bytecode: Counter[str] = Counter()
        self.bytecode_hits: set[str] = set()

    def absorb_bytecode(self, outcome: Outcome) -> None:
        """Record a sampled bytecode verdict without touching the shared sets."""
        if outcome.bytecode is None:
            return
        self.bytecode[str(outcome.bytecode.get("kind", ""))] += 1
        if outcome.bytecode_hits:
            self.bytecode_hits.update(outcome.bytecode_hits.split("\x1f"))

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
                    lane=outcome.lane,
                    reference=outcome.reference,
                )
            else:
                existing.count += 1

    def absorb_hits(self, packed: str) -> None:
        if packed:
            self.hits.update(packed.split("\x1f"))

    def expected_kinds(self, allow: dict[str, Any]) -> None:
        """Move candidates an allowlist calls known out of the bug count."""
        known = allow.get("expected", {}) if isinstance(allow, dict) else {}
        if not isinstance(known, dict):
            print(
                "warning: skipping malformed allowlist: 'expected' is not an object",
                file=sys.stderr,
            )
            return
        for fingerprint, candidate in list(self.candidates.items()):
            for kind, rules in known.items():
                if not isinstance(kind, str) or candidate.kind != kind:
                    continue
                if isinstance(rules, dict):
                    entries = [rules]
                elif isinstance(rules, list):
                    entries = rules
                else:
                    print(
                        f"warning: skipping malformed rule entry for {kind!r}: "
                        f"{rules!r}",
                        file=sys.stderr,
                    )
                    continue
                matched_rule: dict[str, Any] | None = None
                for entry in entries:
                    if not isinstance(entry, dict):
                        print(
                            f"warning: skipping malformed rule entry for {kind!r}: "
                            f"{entry!r}",
                            file=sys.stderr,
                        )
                        continue
                    if self._rule_matches(entry, candidate):
                        matched_rule = entry
                        break
                if matched_rule is None:
                    continue
                candidate.detail = (
                    f"expected: {matched_rule.get('reason', '')}; {candidate.detail}"
                )
                self.expected[kind] += 1
                del self.candidates[fingerprint]
                break

    @staticmethod
    def _rule_matches(rule: dict[str, Any], candidate: Any) -> bool:
        """Whether *rule* applies to *candidate*, honouring every constraint."""
        # Item 11: expiry check
        expiry = rule.get("expiry")
        if expiry:
            try:
                if datetime.date.fromisoformat(expiry) < datetime.date.today():
                    return False
            except (RuntimeError, OSError, ValueError, TypeError):  # noqa: S110
                pass
        features = rule.get("features")
        if features is not None and getattr(candidate, "feature", "") not in features:
            return False
        fingerprints = rule.get("fingerprints")
        if fingerprints is not None and getattr(candidate, "fingerprint", "") not in (
            fingerprints
        ):
            return False
        codes = rule.get("codes")
        if codes is not None:
            detail = getattr(candidate, "detail", "") or ""
            seen = set(re.findall(r"\bE\d{3}\b", detail))
            if not (
                seen.intersection(codes) or any(str(code) in detail for code in codes)
            ):
                return False
        # Item 12: regex matching
        regexes = rule.get("regex") or rule.get("regexes")
        if isinstance(regexes, str):
            regexes = [regexes]
        if regexes:
            detail = getattr(candidate, "detail", "") or ""
            if not any(re.search(rx, detail) for rx in regexes):
                return False
        return True

    @property
    def bugs(self) -> list[Candidate]:
        return sorted(self.candidates.values(), key=lambda item: item.fingerprint)

    def summary(self) -> str:
        rate = self.cases / self.elapsed if self.elapsed else 0.0
        lines = [
            f"cases {self.cases} in {self.elapsed:.1f}s ({rate:.0f}/s)",
            self._host_line(),
            f"statuses: {', '.join(f'{k}={v}' for k, v in self.statuses.items())}",
            f"distinct suspects: {len(self.candidates)} (unconfirmed: replay "
            f"before calling them bugs) (expected {sum(self.expected.values())})",
            f"kinds: {', '.join(f'{k}={v}' for k, v in self.kinds.items()) or 'none'}",
        ]
        if self.bytecode:
            sampled = sum(self.bytecode.values())
            detail = ", ".join(f"{k}={v}" for k, v in sorted(self.bytecode.items()))
            lines.append(
                f"bytecode: {sampled} sampled ({detail}); "
                f"{len(self.bytecode_hits)} bc:* labels reached"
            )
        if fuzz_timeouts.swap_in_use():
            lines.append(
                f"note: the host was paging ({fuzz_timeouts.swap_fraction():.0%} of "
                "swap in use), so a timeout above is more likely the machine "
                "than the program -- replay these before triage"
            )
        return "\n".join(line for line in lines if line)

    def _host_line(self) -> str:
        """What the machine was doing, since the budget is wall clock."""
        if not self.host:
            return ""
        load = self.host.get("load", 0.0)
        return (
            f"host: {self.host.get('cpus', '?')} cpus, "
            f"{self.host.get('workers', '?')} workers, load {load:.1f}"
        )


def _load_allow(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _still_fails(source: str, feature: str, fingerprint: str) -> bool:
    """Does this program still produce the same candidate?

    The minimizer spends one predicate call per attempt, so it must not pay for
    the pool, the coverage instrumentation or the c99 lane. The feature has to
    travel with it: the fingerprint is a hash of kind, feature and detail, so a
    placeholder feature would never match the case being shrunk.
    """
    outcome = _run_case_body((0, source, "minimize", feature, ()))
    return outcome.status == "candidate" and outcome.fingerprint == fingerprint


def _write_case_directory(
    directory: Path,
    candidate: Candidate,
    *,
    minimize: bool,
) -> tuple[Path, bool]:
    """Write the case as a directory a person can rerun without this driver.

    A flat `.poly` is enough to read the bug; the directory adds the two sides'
    logs, the provenance the fingerprint came from, and a `reproduce.sh` that
    runs the same program through `check`, both lanes and the C compiler.
    """
    directory.mkdir(parents=True, exist_ok=True)
    verdict: dict[str, Any] = {
        "status": "candidate",
        "layer": 1,
        "detail": candidate.detail,
        "lane": _side(candidate.lane, "the python lane"),
        "reference": _side(candidate.reference, "the reference"),
    }
    record = fuzz_artifacts.Case(
        fingerprint=candidate.fingerprint,
        kind=candidate.kind,
        name=candidate.name,
        feature=candidate.feature,
        index=candidate.index,
        mutations=candidate.mutations,
        compiler_hash=fuzz_state.compiler_hash(REPO),
        targets_hash=fuzz_state.targets_hash(REPO),
        run=0,
    )
    reduced = None
    if minimize:
        reduced = fuzz_artifacts.minimize(
            candidate.source,
            lambda text: _still_fails(text, candidate.feature, candidate.fingerprint),
            attempts=MINIMIZE_ATTEMPTS,
        )
        if reduced.strip() == candidate.source.strip():
            reduced = None
    path = fuzz_artifacts.write_case(
        directory, candidate.source, verdict, record, minimized=reduced
    )
    return path, reduced is not None


def _merge_state_into_guide(guide: Any) -> None:
    """Fold fuzz_driver's reached labels into this cache when present.

    The two tools keep separate stores; without this, a run of fuzz_driver
    leaves fast_fuzz's reached count stale (often zero).
    """
    state_path = REPO / "build" / "fuzz" / "state.json"
    if not state_path.exists():
        return
    try:
        body = json.loads(state_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return
    reached = {
        key
        for key, target in dict(body.get("targets", {})).items()
        if str(target.get("state", "uncovered")) != "uncovered"
    }
    if reached:
        fuzz_cache.merge_hits(guide, reached, 0)


def _name(classes: set[str]) -> str:
    return "/".join(sorted(classes)) if classes else "something unnamed"


def _side(side: dict[str, Any] | None, absent: str) -> dict[str, Any]:
    if not side:
        return {"kind": "", "detail": absent, "value": "", "stdout": ""}
    return {
        "kind": side.get("kind", ""),
        "error_type": _name(_error_classes(side.get("detail", ""))),
        "detail": side.get("detail", ""),
        "value": _show(side.get("value")),
        "stdout": side.get("stdout", ""),
    }


def _write_artifacts(
    report: Report, directory: Path, *, minimize: bool = False
) -> Path:
    """Write the cases, an index and a readable report.

    Each bug lands twice on purpose: a flat `.poly` to read and a directory with
    the manifest, the two logs and `reproduce.sh` to actually rerun it. Dropping
    the directory is what left an earlier sweep's findings unreproducible -- the
    report named files the driver had already replaced on the next run.
    """
    directory.mkdir(parents=True, exist_ok=True)
    candidates = directory / "candidates"
    candidates.mkdir(exist_ok=True)
    cases = directory / "cases"
    index: list[dict[str, Any]] = []
    for candidate in report.bugs:
        filename = f"{candidate.kind}_{candidate.fingerprint}.poly"
        (candidates / filename).write_text(candidate.source, encoding="utf-8")
        case, reduced = _write_case_directory(
            cases / f"{candidate.kind}_{candidate.fingerprint}",
            candidate,
            minimize=minimize,
        )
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
                "case": str(case),
                "reduced": reduced,
            }
        )
    (directory / "index.json").write_text(
        json.dumps({"host": report.host, "bugs": index}, indent=2),
        encoding="utf-8",
    )
    lines = [
        "# Fast differential fuzz",
        "",
        report.summary(),
        "",
        "## Suspects (unconfirmed -- replay before filing)",
        "",
    ]
    for item in index:
        lines.append(
            f"- `{item['kind']}` {item['fingerprint']} ({item['feature']}, seen {item['seen']})"
        )
        lines.append(f"  - {item['detail']}")
        lines.append(f"  - fingerprint: `{item['fingerprint']}`")
        lines.append(f"  - `{item['file']}`")
        lines.append(f"  - reproduce: `{item['case']}/reproduce.sh`")
        candidate = next(
            (c for c in report.bugs if c.fingerprint == item["fingerprint"]), None
        )
        if candidate is not None:
            lane = _side(candidate.lane, "the python lane")
            reference = _side(candidate.reference, "the reference")
            lines.append("  - side by side:")
            lines.append(
                f"    - lane: {lane.get('kind', '')} {lane.get('detail', '')}"
                f" stdout={lane.get('stdout', '')!r} value={lane.get('value', '')}"
            )
            lines.append(
                f"    - reference: {reference.get('kind', '')} "
                f"{reference.get('detail', '')} stdout={reference.get('stdout', '')!r} "
                f"value={reference.get('value', '')}"
            )
            minimal = candidate.source
            lines.append("  - minimal reproducing source:")
            for source_line in minimal.splitlines():
                lines.append(f"    {source_line}")
    try:
        from tools import fuzz_cache as _fc

        _targets = _fc.discover_targets(REPO)
        _missing = [label for label in _targets if label not in report.hits]
        lines += ["", "## Coverage", ""]
        lines.append(
            f"- reached: {len(report.hits)}/{len(_targets)} labels "
            f"({len(report.hits) / len(_targets):.0%})"
        )
        lines.append(f"- missing: {len(_missing)}")
        for label in _missing:
            lines.append(f"  - {label}")
    except (RuntimeError, OSError, ValueError, TypeError):  # noqa: S110
        pass
    (directory / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return directory / "report.md"


def baseline(workers: int, artifacts: Path, cache_path: Path | None = None) -> int:
    """Run every untouched seed through both lanes and print a parity table."""
    _init_worker(1)
    rows = []
    hits: set[str] = set()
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
        if outcome.hits:
            hits.update(outcome.hits.split("\x1f"))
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
    if cache_path is None:
        cache_path = REPO / "build" / "fuzz" / "coverage.json"
    guide = fuzz_cache.load(cache_path, repo=REPO)
    fuzz_cache.merge_hits(guide, hits, len(rows))
    _merge_state_into_guide(guide)
    fuzz_cache.save(guide, cache_path)
    print(
        f"coverage: {len(guide.hits)}/{len(guide.targets)} labels reached "
        f"({guide.coverage():.0%})"
    )
    missing = guide.uncovered
    print(f"missing labels: {len(missing)}")
    for label in missing[:20]:
        print(f"  {label}")
    return 0


def _host(workers: int) -> dict[str, Any]:
    """What the machine looked like when the run started."""
    try:
        load = os.getloadavg()[0]
    except (OSError, AttributeError):  # not every platform has it
        load = 0.0
    return {"cpus": os.cpu_count() or 1, "workers": workers, "load": round(load, 2)}


def _case_fingerprint(path: Path) -> str:
    """The fingerprint a case was filed under, from its manifest or its name.

    `fuzz_artifacts.write_case` names a directory `<kind>_<fingerprint>` and
    leaves the same fingerprint in `manifest.json`; the flat `.poly` files an
    older sweep wrote say `<kind>_<name>_<fingerprint>`. Either way the last
    twelve characters after the kind are it.
    """
    manifest = path.parent / "manifest.json"
    if manifest.is_file():
        try:
            found = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            found = {}
        fingerprint = str(found.get("fingerprint", ""))
        if fingerprint:
            return fingerprint
    tail = path.stem.rsplit("_", 1)[-1]
    return tail if len(tail) == 12 else ""


def replay(
    directory: Path,
    *,
    update_report: bool = False,
    report_path: Path | None = None,
) -> int:
    """Re-run the cases a previous sweep kept and say which still fail.

    A stored candidate is a claim about a compiler that no longer exists, and a
    report that only ever gets overwritten cannot answer "did the fix land".
    This walks the case directories, or the flat `.poly` files an older driver
    wrote, and prints one line per case: `still` or `fixed`.

    With *update_report* the campaign page is updated too, so a row marked
    `fixed` is the same claim as the line that printed it: the case was re-run
    against this tree and agreed.
    """
    _init_worker(1)
    cases: list[tuple[Path, str, str]] = []
    for path in sorted(directory.rglob("source.poly")):
        cases.append((path, path.parent.name, path.read_text(encoding="utf-8")))
    for path in sorted(directory.glob("candidates/*.poly")):
        cases.append((path, path.stem, path.read_text(encoding="utf-8")))
    if not cases:
        print(f"no cases under {directory}")
        return 1
    still = 0
    verdicts: dict[str, str] = {}
    for path, name, source in cases:
        outcome = _run_case_body((0, source, name, "replay", ()))
        verdict = "still" if outcome.status == "candidate" else "fixed"
        if outcome.status == "candidate":
            still += 1
        detail = outcome.kind or outcome.status
        print(f"{verdict:<6} {name:<48} {detail}")
        fingerprint = _case_fingerprint(path)
        if fingerprint:
            verdicts[fingerprint] = verdict
    print(f"\n{still} of {len(cases)} cases still fail")
    if update_report and verdicts:
        _update_report(verdicts, report_path or BUILD / "history.json")
    return 0 if still == 0 else 1


def _update_report(verdicts: dict[str, str], path: Path) -> None:
    """Carry the replay's verdicts into the campaign page, or say why not.

    The page lives with the artifacts, not with the case directory, so a replay
    of a copied-out case set updates nothing rather than the wrong page; an
    explicit `--report` is how a caller says which page it means.
    """
    history, problem = fuzz_history.load(path)
    if problem:
        print(f"report: {problem}; bug statuses left alone", file=sys.stderr)
        return
    if history is None:
        print(f"report: no campaign page at {path}; bug statuses left alone")
        return
    confirmed, fixed, unknown = fuzz_history.mark_replay(history, verdicts)
    try:
        page = fuzz_history.save(path, history)
    except OSError as error:
        print(f"report: could not update {path} ({error})", file=sys.stderr)
        return
    print(
        f"report: {confirmed} confirmed, {fixed} fixed"
        + (f", {unknown} not on the page" if unknown else "")
        + f" -> {page}"
    )


def _confirmed_bugs(bugs: Sequence[Any], path: Path | None = None) -> set[str]:
    """Which of this run's suspects the campaign page already re-proved.

    Only a replay can turn a lead into a bug: it re-runs the kept case against
    this tree, and `fuzz_history.mark_replay` writes `confirmed` when the case
    still fails. The gate reads that status instead of the run's own opinion,
    which is the one that produced 3195 false `c99_hang` on a swapping laptop.
    """
    history, problem = fuzz_history.load(path or BUILD / "history.json")
    if problem:
        print(f"report: {problem}", file=sys.stderr)
    if history is None:
        return set()
    return {
        item.fingerprint
        for item in bugs
        if (history.bugs.get(item.fingerprint) or {}).get("status") == "confirmed"
    }


def resolve_budget(seconds: float | None, keep_going: bool) -> float | None:
    """How long a run may take; ``None`` means "until ``--cases`` is reached".

    ``--seconds`` is the real budget when it is given. Without it a run stops
    after :data:`DEFAULT_SECONDS`, unless ``--keep-going`` asks for the case
    count to be the only limit -- a 100000-case run that quietly ended at the
    five-minute mark was exactly the confusion this flag removes.
    """
    if seconds is not None:
        return seconds
    return None if keep_going else DEFAULT_SECONDS


def run(
    *,
    cases: int,
    seconds: float | None,
    workers: int,
    seed: int,
    allow_path: Path,
    artifacts: Path,
    cache_path: Path,
    c99_every: int = 0,
    bytecode_every: int = 0,
    minimize: bool = False,
) -> Report:
    """Run the budget, merging coverage and writing artifacts.

    ``seconds=None`` means no time budget: the loop runs until ``cases`` is
    reached, which is what ``--keep-going`` asks for.
    """
    guide = fuzz_cache.load(cache_path, repo=REPO)
    weights = [
        float(guide.weight_for(seed_item.expects)) for seed_item in fuzz_targets.SEEDS
    ]
    started = time.perf_counter()
    report = Report()
    report.host = _host(workers)
    specs = (
        (case.index, case.source, case.name, case.feature, case.mutations)
        for case in fuzz_targets.iter_cases(seed, cases, weights)
    )
    deadline = None if seconds is None else started + seconds
    next_progress = started + PROGRESS_SECONDS
    suspects: list[Outcome] = []
    pool = mp.Pool(
        processes=max(1, workers),
        initializer=_init_worker,
        initargs=(c99_every, bytecode_every),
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
                report.absorb_bytecode(outcome)
            now = time.perf_counter()
            if now >= next_progress:
                # A run can last an hour with nothing on screen.  The clock is
                # printed either way; only a bounded run can say what is left.
                next_progress = now + PROGRESS_SECONDS
                spent = now - started
                left = (
                    ""
                    if deadline is None
                    else f", {max(0.0, deadline - now):.0f}s left"
                )
                print(
                    f"progress: {report.cases}/{cases} cases in {spent:.0f}s{left}",
                    file=sys.stderr,
                    flush=True,
                )
            if deadline is not None and now >= deadline:
                break
    finally:
        pool.terminate()
        pool.join()
    for verdict in _confirm_hangs(suspects):
        report.add(verdict)
    report.elapsed = time.perf_counter() - started
    # Fold this campaign's C timings into the baseline the next one starts from.
    fuzz_timeouts.fold_samples(BUILD)
    return report


def iter_corpus_files(corpus_dir: Path) -> Iterable[Path]:
    """Yield ``*.poly`` files one at a time without building a file list."""
    try:
        entries = os.scandir(corpus_dir)
    except OSError:
        return
    with entries:
        for entry in entries:
            try:
                if entry.is_file() and entry.name.endswith(".poly"):
                    yield Path(entry.path)
            except OSError:
                continue


def evaluate_corpus(
    corpus_dir: Path,
    *,
    allow_path: Path | None = None,
    artifacts: Path | None = None,
    cache_path: Path | None = None,
    c99_every: int = 1,
    bytecode_every: int = 0,
    bytecode_cache: Path | None = None,
    minimize: bool = False,
    emit_json: bool = False,
    no_global_record: bool = False,
) -> int:
    from tools import fuzz_oracles

    _warn_memory(1)
    started = time.perf_counter()
    report = Report()
    guide = fuzz_cache.load(cache_path, repo=REPO)
    before_hits = set(guide.hits)
    parse_rejected = 0
    codegen_errors = 0
    runtime_failures = 0
    total = 0
    for i, path in enumerate(iter_corpus_files(corpus_dir)):
        total += 1
        try:
            src = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            print(f"runtime_crash: {path}: {error}", file=sys.stderr)
            runtime_failures += 1
            continue
        try:
            deep = c99_every > 0 and (i % c99_every == 0)
            sample_bytecode = bytecode_every > 0 and (i % bytecode_every == 0)
            verdict = fuzz_oracles.evaluate(
                i,
                src,
                name=path.stem,
                feature="corpus",
                deep=deep,
                sanitize=True,
                bytecode=sample_bytecode,
            )
        except BaseException as error:  # one bad sample must not stop the run
            print(f"runtime_crash: {path}: {error}", file=sys.stderr)
            runtime_failures += 1
            continue
        if verdict.status in {"parse_error", "refused_by_front_end"}:
            parse_rejected += 1
        elif verdict.status in {"lane_refuses", "unlowered"} or (
            verdict.is_bug and any(token in verdict.kind for token in ("build", "emit"))
        ):
            codegen_errors += 1
        elif verdict.is_bug:
            runtime_failures += 1
        fp = (
            _fingerprint(verdict.kind, "corpus", verdict.detail)
            if verdict.is_bug
            else ""
        )
        outcome = Outcome(
            index=i,
            status="candidate" if verdict.is_bug else verdict.status,
            kind=verdict.kind,
            detail=verdict.detail,
            fingerprint=fp,
            source=src,
            name=path.stem,
            feature="corpus",
            hits=snapshot(set(verdict.hits)),
            lane=vars(verdict.lane) if verdict.lane else None,
            reference=vars(verdict.reference) if verdict.reference else None,
            bytecode=verdict.extra.get("bytecode"),
            bytecode_hits=snapshot(set(verdict.extra.get("bytecode_hits", ()))),
        )
        report.add(outcome)
        report.absorb_hits(outcome.hits)
        # emit_hits (c99/zig codegen labels) are coverage too: credit them so
        # the missing-label count reflects what a run actually reached.
        if verdict.emit_hits:
            report.absorb_hits("\x1f".join(verdict.emit_hits))
        report.absorb_bytecode(outcome)
    if total == 0:
        print(f"no .poly files under {corpus_dir}")
        return 1
    report.elapsed = time.perf_counter() - started
    allow = _load_allow(allow_path)
    report.expected_kinds(allow)
    report_path = _write_artifacts(report, artifacts, minimize=minimize)
    if not no_global_record:
        fuzz_cache.merge_hits(guide, report.hits, report.cases)
        _merge_state_into_guide(guide)
        fuzz_cache.save(guide, cache_path)
    newly_hit = len(set(guide.hits) - before_hits)
    print(report.summary())
    print(
        f"corpus summary: total={total} "
        f"parse_rejected={parse_rejected} codegen_error={codegen_errors} "
        f"runtime_failure={runtime_failures} newly_hit={newly_hit}"
    )
    print(
        f"coverage: {len(guide.hits)}/{len(guide.targets)} labels reached ({guide.coverage():.0%})"
    )
    missing = guide.uncovered
    print(f"missing labels: {len(missing)}")
    for label in missing[:20]:
        print(f"  {label}")
    print(f"artifacts: {report_path}")
    ledger_line = save_bytecode_ledger(report, bytecode_cache)
    if ledger_line:
        print(ledger_line)
    if no_global_record:
        print("coverage: not recorded (--no-global-record)")
    if emit_json:
        print(
            json.dumps({"bugs": [item.__dict__ for item in report.bugs]}, default=str)
        )
    return 1 if report.bugs else 0


def clear_coverage(cache_path: Path) -> int:
    """Wipe the saved global coverage database."""
    path = Path(cache_path)
    try:
        path.unlink(missing_ok=True)
    except OSError as error:
        print(f"warning: could not clear {path}: {error}", file=sys.stderr)
        return 1
    print(f"cleared coverage: {path}")
    return 0


def import_coverage(source_path: Path, cache_path: Path) -> int:
    """Merge an external coverage snapshot into the saved database."""
    try:
        body = json.loads(Path(source_path).read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as error:
        print(f"error: could not read {source_path}: {error}", file=sys.stderr)
        return 1
    if isinstance(body, dict):
        hits = body.get("hits", body.get("labels", []))
    elif isinstance(body, list):
        hits = body
    else:
        print("error: coverage snapshot must be an object or a list", file=sys.stderr)
        return 1
    if not isinstance(hits, list):
        print("error: coverage snapshot has no hit list", file=sys.stderr)
        return 1
    guide = fuzz_cache.load(cache_path, repo=REPO)
    fuzz_cache.merge_hits(guide, {str(item) for item in hits}, 0)
    _merge_state_into_guide(guide)
    fuzz_cache.save(guide, cache_path)
    print(
        f"imported {len(hits)} labels: {len(guide.hits)}/{len(guide.targets)} reached"
    )
    return 0


#: Unsupported placeholders that no valid program lowers to.
_UNREACHABLE_IR = frozenset({"ir:IUnsupported", "ir:SUnsupported"})


def coverage_hints(verdict: Any, label: str, hits: set[str]) -> list[str]:
    """Explain why *label* was not hit after parse/codegen passed."""
    hints: list[str] = []
    status = getattr(verdict, "status", "")
    detail = getattr(verdict, "detail", "")
    lane = label.split(":", 1)[0]
    if status in {"parse_error", "refused_by_front_end"}:
        hints.append(f"the front end rejected the sample: {detail or status}")
        return hints
    if status in {"lane_refuses", "unlowered"}:
        hints.append(
            f"the Python lane refused the program before the {lane} branch ran: "
            f"{detail or status}"
        )
        return hints
    emits = getattr(verdict, "extra", {}).get("emit", [])
    for entry in emits:
        text = str(entry)
        if text.startswith(f"{lane}:") and "refused" in text:
            hints.append(f"the {lane} emitter refused this program: {text}")
    if label in _UNREACHABLE_IR:
        hints.append(
            "this IR class is an unsupported placeholder; valid programs do not "
            "lower to it"
        )
    elif lane == "zig" and not any(item.startswith("zig:") for item in hits):
        hints.append(
            "the zig lane was not reached; the program did not lower far enough for "
            "the zig emitter to run a method"
        )
    elif lane == "c99" and not any(item.startswith("c99:") for item in hits):
        hints.append(
            "the c99 lane was not reached; the program did not lower far enough for "
            "the c99 emitter to run a method"
        )
    elif lane == "python" and status == "agree":
        hints.append(
            "the program parsed and ran, but never entered this method; add the "
            "syntax this coverage branch handles"
        )
    elif status == "agree":
        hints.append(
            "the sample passed parse and codegen but did not enter this coverage "
            "branch; adjust the construct so the emitter takes that path"
        )
    else:
        hints.append(
            f"the sample reached the oracle with status {status or 'unknown'} but did "
            "not record this label"
        )
    return hints


def single_coverage(
    path: Path,
    *,
    cache_path: Path | None = None,
    json_output: bool = False,
    expect_labels: Sequence[str] = (),
) -> int:
    """Run one sample, report labels hit, and diagnose missing targets."""
    from tools import fuzz_oracles

    _init_worker(0)
    source = Path(path).read_text(encoding="utf-8")
    verdict = fuzz_oracles.evaluate(
        0,
        source,
        name=Path(path).stem,
        feature="single",
        deep=False,
        sanitize=False,
        emit_lanes=("c99", "zig"),
    )
    hits = sorted(set(verdict.hits) | set(verdict.emit_hits))
    hit_set = set(hits)
    expected = [label for label in expect_labels if label]
    missing = [label for label in expected if label not in hit_set]
    hints = {label: coverage_hints(verdict, label, hit_set) for label in missing}
    if json_output:
        payload: dict[str, Any] = {
            "file": str(path),
            "labels": hits,
            "count": len(hits),
            "status": verdict.status,
        }
        if expected:
            payload["expected_labels"] = expected
            payload["missing_labels"] = missing
            payload["hints"] = hints
        print(json.dumps(payload, sort_keys=True))
    else:
        for label in hits:
            print(label)
        print(f"{len(hits)} labels")
        if expected:
            for label in expected:
                if label in hit_set:
                    print(f"hit expected label: {label}")
                else:
                    print(f"missing expected label: {label}")
                    for hint in hints[label]:
                        print(f"  hint: {hint}")
    return 1 if missing else 0


def generate_missing_cases(
    *,
    cache_path: Path,
    output_dir: Path,
    quiet: bool = False,
) -> int:
    """Render templates for missing labels, validate them, and write the valid ones."""
    from tools import fuzz_oracles

    _init_worker(0)
    guide = fuzz_cache.load(cache_path, repo=REPO)
    _merge_state_into_guide(guide)
    wanted = guide.uncovered
    if not wanted:
        print("generate-missing-cases: no missing labels")
        return 0
    output_dir.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    for existing in sorted(output_dir.glob("*.poly")):
        try:
            seen.add(
                hashlib.sha1(existing.read_text(encoding="utf-8").encode()).hexdigest()
            )
        except (OSError, UnicodeError):
            continue
    written = 0
    unmapped = 0
    invalid = 0
    duplicates = 0
    for label in wanted:
        source = fuzz_templates.template_for(label)
        if source is None:
            unmapped += 1
            continue
        if fuzz_targets.parse_error(source):
            invalid += 1
            continue
        verdict = fuzz_oracles.evaluate(
            0,
            source,
            name=f"template-{label}",
            feature="template",
            deep=False,
            sanitize=False,
            emit_lanes=("c99", "zig"),
        )
        hits = set(verdict.hits) | set(verdict.emit_hits)
        emits = [str(item) for item in verdict.extra.get("emit", [])]
        codegen_ok = all(
            any(item.startswith(f"{lane}: ok") for item in emits)
            for lane in ("c99", "zig")
        )
        if (
            verdict.status
            in {"parse_error", "refused_by_front_end", "lane_refuses", "unlowered"}
            or not codegen_ok
            or label not in hits
        ):
            invalid += 1
            if not quiet:
                reason = verdict.detail or verdict.status
                print(f"skip {label}: {reason[:120]}")
            continue
        digest = hashlib.sha1(source.encode()).hexdigest()
        if digest in seen:
            duplicates += 1
            continue
        seen.add(digest)
        safe = label.replace(":", "_").replace("/", "_")
        path = output_dir / f"generated_{safe}.poly"
        path.write_text(source, encoding="utf-8")
        written += 1
        if not quiet:
            print(f"wrote {label}: {path}")
    print(
        f"generate-missing-cases: missing={len(wanted)} written={written} "
        f"invalid={invalid} duplicate={duplicates} unmapped={unmapped} "
        f"-> {output_dir}"
    )
    return 0 if written else 1


def _main(argv: Sequence[str] | None = None) -> int:
    _init_worker()
    parser = argparse.ArgumentParser(
        prog="fast_fuzz",
        description="In-process differential fuzz for the shared lowering lanes.",
    )
    parser.add_argument("--seed", type=int, default=fuzz_targets.DEFAULT_SEED)
    parser.add_argument("--cases", type=int, default=50000)
    parser.add_argument(
        "--seconds",
        type=float,
        default=None,
        help=(
            "Time budget for the run (default 300 s). With --keep-going the "
            "default budget is dropped, so --cases is the only limit."
        ),
    )
    parser.add_argument(
        "--keep-going",
        action="store_true",
        help=(
            "Run until --cases is reached instead of stopping at the 300 s "
            "budget. Found bugs and hangs are recorded, never a reason to stop."
        ),
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="worker processes (default: suggested from CPU and available memory)",
    )
    parser.add_argument(
        "--suggest-workers",
        action="store_true",
        help="print the suggested worker count and available memory, then exit",
    )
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
        "--zig-every",
        type=int,
        default=0,
        metavar="N",
        help="sample the Zig lane on every Nth agreeing case (0 = off)",
    )
    parser.add_argument(
        "--bytecode-every",
        type=int,
        default=0,
        metavar="N",
        help=(
            "sample the bytecode VM on every Nth agreeing case (0 = off); "
            "programs outside its phase subset are counted as skipped, not bugs"
        ),
    )
    parser.add_argument(
        "--bytecode-cache",
        type=Path,
        default=BYTECODE_CACHE,
        help=(
            "ledger for the bytecode lane's labels (default: build/fuzz/coverage-bytecode.json); "
            "kept apart from --cache, which measures the other lanes"
        ),
    )
    parser.add_argument(
        "--baseline",
        action="store_true",
        help="run the untouched seeds and print a parity table",
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--fail-on-bugs",
        action="store_true",
        help=(
            "exit 1 only when a suspect of this run was already confirmed by a "
            "replay (`--replay --update-report` writes that status). A sweep "
            "cannot confirm anything by itself: it sees one host on one "
            "afternoon, which is how 3195 `c99_hang` leads were born"
        ),
    )
    parser.add_argument(
        "--fail-on-suspects",
        action="store_true",
        help=(
            "exit 1 on any suspect not listed in the allowlist, confirmed or "
            "not; use it to keep a fresh lead from scrolling past, not to gate "
            "a merge"
        ),
    )
    parser.add_argument(
        "--missing-labels",
        action="store_true",
        help="print the labels no run has reached yet, then exit",
    )
    parser.add_argument(
        "--template-for",
        type=str,
        metavar="LABEL",
        help="print the built-in minimal poly template for one coverage label",
    )
    parser.add_argument(
        "--generate-missing-cases",
        action="store_true",
        help=(
            "render built-in templates for missing labels, validate parse, c99 and "
            "zig codegen and coverage hit, then write valid samples to the corpus"
        ),
    )
    parser.add_argument(
        "--corpus-out",
        type=Path,
        metavar="DIR",
        help="destination for --generate-missing-cases (default: build/fuzz/corpus)",
    )
    parser.add_argument(
        "--minimize",
        action="store_true",
        help="shrink each new candidate while its fingerprint holds",
    )
    parser.add_argument(
        "--corpus-dir",
        type=Path,
        metavar="DIR",
        help="evaluate all .poly files in a directory (e.g. build/fuzz/corpus)",
    )
    parser.add_argument(
        "--single-coverage",
        type=Path,
        metavar="FILE",
        help="run one .poly file and print the coverage labels it hits",
    )
    parser.add_argument(
        "--expect-label",
        action="append",
        default=[],
        metavar="LABEL",
        help="with --single-coverage, check that this label is hit and explain misses",
    )
    parser.add_argument(
        "--no-global-record",
        action="store_true",
        help="evaluate corpus without writing the global coverage database",
    )
    parser.add_argument(
        "--clear-coverage",
        action="store_true",
        help="wipe the saved global coverage database and exit",
    )
    parser.add_argument(
        "--import-coverage",
        type=Path,
        metavar="FILE",
        help="merge an external coverage snapshot into the saved database",
    )
    parser.add_argument(
        "--replay",
        type=Path,
        metavar="DIR",
        help="re-run the cases a previous sweep kept instead of fuzzing",
    )
    parser.add_argument(
        "--update-report",
        action="store_true",
        help="carry replay verdicts into the campaign page (fixed / confirmed)",
    )
    parser.add_argument(
        "--report",
        type=Path,
        metavar="FILE",
        help="the campaign page to update (default: build/fuzz/history.json)",
    )
    parser.add_argument(
        "--backend",
        choices=("inhouse", *fuzz_engines.BACKENDS),
        default="inhouse",
        help="which fuzzer to run; the default is this module's own generator",
    )
    parser.add_argument(
        "--harvest",
        type=int,
        default=100,
        metavar="N",
        help="programs to generate for the grammarinator backend",
    )
    parser.add_argument(
        "--harvest-cap",
        type=int,
        default=64,
        metavar="N",
        help="max grammarinator seeds written to the corpus per batch",
    )
    parser.add_argument(
        "--seed-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help="starting seed directory for grammarinator (e.g. build/fuzz/seeds)",
    )
    parser.add_argument(
        "--bias-for-missing-coverage",
        action="store_true",
        help="bias grammarinator toward syntax whose coverage labels are missing",
    )
    parser.add_argument(
        "--schema",
        type=Path,
        metavar="FILE",
        help="OpenAPI/GraphQL schema for the schemathesis backend",
    )
    args = parser.parse_args(argv)
    if args.workers is None:
        args.workers = suggest_workers()
    # An explicit `--seconds` always wins, so a bounded smoke run stays bounded;
    # `--keep-going` only removes the default budget.
    seconds = resolve_budget(args.seconds, args.keep_going)
    if args.suggest_workers:
        available = available_memory_mb()
        print(
            f"available_memory_mb={available if available is not None else 'unknown'} "
            f"cpus={os.cpu_count() or 1} suggested_workers={suggest_workers()}"
        )
        return 0
    if args.template_for:
        source = fuzz_templates.template_for(args.template_for)
        if source is None:
            print(
                f"error: no built-in template for {args.template_for!r}",
                file=sys.stderr,
            )
            return 1
        if args.json:
            print(
                json.dumps(
                    {"label": args.template_for, "source": source}, sort_keys=True
                )
            )
        else:
            sys.stdout.write(source)
        return 0
    if args.generate_missing_cases:
        output_dir = args.corpus_out or args.corpus_dir or fuzz_corpus.corpus_dir(REPO)
        return generate_missing_cases(
            cache_path=args.cache,
            output_dir=Path(output_dir),
            quiet=args.json,
        )
    if args.clear_coverage:
        return clear_coverage(args.cache)
    if args.import_coverage is not None:
        return import_coverage(args.import_coverage, args.cache)
    if args.single_coverage is not None:
        return single_coverage(
            args.single_coverage,
            cache_path=args.cache,
            json_output=args.json,
            expect_labels=tuple(args.expect_label),
        )
    if args.missing_labels:
        guide = fuzz_cache.load(args.cache, repo=REPO)
        _merge_state_into_guide(guide)
        missing = guide.uncovered
        print(
            f"total: {len(guide.targets)} | covered: {len(set(guide.hits))} "
            f"| missing: {len(missing)}"
        )
        if args.json:
            print(
                json.dumps(
                    {
                        "total_coverage_labels": len(guide.targets),
                        "covered_labels": sorted(set(guide.hits)),
                        "missing_labels": missing,
                        "covered_count": len(set(guide.hits)),
                        "missing_count": len(missing),
                    },
                    sort_keys=True,
                )
            )
        else:
            for label in missing:
                print(label)
            print(f"{len(missing)} of {len(guide.targets)} labels missing")
        return 0
    if args.backend != "inhouse":
        return fuzz_engines.run(
            args.backend,
            # `None` is `--keep-going`: the backend's own case target ends the
            # run, not a 300 s budget nobody asked for.
            seconds=seconds,
            seed=args.seed,
            artifacts=args.artifacts,
            harvest=args.harvest,
            harvest_cap=args.harvest_cap,
            bias_for_missing_coverage=args.bias_for_missing_coverage,
            cache_path=args.cache,
            workers=args.workers,
            seed_dir=args.seed_dir,
            minimize=args.minimize,
            schema=args.schema,
            max_examples=args.cases,
        )
    if args.corpus_dir is not None:
        if args.clear_coverage:
            return clear_coverage(args.cache)
        if args.import_coverage is not None:
            return import_coverage(args.import_coverage, args.cache)
        if args.single_coverage is not None:
            return single_coverage(
                args.single_coverage,
                cache_path=args.cache,
                json_output=args.json,
                expect_labels=tuple(args.expect_label),
            )
        return evaluate_corpus(
            args.corpus_dir,
            allow_path=args.allow,
            artifacts=args.artifacts,
            cache_path=args.cache,
            c99_every=args.c99_every or 1,
            bytecode_every=args.bytecode_every,
            bytecode_cache=args.bytecode_cache,
            minimize=args.minimize,
            emit_json=args.json,
            no_global_record=args.no_global_record,
        )
    if args.replay is not None:
        return replay(
            args.replay, update_report=args.update_report, report_path=args.report
        )
    if args.baseline:
        return baseline(
            args.workers,
            Path(args.artifacts or BUILD / "baseline"),
            args.cache,
        )

    _warn_memory(args.workers)
    report = run(
        cases=args.cases,
        seconds=seconds,
        workers=args.workers,
        seed=args.seed,
        allow_path=args.allow,
        artifacts=args.artifacts,
        cache_path=args.cache,
        c99_every=args.c99_every,
        bytecode_every=args.bytecode_every,
        minimize=args.minimize,
    )
    allow = _load_allow(args.allow)
    report.expected_kinds(allow)
    report_path = _write_artifacts(report, args.artifacts, minimize=args.minimize)
    guide = fuzz_cache.load(args.cache, repo=REPO)
    fuzz_cache.merge_hits(guide, report.hits, report.cases)
    _merge_state_into_guide(guide)
    fuzz_cache.save(guide, args.cache)
    print(report.summary())
    print(
        f"coverage: {len(guide.hits)}/{len(guide.targets)} labels reached ({guide.coverage():.0%})"
    )
    missing = guide.uncovered
    print(f"missing labels: {len(missing)}")
    for label in missing[:20]:
        print(f"  {label}")
    print(f"artifacts: {report_path}")
    ledger_line = save_bytecode_ledger(report, args.bytecode_cache)
    if ledger_line:
        print(ledger_line)
    if args.json:
        print(
            json.dumps({"bugs": [item.__dict__ for item in report.bugs]}, default=str)
        )
    if args.fail_on_suspects and report.bugs:
        return 1
    if args.fail_on_bugs:
        confirmed = _confirmed_bugs(report.bugs, args.report)
        if confirmed:
            print(
                f"fail-on-bugs: {len(confirmed)} suspect(s) already confirmed by a "
                "replay: " + ", ".join(sorted(confirmed))
            )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
