"""Run deterministic allocator and I/O fault checks over real stdlib modules.

The Python lane compiles ``stdlib/collections.poly``, ``stdlib/algo.poly``,
``stdlib/yaml.poly`` and ``stdlib/io.poly``.  Its allocation helpers
(``_vec_push``, ``_clone``, ``_vec_chunks``) are wrapped with a
:class:`~tools.fault_injection.allocator.FaultAllocator`, so every mutation and
copy site becomes an injectable allocation point without changing the language.

The checks compare a no-fault baseline against each schedule.  An injected OOM
must either leave the object unchanged and internally consistent, or propagate
as :class:`InjectedOOM`; a torn pair, an unexpected exception or a silent
partial result is recorded as a finding.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backends.python.translator import compile_rust
from compiler.core.include_expander import load_program
from tools.abi_parity.spec import IO_KIND_TO_CODE

from .allocator import (
    FaultAllocator,
    FaultSchedule,
    InjectedOOM,
    smoke_fail_points,
)
from .io_seam import (
    HostSeam,
    install_into_namespace,
)

ROOT = Path(__file__).resolve().parent.parent.parent
STDLIB = ROOT / "stdlib"


@dataclass
class CheckReport:
    name: str
    ok: bool
    schedules: int = 0
    findings: list[dict[str, Any]] = field(default_factory=list)
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "schedules": self.schedules,
            "findings": self.findings,
            "detail": self.detail,
        }


def _compile_module(module: str, workdir: Path) -> dict[str, Any]:
    path = workdir / f"fault_{module}.poly"
    path.write_text(
        f'include!("std:{module}");\nfn main() -> i64 {{ 0 }}\n',
        encoding="utf-8",
    )
    return compile_rust(load_program(path))


class AllocatorHook:
    """Replace the Python lane's allocation helpers with fault-aware ones."""

    def __init__(self, namespace: dict[str, Any]) -> None:
        self.namespace = namespace
        self.allocator = FaultAllocator()
        self._original: dict[str, Callable[..., Any]] = {}
        self._install()

    def arm(self, schedule: FaultSchedule | None) -> FaultAllocator:
        self.allocator = FaultAllocator(schedule)
        return self.allocator

    def _install(self) -> None:
        originals = {
            name: self.namespace[name]
            for name in ("_vec_push", "_clone", "_vec_chunks", "_vec_chunks_exact")
            if name in self.namespace
        }
        self._original = originals

        def units(value: Any) -> int:
            try:
                return max(1, len(value))
            except TypeError:
                return 1

        def vec_push(values: Any, value: Any) -> Any:
            self.allocator.alloc(1, "vec_push")
            return originals["_vec_push"](values, value)

        def clone(value: Any) -> Any:
            self.allocator.alloc(units(value), "clone")
            return originals["_clone"](value)

        def vec_chunks(values: Any, size: int) -> Any:
            chunks = max(1, (len(values) + max(int(size), 1) - 1) // max(int(size), 1))
            self.allocator.alloc(chunks, "vec_chunks")
            return originals["_vec_chunks"](values, size)

        def vec_chunks_exact(values: Any, size: int) -> Any:
            chunks = max(
                0,
                (len(values) - max(int(size), 1) + max(int(size), 1))
                // max(int(size), 1),
            )
            self.allocator.alloc(max(1, chunks), "vec_chunks_exact")
            return originals["_vec_chunks_exact"](values, size)

        for name, wrapper in (
            ("_vec_push", vec_push),
            ("_clone", clone),
            ("_vec_chunks", vec_chunks),
            ("_vec_chunks_exact", vec_chunks_exact),
        ):
            if name in originals:
                self.namespace[name] = wrapper


def _fail_points(total: int, smoke: bool) -> tuple[int, ...]:
    if total <= 0:
        return ()
    if smoke:
        return smoke_fail_points(total)
    return tuple(range(1, total + 1))


def _result_norm(result: Any) -> tuple[str, Any]:
    if result.is_ok():
        return ("ok", result.unwrap())
    return ("err", result.unwrap_err())


def _norm(value: Any) -> Any:
    if isinstance(value, list):
        return [_norm(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_norm(item) for item in value)
    return value


# ---------------------------------------------------------------------------
# std:collections
# ---------------------------------------------------------------------------


def _counter_ok(counter: Any) -> bool:
    names = list(counter.names)
    counts = list(counter.counts)
    return len(names) == len(counts) and len(set(names)) == len(names)


def _map_ok(mapping: Any) -> bool:
    return len(mapping.key_order) == len(mapping.value_order)


def check_collections(namespace: dict[str, Any], *, smoke: bool) -> CheckReport:
    hook = AllocatorHook(namespace)
    findings: list[dict[str, Any]] = []
    schedules = 0
    ns = namespace

    def fresh_counter() -> Any:
        hook.arm(None)
        counter = ns["Counter"].new()
        counter.add_many("seed", 2)
        counter.add_many("other", 3)
        return counter

    def fresh_map() -> Any:
        hook.arm(None)
        mapping = ns["MapI64"].new()
        mapping.insert(1, 10)
        mapping.insert(2, 20)
        return mapping

    def record(name: str, detail: str) -> None:
        findings.append({"case": name, "detail": detail})

    # Exact-N-th OOM on each growing operation.
    cases: list[
        tuple[str, Callable[[], Any], Callable[[Any], bool], Callable[[Any], Any]]
    ] = [
        (
            "Counter.add_many(new)",
            fresh_counter,
            _counter_ok,
            lambda obj: obj.add_many("new", 5),
        ),
        (
            "MapI64.insert(new)",
            fresh_map,
            _map_ok,
            lambda obj: obj.insert(3, 30),
        ),
        (
            "Stack.push",
            lambda: _fresh_seq(ns, hook, "Stack", lambda s: s.push(1)),
            lambda obj: len(obj.items) >= 1,
            lambda obj: obj.push(2),
        ),
        (
            "Queue.enqueue",
            lambda: _fresh_seq(ns, hook, "Queue", lambda q: q.enqueue(1)),
            lambda obj: len(obj.items) >= 1,
            lambda obj: obj.enqueue(2),
        ),
        (
            "SetI64.insert(new)",
            lambda: _fresh_seq(ns, hook, "SetI64", lambda s: s.insert(1)),
            lambda obj: len(obj.items) >= 1,
            lambda obj: obj.insert(2),
        ),
    ]
    for case_name, build, invariant, operation in cases:
        hook.arm(None)
        obj = build()
        baseline = _state_of(obj)
        hook.arm(None)
        operation(obj)
        total = hook.allocator.attempts
        for point in _fail_points(total, smoke):
            obj = build()
            before = _state_of(obj)
            hook.arm(FaultSchedule(fail_after=point))
            schedules += 1
            try:
                operation(obj)
            except InjectedOOM:
                if not invariant(obj):
                    record(
                        case_name, f"fail_after({point}): invariant broken after OOM"
                    )
                if _state_of(obj) != before:
                    record(
                        case_name,
                        f"fail_after({point}): partial mutation leaked: {before} -> {_state_of(obj)}",
                    )
            except Exception as error:
                record(
                    case_name,
                    f"fail_after({point}): unexpected {type(error).__name__}: {error}",
                )
            else:
                if not invariant(obj):
                    record(
                        case_name, f"fail_after({point}): invariant broken on success"
                    )
        # Budget cap schedules cover the same allocation window.
        for budget in (0, 1):
            obj = build()
            before = _state_of(obj)
            hook.arm(FaultSchedule(budget=budget))
            schedules += 1
            try:
                operation(obj)
            except InjectedOOM:
                if not invariant(obj) or _state_of(obj) != before:
                    record(
                        case_name,
                        f"budget({budget}): state changed: {before} -> {_state_of(obj)}",
                    )
            except Exception as error:
                record(
                    case_name,
                    f"budget({budget}): unexpected {type(error).__name__}: {error}",
                )
        # The no-fault baseline result must still be the expected state.
        hook.arm(None)
        obj = build()
        operation(obj)
        if not invariant(obj):
            record(case_name, f"baseline invariant broken: {baseline}")

    # Existing-key update allocates nothing, so even fail_after(1) must pass.
    counter = fresh_counter()
    hook.arm(FaultSchedule(fail_after=1))
    schedules += 1
    try:
        counter.add_many("seed", 1)
        if counter.get("seed") != 3:
            record(
                "Counter.add_many(existing)", "existing-key update did not take effect"
            )
    except InjectedOOM as error:
        record("Counter.add_many(existing)", f"unexpected OOM: {error}")
    if hook.allocator.attempts != 0:
        record(
            "Counter.add_many(existing)",
            f"existing-key update allocated {hook.allocator.attempts} time(s)",
        )

    # Repeated-OOM stress: every iteration injects an OOM and checks the
    # parallel-vector invariant before the next operation.
    iterations = 12 if smoke else 60

    def add_counter_key(obj: Any, index: int) -> None:
        obj.add_many(f"k{index}", index + 1)

    def insert_map_key(obj: Any, index: int) -> None:
        obj.insert(100 + index, index)

    for label, build, invariant, make_key in (
        ("Counter", fresh_counter, _counter_ok, add_counter_key),
        ("MapI64", fresh_map, _map_ok, insert_map_key),
    ):
        obj = build()
        hook.arm(None)
        make_key(obj, 0)
        op_allocs = max(1, hook.allocator.attempts)
        cycle = op_allocs + 1
        obj = build()
        success = 0
        for index in range(iterations):
            before = _state_of(obj)
            hook.arm(FaultSchedule(fail_after=(index % cycle) + 1))
            schedules += 1
            try:
                make_key(obj, index)
                success += 1
            except InjectedOOM:
                if _state_of(obj) != before:
                    record(
                        f"{label}.stress",
                        f"iteration {index}: partial mutation {before} -> {_state_of(obj)}",
                    )
            except Exception as error:
                record(
                    f"{label}.stress",
                    f"iteration {index}: unexpected {type(error).__name__}: {error}",
                )
            if not invariant(obj):
                record(f"{label}.stress", f"iteration {index}: invariant broken")
        # The object must remain usable after the stress run.
        hook.arm(None)
        try:
            if label == "Counter":
                obj.add_many("final", 7)
                if obj.get("final") != 7 or obj.top_key().is_none():
                    record("Counter.stress", "object unusable after OOM stress")
            else:
                obj.insert(999, 1)
                if obj.get(999).is_none():
                    record("MapI64.stress", "object unusable after OOM stress")
        except Exception as error:
            record(
                f"{label}.stress",
                f"object unusable after OOM stress: {type(error).__name__}: {error}",
            )
        if success == 0:
            record(f"{label}.stress", "no operation succeeded across the stress run")

    return CheckReport(
        name="std:collections",
        ok=not findings,
        schedules=schedules,
        findings=findings,
        detail="Stack, Queue, SetI64, Counter, MapI64 exact-N OOM and repeated-OOM stress",
    )


def _fresh_seq(
    ns: dict[str, Any], hook: AllocatorHook, name: str, seed: Callable[[Any], Any]
) -> Any:
    hook.arm(None)
    obj = ns[name].new()
    seed(obj)
    return obj


def _state_of(obj: Any) -> tuple[Any, ...]:
    if hasattr(obj, "names"):
        return (tuple(obj.names), tuple(obj.counts))
    if hasattr(obj, "key_order"):
        return (tuple(obj.key_order), tuple(obj.value_order))
    return (tuple(obj.items),)


# ---------------------------------------------------------------------------
# std:algo
# ---------------------------------------------------------------------------


def check_algo(namespace: dict[str, Any], *, smoke: bool) -> CheckReport:
    hook = AllocatorHook(namespace)
    findings: list[dict[str, Any]] = []
    schedules = 0
    ns = namespace
    operations: list[tuple[str, Callable[[], Any]]] = [
        ("chunk_sum", lambda: ns["chunk_sum"]([1, 2, 3, 4, 5], 2)),
        ("sort", lambda: ns["sort"]([3, 1, 2])),
        ("bubble_sort", lambda: ns["bubble_sort"]([3, 1, 2])),
        ("running_max", lambda: ns["running_max"]([1, 3, 2, 5, 4])),
        ("unique", lambda: ns["unique"]([3, 1, 3, 2, 1])),
        ("partition", lambda: ns["partition"]([5, 1, 4, 2], 3)),
        ("zip_sum", lambda: ns["zip_sum"]([1, 2, 3], [10, 20])),
    ]
    for name, operation in operations:
        hook.arm(None)
        baseline = _norm(operation())
        hook.arm(None)
        operation()
        total = hook.allocator.attempts
        for point in _fail_points(total, smoke):
            hook.arm(FaultSchedule(fail_after=point))
            schedules += 1
            try:
                got = _norm(operation())
            except InjectedOOM:
                continue
            except Exception as error:
                findings.append(
                    {
                        "case": f"algo.{name}",
                        "detail": f"fail_after({point}): unexpected {type(error).__name__}: {error}",
                    }
                )
                continue
            if got != baseline:
                findings.append(
                    {
                        "case": f"algo.{name}",
                        "detail": f"fail_after({point}): result {got!r} != baseline {baseline!r}",
                    }
                )
        if total == 0:
            findings.append(
                {
                    "case": f"algo.{name}",
                    "detail": "operation made no instrumented allocation",
                }
            )
    # `chunk_sum` with size 0 has no allocation and returns an empty vector.
    hook.arm(None)
    if list(ns["chunk_sum"]([1, 2, 3], 0)) != []:
        findings.append(
            {"case": "algo.chunk_sum", "detail": "size=0 did not return []"}
        )
    return CheckReport(
        name="std:algo",
        ok=not findings,
        schedules=schedules,
        findings=findings,
        detail="chunk_sum, sort, bubble_sort, running_max, unique, partition, zip_sum under exact-N OOM",
    )


# ---------------------------------------------------------------------------
# std:yaml
# ---------------------------------------------------------------------------


def check_yaml(namespace: dict[str, Any], *, smoke: bool) -> CheckReport:
    hook = AllocatorHook(namespace)
    findings: list[dict[str, Any]] = []
    schedules = 0
    ns = namespace
    valid_doc = "# comment\nname: polyglot\nport: +007\nstrict: true\n"
    malformed = [
        "\tkey: 1",
        "  key: 1",
        "outer:\n  inner: 1",
        "a: &anchor",
        'a: "\\q"',
        "a: 99999999999999999999",
        "a: 1\n---\nb: 2",
        'a: "unterminated',
        "a: 'it''s' extra",
    ]
    scalar_bad = [
        "&anchor",
        "!!tag",
        '"\\q"',
        '"unterminated',
        "'unterminated",
        "9223372036854775808",
    ]

    def check_call(
        label: str, call: Callable[[], Any], *, expect_error: bool = False
    ) -> None:
        nonlocal schedules
        hook.arm(None)
        baseline = _result_norm(call())
        if expect_error and baseline[0] != "err":
            findings.append(
                {"case": label, "detail": f"baseline did not return Err: {baseline!r}"}
            )
        if baseline[0] == "err" and not str(baseline[1]):
            findings.append({"case": label, "detail": "empty ParseError message"})
        hook.arm(None)
        call()
        total = hook.allocator.attempts
        for point in _fail_points(total, smoke):
            hook.arm(FaultSchedule(fail_after=point))
            schedules += 1
            try:
                got = _result_norm(call())
            except InjectedOOM:
                continue
            except Exception as error:
                findings.append(
                    {
                        "case": label,
                        "detail": (
                            f"fail_after({point}): unexpected {type(error).__name__}: {error}"
                        ),
                    }
                )
                continue
            if got != baseline:
                findings.append(
                    {
                        "case": label,
                        "detail": f"fail_after({point}): {got!r} != baseline {baseline!r}",
                    }
                )

    check_call("yaml.parse(valid)", lambda: ns["parse"](valid_doc))
    for index, document in enumerate(malformed):
        check_call(
            f"yaml.parse(malformed[{index}])",
            lambda document=document: ns["parse"](document),
            expect_error=True,
        )
    for index, scalar in enumerate(scalar_bad):
        check_call(
            f"yaml.parse_scalar(bad[{index}])",
            lambda scalar=scalar: ns["parse_scalar"](scalar),
            expect_error=True,
        )
    # After an interrupted parse the module must still parse a clean document.
    hook.arm(FaultSchedule(fail_after=1))
    try:
        ns["parse"](valid_doc)
    except InjectedOOM:
        pass
    hook.arm(None)
    final = _result_norm(ns["parse"](valid_doc))
    if final[0] != "ok":
        findings.append(
            {"case": "yaml.parse(valid)", "detail": "module unusable after OOM"}
        )
    return CheckReport(
        name="std:yaml",
        ok=not findings,
        schedules=schedules,
        findings=findings,
        detail="valid/malformed parse, indentation, quote and scalar errors under exact-N OOM",
    )


# ---------------------------------------------------------------------------
# std:io
# ---------------------------------------------------------------------------


def check_io(namespace: dict[str, Any], *, smoke: bool) -> CheckReport:
    findings: list[dict[str, Any]] = []
    schedules = 0
    ns = namespace
    payload = "hello world"
    result = ns["_Result"]
    hook = AllocatorHook(ns)

    def fresh_seam(files: dict[str, str] | None = None) -> HostSeam:
        seam = HostSeam(files=dict(files or {"src": payload}))
        install_into_namespace(ns, seam)
        return seam

    def record(case: str, detail: str) -> None:
        findings.append({"case": case, "detail": detail})

    # Baseline copy is independent of the buffer size, and preserves content.
    buffer_sizes = (1, 2, 4, 8, 64)
    for size in buffer_sizes:
        seam = fresh_seam()
        got = ns["copy"]("src", "dst", size)
        schedules += 1
        if _result_norm(got) != ("ok", len(payload)):
            record(f"io.copy(buf={size})", f"unexpected result {_result_norm(got)!r}")
        if seam.files.get("dst") != payload:
            record(f"io.copy(buf={size})", "destination content differs")
        if seam.files.get("src") != payload:
            record(f"io.copy(buf={size})", "source content changed")

    seam = fresh_seam()
    if _result_norm(ns["read_to_string"]("src")) != ("ok", payload):
        record("io.read_to_string", "baseline read failed")
    if _result_norm(ns["read_to_string"]("missing"))[0] != "err":
        record("io.read_to_string", "missing file did not return Err")
    if _result_norm(ns["write_all"]("written", payload))[0] != "ok":
        record("io.write_all", "baseline write failed")
    if seam.files.get("written") != payload:
        record("io.write_all", "written content differs")

    # Error-code mapping for injected read/write faults on every kind.
    for kind, code in sorted(IO_KIND_TO_CODE.items()):
        seam = fresh_seam()
        seam.queue_fault("read", kind)
        got = _result_norm(ns["read_to_string"]("src"))
        schedules += 1
        if got[0] != "err" or code not in str(got[1]):
            record(f"io.read_to_string({kind})", f"expected {code}, got {got!r}")

        seam = fresh_seam()
        seam.queue_fault("write", kind)
        got = _result_norm(ns["write_all"]("dst", payload))
        schedules += 1
        if got[0] != "err" or code not in str(got[1]):
            record(f"io.write_all({kind})", f"expected {code}, got {got!r}")

        # copy propagates a read fault and leaves the destination untouched.
        seam = fresh_seam()
        seam.queue_fault("read", kind)
        got = _result_norm(ns["copy"]("src", "dst", 4))
        schedules += 1
        if got[0] != "err" or code not in str(got[1]):
            record(f"io.copy(read {kind})", f"expected {code}, got {got!r}")
        if "dst" in seam.files:
            record(f"io.copy(read {kind})", "destination written despite read failure")

    # Partial-write injection: 3 bytes land, then WouldBlock maps to E007.
    for size in buffer_sizes:
        seam = fresh_seam()
        seam.queue_fault("write", "WouldBlock", after_bytes=3)
        got = _result_norm(ns["copy"]("src", "dst", size))
        schedules += 1
        if got[0] != "err" or "E007" not in str(got[1]):
            record(f"io.copy(partial buf={size})", f"expected E007, got {got!r}")
        if seam.files.get("dst") != payload[:3]:
            record(
                f"io.copy(partial buf={size})",
                f"persisted prefix {seam.files.get('dst')!r} != {payload[:3]!r}",
            )

    # Real declarations from stdlib/io.poly: Cursor, BufReader and BufWriter
    # are compiled by the reference lane, not modelled in Python.
    for name in ("Cursor", "BufReader", "BufWriter"):
        if name not in ns:
            record("io.declarations", f"missing stdlib declaration {name}")

    data = b"abcdefghij"
    data_list = list(data)

    # Cursor: typed byte position, E003/E004 errors, and OOM-safe reads.
    hook.arm(None)
    cursor = ns["Cursor"].new(data_list)
    if cursor.read(3) != list(data[:3]) or cursor.pos() != 3 or cursor.remaining() != 7:
        record("io.Cursor", "cursor read/position differs")
    if _result_norm(cursor.read_u8()) != ("ok", data[3]):
        record("io.Cursor", "read_u8 did not return the next byte")
    if _result_norm(cursor.seek(-1))[0] != "err" or "E003" not in str(
        _result_norm(cursor.seek(-1))[1]
    ):
        record("io.Cursor", "negative seek did not return E003")
    cursor = ns["Cursor"].new(data_list)
    cursor.seek(len(data))
    missing = _result_norm(cursor.read_u8())
    if missing[0] != "err" or "E004" not in str(missing[1]):
        record("io.Cursor", "read_u8 at end did not return E004")

    hook.arm(None)
    cursor = ns["Cursor"].new(data_list)
    cursor.read(4)
    total = hook.allocator.attempts
    for point in _fail_points(total, smoke):
        hook.arm(None)
        cursor = ns["Cursor"].new(data_list)
        cursor.read(3)
        before = (list(cursor.data), cursor.position)
        hook.arm(FaultSchedule(fail_after=point))
        schedules += 1
        try:
            cursor.read(4)
        except InjectedOOM:
            if (list(cursor.data), cursor.position) != before:
                record(
                    "io.Cursor(read)",
                    f"fail_after({point}): state changed {before} -> "
                    f"{(list(cursor.data), cursor.position)}",
                )
        else:
            record("io.Cursor(read)", f"fail_after({point}): OOM did not trigger")

    # BufReader: chunked fills from the host seam, mid-stream E005, OOM-safe.
    for chunk in (1, 2, 3, 5, 16):
        fresh_seam(files={"blob": data.decode("ascii")})
        created = ns["BufReader"].new("blob", chunk)
        if _result_norm(created)[0] != "ok":
            record(f"io.BufReader(buf={chunk})", "constructor failed")
            continue
        reader = created.unwrap()
        first = _result_norm(reader.read(3))
        rest = _result_norm(reader.read(-1))
        if first != ("ok", data_list[:3]) or rest != ("ok", data_list[3:]):
            record(f"io.BufReader(buf={chunk})", "chunked read differs")
        if reader.position() != len(data) or reader.fill_count() < 1:
            record(f"io.BufReader(buf={chunk})", "fill count or position differs")

        seam = HostSeam(files={"blob": data.decode("ascii")})
        install_into_namespace(ns, seam)
        seam.queue_fault("read", "Interrupted", skip=1)
        reader = ns["BufReader"].new("blob", chunk).unwrap()
        got = _result_norm(reader.read(-1))
        schedules += 1
        if got[0] != "err" or "E005" not in str(got[1]):
            record(f"io.BufReader(buf={chunk})", f"mid-stream fault: {got!r}")

    def reader_state(reader: Any) -> tuple[Any, ...]:
        return (
            list(reader.buffer),
            reader.offset,
            reader.loaded,
            reader.eof,
            reader.fills,
        )

    hook.arm(None)
    fresh_seam(files={"blob": data.decode("ascii")})
    reader = ns["BufReader"].new("blob", 4).unwrap()
    reader.read(3)
    hook.arm(None)
    reader.read(-1)
    total = hook.allocator.attempts
    for point in _fail_points(total, smoke):
        hook.arm(None)
        fresh_seam(files={"blob": data.decode("ascii")})
        reader = ns["BufReader"].new("blob", 4).unwrap()
        reader.read(3)
        before = reader_state(reader)
        hook.arm(FaultSchedule(fail_after=point))
        schedules += 1
        try:
            reader.read(-1)
        except InjectedOOM:
            if reader_state(reader) != before:
                record(
                    "io.BufReader(read)",
                    f"fail_after({point}): state changed",
                )
            hook.arm(None)
            recovered = _result_norm(reader.read(3))
            if recovered != ("ok", data_list[3:6]):
                record(
                    "io.BufReader(read)",
                    f"fail_after({point}): unusable after OOM: {recovered!r}",
                )
        else:
            hook.arm(None)
            record("io.BufReader(read)", f"fail_after({point}): OOM did not trigger")

    # BufWriter: full chunks flush while writing, close flushes the tail,
    # partial writes keep the accepted prefix, and OOM leaves state intact.
    for chunk in (1, 2, 3, 5, 16):
        hook.arm(None)
        seam = HostSeam()
        install_into_namespace(ns, seam)
        created = ns["BufWriter"].new("dst", chunk)
        if _result_norm(created)[0] != "ok":
            record(f"io.BufWriter(buf={chunk})", "constructor failed")
            continue
        writer = created.unwrap()
        wrote = _result_norm(writer.write(data_list))
        closed = _result_norm(writer.close())
        if wrote[0] != "ok" or closed[0] != "ok":
            record(f"io.BufWriter(buf={chunk})", f"baseline failed: {wrote!r}")
        if seam._raw_bytes("dst") != data:
            record(f"io.BufWriter(buf={chunk})", "streamed bytes differ")
        if writer.position() != len(data) or writer.flush_count() < 1:
            record(f"io.BufWriter(buf={chunk})", "flush count or position differs")

        seam = HostSeam()
        install_into_namespace(ns, seam)
        seam.queue_fault("write", "WouldBlock", after_bytes=5)
        writer = ns["BufWriter"].new("dst", chunk).unwrap()
        got = _result_norm(writer.write(data_list))
        if got[0] == "ok":
            got = _result_norm(writer.close())
        schedules += 1
        if got[0] != "err" or "E007" not in str(got[1]):
            record(f"io.BufWriter(buf={chunk})", f"partial write: {got!r}")
        if seam._raw_bytes("dst") != data[:5]:
            record(
                f"io.BufWriter(buf={chunk})",
                f"persisted {seam._raw_bytes('dst')!r} != {data[:5]!r}",
            )

    def writer_state(writer: Any) -> tuple[Any, ...]:
        return (
            list(writer.buffer),
            writer.offset,
            writer.flushes,
            writer.closed,
        )

    seam = HostSeam()
    install_into_namespace(ns, seam)
    hook.arm(None)
    writer = ns["BufWriter"].new("dst", 4).unwrap()
    writer.write(data_list)
    total = hook.allocator.attempts
    for point in _fail_points(total, smoke):
        hook.arm(None)
        seam = HostSeam()
        install_into_namespace(ns, seam)
        writer = ns["BufWriter"].new("dst", 4).unwrap()
        before = writer_state(writer)
        hook.arm(FaultSchedule(fail_after=point))
        schedules += 1
        try:
            writer.write(data_list)
        except InjectedOOM:
            if writer_state(writer) != before:
                record(
                    "io.BufWriter(write)",
                    f"fail_after({point}): state changed "
                    f"{before} -> {writer_state(writer)}",
                )
            hook.arm(None)
            recovered = _result_norm(writer.write(data_list))
            if recovered[0] == "ok":
                recovered = _result_norm(writer.close())
            if recovered[0] != "ok" or seam._raw_bytes("dst") != data:
                record(
                    "io.BufWriter(write)",
                    f"fail_after({point}): unusable after OOM: "
                    f"{recovered!r}, bytes={seam._raw_bytes('dst')!r}",
                )
        else:
            hook.arm(None)
            record("io.BufWriter(write)", f"fail_after({point}): OOM did not trigger")

    # Sanity: the Result helper is still the lane's Result type.
    if not isinstance(result.from_ok(1), type(result.from_err("x"))):
        record("io.result", "Result helper class changed")

    return CheckReport(
        name="std:io",
        ok=not findings,
        schedules=schedules,
        findings=findings,
        detail=(
            "read_to_string/write_all/copy buffer sizes, E001-E008 injection, "
            "partial writes and Cursor/BufReader/BufWriter declarations under OOM"
        ),
    )


# ---------------------------------------------------------------------------
# Suite entry point.
# ---------------------------------------------------------------------------


def run_fault_suite(*, smoke: bool = True) -> dict[str, Any]:
    """Run every stdlib fault check and return a JSON-serialisable report."""
    with tempfile.TemporaryDirectory(prefix="polyglot-fault-suite-") as tmp:
        workdir = Path(tmp)
        checks: list[CheckReport] = []
        modules = {
            "collections": lambda ns: check_collections(ns, smoke=smoke),
            "algo": lambda ns: check_algo(ns, smoke=smoke),
            "yaml": lambda ns: check_yaml(ns, smoke=smoke),
            "io": lambda ns: check_io(ns, smoke=smoke),
        }
        for module, runner in modules.items():
            namespace = _compile_module(module, workdir)
            checks.append(runner(namespace))
    findings = [
        {"module": check.name, **finding}
        for check in checks
        for finding in check.findings
    ]
    return {
        "ok": not findings,
        "smoke": smoke,
        "checks": [check.to_dict() for check in checks],
        "findings": findings,
        "schedules": sum(check.schedules for check in checks),
    }


def render_text(report: dict[str, Any]) -> str:
    lines = [
        "Allocator/OOM fault-injection report",
        "=" * 50,
        f"mode: {'smoke' if report['smoke'] else 'full'}; schedules run: {report['schedules']}",
    ]
    for check in report["checks"]:
        status = "PASS" if check["ok"] else "FAIL"
        lines.append(
            f"{status} {check['name']}: {check['schedules']} schedule(s) - {check['detail']}"
        )
        for finding in check["findings"]:
            lines.append(f"  - [{finding['case']}] {finding['detail']}")
    lines.append(f"findings: {len(report['findings'])}")
    lines.append("RESULT: " + ("CLEAN" if report["ok"] else "FAILED"))
    return "\n".join(lines)
