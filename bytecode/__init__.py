"""Bytecode backend — phase 1 (the seventh backend).

Public surface::

    from backends import get_backend
    ns = get_backend("bytecode", trusted=True).compile(program)
    ns["add"](2, 3)          # -> 5

Modules:
    vm.py       values, heap, frames, opcode dispatch
    lower.py    shared IR -> flat instructions (the phase-1 subset)
    backend.py  the ``Backend`` wrapper handed out by the registry
"""

from __future__ import annotations

from .backend import BytecodeBackend, compile_source, run_source
from .lower import lower_module, lower_source
from .vm import (
    BytecodeCompileError,
    BytecodeUnsupportedError,
    Cell,
    ClosureVal,
    EnumVal,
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
    "Program",
    "StructVal",
    "VM",
    "VMError",
    "compile_source",
    "lower_module",
    "lower_source",
    "run_source",
]
