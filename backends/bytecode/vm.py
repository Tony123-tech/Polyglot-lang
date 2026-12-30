"""Phase 1 of the bytecode backend: values, call frames, dispatch.

This is the seventh backend, next to python / native / wasm / jit / zig / c99.
It executes a flat instruction list produced by :mod:`backends.bytecode.lower`
and is deliberately small:

* values: ``i64``, ``bool``, ``String``, plus aggregates (struct, enum,
  ``Option``, ``Result``) that live in a heap arena;
* execution: a frame stack, one operand stack per frame, local slots,
  binary arithmetic, ``if``/``else``, calls, ``return``.

Not in this phase: closures, ``defer``, ``yield``/generators, host calls,
``TRACE_LABEL``, garbage collection, ``match``, loops.  ``lower`` refuses
those with :class:`BytecodeUnsupportedError`, so the VM never meets a
construct it cannot run.

Why a frame *list* rather than one stack: a call has to keep its own operand
stack and locals, otherwise a nested call interleaves with the caller's
evaluation.  The loop owns the list, so call depth costs a list entry rather
than a Python stack frame.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Any, Callable

__all__ = [
    "BytecodeCompileError",
    "BytecodeUnsupportedError",
    "EnumVal",
    "Frame",
    "Function",
    "Heap",
    "Instr",
    "Program",
    "StructVal",
    "VM",
    "VMError",
]


class VMError(RuntimeError):
    """A program the VM was asked to run does something the phase forbids."""


class BytecodeCompileError(ValueError):
    """A program error phase 1 detects at lower time, before anything runs.

    Kept apart from :class:`BytecodeUnsupportedError`: "the phase does not model
    this" and "this program is wrong" deserve different answers, and the second
    one matches the reference lane's wording (``E003``).
    """


class BytecodeUnsupportedError(NotImplementedError):
    """Raised at lowering time for a construct phase 1 does not model.

    The message is the contract the CLI and the tests rely on, so it is built
    in one place: ``unsupported by bytecode backend (phase 1): <what>``.
    """

    def __init__(self, what: str, *, where: str = "") -> None:
        text = f"unsupported by bytecode backend (phase 1): {what}"
        if where:
            text = f"{text} (at {where})"
        super().__init__(text)
        self.what = what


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


class Heap:
    """Arena for aggregate values.

    Phase 1 aggregates are immutable after construction, so a handle *is* the
    object and every read sees the same value.  The arena still exists as a
    separate object because that is where phase 6 puts the collector and the
    snapshot log: keeping allocation in one place now means that phase
    changes this class and nothing else.
    """

    def __init__(self) -> None:
        self.objects: list[Any] = []

    def alloc(self, value: Any) -> Any:
        self.objects.append(value)
        return value

    @property
    def live(self) -> int:
        return len(self.objects)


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


@dataclass
class Program:
    """A lowered unit: functions plus the type tables the VM needs."""

    functions: dict[str, Function] = field(default_factory=dict)
    structs: dict[str, tuple[str, ...]] = field(default_factory=dict)
    enums: dict[str, dict[str, int]] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Helpers shared with the handlers
# ---------------------------------------------------------------------------


def _div(left: int, right: int) -> int:
    """Rust integer ``/``: truncate toward zero, not Python's floor."""
    if right == 0:
        raise VMError("integer division by zero")
    quotient = abs(left) // abs(right)
    return quotient if (left < 0) == (right < 0) else -quotient


def _mod(left: int, right: int) -> int:
    """Rust integer ``%``: the remainder keeps the dividend's sign."""
    return left - _div(left, right) * right


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    raise VMError(f"expected bool, found {value!r}")


def _render(value: Any) -> str:
    """How ``print`` shows a value in this phase."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value
    raise VMError(f"print of a {type(value).__name__} value is not in phase 1")


# ---------------------------------------------------------------------------
# Frames and execution
# ---------------------------------------------------------------------------


@dataclass
class Frame:
    fn: Function
    slots: list[Any]
    stack: list[Any] = field(default_factory=list)
    pc: int = 0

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
    ) -> None:
        self.program = program
        self.heap = Heap()
        self.steps = 0
        self.step_limit = step_limit
        self._write = stdout if stdout is not None else sys.stdout.write

    # -- public surface ----------------------------------------------------

    def call(self, name: str, *args: Any) -> Any:
        """Run ``name`` with ``args`` and return its value."""
        fn = self.program.functions.get(name)
        if fn is None:
            raise VMError(f"no function {name!r} in this module")
        if len(args) != len(fn.params):
            raise VMError(
                f"{name}() takes {len(fn.params)} argument(s), got {len(args)}"
            )
        return self._invoke(fn, list(args))

    def disassemble(self, name: str) -> list[str]:
        """``[pc] OP arg`` lines for one function; used by failures and tests."""
        out = []
        for index, instr in enumerate(self.program.functions[name].code):
            out.append(f"[{index}] {instr}")
        return out

    # -- execution ---------------------------------------------------------

    def _invoke(self, fn: Function, args: list[Any]) -> Any:
        frames = [self._frame(fn, args)]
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

            if instr.op == "RETURN":
                value = frame.pop() if frame.stack else None
                frames.pop()
                if not frames:
                    return value
                frames[-1].push(value)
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
                frames.append(self._frame(callee, call_args))
                continue

            handler = OPS.get(instr.op)
            if handler is None:
                raise VMError(f"unknown opcode {instr.op!r}")
            handler(frame, self, instr)
        raise VMError("no frame returned a value")

    def _frame(self, fn: Function, args: list[Any]) -> Frame:
        if len(args) > fn.slot_count:
            # slot_count covers the params; more arguments than params is a
            # lowering bug, not a user error, and would silently drop values.
            raise VMError(f"{fn.name}() got {len(args)} slots for {fn.slot_count}")
        slots = list(args) + [None] * (fn.slot_count - len(args))
        return Frame(fn=fn, slots=slots)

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
        raise VMError(f"len of a {type(value).__name__} value is not in phase 1")


# ---------------------------------------------------------------------------
# Opcode handlers
# ---------------------------------------------------------------------------


@op("LOAD_CONST")
def _load_const(frame: Frame, vm: VM, instr: Instr) -> None:
    frame.push(instr.arg)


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


@op("GET_FIELD")
def _get_field(frame: Frame, vm: VM, instr: Instr) -> None:
    value = frame.pop()
    if not isinstance(value, StructVal):
        raise VMError(f"field access on a {type(value).__name__} value")
    if instr.arg not in value.fields:
        raise VMError(f"{value.ty} has no field {instr.arg!r}")
    frame.push(value.fields[instr.arg])
