"""Phase 6c of the bytecode backend: a probe debugger over the dispatch loop.

The VM calls ``vm.on_step`` at every instruction boundary, before the
instruction runs.  That is enough to build the three things one actually wants
from a bytecode debugger at this stage:

* **a step trace** — every ``fn@pc OP`` in execution order, which is how you
  read a defer trampoline or a generator suspension without guessing;
* **breakpoints** — ``"fn:pc"`` pairs, matched exactly, with an optional
  ``when`` predicate over the stop for conditional probing;
* **a snapshot at each stop** — the frame list plus the heap graph of
  :mod:`bytecode.snapshot`, so a stop shows slots, operand stack and the
  aggregates those slots reach.

What it deliberately is not: a pause-and-resume debugger.  Stopping means
capturing state and carrying on, because the frame list is a Python list owned by
the dispatch loop, not something a debugger can lift out and put back.  An
interactive prompt needs that ability, so it waits for the serialisable VM.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .snapshot import describe, snapshot, to_json
from .vm import Frame, Instr, VM


@dataclass(frozen=True)
class Event:
    """One executed instruction boundary."""

    fn: str
    pc: int
    op: str
    depth: int
    steps: int

    def __str__(self) -> str:
        return f"{self.fn}@{self.pc} {self.op}"


@dataclass
class Stop:
    """A breakpoint hit: the event and the state before it executed."""

    event: Event
    snapshot: dict[str, Any]
    #: The frame the breakpoint is in, for slot-level assertions in tests.
    frame: Frame = field(repr=False, default=None)  # type: ignore[assignment]

    def __str__(self) -> str:
        slots = ", ".join(
            f"{index}={describe(value)}"
            for index, value in enumerate(self.frame.slots)
            if value is not None
        )
        return f"stop {self.event}  [{slots}]"


class Debugger:
    """Attach to a VM, record events, capture snapshots at breakpoints.

    ``breakpoints`` are ``"fn:pc"`` strings or ``(fn, pc)`` pairs.  ``when`` gets
    the :class:`Stop` and returns whether to keep it, which is how you say "stop
    on the tenth pass" without a loop of runs.
    """

    def __init__(
        self,
        vm: VM,
        *,
        breakpoints: Iterable[str | tuple[str, int]] = (),
        when: Callable[[Stop], bool] | None = None,
        trace: bool = False,
        event_limit: int = 100_000,
    ) -> None:
        self.vm = vm
        self.breakpoints = {self._parse(item) for item in breakpoints}
        self.when = when
        self.trace = trace
        self.event_limit = event_limit
        self.events: list[Event] = []
        self.stops: list[Stop] = []
        #: True while the hook is installed; ``detach`` clears it.
        self.attached = False

    @staticmethod
    def _parse(item: str | tuple[str, int]) -> tuple[str, int]:
        if isinstance(item, tuple):
            return item
        name, _, pc = item.rpartition(":")
        if not name or not pc.lstrip("-").isdigit():
            raise ValueError(f"a breakpoint is 'fn:pc', not {item!r}")
        return name, int(pc)

    # -- install / remove --------------------------------------------------

    def attach(self) -> "Debugger":
        self._hook_ref = self._hook
        self.vm.on_step = self._hook_ref
        self.attached = True
        return self

    def detach(self) -> None:
        # A bound method is a fresh object on every attribute access, so the
        # identity check has to go through the attribute that was installed.
        if self.vm.on_step is getattr(self, "_hook_ref", None):
            self.vm.on_step = None
        self.attached = False

    def __enter__(self) -> "Debugger":
        return self.attach()

    def __exit__(self, *exc: Any) -> None:
        self.detach()

    # -- the hook ----------------------------------------------------------

    def _hook(self, vm: VM, frames: list[Frame], frame: Frame, instr: Instr, steps: int) -> None:
        event = Event(
            fn=frame.fn.name,
            pc=frame.pc - 1,  # the pc was advanced before the hook ran
            op=instr.op,
            depth=len(frames),
            steps=steps,
        )
        if self.trace and len(self.events) < self.event_limit:
            self.events.append(event)
        if (event.fn, event.pc) not in self.breakpoints:
            return
        stop = Stop(
            event=event,
            snapshot=snapshot(vm, frames),
            frame=frame,
        )
        if self.when is not None and not self.when(stop):
            return
        self.stops.append(stop)

    # -- driving ------------------------------------------------------------

    def run(self, name: str = "main", *args: Any) -> Any:
        """Call ``name`` with the hook installed and return its value."""
        with self:
            return self.vm.call(name, *args)

    def ops(self) -> list[str]:
        """``["LOAD_SLOT", "LOAD_CONST", ...]``, one per traced instruction."""
        return [event.op for event in self.events]

    def report(self, *, snapshots: bool = False) -> str:
        lines = [f"bytecode debug: {len(self.events)} steps, {len(self.stops)} stop(s)"]
        for stop in self.stops:
            lines.append(str(stop))
            if snapshots:
                lines.append(to_json(stop.snapshot))
        return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """``python -m bytecode.debug FILE [--break fn:pc]... [--trace] [--json]``."""
    parser = argparse.ArgumentParser(prog="bytecode.debug", description=__doc__.splitlines()[0])
    parser.add_argument("path", help="a .poly file")
    parser.add_argument(
        "--break",
        dest="breaks",
        action="append",
        default=[],
        metavar="FN:PC",
        help="stop before the instruction at that pc (repeatable)",
    )
    parser.add_argument("--trace", action="store_true", help="record every step")
    parser.add_argument("--json", action="store_true", help="dump each stop's snapshot")
    parser.add_argument("--entry", default="main", help="entry function (default: main)")
    args = parser.parse_args(argv)

    from .backend import compile_source

    source = open(args.path, encoding="utf-8").read()
    ns = compile_source(source, stdout=lambda text: sys.stdout.write(text))
    debugger = Debugger(
        ns["__vm__"], breakpoints=args.breaks, trace=args.trace
    )
    value = debugger.run(args.entry)
    print(debugger.report(snapshots=args.json))
    if value is not None:
        print(f"returned {value}")
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through subprocess
    raise SystemExit(main())
