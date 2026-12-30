"""The bytecode backend's runtime: values, call frames, suspension, dispatch.

This is the seventh backend, next to python / native / wasm / jit / zig / c99.
It executes a flat instruction list produced by :mod:`bytecode.lower`:

* values: ``i64``, ``bool``, ``String``, plus aggregates (struct, enum,
  ``Option``, ``Result``) that live in a heap arena, function values with
  capture cells, and generator values with a suspended frame;
* execution: a frame list, one operand stack per frame, local slots, binary
  arithmetic, ``if``/``else``, calls, ``return``, loops, ``?``;
* exit paths: a per-frame list of registered ``defer``/``errdefer`` blocks,
  run through a trampoline inside the *same* frame so a deferred statement
  still sees the locals it was written next to;
* suspension: a ``yield`` parks the frame's ``pc`` and operand stack; the next
  resume pushes the sent value where the ``yield`` was;
* host calls: a reserved name (``__time_now_ms`` ...) is a ``CALL_HOST``
  instruction; the callable comes from :mod:`bytecode.host`, so the clock is
  injectable and a test can run a program against a deterministic one.

Not in this phase: ``TRACE_LABEL``, garbage collection, ``match``.  ``lower``
refuses those with :class:`BytecodeUnsupportedError`, so the VM never meets a
construct it cannot run.

Why a frame *list* rather than one stack: a call has to keep its own operand
stack and locals, otherwise a nested call interleaves with the caller's
evaluation.  The loop owns the list, so call depth costs a list entry rather
than a Python stack frame.  A generator resumes through the same loop with its
own frame at the bottom of a fresh list.
"""

from __future__ import annotations

import math
import struct
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .host import default_host
from .trace import label_for_op

__all__ = [
    "BytecodeCompileError",
    "BytecodeUnsupportedError",
    "Cell",
    "ClosureVal",
    "DequeVal",
    "EnumVal",
    "Frame",
    "Function",
    "GeneratorVal",
    "Heap",
    "HostFn",
    "Instr",
    "MapVal",
    "Program",
    "StructVal",
    "UpvalueSpec",
    "VM",
    "VMError",
    "CharVal",
]


#: The phase this VM models.  Both the refusal message and the docs name it, so
#: it lives in one place: :class:`BytecodeUnsupportedError` defaults to it and
#: :mod:`bytecode.lower` imports it rather than keeping a second copy.
PHASE = "phase 14"


class VMError(RuntimeError):
    """A program the VM was asked to run does something the phase forbids."""


class BytecodeCompileError(ValueError):
    """A program error the backend detects at lower time, before anything runs.

    Kept apart from :class:`BytecodeUnsupportedError`: "the phase does not model
    this" and "this program is wrong" deserve different answers, and the second
    one matches the reference lane's wording (``E003``).
    """


class BytecodeUnsupportedError(NotImplementedError):
    """Raised at lowering time for a construct this phase does not model.

    The message is the contract the CLI and the tests rely on, so it is built
    in one place: ``unsupported by bytecode backend (phase N): <what>``.
    """

    def __init__(self, what: str, *, where: str = "", phase: str = PHASE) -> None:
        text = f"unsupported by bytecode backend ({phase}): {what}"
        if where:
            text = f"{text} (at {where})"
        super().__init__(text)
        self.what = what
        #: Which phase refused it, so a report can say "phase 11 declined this"
        #: rather than only quote the message.
        self.phase = phase


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------


@dataclass
class StructVal:
    """A struct instance: the type name plus its fields."""

    ty: str
    fields: dict[str, Any] = field(default_factory=dict)

    def __repr__(self) -> str:  # keeps failure output readable
        inner = ", ".join(f"{k}: {v!r}" for k, v in self.fields.items())
        return f"{self.ty} {{ {inner} }}"


@dataclass(eq=False)
class VecVal:
    """A growable sequence: the one *mutable* aggregate.

    Every other aggregate is immutable after construction, which is what lets a
    handle be the object.  A vector changes in place (``push`` / ``pop``), so the
    reachability walk follows ``items`` and a collection keeps the vector when a
    slot still names it — the elements travel with it.
    """

    items: list[Any] = field(default_factory=list)
    #: The element type as source spelled it, for disassembly and messages only.
    elem: str = ""

    def __repr__(self) -> str:
        return f"<vec {len(self.items)} of {self.elem or '?'}>"

    def __eq__(self, other: Any) -> bool:
        """Equality is the *contents*: the element-type spelling is a label, so
        `vec![1, 2] == Vec::new()` after pushes must not hinge on it."""
        return isinstance(other, VecVal) and self.items == other.items

    __hash__ = None  # a mutable sequence is not hashable


@dataclass
class EnumVal:
    """One enum / ``Option`` / ``Result`` value.

    ``Option`` and ``Result`` reuse this shape instead of their own classes:
    the language prints them as variants, and a single shape keeps ``match``
    (phase 2 of this backend) from needing three cases.
    """

    ty: str
    variant: str
    payload: tuple[Any, ...] = ()

    def __repr__(self) -> str:
        if not self.payload:
            return f"{self.ty}::{self.variant}"
        inner = ", ".join(repr(item) for item in self.payload)
        return f"{self.ty}::{self.variant}({inner})"


@dataclass(eq=False)
class DequeVal:
    """A `VecDeque<T>`: a list with both ends open.

    `eq=False` is deliberate and was measured, not assumed: the reference lane
    keeps a deque as a Python ``collections.deque``, which compares by *identity*
    (so `d == e` is `false` for two equal deques), while its `HashMap` wraps a
    dict and compares by contents.  Reproducing that is the honest choice here —
    a deque is mutable, and the only equal deque is the same object.
    """

    items: list[Any] = field(default_factory=list)
    #: The element type as source spelled it, for disassembly and messages only.
    elem: str = ""

    def __repr__(self) -> str:
        return f"<deque {len(self.items)} of {self.elem or '?'}>"

    __hash__ = None  # a mutable sequence is not hashable


#: "There was no value": an out-of-range index and a missing key share it, which
#: is what lets both answer `Option<T>`.
_MISSING = object()


@dataclass
class MapVal:
    """A `HashMap<K, V>`: insertion-ordered pairs, compared by contents.

    Pairs are a list rather than a dict because the keys are VM values (a
    `StructVal` is unhashable, and so is anything holding a vector), and because
    the reference lane's order is insertion order with a replaced value keeping
    its first position.  A program here is small, so a linear probe is the right
    shape: fewer moving parts than a hash table, the same answers.
    """

    pairs: list[tuple[Any, Any]] = field(default_factory=list)
    #: Key and value type as source spelled them, for messages only.
    key: str = ""
    value: str = ""

    def __repr__(self) -> str:
        return f"<map {len(self.pairs)} of {self.key or '?'} -> {self.value or '?'}>"

    def find(self, key: Any) -> int:
        """The index of ``key``, or ``-1``: equality is VM value equality."""
        for index, (existing, _value) in enumerate(self.pairs):
            if existing == key:
                return index
        return -1

    def get(self, key: Any) -> Any:
        index = self.find(key)
        return _MISSING if index < 0 else self.pairs[index][1]

    def put(self, key: Any, value: Any) -> Any:
        """Insert or replace; answers the previous value, or ``_MISSING``.

        A replaced entry keeps its position, which is what the reference's dict
        does and what its printing shows (`{'c': 3, 'a': 9, 'b': 2}`).
        """
        index = self.find(key)
        if index < 0:
            self.pairs.append((key, value))
            return _MISSING
        previous = self.pairs[index][1]
        self.pairs[index] = (key, value)
        return previous

    def remove(self, key: Any) -> Any:
        index = self.find(key)
        return _MISSING if index < 0 else self.pairs.pop(index)[1]

    def __eq__(self, other: Any) -> bool:
        """Content equality, and **order does not matter**.

        Measured: the reference keeps a map in a Python dict, and `{1: 10,
        2: 20} == {2: 20, 1: 10}` is `true` there.  Comparing the pair lists
        directly would answer `false`, so the pairs are matched up by key.
        """
        if not isinstance(other, MapVal) or len(self.pairs) != len(other.pairs):
            return False
        for key, value in self.pairs:
            index = other.find(key)
            if index < 0 or other.pairs[index][1] != value:
                return False
        return True

    __hash__ = None


@dataclass(frozen=True)
class CharVal:
    """A `char`: one code point, and a *type* of its own.

    Measured: the reference keeps a `char` as a Python one-character string, so
    `'a' == 97` is false and `println('a')` prints `a` while a vector of chars
    prints `["a"]`.  A plain int would answer `97` and compare equal, so the
    code point travels in a wrapper and every place that shows or compares it
    knows what it has.
    """

    code: int

    def __str__(self) -> str:
        return chr(self.code)


@dataclass
class Cell:
    """One boxed variable: the sharing unit a by-reference capture needs.

    A closure that outlives its defining call must still see later writes to the
    captured local, so the slot holds a ``Cell`` and both sides read and write
    through it.  ``move`` closures capture the *value* instead and need no cell.
    """

    value: Any = None


@dataclass
class ClosureVal:
    """A function value: which function, plus the values it captured.

    ``upvalues`` holds ``Cell`` objects for by-reference captures and plain
    values for ``move`` captures, in the order ``Function.upvalues`` lists.
    """

    fn: str
    upvalues: tuple[Any, ...] = ()
    #: The machine that made this value, so a closure handed back to Python is
    #: still callable (`ns["mk"](2)(3)`) the way the reference lane's function
    #: object is.  Not part of equality or repr: it is plumbing, not data.
    vm: Any = field(default=None, compare=False, repr=False)

    def __repr__(self) -> str:
        return f"<closure {self.fn}>"

    def __call__(self, *args: Any) -> Any:
        if self.vm is None:
            raise VMError("this closure is detached from its VM")
        return self.vm.call_value(self, *args)


@dataclass(frozen=True)
class HostFn:
    """A host callable used as a value (``let f = __time_now_ms; f()``).

    The reference lane lets a program take a bare host name as a value; this is
    the same thing minus the capture: the name travels, the body lives on the
    machine.
    """

    name: str
    vm: Any = field(default=None, compare=False, repr=False)

    def __repr__(self) -> str:
        return f"<host {self.name}>"

    def __call__(self, *args: Any) -> Any:
        if self.vm is None:
            raise VMError("this host function is detached from its VM")
        return self.vm.call_host(self.name, list(args))


@dataclass
class GeneratorVal:
    """A suspended frame plus the bookkeeping a resume needs.

    The frame is *the* state: ``pc`` says where the body stopped, the operand
    stack still holds the partial expression a ``yield`` sat inside, and the
    pending defer list survives the suspension.  Nothing is copied at a yield,
    which is the whole point of a suspension model.
    """

    fn: str
    frame: "Frame"
    vm: Any = field(default=None, compare=False, repr=False)
    #: True once the body has produced at least one element: from then on a
    #: resume delivers the sent value where the ``yield`` was.
    started: bool = False
    done: bool = False

    def __repr__(self) -> str:
        state = "done" if self.done else "suspended"
        return f"<generator {self.fn} ({state})>"

    # The host-facing surface matches the language's: a generator handed to
    # Python is advanced the same way `it.resume()` / `it.send(v)` advance it
    # inside a .poly program.
    def resume(self) -> "EnumVal":
        return self.step(None)

    def send(self, value: Any) -> "EnumVal":
        return self.step(value)

    def step(self, sent: Any = None) -> "EnumVal":
        """Advance one element.  ``Some(value)`` or ``None`` after completion."""
        if self.done:
            return EnumVal("Option", "None", ())
        frame = self.frame
        if self.started:
            # The sent value is never pushed here: the instruction the frame is
            # parked on decides what to do with it.  `yield` makes it the
            # expression's result; `yield from` forwards it to the child.
            frame.sent = sent
        self.started = True
        outcome = self.vm.run_frame(frame, self)
        if outcome is _DONE:
            self.done = True
            return EnumVal("Option", "None", ())
        return self.vm.heap.pin(outcome)


@dataclass(frozen=True)
class UpvalueSpec:
    """Where one captured value comes from, as seen by the *enclosing* frame."""

    #: True when the value comes from the enclosing frame's own upvalue list.
    from_upvalue: bool
    #: Slot index or upvalue index, depending on ``from_upvalue``.
    index: int
    #: True for a shared cell (`|x| ...`), False for a copied value (`move ||`).
    by_ref: bool
    #: The source name, for disassembly only.
    name: str = ""


class Heap:
    """Arena for aggregate values, and the reachability ledger over it.

    Aggregates are immutable after construction, so a handle *is* the object and
    every read sees the same value.  The arena is what makes a collection
    possible: allocation happens in exactly one place, so one sweep can say how
    many aggregates a program left behind and drop the ones nothing can reach.

    What a collection *is* here, precisely: Python owns the memory, so sweeping
    does not free anything — it prunes the arena of objects the VM can no longer
    reach from its own roots, which is what ``live`` and ``freed`` count.  A
    value the host still holds stays pinned, so "reachable" means "reachable
    from the VM or pinned by the host", never "the Python object died".
    """

    def __init__(self) -> None:
        self.objects: list[Any] = []
        #: Objects the host holds: a closure returned to Python, a generator
        #: parked between resumes.  A collection must never drop these.
        self.pinned: list[Any] = []
        self.collections = 0
        self.freed = 0

    def alloc(self, value: Any) -> Any:
        self.objects.append(value)
        return value

    def pin(self, value: Any) -> Any:
        """Record that the host holds ``value``; returns it unchanged.

        Scalars are skipped: they never live in the arena, and pinning every
        integer a host call returned would make the pin list the leak it is
        supposed to detect.
        """
        if value is None or isinstance(value, (bool, int, str)):
            return value
        self.pinned.append(value)
        return value

    @property
    def live(self) -> int:
        return len(self.objects)

    # -- collection --------------------------------------------------------

    def collect(self, roots: Iterable[Any]) -> int:
        """Sweep the arena, keeping everything reachable from ``roots``.

        Returns how many objects were dropped.  Roots are the values a frame can
        still name (slots, operand stack, upvalues) plus anything pinned; the
        walk follows aggregate payloads, closure cells and generator frames, so
        a value reached only through a captured cell survives.
        """
        marked: set[int] = set()
        stack = list(roots) + list(self.pinned)
        while stack:
            value = stack.pop()
            if value is None or isinstance(value, (bool, int, str)):
                continue
            if id(value) in marked:
                continue
            marked.add(id(value))
            stack.extend(_children(value))
        before = len(self.objects)
        self.objects = [obj for obj in self.objects if id(obj) in marked]
        dropped = before - len(self.objects)
        self.collections += 1
        self.freed += dropped
        return dropped


# ---------------------------------------------------------------------------
# Code
# ---------------------------------------------------------------------------


@dataclass
class Instr:
    """One instruction.  ``op`` is a short string, ``arg`` its operand.

    Strings rather than integers: phase 1 is read far more often than it is
    executed, and ``LOAD_SLOT 2`` needs no lookup table to understand.
    """

    op: str
    arg: Any = None
    line: int = 0

    def __repr__(self) -> str:
        if self.arg is None:
            return self.op
        return f"{self.op} {self.arg!r}"


@dataclass
class Function:
    name: str
    params: list[str]
    code: list[Instr] = field(default_factory=list)
    slot_count: int = 0
    ret: str = ""
    #: Captured values this function expects, in the order they were captured.
    upvalues: list[UpvalueSpec] = field(default_factory=list)
    #: Parameter slots a nested closure shares: the frame boxes those arguments
    #: on entry, so a capture made later already points at the shared cell.
    boxed_params: tuple[int, ...] = ()
    #: Declared ``Iterator<T>`` / ``Generator<T>``: calling it makes a value
    #: instead of running the body.
    is_generator: bool = False
    #: Deferred blocks: id -> entry ``pc`` of the body, which ends in ``SUB_RET``.
    defer_entries: dict[int, int] = field(default_factory=dict)


@dataclass
class Program:
    """A lowered unit: functions plus the type tables the VM needs."""

    functions: dict[str, Function] = field(default_factory=dict)
    structs: dict[str, tuple[str, ...]] = field(default_factory=dict)
    enums: dict[str, dict[str, int]] = field(default_factory=dict)
    #: Names the namespace exposes; closure bodies live in ``functions`` too but
    #: are reached through a value, never by name.
    entries: set[str] = field(default_factory=set)


# ---------------------------------------------------------------------------
# Helpers shared with the handlers
# ---------------------------------------------------------------------------


def _div(left: int, right: int) -> int:
    """Rust integer ``/``: truncate toward zero, not Python's floor."""
    if right == 0:
        raise VMError("division by zero")
    quotient = abs(left) // abs(right)
    return quotient if (left < 0) == (right < 0) else -quotient


def _mod(left: int, right: int) -> int:
    """Rust integer ``%``: the remainder keeps the dividend's sign."""
    return left - _div(left, right) * right


def _int_of(value: Any) -> int:
    """The integer a value stands for, refusing what is not one.

    A `bool` counts (``true as i64`` is `1`), and so does a `char` code point;
    a float reaching an integer context is a bug in the lowering, not data.
    """
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, CharVal):
        return value.code
    if isinstance(value, int):
        return value
    raise VMError(f"expected an integer, found {type(value).__name__}")


def _float_of(value: Any) -> float:
    """The float a value stands for: an int widens, a float passes through."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    raise VMError(f"expected a number, found {type(value).__name__}")


def _f32(value: Any) -> float:
    """Round a float to `f32`, which is what the reference lane stores.

    `f32` is Python's ``struct`` format ``'f'``: 0.1 becomes
    0.10000000149011612, and every later operation rounds again.
    """
    return struct.unpack("f", struct.pack("f", _float_of(value)))[0]


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    raise VMError(f"expected bool, found {value!r}")


def _render_py(value: Any) -> str:
    """The reference lane's *Python* spelling, which `VecDeque`/`HashMap` print.

    Measured: a deque and a map print through Python's ``repr`` on the reference
    lane — `VecDeque([0, 1, 2])`, `VecDeque(['a', 'b'])`, `VecDeque([])`,
    `VecDeque([P(x=1)])`, `{'a': 9}`, `{}`, `{1: True}` — not in the language
    format a vector uses.  Matching that is the point: a reader comparing the two
    lanes must see the same text, quirks included (a struct's fields are named
    with ``=`` here, and a variant *with* a payload becomes a Python tuple).
    """
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, CharVal):
        return repr(chr(value.code))
    if isinstance(value, float):
        return _float_text(value, inner=True)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return repr(value)
    if value is None:
        return "None"
    if isinstance(value, EnumVal):
        if not value.payload:
            return value.variant
        inner = ", ".join(_render_py(item) for item in value.payload)
        if value.ty in {"Option", "Result"}:
            return f"{value.variant}({inner})"
        return f"({value.variant}, {inner})"
    if isinstance(value, StructVal):
        inner = ", ".join(
            f"{name}={_render_py(item)}" for name, item in value.fields.items()
        )
        return f"{value.ty}({inner})"
    if isinstance(value, VecVal):
        return "[" + ", ".join(_render_py(item) for item in value.items) + "]"
    if isinstance(value, DequeVal):
        return "VecDeque([" + ", ".join(_render_py(item) for item in value.items) + "])"
    if isinstance(value, MapVal):
        return (
            "{"
            + ", ".join(
                f"{_render_py(key)}: {_render_py(item)}" for key, item in value.pairs
            )
            + "}"
        )
    raise VMError(f"print of a {type(value).__name__} value is not in this phase")


def _float_text(value: float, *, inner: bool) -> str:
    """How a float prints, measured value by value.

    Top level: `100000.0` prints `100000`, `-0.0` prints `0`, `1e16` prints
    `1e+16` and `1e-07` stays exponent form — i.e. Python's own spelling with a
    trailing ``.0`` dropped, plus `-0` folded to `0`, and `NaN`/`inf` for the
    two values Python writes in lower case.  Inside a struct field or a vector
    the ``.0`` is *kept* (`P { x: 1.0 }`, `[1.5, 2.0]`).
    """
    if value != value:
        return "NaN"
    if value == math.inf:
        return "inf"
    if value == -math.inf:
        return "-inf"
    text = repr(value)
    if inner:
        return text
    if text.endswith(".0"):
        text = text[:-2]
    if text == "-0":
        text = "0"
    return text


def _render(value: Any) -> str:
    """How ``print`` shows a value.

    Measured against the reference lane (2026-12-30): a struct prints as
    ``P { x: 1, name: "yo" }``, an enum as the bare variant (``Red``,
    ``Custom(3)``), ``Option``/``Result`` as the variant with its payload.  One
    known difference: the reference reaches Python's ``repr`` for a string
    payload (``Some('hi')``); this renderer quotes with ``"`` like a field.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, CharVal):
        # Measured: `println('a')` prints `a`, and `"{}"` on a char the same.
        return chr(value.code)
    if isinstance(value, float):
        return _float_text(value, inner=False)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value
    if value is None:
        # `println(__time_sleep_ms(1))` — the reference prints unit as `None`.
        return "None"
    if isinstance(value, EnumVal):
        if not value.payload:
            return value.variant
        inner = ", ".join(_render_payload(item) for item in value.payload)
        return f"{value.variant}({inner})"
    if isinstance(value, StructVal):
        inner = ", ".join(
            f"{name}: {_render_inner(item)}" for name, item in value.fields.items()
        )
        return f"{value.ty} {{ {inner} }}"
    if isinstance(value, VecVal):
        # Measured: the reference prints a vector in *language* format, not as a
        # Python list — `["a", "b"]`, `[true, false]`, `[P { x: 1 }]`, `[]`.
        return "[" + ", ".join(_render_inner(item) for item in value.items) + "]"
    if isinstance(value, (DequeVal, MapVal)):
        # The one place the reference does print Python: see `_render_py`.
        return _render_py(value)
    raise VMError(f"print of a {type(value).__name__} value is not in this phase")


def _render_inner(value: Any) -> str:
    """A value inside a *struct field*: a string keeps its quotes there."""
    if isinstance(value, str):
        return f'"{value}"'
    if isinstance(value, CharVal):
        # Measured: `P { y: "a" }` and `["a", "b"]` — a char is quoted inside an
        # aggregate even though `println('a')` prints it bare.
        return f'"{chr(value.code)}"'
    if isinstance(value, float):
        # Measured: `P { x: 1.0 }` and `[1.5, 2.0]` keep Python's spelling.
        return _float_text(value, inner=True)
    return _render(value)


def _render_payload(value: Any) -> str:
    """A value inside an *enum* payload.

    Measured: a struct field is rendered by the language (``ok: true``, a
    quoted string), but an enum payload goes through the reference lane's
    Python repr, so ``Some(true)`` prints as ``Some(True)`` and ``Err("boom")``
    as ``Err('boom')``.  One nested case stays different: an enum variant *with*
    a payload prints as a Python tuple there (``Some((Custom, 3))``) and as
    ``Some(Custom(3))`` here — see docs/bytecode-backend.md.
    """
    if isinstance(value, str):
        return repr(value)
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, CharVal):
        return repr(chr(value.code))
    if isinstance(value, float):
        return _float_text(value, inner=True)
    return _render(value)


def _render_debug(value: Any) -> str:
    """How `{:?}` shows a value.

    Measured: Debug and Display part company in two places.  A string keeps its
    quotes in Debug, and an enum payload is rendered *by the language* here
    (``Some("hi")``) where Display goes through the reference lane's Python
    ``repr`` (``Some('hi')``).  Everything else — bool, int, unit, struct,
    vector — prints the same either way.
    """
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if isinstance(value, CharVal):
        # Measured: `format!("{:?}", 'x')` prints `"x"`, the same as a string.
        return f'"{chr(value.code)}"'
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        # Measured: `format!("{:?}", 1.5)` is `1.5`, the same as Display.
        return _float_text(value, inner=False)
    if isinstance(value, int):
        return str(value)
    if value is None:
        return "None"
    if isinstance(value, EnumVal):
        if not value.payload:
            return value.variant
        inner = ", ".join(_render_debug(item) for item in value.payload)
        return f"{value.variant}({inner})"
    if isinstance(value, StructVal):
        inner = ", ".join(
            f"{name}: {_render_debug(item)}" for name, item in value.fields.items()
        )
        return f"{value.ty} {{ {inner} }}"
    if isinstance(value, VecVal):
        return "[" + ", ".join(_render_debug(item) for item in value.items) + "]"
    raise VMError(f"debug of a {type(value).__name__} value is not in this phase")


def _children(value: Any) -> list[Any]:
    """What a value points at, for the reachability walk.

    Unknown shapes yield nothing rather than failing: a collection must never be
    the thing that breaks a running program.
    """
    if isinstance(value, StructVal):
        return list(value.fields.values())
    if isinstance(value, EnumVal):
        return list(value.payload)
    if isinstance(value, VecVal):
        return list(value.items)
    if isinstance(value, DequeVal):
        return list(value.items)
    if isinstance(value, MapVal):
        return [item for pair in value.pairs for item in pair]
    if isinstance(value, Cell):
        return [value.value]
    if isinstance(value, ClosureVal):
        return list(value.upvalues)
    if isinstance(value, GeneratorVal):
        return [value.frame]
    if isinstance(value, Frame):
        return [*value.slots, *value.stack, *value.upvalues, value.delegate]
    return []


# ---------------------------------------------------------------------------
# Frames and execution
# ---------------------------------------------------------------------------


#: Returned by :meth:`VM.run_frame` when a generator frame ran to completion.
_DONE = object()


@dataclass
class Frame:
    fn: Function
    slots: list[Any]
    stack: list[Any] = field(default_factory=list)
    pc: int = 0
    upvalues: tuple[Any, ...] = ()
    #: ``(block id, scope id, kind)`` in registration order, kind being
    #: ``"defer"`` or ``"errdefer"``.  A scope exit takes the entries it owns;
    #: an error exit takes the ``errdefer`` entries first, then the ``defer``
    #: ones (measured on the reference lane: `e2, e1, d2, d1`).
    pending: list[tuple[int, int, str]] = field(default_factory=list)
    #: Trampoline state: ``(resume pc, block ids still to run)``.  A deferred
    #: body runs in *this* frame, so the frame needs a place to remember where
    #: to carry on afterwards.
    continuations: list[tuple[int, list[int]]] = field(default_factory=list)
    #: The generator a ``yield from`` is currently driving, if any.
    delegate: Any = None
    #: The value this resume delivered, waiting for the suspended ``yield`` to
    #: become that expression's result (or for ``yield from`` to forward it).
    sent: Any = None
    #: The ``pc`` of the ``yield`` / ``yield from`` this frame is parked on.  A
    #: resume re-enters that instruction and delivers ``sent``; this field is
    #: how the instruction tells a first visit from a resuming one.
    yield_pc: int | None = None
    #: Set by ``MARK_EXIT``: whether the value this frame is returning is an
    #: ``Err``.  An error exit runs ``errdefer`` before ``defer``; a normal one
    #: runs only ``defer``.
    error_exit: bool = False

    def push(self, value: Any) -> None:
        self.stack.append(value)

    def pop(self) -> Any:
        if not self.stack:
            raise VMError(f"operand stack underflow in {self.fn.name}()")
        return self.stack.pop()


#: Handlers take ``(frame, vm, instr)`` and act on the frame's stack.
#: ``CALL`` and ``RETURN`` are not here: they move the frame list, so they live
#: in :meth:`VM._invoke`.
OPS: dict[str, Callable[[Frame, "VM", Instr], None]] = {}


def op(name: str) -> Callable[[Callable[[Frame, "VM", Instr], None]], Any]:
    def register(fn: Callable[[Frame, "VM", Instr], None]) -> Any:
        OPS[name] = fn
        return fn

    return register


class VM:
    """A small stack machine over :class:`Program`."""

    def __init__(
        self,
        program: Program,
        *,
        stdout: Callable[[str], None] | None = None,
        step_limit: int = 1_000_000,
        host: dict[str, Callable[..., Any]] | None = None,
        trace: Any = None,
        gc_threshold: int | None = 10_000,
    ) -> None:
        self.program = program
        self.heap = Heap()
        #: Reserved host name -> callable.  ``bytecode.host`` ships a real clock
        #: and a mock one; a test passes ``MockClock().table`` instead of
        #: reaching for the wall clock.
        self.host = dict(host) if host is not None else default_host()
        #: Optional TRACE_LABEL sink (``bytecode.trace.Trace``).  The dispatch
        #: loop calls it with a label per executed instruction; ``None`` means
        #: off, and the cost of being off is one ``is not None`` per step.
        self.trace = trace
        #: Collect once the arena holds this many aggregates.  ``None`` turns the
        #: collector off, which is what the leak test uses as its baseline.
        self.gc_threshold = gc_threshold
        #: Optional debugger hook, called at every instruction boundary with
        #: ``(vm, frames, frame, instr, steps)`` *before* the instruction runs,
        #: so a stop sees the state the instruction is about to act on.
        #: ``None`` means off; being off costs one ``is not None`` per step.
        self.on_step: Callable[..., None] | None = None
        self.steps = 0
        self.step_limit = step_limit
        self._write = stdout if stdout is not None else sys.stdout.write

    # -- public surface ----------------------------------------------------

    def call(self, name: str, *args: Any) -> Any:
        """Run ``name`` with ``args`` and return its value.

        A generator function returns a :class:`GeneratorVal` instead: calling it
        must not run the body, and the frame stays suspended until the first
        ``resume()``.
        """
        fn = self.program.functions.get(name)
        if fn is None:
            raise VMError(f"no function {name!r} in this module")
        if len(args) != len(fn.params):
            raise VMError(
                f"{name}() takes {len(fn.params)} argument(s), got {len(args)}"
            )
        if fn.is_generator:
            return self.heap.pin(self._generator(fn, list(args)))
        return self.heap.pin(self._invoke(fn, list(args)))

    def call_value(self, closure: "ClosureVal", *args: Any) -> Any:
        """Call a closure value with ``args``.

        A closure is not a name, so it cannot go through :meth:`call`; this is
        the entry the host uses (``ClosureVal.__call__``) and the tests use.
        """
        if not isinstance(closure, ClosureVal):
            raise VMError(f"call of a {type(closure).__name__} value, not a closure")
        fn = self.program.functions.get(closure.fn)
        if fn is None:
            raise VMError(f"call to unknown closure {closure.fn!r}")
        if fn.is_generator:
            return self.heap.pin(
                self._generator(fn, list(args), upvalues=closure.upvalues)
            )
        return self.heap.pin(
            self._invoke(fn, list(args), upvalues=closure.upvalues)
        )

    def call_host(self, name: str, args: list[Any]) -> Any:
        """Run one reserved host name (``__time_now_ms`` ...).

        The arity was settled at lower time against the shared seam table, so a
        mismatch here means the lowering is wrong, not the program.
        """
        fn = self.host.get(name)
        if fn is None:
            raise VMError(f"host function {name!r} is not wired into this VM")
        return fn(*args)

    def _generator(
        self,
        fn: Function,
        args: list[Any],
        *,
        upvalues: tuple[Any, ...] = (),
    ) -> "GeneratorVal":
        return GeneratorVal(fn.name, self._frame(fn, args, upvalues=upvalues), self)

    def run_frame(self, frame: "Frame", generator: "GeneratorVal") -> Any:
        """Advance one generator frame; ``Some(value)`` or :data:`_DONE`."""
        return self._run([frame], generator=generator)

    def roots(
        self, frames: list[Frame], generator: "GeneratorVal | None" = None
    ) -> list[Any]:
        """What a collection may start from: the live frames, plus the generator
        being driven when it is not on the list (a resume from the host)."""
        roots: list[Any] = list(frames)
        if generator is not None:
            roots.append(generator.frame)
        return roots

    def collect(
        self, frames: list[Frame], generator: "GeneratorVal | None" = None
    ) -> int:
        """Sweep the arena, keeping what ``frames`` can still reach."""
        return self.heap.collect(self.roots(frames, generator))

    def collect_now(self) -> int:
        """Collect from the host's point of view: no frames are live, so only
        pinned values survive.  This is how a test asks "what did it leave
        behind?" after the program finished."""
        return self.heap.collect([])

    def label(self, frame: Frame, instr: Instr) -> str | None:
        """The TRACE_LABEL for one execution of ``instr``, or ``None``.

        Mostly a table lookup, with two exceptions that only the frame knows:
        ``RUN_DEFERS`` is a normal or an error exit depending on what reached
        it, and a ``YIELD`` the frame is parked on is a resume, not a yield.
        ``None`` means bookkeeping (a slot store, a stack dup): not a construct.
        """
        op = instr.op
        if op == "RUN_DEFERS":
            mode = instr.arg[1]
            if mode == "auto":
                mode = "error" if frame.error_exit else "normal"
            return f"bc:defer:run:{mode}"
        if op == "YIELD":
            index = frame.pc - 1
            return "bc:gen:resume" if frame.yield_pc == index else "bc:gen:yield"
        return label_for_op(op)

    def disassemble(self, name: str) -> list[str]:
        """``[pc] OP arg`` lines for one function; used by failures and tests."""
        out = []
        for index, instr in enumerate(self.program.functions[name].code):
            out.append(f"[{index}] {instr}")
        return out

    # -- execution ---------------------------------------------------------

    def _invoke(
        self,
        fn: Function,
        args: list[Any],
        *,
        upvalues: tuple[Any, ...] = (),
    ) -> Any:
        return self._run([self._frame(fn, args, upvalues=upvalues)])

    def _run(self, frames: list[Frame], *, generator: "GeneratorVal | None" = None) -> Any:
        """Drive ``frames`` until the bottom one returns or the generator yields.

        ``generator`` is the value the bottom frame belongs to.  ``YIELD`` and
        ``YIELD_FROM`` hand an element back through it; ``RETURN`` from that
        frame reports :data:`_DONE` instead of a value, because a generator's
        completion is not a value the caller receives.
        """
        while frames:
            frame = frames[-1]
            if frame.pc >= len(frame.fn.code):
                # A body always ends in RETURN; falling off is a lowering bug.
                raise VMError(f"{frame.fn.name}() ran past its last instruction")
            instr = frame.fn.code[frame.pc]
            frame.pc += 1
            self.steps += 1
            if self.steps > self.step_limit:
                raise VMError(f"step limit {self.step_limit} exceeded")
            if self.trace is not None:
                label = self.label(frame, instr)
                if label is not None:
                    self.trace(label)
            if (
                self.gc_threshold is not None
                and self.steps % 256 == 0
                and len(self.heap.objects) >= self.gc_threshold
            ):
                # Collected at an instruction boundary, where the frame list is
                # the complete set of roots — never in the middle of a handler,
                # where a half-built aggregate would look unreachable.
                self.collect(frames, generator)
            if self.on_step is not None:
                self.on_step(self, frames, frame, instr, self.steps)

            if instr.op == "RETURN":
                value = frame.pop() if frame.stack else None
                frames.pop()
                if not frames:
                    return _DONE if generator is not None else value
                frames[-1].push(value)
                continue

            if instr.op == "YIELD":
                if generator is None or len(frames) != 1:
                    raise VMError("yield outside a generator body")
                index = frame.pc - 1
                if frame.yield_pc == index:
                    # Second visit: this is the resume.  The sent value is the
                    # result of the `yield` expression, so it goes where the
                    # expression stood — on the operator stack, above whatever
                    # the enclosing expression had already pushed.
                    frame.yield_pc = None
                    frame.push(frame.sent)
                    frame.sent = None
                    continue
                yielded = frame.pop()
                frame.yield_pc = index
                frame.pc = index
                return EnumVal("Option", "Some", (yielded,))

            if instr.op == "YIELD_FROM":
                if generator is None or len(frames) != 1:
                    raise VMError("yield from outside a generator body")
                index = frame.pc - 1
                child = frame.delegate
                if child is None:
                    child = frame.pop()
                    if not isinstance(child, GeneratorVal):
                        raise VMError(
                            f"yield from a {type(child).__name__} value, "
                            "not a generator"
                        )
                    frame.delegate = child
                sent, frame.sent = frame.sent, None
                outcome = child.step(sent)
                if outcome.variant == "Some":
                    # Stay on this instruction: the next resume forwards to the
                    # child again rather than running past it.
                    frame.pc = index
                    return outcome
                frame.delegate = None
                frame.push(None)  # `let r = yield from inner();` binds unit
                continue

            if instr.op == "RUN_DEFERS":
                scope_id, mode = instr.arg
                if mode == "auto":
                    mode = "error" if frame.error_exit else "normal"
                errdefers = [
                    block
                    for block, scope, kind in frame.pending
                    if scope == scope_id and kind == "errdefer"
                ]
                defers = [
                    block
                    for block, scope, kind in frame.pending
                    if scope == scope_id and kind == "defer"
                ]
                frame.pending = [
                    entry for entry in frame.pending if entry[1] != scope_id
                ]
                # Measured on the reference lane: an error exit runs the
                # errdefer group first, then the plain group, each last-in
                # first (e2, e1, d2, d1).
                queue = list(reversed(errdefers)) if mode == "error" else []
                queue += list(reversed(defers))
                if queue:
                    frame.continuations.append((frame.pc, queue))
                    frame.pc = frame.fn.defer_entries[queue[0]]
                continue

            if instr.op == "SUB_RET":
                if not frame.continuations:
                    raise VMError("defer trampoline return without a caller")
                resume_pc, queue = frame.continuations[-1]
                rest = queue[1:]
                if rest:
                    frame.continuations[-1] = (resume_pc, rest)
                    frame.pc = frame.fn.defer_entries[rest[0]]
                else:
                    frame.continuations.pop()
                    frame.pc = resume_pc
                continue

            if instr.op == "CALL":
                name, argc = instr.arg
                call_args = [frame.pop() for _ in range(argc)][::-1]
                builtin = self.builtin(name)
                if builtin is not None:
                    frame.push(builtin(*call_args))
                    continue
                callee = self.program.functions.get(name)
                if callee is None:
                    raise VMError(f"call to unknown function {name!r}")
                if len(call_args) != len(callee.params):
                    raise VMError(
                        f"{name}() takes {len(callee.params)} argument(s), "
                        f"got {len(call_args)}"
                    )
                if callee.is_generator:
                    frame.push(self._generator(callee, call_args))
                    continue
                frames.append(self._frame(callee, call_args))
                continue

            if instr.op == "CALL_HOST":
                name, argc = instr.arg
                call_args = [frame.pop() for _ in range(argc)][::-1]
                frame.push(self.call_host(name, call_args))
                continue

            if instr.op == "CALL_VALUE":
                argc = instr.arg
                call_args = [frame.pop() for _ in range(argc)][::-1]
                closure = frame.pop()
                if isinstance(closure, HostFn):
                    # `let f = __time_now_ms; f()`: a bare host name travels as
                    # a value, and the call still lands on the host table.
                    frame.push(self.call_host(closure.name, call_args))
                    continue
                if not isinstance(closure, ClosureVal):
                    raise VMError(
                        f"call of a {type(closure).__name__} value, not a closure"
                    )
                callee = self.program.functions.get(closure.fn)
                if callee is None:
                    raise VMError(f"call to unknown closure {closure.fn!r}")
                if len(call_args) != len(callee.params):
                    raise VMError(
                        f"{closure.fn}() takes {len(callee.params)} argument(s), "
                        f"got {len(call_args)}"
                    )
                if callee.is_generator:
                    frame.push(
                        self._generator(
                            callee, call_args, upvalues=closure.upvalues
                        )
                    )
                    continue
                frames.append(
                    self._frame(callee, call_args, upvalues=closure.upvalues)
                )
                continue

            handler = OPS.get(instr.op)
            if handler is None:
                raise VMError(f"unknown opcode {instr.op!r}")
            handler(frame, self, instr)
        raise VMError("no frame returned a value")

    def _frame(
        self,
        fn: Function,
        args: list[Any],
        *,
        upvalues: tuple[Any, ...] = (),
    ) -> Frame:
        if len(args) > fn.slot_count:
            # slot_count covers the params; more arguments than params is a
            # lowering bug, not a user error, and would silently drop values.
            raise VMError(f"{fn.name}() got {len(args)} slots for {fn.slot_count}")
        if len(upvalues) != len(fn.upvalues):
            raise VMError(
                f"{fn.name}() expects {len(fn.upvalues)} upvalue(s), "
                f"got {len(upvalues)}"
            )
        slots = list(args) + [None] * (fn.slot_count - len(args))
        for index in fn.boxed_params:
            slots[index] = Cell(slots[index])
        return Frame(fn=fn, slots=slots, upvalues=tuple(upvalues))

    # -- builtins ----------------------------------------------------------

    def builtin(self, name: str) -> Callable[..., Any] | None:
        if name in {"print", "println"}:
            return self._print
        if name == "len":
            return self._len
        return None

    def _print(self, *args: Any) -> None:
        self._write("".join(_render(arg) for arg in args) + "\n")
        return None

    def _len(self, value: Any) -> int:
        if isinstance(value, str):
            return len(value)
        if isinstance(value, VecVal):
            # The reference lane's `len` is Python's, so a vector answers too.
            return len(value.items)
        if isinstance(value, DequeVal):
            return len(value.items)
        if isinstance(value, MapVal):
            return len(value.pairs)
        raise VMError(f"len of a {type(value).__name__} value is not in phase 1")


# ---------------------------------------------------------------------------
# Opcode handlers
# ---------------------------------------------------------------------------


@op("LOAD_CONST")
def _load_const(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.push(instr.arg)


@op("LOAD_CHAR")
def _load_char(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.push(CharVal(int(instr.arg)))


@op("WRAP")
def _wrap(frame: Frame, vm: VM, instr: Instr) -> None:
    """Truncate to a narrow width and sign-extend, as the reference lane does.

    Measured: `let a: i8 = 200` is `-56` there, `i8 127 + 1` is `-128`, and a
    function declared `-> u8` returning `300` answers `44`.  A 64-bit spelling
    keeps arbitrary precision in both lanes, so it never reaches this op.
    """
    bits, signed = instr.arg
    value = _int_of(frame.pop())
    value &= (1 << bits) - 1
    if signed and value >= 1 << (bits - 1):
        value -= 1 << bits
    frame.push(value)


@op("NARROW_F32")
def _narrow_f32(frame: Frame, vm: VM, instr: Instr) -> None:
    """Round to the nearest `f32`, the way every `f32` operation does there.

    Measured: `let a: f32 = 0.1` prints `0.10000000149011612`, and `a / 3.0`
    prints `0.3333333432674408` — the value is rounded after *each* operation,
    not just when it is stored.
    """
    frame.push(_f32(frame.pop()))


@op("TO_F64")
def _to_f64(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.push(_float_of(frame.pop()))


@op("INT_TO_FLOAT")
def _int_to_float(frame: Frame, vm: VM, instr: Instr) -> None:
    """`x as f32` / `x as f64`: an integer becomes a float (narrowed if `f32`)."""
    value = _float_of(frame.pop())
    frame.push(_f32(value) if instr.arg == 32 else value)


@op("TO_INT")
def _to_int(frame: Frame, vm: VM, instr: Instr) -> None:
    """`x as iN` / `x as uN`: float truncates toward zero, then narrows.

    Measured: `3.9 as i64` is `3`, `-3.9 as i64` is `-3` (toward zero, not
    floor), and `'a' as u8` is `97`.
    """
    bits, signed = instr.arg
    value = frame.pop()
    if isinstance(value, CharVal):
        value = value.code
    elif isinstance(value, bool):
        value = int(value)
    elif isinstance(value, float):
        value = int(value)  # truncates toward zero, as the reference does
    else:
        value = _int_of(value)
    if bits != 64:
        value &= (1 << bits) - 1
        if signed and value >= 1 << (bits - 1):
            value -= 1 << bits
    frame.push(value)


@op("TO_CHAR")
def _to_char(frame: Frame, vm: VM, instr: Instr) -> None:
    value = frame.pop()
    if isinstance(value, CharVal):
        frame.push(value)
        return
    frame.push(CharVal(int(_int_of(value))))


@op("TO_BOOL")
def _to_bool(frame: Frame, vm: VM, instr: Instr) -> None:
    value = frame.pop()
    if isinstance(value, bool):
        frame.push(value)
        return
    frame.push(_int_of(value) != 0)


@op("CAST_OVERFLOW")
def _cast_overflow(frame: Frame, vm: VM, instr: Instr) -> None:
    """A literal that does not fit its target, which the reference refuses.

    Measured: `println(300 as i8)` raises `OverflowError: value 300 does not fit
    in i8 (range -128..=127)` there, while `let x = 300; x as i8` truncates to
    `44` — so only the literal is checked, and the message is the same text.
    """
    value, spelling, low, high = instr.arg
    raise VMError(
        f"value {value} does not fit in {spelling} (range {low}..={high})"
    )


@op("LOAD_HOST")
def _load_host(frame: Frame, vm: "VM", instr: Instr) -> None:
    """Push a reserved host name as a value, for `let f = __time_now_ms;`."""
    frame.push(HostFn(instr.arg, vm))


@op("LOAD_SLOT")
def _load_slot(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.push(frame.slots[instr.arg])


@op("STORE_SLOT")
def _store_slot(frame: Frame, vm: VM, instr: Instr) -> None:
    # Assignment is an expression of type `()`: it consumes the value and
    # leaves `None` behind, so a statement-position POP has something to eat.
    frame.slots[instr.arg] = frame.pop()
    frame.push(None)


@op("POP")
def _pop(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.pop()


@op("DUP")
def _dup(frame: Frame, vm: VM, instr: Instr) -> None:
    value = frame.pop()
    frame.push(value)
    frame.push(value)


@op("NEG")
def _neg(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.push(-frame.pop())


@op("NOT")
def _not(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.push(not _bool(frame.pop()))


@op("BIN")
def _bin(frame: Frame, vm: VM, instr: Instr) -> None:
    right = frame.pop()
    left = frame.pop()
    opname = instr.arg
    if isinstance(left, CharVal) or isinstance(right, CharVal):
        frame.push(_char_bin(left, right, opname))
        return
    if isinstance(left, float) or isinstance(right, float):
        frame.push(_float_bin(left, right, opname))
        return
    if opname == "+":
        frame.push(left + right)
    elif opname == "-":
        frame.push(left - right)
    elif opname == "*":
        frame.push(left * right)
    elif opname == "/":
        frame.push(_div(left, right))
    elif opname == "%":
        frame.push(_mod(left, right))
    elif opname == "==":
        frame.push(left == right)
    elif opname == "!=":
        frame.push(left != right)
    elif opname == "<":
        frame.push(left < right)
    elif opname == ">":
        frame.push(left > right)
    elif opname == "<=":
        frame.push(left <= right)
    elif opname == ">=":
        frame.push(left >= right)
    else:
        raise VMError(f"binary operator {opname!r} is not in phase 1")


def _char_bin(left: Any, right: Any, opname: str) -> Any:
    """Compare two `char`s by code point; nothing else is defined for them.

    Measured: `'a' < 'b'` is true and `'a' == 'a'` true, while `'a' == 97` is
    false and `'z' < 100` is a `TypeError` on the reference lane — the lowerer
    refuses mixed ordering before it gets here.
    """
    if not isinstance(left, CharVal) or not isinstance(right, CharVal):
        if opname == "==":
            return False
        if opname == "!=":
            return True
        raise VMError(f"`{opname}` between a char and a {type(right).__name__}")
    if opname == "==":
        return left.code == right.code
    if opname == "!=":
        return left.code != right.code
    if opname == "<":
        return left.code < right.code
    if opname == ">":
        return left.code > right.code
    if opname == "<=":
        return left.code <= right.code
    if opname == ">=":
        return left.code >= right.code
    raise VMError(f"operator `{opname}` is not defined for chars")


def _float_div(left: float, right: float) -> float:
    """IEEE division, including the two results Python raises on.

    Measured: `1.0 / 0.0` prints `inf`, `-1.0 / 0.0` prints `-inf`, and
    `0.0 / 0.0` prints `NaN`.
    """
    if right != 0.0:
        return left / right
    if left == 0.0 or left != left:
        return math.nan
    negative = math.copysign(1.0, left) != math.copysign(1.0, right)
    return -math.inf if negative else math.inf


def _float_bin(left: Any, right: Any, opname: str) -> Any:
    """Arithmetic with at least one float operand.

    `%` is `fmod`, not Python's floor-mod: measured, `-5.0 % 2.0` prints `-1`
    there where Python would answer `3.0`.
    """
    a = _float_of(left)
    b = _float_of(right)
    if opname == "+":
        return a + b
    if opname == "-":
        return a - b
    if opname == "*":
        return a * b
    if opname == "/":
        return _float_div(a, b)
    if opname == "%":
        if b == 0.0:
            return math.nan
        return math.fmod(a, b)
    if opname == "==":
        return a == b
    if opname == "!=":
        return a != b
    if opname == "<":
        return a < b
    if opname == ">":
        return a > b
    if opname == "<=":
        return a <= b
    if opname == ">=":
        return a >= b
    raise VMError(f"binary operator {opname!r} is not defined for floats")


@op("JUMP")
def _jump(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.pc = instr.arg


@op("JUMP_IF_FALSE")
def _jump_if_false(frame: Frame, vm: VM, instr: Instr) -> None:
    if not _bool(frame.pop()):
        frame.pc = instr.arg


@op("JUMP_IF_TRUE")
def _jump_if_true(frame: Frame, vm: VM, instr: Instr) -> None:
    if _bool(frame.pop()):
        frame.pc = instr.arg


@op("ALLOC_STRUCT")
def _alloc_struct(frame: Frame, vm: VM, instr: Instr) -> None:
    ty, names = instr.arg
    values = [frame.pop() for _ in names][::-1]
    frame.push(vm.heap.alloc(StructVal(ty, dict(zip(names, values)))))


@op("ALLOC_ENUM")
def _alloc_enum(frame: Frame, vm: VM, instr: Instr) -> None:
    ty, variant, arity = instr.arg
    values = [frame.pop() for _ in range(arity)][::-1]
    frame.push(vm.heap.alloc(EnumVal(ty, variant, tuple(values))))


@op("MAKE_CELL")
def _make_cell(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.push(Cell(frame.pop()))


@op("DEREF")
def _deref(frame: Frame, vm: VM, instr: Instr) -> None:
    cell = frame.pop()
    if not isinstance(cell, Cell):
        raise VMError(f"dereference of a {type(cell).__name__} value")
    frame.push(cell.value)


@op("STORE_SLOT_BOXED")
def _store_slot_boxed(frame: Frame, vm: VM, instr: Instr) -> None:
    # A boxed slot keeps its cell: replacing the cell would cut every closure
    # that already captured it off from later writes.
    value = frame.pop()
    cell = frame.slots[instr.arg]
    if not isinstance(cell, Cell):
        raise VMError(f"slot {instr.arg} is not boxed")
    cell.value = value
    frame.push(None)


@op("LOAD_UPVALUE")
def _load_upvalue(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.push(frame.upvalues[instr.arg])


@op("STORE_UPVALUE")
def _store_upvalue(frame: Frame, vm: VM, instr: Instr) -> None:
    value = frame.pop()
    cell = frame.upvalues[instr.arg]
    if not isinstance(cell, Cell):
        raise VMError("assignment to a by-value capture")
    cell.value = value
    frame.push(None)


@op("MAKE_CLOSURE")
def _make_closure(frame: Frame, vm: VM, instr: Instr) -> None:
    fn_name, specs = instr.arg
    captured = [frame.pop() for _ in specs][::-1]
    frame.push(vm.heap.alloc(ClosureVal(fn_name, tuple(captured), vm)))


@op("GET_FIELD")
def _get_field(frame: Frame, vm: VM, instr: Instr) -> None:
    value = frame.pop()
    if not isinstance(value, StructVal):
        raise VMError(f"field access on a {type(value).__name__} value")
    if instr.arg not in value.fields:
        raise VMError(f"{value.ty} has no field {instr.arg!r}")
    frame.push(value.fields[instr.arg])


@op("TEST_VARIANT")
def _test_variant(frame: Frame, vm: VM, instr: Instr) -> None:
    """`match` arm test: is this value the given variant?

    ``instr.arg`` is ``(enum type or None, variant)``.  A user variant carries
    its enum name; ``Some``/``None``/``Ok``/``Err`` and a bare tag from a
    ``PPath`` pattern may leave the type out, which matches the reference lane's
    ``code.tag == 'Red'`` (tag only) form.
    """
    value = frame.pop()
    ty, variant = instr.arg
    if not isinstance(value, EnumVal):
        frame.push(False)
        return
    if ty is not None and value.ty != ty:
        frame.push(False)
        return
    frame.push(value.variant == variant)


@op("TEST_STRUCT")
def _test_struct(frame: Frame, vm: VM, instr: Instr) -> None:
    """`match` arm test for a struct pattern: is this an instance of `ty`?"""
    value = frame.pop()
    frame.push(isinstance(value, StructVal) and value.ty == instr.arg)


@op("GET_PAYLOAD")
def _get_payload(frame: Frame, vm: VM, instr: Instr) -> None:
    """Read one enum payload slot: what a `Some(v)` / `Color::Rgb(r, g)` arm
    binds from.  Missing payload is a lowering bug, not a user error."""
    value = frame.pop()
    if not isinstance(value, EnumVal):
        raise VMError(f"payload of a {type(value).__name__} value")
    try:
        frame.push(value.payload[instr.arg])
    except IndexError:
        raise VMError(
            f"{value.ty}::{value.variant} has no payload slot {instr.arg}"
        ) from None


@op("FMT_DEBUG")
def _fmt_debug(frame: Frame, vm: VM, instr: Instr) -> None:
    """One `{:?}` placeholder: Debug form of the next `format!` argument."""
    frame.push(_render_debug(frame.pop()))


@op("CONCAT")
def _concat(frame: Frame, vm: VM, instr: Instr) -> None:
    """Join the pieces of one `format!`: literals and already-rendered values."""
    count = instr.arg
    parts = [frame.pop() for _ in range(count)][::-1]
    frame.push("".join(_render(part) for part in parts))


@op("ALLOC_VEC")
def _alloc_vec(frame: Frame, vm: VM, instr: Instr) -> None:
    """`Vec::new()` (arity 0) and `vec![a, b]` (arity n) land here."""
    count = instr.arg[0]
    elem = instr.arg[1]
    items = [frame.pop() for _ in range(count)][::-1]
    frame.push(vm.heap.alloc(VecVal(items=items, elem=elem)))


@op("VEC_PUSH")
def _vec_push(frame: Frame, vm: VM, instr: Instr) -> None:
    value = frame.pop()
    target = frame.pop()
    _need_vec(target, "push")
    target.items.append(value)
    frame.push(None)  # `push` is unit; the statement pops it


@op("VEC_POP")
def _vec_pop(frame: Frame, vm: VM, instr: Instr) -> None:
    target = frame.pop()
    _need_vec(target, "pop")
    if not target.items:
        frame.push(EnumVal("Option", "None", ()))
        return
    frame.push(EnumVal("Option", "Some", (target.items.pop(),)))


def _vec_edge(frame: Frame, target: Any, which: str, push: Any) -> None:
    _need_vec(target, which)
    if not target.items:
        frame.push(EnumVal("Option", "None", ()))
    else:
        frame.push(EnumVal("Option", "Some", (push(target.items),)))


@op("VEC_FIRST")
def _vec_first(frame: Frame, vm: VM, instr: Instr) -> None:
    _vec_edge(frame, frame.pop(), "first", lambda items: items[0])


@op("VEC_LAST")
def _vec_last(frame: Frame, vm: VM, instr: Instr) -> None:
    _vec_edge(frame, frame.pop(), "last", lambda items: items[-1])


def _seq_items(value: Any, what: str) -> list[Any]:
    """The list a `for` loop walks: a vector, a deque, or a map's keys.

    `for x in d` and `for k in m` are the same index loop as `for x in v` (see
    `lower.for_vec`), and the reference lane iterates a map by keys, so the one
    pair of instructions serves all three.
    """
    if isinstance(value, VecVal):
        return value.items
    if isinstance(value, DequeVal):
        return value.items
    if isinstance(value, MapVal):
        return [key for key, _value in value.pairs]
    raise VMError(f"{what} of a {type(value).__name__} value, not a sequence")


@op("VEC_LEN")
def _vec_len(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.push(len(_seq_items(frame.pop(), "len")))


@op("VEC_GET")
def _vec_get(frame: Frame, vm: VM, instr: Instr) -> None:
    index = frame.pop()
    target = frame.pop()
    _need_vec(target, "get")
    if not isinstance(index, int) or index < 0 or index >= len(target.items):
        frame.push(EnumVal("Option", "None", ()))
        return
    frame.push(EnumVal("Option", "Some", (target.items[index],)))


@op("VEC_CONTAINS")
def _vec_contains(frame: Frame, vm: VM, instr: Instr) -> None:
    value = frame.pop()
    target = frame.pop()
    _need_vec(target, "contains")
    frame.push(value in target.items)


@op("VEC_INDEX")
def _vec_index(frame: Frame, vm: VM, instr: Instr) -> None:
    index = frame.pop()
    target = frame.pop()
    items = _seq_items(target, "indexing")
    if not isinstance(index, int):
        raise VMError(f"index of a sequence with a {type(index).__name__}")
    if index < 0 or index >= len(items):
        raise VMError(f"index {index} out of bounds for a sequence of {len(items)}")
    frame.push(items[index])


@op("VEC_CLONE")
def _vec_clone(frame: Frame, vm: VM, instr: Instr) -> None:
    target = frame.pop()
    _need_vec(target, "clone")
    frame.push(
        vm.heap.alloc(VecVal(items=list(target.items), elem=target.elem))
    )


def _need_vec(value: Any, what: str) -> None:
    if not isinstance(value, VecVal):
        raise VMError(f"{what} of a {type(value).__name__} value, not a vector")


# ---------------------------------------------------------------------------
# VecDeque and HashMap (phase 11)
# ---------------------------------------------------------------------------


@op("ALLOC_DEQUE")
def _alloc_deque(frame: Frame, vm: VM, instr: Instr) -> None:
    """`VecDeque::new()`."""
    frame.push(vm.heap.alloc(DequeVal(items=[], elem=instr.arg or "")))


@op("ALLOC_MAP")
def _alloc_map(frame: Frame, vm: VM, instr: Instr) -> None:
    """`HashMap::new()`."""
    key, value = instr.arg or ("", "")
    frame.push(vm.heap.alloc(MapVal(pairs=[], key=key, value=value)))


def _need_deque(value: Any, what: str) -> None:
    if not isinstance(value, DequeVal):
        raise VMError(f"{what} of a {type(value).__name__} value, not a deque")


def _need_map(value: Any, what: str) -> None:
    if not isinstance(value, MapVal):
        raise VMError(f"{what} of a {type(value).__name__} value, not a map")


def _some(value: Any) -> EnumVal:
    """An `Option<T>` answer: `Some(value)`, or `None` for the missing marker."""
    if value is _MISSING:
        return EnumVal("Option", "None", ())
    return EnumVal("Option", "Some", (value,))


def _need_option(value: Any, what: str) -> EnumVal:
    if not isinstance(value, EnumVal) or value.ty != "Option":
        raise VMError(f"`{what}` on a {type(value).__name__} value, not an Option")
    return value


def _need_result(value: Any, what: str) -> EnumVal:
    if not isinstance(value, EnumVal) or value.ty != "Result":
        raise VMError(f"`{what}` on a {type(value).__name__} value, not a Result")
    return value


def _opt_args(frame: Frame, argc: int) -> list[Any]:
    """Pop ``argc`` arguments in source order, leaving the receiver on top."""
    return [frame.pop() for _ in range(argc)][::-1]


@op("OPT_IS_SOME")
def _opt_is_some(frame: Frame, vm: VM, instr: Instr) -> None:
    """`o.is_some()`: the reference answers a bool, not the value."""
    frame.push(_need_option(frame.pop(), "is_some").variant == "Some")


@op("OPT_IS_NONE")
def _opt_is_none(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.push(_need_option(frame.pop(), "is_none").variant == "None")


@op("OPT_UNWRAP")
def _opt_unwrap(frame: Frame, vm: VM, instr: Instr) -> None:
    """`o.unwrap()`: the payload, or the reference's own refusal.

    The reference raises ``ValueError`` with this message; the VM raises its own
    error class with the same text, which is the difference the docs record.
    """
    value = _need_option(frame.pop(), "unwrap")
    if value.variant == "None":
        raise VMError("called `Option::unwrap()` on a `None` value")
    frame.push(value.payload[0])


@op("OPT_UNWRAP_OR")
def _opt_unwrap_or(frame: Frame, vm: VM, instr: Instr) -> None:
    (default,) = _opt_args(frame, 1)
    value = _need_option(frame.pop(), "unwrap_or")
    frame.push(default if value.variant == "None" else value.payload[0])


@op("OPT_MAP")
def _opt_map(frame: Frame, vm: VM, instr: Instr) -> None:
    """`o.map(f)`: `f` runs only on `Some`, and the answer is an Option again.

    The call goes through :meth:`VM.call_value`, which starts a frame of its
    own.  That is one Python frame per *nested* `map`, not per call: a program
    with `o.map(f).map(g)` nests twice, and the frame list the VM drives for
    ordinary calls is untouched.
    """
    (fn,) = _opt_args(frame, 1)
    value = _need_option(frame.pop(), "map")
    if value.variant == "None":
        frame.push(vm.heap.alloc(EnumVal("Option", "None", ())))
        return
    frame.push(vm.heap.alloc(_some(vm.call_value(fn, value.payload[0]))))


@op("OPT_OK_OR")
def _opt_ok_or(frame: Frame, vm: VM, instr: Instr) -> None:
    """`o.ok_or(e)`: `Some(v)` becomes `Ok(v)`, `None` becomes `Err(e)`."""
    (error,) = _opt_args(frame, 1)
    value = _need_option(frame.pop(), "ok_or")
    if value.variant == "None":
        frame.push(vm.heap.alloc(EnumVal("Result", "Err", (error,))))
        return
    frame.push(vm.heap.alloc(EnumVal("Result", "Ok", (value.payload[0],))))


@op("RES_IS_OK")
def _res_is_ok(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.push(_need_result(frame.pop(), "is_ok").variant == "Ok")


@op("RES_IS_ERR")
def _res_is_err(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.push(_need_result(frame.pop(), "is_err").variant == "Err")


@op("RES_UNWRAP")
def _res_unwrap(frame: Frame, vm: VM, instr: Instr) -> None:
    """`r.unwrap()`: the Ok payload, or the reference's message for an Err."""
    value = _need_result(frame.pop(), "unwrap")
    if value.variant == "Err":
        raise VMError(
            "called `Result::unwrap()` on an `Err` value: "
            f"{_render_payload(value.payload[0])}"
        )
    frame.push(value.payload[0])


@op("RES_UNWRAP_OR")
def _res_unwrap_or(frame: Frame, vm: VM, instr: Instr) -> None:
    (default,) = _opt_args(frame, 1)
    value = _need_result(frame.pop(), "unwrap_or")
    frame.push(default if value.variant == "Err" else value.payload[0])


@op("RES_MAP")
def _res_map(frame: Frame, vm: VM, instr: Instr) -> None:
    """`r.map(f)`: `f` runs on the Ok payload only; an Err passes through."""
    (fn,) = _opt_args(frame, 1)
    value = _need_result(frame.pop(), "map")
    if value.variant == "Err":
        frame.push(value)
        return
    frame.push(
        vm.heap.alloc(EnumVal("Result", "Ok", (vm.call_value(fn, value.payload[0]),)))
    )


@op("RES_EXPECT")
def _res_expect(frame: Frame, vm: VM, instr: Instr) -> None:
    """`r.expect(message)`: the payload, or `"<message>: <err>"` like the
    reference's `RuntimeError`."""
    (message,) = _opt_args(frame, 1)
    value = _need_result(frame.pop(), "expect")
    if value.variant == "Err":
        raise VMError(f"{message}: {_render_payload(value.payload[0])}")
    frame.push(value.payload[0])


@op("RES_OK")
def _res_ok(frame: Frame, vm: VM, instr: Instr) -> None:
    """`r.ok()`: the Ok payload as `Some`, an Err as `None`."""
    value = _need_result(frame.pop(), "ok")
    if value.variant == "Err":
        frame.push(vm.heap.alloc(EnumVal("Option", "None", ())))
        return
    frame.push(vm.heap.alloc(_some(value.payload[0])))


@op("RES_ERR")
def _res_err(frame: Frame, vm: VM, instr: Instr) -> None:
    """`r.err()`: the error payload as `Some`, an Ok as `None`."""
    value = _need_result(frame.pop(), "err")
    if value.variant == "Ok":
        frame.push(vm.heap.alloc(EnumVal("Option", "None", ())))
        return
    frame.push(vm.heap.alloc(_some(value.payload[0])))


@op("DQ_PUSH_BACK")
def _dq_push_back(frame: Frame, vm: VM, instr: Instr) -> None:
    value = frame.pop()
    target = frame.pop()
    _need_deque(target, "push_back")
    target.items.append(value)
    frame.push(None)


@op("DQ_PUSH_FRONT")
def _dq_push_front(frame: Frame, vm: VM, instr: Instr) -> None:
    value = frame.pop()
    target = frame.pop()
    _need_deque(target, "push_front")
    target.items.insert(0, value)
    frame.push(None)


@op("DQ_POP_FRONT")
def _dq_pop_front(frame: Frame, vm: VM, instr: Instr) -> None:
    target = frame.pop()
    _need_deque(target, "pop_front")
    frame.push(_some(target.items.pop(0) if target.items else _MISSING))


@op("DQ_POP_BACK")
def _dq_pop_back(frame: Frame, vm: VM, instr: Instr) -> None:
    target = frame.pop()
    _need_deque(target, "pop_back")
    frame.push(_some(target.items.pop() if target.items else _MISSING))


def _dq_edge(frame: Frame, which: str, first: bool) -> None:
    target = frame.pop()
    _need_deque(target, which)
    if not target.items:
        frame.push(EnumVal("Option", "None", ()))
    else:
        frame.push(EnumVal("Option", "Some", (target.items[0 if first else -1],)))


@op("DQ_FRONT")
def _dq_front(frame: Frame, vm: VM, instr: Instr) -> None:
    _dq_edge(frame, "front", True)


@op("DQ_BACK")
def _dq_back(frame: Frame, vm: VM, instr: Instr) -> None:
    _dq_edge(frame, "back", False)


@op("DQ_GET")
def _dq_get(frame: Frame, vm: VM, instr: Instr) -> None:
    index = frame.pop()
    target = frame.pop()
    _need_deque(target, "get")
    if not isinstance(index, int) or index < 0 or index >= len(target.items):
        frame.push(EnumVal("Option", "None", ()))
        return
    frame.push(EnumVal("Option", "Some", (target.items[index],)))


@op("DQ_CONTAINS")
def _dq_contains(frame: Frame, vm: VM, instr: Instr) -> None:
    value = frame.pop()
    target = frame.pop()
    _need_deque(target, "contains")
    frame.push(value in target.items)


@op("DQ_CLONE")
def _dq_clone(frame: Frame, vm: VM, instr: Instr) -> None:
    target = frame.pop()
    _need_deque(target, "clone")
    frame.push(vm.heap.alloc(DequeVal(items=list(target.items), elem=target.elem)))


@op("DQ_LEN")
def _dq_len(frame: Frame, vm: VM, instr: Instr) -> None:
    target = frame.pop()
    _need_deque(target, "len")
    frame.push(len(target.items))


@op("HASH_INSERT")
def _hash_insert(frame: Frame, vm: VM, instr: Instr) -> None:
    """`m.insert(k, v)` answers the *old* value as an `Option`."""
    value = frame.pop()
    key = frame.pop()
    target = frame.pop()
    _need_map(target, "insert")
    frame.push(_some(target.put(key, value)))


@op("HASH_GET")
def _hash_get(frame: Frame, vm: VM, instr: Instr) -> None:
    key = frame.pop()
    target = frame.pop()
    _need_map(target, "get")
    frame.push(_some(target.get(key)))


@op("HASH_REMOVE")
def _hash_remove(frame: Frame, vm: VM, instr: Instr) -> None:
    key = frame.pop()
    target = frame.pop()
    _need_map(target, "remove")
    frame.push(_some(target.remove(key)))


@op("HASH_CONTAINS")
def _hash_contains(frame: Frame, vm: VM, instr: Instr) -> None:
    key = frame.pop()
    target = frame.pop()
    _need_map(target, "contains_key")
    frame.push(target.find(key) >= 0)


@op("HASH_LEN")
def _hash_len(frame: Frame, vm: VM, instr: Instr) -> None:
    target = frame.pop()
    _need_map(target, "len")
    frame.push(len(target.pairs))


@op("HASH_KEYS")
def _hash_keys(frame: Frame, vm: VM, instr: Instr) -> None:
    """`keys()` is a `Vec<K>`: measured, it prints in *language* format."""
    target = frame.pop()
    _need_map(target, "keys")
    frame.push(
        vm.heap.alloc(
            VecVal(items=[key for key, _value in target.pairs], elem=target.key)
        )
    )


@op("HASH_VALUES")
def _hash_values(frame: Frame, vm: VM, instr: Instr) -> None:
    target = frame.pop()
    _need_map(target, "values")
    frame.push(
        vm.heap.alloc(
            VecVal(items=[item for _key, item in target.pairs], elem=target.value)
        )
    )


@op("HASH_CLONE")
def _hash_clone(frame: Frame, vm: VM, instr: Instr) -> None:
    target = frame.pop()
    _need_map(target, "clone")
    frame.push(
        vm.heap.alloc(
            MapVal(pairs=list(target.pairs), key=target.key, value=target.value)
        )
    )


@op("PUSH_DEFER")
def _push_defer(frame: Frame, vm: VM, instr: Instr) -> None:
    # Registration only: the body is compiled once, out of line, and reached
    # through the trampoline when the scope exits.
    frame.pending.append(instr.arg)


@op("GEN_RESUME")
def _gen_resume(frame: Frame, vm: VM, instr: Instr) -> None:
    value = frame.pop()
    if not isinstance(value, GeneratorVal):
        raise VMError(f"resume() on a {type(value).__name__} value")
    frame.push(value.step(None))


@op("GEN_SEND")
def _gen_send(frame: Frame, vm: VM, instr: Instr) -> None:
    sent = frame.pop()
    value = frame.pop()
    if not isinstance(value, GeneratorVal):
        raise VMError(f"send() on a {type(value).__name__} value")
    frame.push(value.step(sent))


@op("MARK_EXIT")
def _mark_exit(frame: Frame, vm: VM, instr: Instr) -> None:
    """Decide the exit kind from the value being returned.

    The reference lane runs `errdefer` when the function hands back an `Err`,
    however it got there — a tail `Err(..)`, `return Err(..)`, or `?`.  Reading
    the value that is already on the stack is how all three become one rule.
    """
    value = frame.stack[-1] if frame.stack else None
    frame.error_exit = (
        isinstance(value, EnumVal) and value.ty == "Result" and value.variant == "Err"
    )


@op("OPT_SPLIT")
def _opt_split(frame: Frame, vm: VM, instr: Instr) -> None:
    """``Some(v)`` leaves ``v``; ``None`` jumps to ``instr.arg``."""
    value = frame.pop()
    if not isinstance(value, EnumVal) or value.ty != "Option":
        raise VMError(f"expected an Option, found {value!r}")
    if value.variant == "None":
        frame.pc = instr.arg
    else:
        frame.push(value.payload[0])


@op("RESULT_SPLIT")
def _result_split(frame: Frame, vm: VM, instr: Instr) -> None:
    """``Ok(v)`` leaves ``v``; ``Err`` jumps to ``instr.arg`` (the error path)."""
    value = frame.pop()
    if not isinstance(value, EnumVal) or value.ty != "Result":
        raise VMError(f"expected a Result, found {value!r}")
    if value.variant == "Err":
        frame.pc = instr.arg
    else:
        frame.push(value.payload[0])
