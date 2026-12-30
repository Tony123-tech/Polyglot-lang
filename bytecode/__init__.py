"""Bytecode backend — phase 8 (the seventh backend).

Public surface::

    from backends import get_backend
    ns = get_backend("bytecode", trusted=True).compile(program)
    ns["add"](2, 3)          # -> 5
    ns["counter"]().resume() # -> Option::Some(0) from a generator

Modules:
    vm.py       values, heap, frames, opcode dispatch (with ``VecVal``)
    lower.py    shared IR -> flat instructions (values, closures, defer, generators, match, Vec)
    host.py     the reserved host names this phase wires (the std:time seam)
    trace.py    TRACE_LABEL: which constructs a run reached, for coverage
    snapshot.py a flat object graph of the heap and the frames, as plain data
    debug.py    a probe debugger over the dispatch loop (steps, breakpoints)
    backend.py  the ``Backend`` wrapper handed out by the registry
"""

from __future__ import annotations

from .backend import BytecodeBackend, compile_source, run_source
from .host import MockClock, real_host
from .trace import TARGETS, Trace
from .snapshot import SnapshotError, decode, encode, snapshot as vm_snapshot, to_json
from .debug import Debugger, Stop
from .lower import lower_module, lower_source
from .vm import (
    BytecodeCompileError,
    BytecodeUnsupportedError,
    Cell,
    ClosureVal,
    EnumVal,
    GeneratorVal,
    HostFn,
    Program,
    StructVal,
    VM,
    VMError,
)

__all__ = [
    "BytecodeBackend",
    "BytecodeCompileError",
    "Cell",
    "ClosureVal",
    "BytecodeUnsupportedError",
    "EnumVal",
    "GeneratorVal",
    "HostFn",
    "MockClock",
    "TARGETS",
    "Trace",
    "Program",
    "StructVal",
    "VM",
    "VMError",
    "Debugger",
    "SnapshotError",
    "Stop",
    "compile_source",
    "decode",
    "encode",
    "to_json",
    "vm_snapshot",
    "lower_module",
    "lower_source",
    "real_host",
    "run_source",
]
