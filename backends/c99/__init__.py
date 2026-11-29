"""Experimental ``c99`` backend: Polyglot scalars compiled by a C compiler.

Supported today, and nothing else: ``i64``/``f64``/``bool``/``String`` parameters
and returns, a local ``Vec<i64>`` (literal, ``push``, indexing, ``len``), local
scalar-field structs (literal and field read/write), ``let``
(annotated or inferable), assignment and compound assignment,
``if``/``while``/``loop``/``for`` and integer ``match`` with
``break``/``continue``/``return``, user function
calls, and casts between the numeric types. Everything else raises
:class:`C99UnsupportedError` naming the construct and the line, because a
half-supported backend that emits plausible C is worse than one that refuses.

The output is a real C translation unit compiled with the system compiler and
loaded through ``ctypes``; there is no hand-written lowering on the Python side.
"""

from __future__ import annotations

from typing import Any

from backends.c99.codegen import C99UnsupportedError, CCodeGen, emit
from backends.c99.compiler import (
    C99Backend,
    C99ToolchainError,
    build_c_source,
    find_cc,
)
from compiler.core.ast_nodes import Program


def compile_c99(
    program: Program, *, trusted: bool = True, **kwargs: Any
) -> dict[str, Any]:
    """Compile ``program`` to a shared library and return its functions."""
    return C99Backend(trusted=trusted, **kwargs).compile(program)


__all__ = [
    "C99Backend",
    "C99ToolchainError",
    "C99UnsupportedError",
    "CCodeGen",
    "build_c_source",
    "compile_c99",
    "emit",
    "find_cc",
]
