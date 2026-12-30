"""The bytecode backend: phase 11 of the seventh backend.

``get_backend("bytecode")`` returns one of these.  ``compile(program)`` lowers
the shared IR to a flat instruction list and hands back a namespace whose
entries run the VM, so the CLI, the visualizer and the tests treat it exactly
like the other backends.

Scope: see :mod:`bytecode.lower`.  A program outside the current phase raises
``BytecodeUnsupportedError`` at compile time with the message
``unsupported by bytecode backend (phase N): <what>``.

``host=`` hands the VM the table it calls reserved names through
(:mod:`bytecode.host`); omitting it means the wall clock, and a test passes
``MockClock().table`` instead.
"""

from __future__ import annotations

from typing import Any

from backends.base import BackendBase

from .lower import lower_program_ir
from .vm import VM, Program

__all__ = ["BytecodeBackend", "compile_source", "run_source"]


class BytecodeBackend(BackendBase):
    """The bytecode backend (phase 11)."""

    name = "bytecode"

    def __init__(
        self,
        *,
        trusted: bool = True,
        host: dict[str, Any] | None = None,
        trace: Any = None,
    ) -> None:
        super().__init__(trusted=trusted)
        #: Optional host table handed to every VM this backend creates.
        self.host = host
        #: Optional TRACE_LABEL sink (``bytecode.trace.Trace``).
        self.trace = trace

    def compile(self, program: Any) -> dict[str, Any]:
        """Lower ``program`` and return ``{name: vm-runner}``.

        Every function gets an entry, not just ``pub`` ones: the python backend
        also exposes module-level definitions, and the parity tests call
        non-public helpers.
        """
        self._check_trust()
        bytecode: Program = lower_program_ir(program)
        return namespace_for(bytecode, host=self.host, trace=self.trace)

    def compile_bytecode(self, program: Any) -> Program:
        """The lowered unit itself, for disassembly and the VM tests."""
        self._check_trust()
        return lower_program_ir(program)


def namespace_for(
    program: Program,
    *,
    stdout=None,
    host=None,
    trace=None,
    step_limit: int = 1_000_000,
) -> dict[str, Any]:
    """Bind every function of ``program`` to a fresh VM instance."""
    vm = VM(program, stdout=stdout, host=host, trace=trace, step_limit=step_limit)
    namespace: dict[str, Any] = {}
    # Closure bodies live in `functions` too, under a `$cl` name; they are
    # reached through a value, never through the namespace.
    exposed = program.entries or set(program.functions)
    for name in sorted(exposed):

        def runner(*args: Any, _name: str = name) -> Any:
            return vm.call(_name, *args)

        runner.__name__ = name
        namespace[name] = runner
    namespace["__bytecode__"] = program
    namespace["__vm__"] = vm
    return namespace


def compile_source(
    source: str, *, stdout=None, host=None, trace=None, step_limit: int = 1_000_000
) -> dict[str, Any]:
    """Lower and bind in one step; the tests' entry point."""
    from .lower import lower_source

    return namespace_for(
        lower_source(source),
        stdout=stdout,
        host=host,
        trace=trace,
        step_limit=step_limit,
    )


def run_source(
    source: str, entry: str, *args: Any, stdout=None, host=None, trace=None
) -> Any:
    """Compile ``source`` and call ``entry(*args)``."""
    return compile_source(source, stdout=stdout, host=host, trace=trace)[entry](*args)
