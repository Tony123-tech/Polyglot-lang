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

Phase 9 adds the other half: :class:`Pause` unwinds the dispatch loop with the
frame list attached, and :class:`Interactive` puts that list back, so a stop is a
real stop — the instruction that was about to run has not run yet, and
``step`` / ``continue`` resume from exactly there.  :mod:`bytecode.serialize`
writes that position down so it can be resumed in a fresh VM.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .serialize import load_run, save_run, to_json as run_to_json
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


# ---------------------------------------------------------------------------
# Pause and resume
# ---------------------------------------------------------------------------


class Pause(Exception):
    """The dispatch loop was stopped on purpose, with its frames attached.

    Raised from the hook, so it unwinds ``_run`` at an instruction boundary:
    the handler for the pending instruction has not been entered, no frame was
    popped, no value was pushed.  The top frame's ``pc`` has been rewound to
    that instruction, which is what makes a resume run it once.
    """

    def __init__(
        self,
        vm: VM,
        frames: list[Frame],
        frame: Frame,
        instr: Instr,
        steps: int,
        *,
        reason: str = "step",
    ) -> None:
        super().__init__(f"paused at {frame.fn.name}@{frame.pc} ({instr.op})")
        #: The instruction's own index, frozen here: the frame's ``pc`` moves on
        #: as soon as the session resumes, so an event cannot read it live.
        self.pc = frame.pc
        self.vm = vm
        self.frames = frames
        self.frame = frame
        self.instr = instr
        self.steps = steps
        self.reason = reason

    @property
    def event(self) -> Event:
        return Event(
            fn=self.frame.fn.name,
            pc=self.pc,
            op=self.instr.op,
            depth=len(self.frames),
            steps=self.steps,
        )


def _describe(value: Any) -> str:
    """``describe`` that never raises: a slot may hold a ``Cell`` or a closure,
    which ``_render`` (the program's own printer) has no case for."""
    try:
        return describe(value)
    except Exception:  # noqa: BLE001 - a debugger must not fail on a value
        return repr(value)


class Interactive:
    """A pause/resume driver over one VM: step, continue, inspect, save, load.

    The VM's hook raises :class:`Pause`; nothing else changes in the machine, so
    a session sees the same steps a plain run would execute, only spread over
    commands.  ``commands`` is the command set the CLI and the tests share.
    """

    #: What the prompt accepts.  Kept as data so ``help`` cannot drift from it.
    COMMANDS = {
        "s": "step [n] — run n instructions (default 1), then stop",
        "c": "continue — run until a breakpoint or the end",
        "bt": "bt — backtrace: every live frame, top first",
        "p": "p N — one slot of the current frame",
        "slots": "slots — every non-empty slot of the current frame",
        "stack": "stack — the current frame's operand stack",
        "dis": "dis [fn] — disassemble (default: current function)",
        "b": "b FN:PC — add a breakpoint",
        "heap": "heap — arena size and the live objects",
        "snap": "snap [FILE] — snapshot the machine as JSON",
        "save": "save FILE — write a resumable run document",
        "load": "load FILE — replace the session with a saved run",
        "q": "q — quit",
    }

    def __init__(
        self,
        vm: VM,
        *,
        breakpoints: Iterable[str | tuple[str, int]] = (),
        source: str | None = None,
        out: Callable[[str], None] = print,
    ) -> None:
        self.vm = vm
        self.breakpoints = {Debugger._parse(item) for item in breakpoints}
        self.source = source
        self.out = out
        self.frames: list[Frame] | None = None
        self.generator: Any = None
        self.paused = False
        self.finished = False
        self.result: Any = None
        #: ``"step"`` stops at the next instruction, ``"continue"`` only at a
        #: breakpoint.  A fresh session starts in step mode, so the first stop
        #: is the entry instruction rather than "somewhere later".
        self.mode = "step"
        self.pauses: list[Pause] = []
        #: Set by ``_advance``: the first hook after a resume belongs to the
        #: instruction the pause already stopped on, so it must not stop again.
        self._resume_skip = False
        self._hook_ref = self._hook

    # -- attach ------------------------------------------------------------

    def attach(self) -> "Interactive":
        self.vm.on_step = self._hook_ref
        return self

    def detach(self) -> None:
        if self.vm.on_step is self._hook_ref:
            self.vm.on_step = None

    def __enter__(self) -> "Interactive":
        return self.attach()

    def __exit__(self, *exc: Any) -> None:
        self.detach()

    # -- the hook ----------------------------------------------------------

    def _hook(
        self, vm: VM, frames: list[Frame], frame: Frame, instr: Instr, steps: int
    ) -> None:
        if self._resume_skip:
            # The pause rewound ``pc`` to this instruction; this run is the one
            # that executes it, so stepping past it must not stop here again.
            self._resume_skip = False
            return
        index = frame.pc - 1
        if self.mode != "step" and (frame.fn.name, index) not in self.breakpoints:
            return
        # Rewound before unwinding: the instruction has not run, and a resume
        # has to enter it again rather than step over it.
        frame.pc = index
        pause = Pause(
            vm,
            frames,
            frame,
            instr,
            steps,
            reason="step" if self.mode == "step" else "breakpoint",
        )
        self.pauses.append(pause)
        raise pause

    # -- driving -----------------------------------------------------------

    def start(self, name: str = "main", *args: Any) -> "Interactive":
        """Begin a run and stop at the first instruction (or first breakpoint)."""
        self.attach()
        self.mode = "step"
        try:
            self.result = self.vm.call(name, *args)
            self.finished = True
        except Pause as pause:
            self._absorb(pause)
        return self

    def step(self, count: int = 1) -> Any:
        """Run ``count`` instructions, stopping before the one after them."""
        self.mode = "step"
        for _ in range(max(1, count)):
            if self.finished:
                break
            self._advance()
            if self.paused:
                # One instruction per iteration unless a breakpoint is hit
                # again; stepping is not "run until you feel like stopping".
                self.mode = "step"
        return self.result

    def continue_(self) -> Any:
        """Run until a breakpoint or completion."""
        if self.finished:
            return self.result
        self.mode = "continue"
        self._advance()
        return self.result

    def _advance(self) -> Any:
        if self.frames is None:
            raise RuntimeError("the session has no frame list to resume")
        self._resume_skip = True
        try:
            outcome = self.vm._run(self.frames, generator=self.generator)
        except Pause as pause:
            self._absorb(pause)
            return self.result
        self.finished = True
        self.paused = False
        self.result = outcome
        return outcome

    def _absorb(self, pause: Pause) -> None:
        self.frames = pause.frames
        self.paused = True

    # -- inspection --------------------------------------------------------

    @property
    def frame(self) -> Frame:
        if not self.frames or self.finished:
            raise RuntimeError("the session is not paused")
        return self.frames[-1]

    def _paused(self) -> bool:
        """Whether a command that reads the current frame can run."""
        if self.finished or not self.frames:
            self.out("the run has finished; `load FILE` resumes a saved one")
            return False
        return True

    def backtrace(self) -> list[str]:
        lines = []
        for depth, frame in enumerate(reversed(self.frames or []), 1):
            current = " <- current" if frame is self.frame else ""
            lines.append(f"#{depth} {frame.fn.name}@{frame.pc}{current}")
        return lines

    def slots(self, frame: Frame | None = None) -> list[str]:
        frame = frame or self.frame
        return [
            f"{index}: {_describe(value)}"
            for index, value in enumerate(frame.slots)
            if value is not None
        ]

    def snapshot(self) -> dict[str, Any]:
        return snapshot(self.vm, self.frames or [])

    def save(self, path: str) -> None:
        """Write a resumable document (source included when the session has it)."""
        document = save_run(
            self.vm, self.frames or [], generator=self.generator, source=self.source
        )
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(run_to_json(document) + "\n")

    def load(self, path: str) -> None:
        """Replace the session with a saved run, paused where it was written."""
        import json

        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
        run = load_run(document, source=self.source, stdout=self.vm._write)
        self.detach()
        self.vm = run.vm
        self.frames = run.frames
        self.generator = run.generator
        self.finished = run.finished
        self.result = run.result
        self.paused = True
        self.attach()

    # -- the command loop --------------------------------------------------

    def run_command(self, line: str) -> bool:
        """Execute one prompt line.  Returns False when the session should end."""
        parts = line.split()
        if not parts:
            return True
        command, rest = parts[0], parts[1:]
        if command in {"q", "quit", "exit"}:
            return False
        if command in {"h", "help", "?"}:
            for name, text in self.COMMANDS.items():
                self.out(f"  {text}")
            return True
        if command in {"s", "step"}:
            count = int(rest[0]) if rest and rest[0].lstrip("-").isdigit() else 1
            self.step(count)
            self._report()
            return True
        if command in {"c", "continue"}:
            self.continue_()
            self._report()
            return True
        if command in {"bt", "where"}:
            if not self._paused():
                return True
            for text in self.backtrace():
                self.out(text)
            return True
        if command in {"slots", "s."}:
            if not self._paused():
                return True
            for text in self.slots():
                self.out(text)
            return True
        if command in {"p", "x"}:
            if not self._paused():
                return True
            if not rest or not rest[0].lstrip("-").isdigit():
                self.out("p N — one slot index")
                return True
            index = int(rest[0])
            frame = self.frame
            if not 0 <= index < len(frame.slots):
                self.out(f"no slot {index} in {frame.fn.name}()")
                return True
            self.out(f"{index}: {_describe(frame.slots[index])}")
            return True
        if command == "stack":
            if not self._paused():
                return True
            self.out("[" + ", ".join(_describe(item) for item in self.frame.stack) + "]")
            return True
        if command in {"dis", "disasm"}:
            if not self._paused():
                return True
            name = rest[0] if rest else self.frame.fn.name
            for text in self.vm.disassemble(name):
                self.out(text)
            return True
        if command in {"b", "break"}:
            if not rest:
                self.out("b FN:PC")
                return True
            self.breakpoints.add(Debugger._parse(rest[0]))
            self.out(f"breakpoint {rest[0]}")
            return True
        if command == "heap":
            self.out(f"{self.vm.heap.live} object(s): {self.vm.heap.objects}")
            return True
        if command == "snap":
            text = to_json(self.snapshot())
            if rest:
                with open(rest[0], "w", encoding="utf-8") as handle:
                    handle.write(text + "\n")
                self.out(f"snapshot -> {rest[0]}")
            else:
                self.out(text)
            return True
        if command == "save":
            if not rest:
                self.out("save FILE")
                return True
            self.save(rest[0])
            self.out(f"run -> {rest[0]}")
            return True
        if command == "load":
            if not rest:
                self.out("load FILE")
                return True
            self.load(rest[0])
            self.out(f"run <- {rest[0]}")
            self._report()
            return True
        self.out(f"unknown command {command!r}; `help` lists them")
        return True

    def _report(self) -> None:
        if self.finished:
            self.out(f"finished: {_describe(self.result)}")
            return
        self.out(f"paused {self.pauses[-1].event}")

    def loop(self, stdin: Callable[[str], str] = input) -> Any:
        """The prompt: read a line, run it, repeat until ``q`` or completion."""
        while True:
            try:
                line = stdin("bc> ")
            except EOFError:
                return self.result
            if not self.run_command(line):
                return self.result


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
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="pause/resume prompt: step, continue, inspect, save, load",
    )
    parser.add_argument(
        "--save",
        metavar="PATH",
        help="run to the first breakpoint, write a resumable run document, exit",
    )
    parser.add_argument(
        "--load",
        metavar="PATH",
        help="resume a saved run instead of starting the program",
    )
    parser.add_argument(
        "--steps",
        type=int,
        default=0,
        metavar="N",
        help="with --save: stop before instruction N (default: first breakpoint)",
    )
    args = parser.parse_args(argv)

    from .backend import compile_source

    source = open(args.path, encoding="utf-8").read()
    ns = compile_source(source, stdout=lambda text: sys.stdout.write(text))

    if args.interactive or args.save or args.load:
        session = Interactive(ns["__vm__"], breakpoints=args.breaks, source=source)
        if args.load:
            session.load(args.load)
        else:
            # A fresh session stops before the entry instruction.
            session.start(args.entry)
            # `--steps N` means "stop before instruction N": the session already
            # stopped before instruction 0, so N more single steps land on N.
            for _ in range(max(0, args.steps)):
                if session.finished or not session.paused:
                    break
                session.step(1)
        if args.save:
            session.save(args.save)
            print(f"paused at {session.pauses[-1].event}; run -> {args.save}")
            return 0
        if args.interactive:
            session.loop()
            return 0
        value = session.result
    else:
        debugger = Debugger(
            ns["__vm__"], breakpoints=args.breaks, trace=args.trace
        )
        value = debugger.run(args.entry)
    if not (args.interactive or args.save or args.load):
        print(debugger.report(snapshots=args.json))
    if value is not None:
        print(f"returned {value}")
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through subprocess
    raise SystemExit(main())
