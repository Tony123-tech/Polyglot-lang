"""`polyglot debug`: a REPL debugger over the Python backend's compiled module.

Breakpoints are function-level, not line-level, and that is a limit of the
translation rather than a design choice: the translator emits Python without
copying the `.poly` line numbers onto the generated statements, so a line
breakpoint would stop at the wrong place and pretend otherwise. The debugger
says this in its own banner.

Inspection is by name (`print x`, `locals`), not by expression. Evaluating an
arbitrary expression inside a live frame would run host Python in a session that
is meant to be a Polyglot session; a name lookup cannot.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TextIO

PROGRAM_FILE = "<polyglot>"

HELP = """commands:
  break <fn>     stop when <fn> is entered
  delete <fn>    remove the breakpoint
  continue       run until the next breakpoint
  step           stop at the next function call
  locals         print the current frame's locals
  print <name>   print one local by name
  where          print the call stack (function names only)
  quit           stop the program
"""


def _mangle(name: str) -> str:
    """The translator's identifier rule, near enough for a lookup fallback."""
    out = []
    for char in name:
        out.append(char if char.isalnum() or char == "_" else "_")
    return "".join(out) or "_"


class Debugger:
    def __init__(
        self,
        namespace: dict,
        commands: Iterable[str],
        out: TextIO,
        breakpoints: Iterable[str] = (),
    ) -> None:
        self.namespace = namespace
        self.commands = iter(commands)
        self.out = out
        self.breakpoints = set(breakpoints)
        self.stop_next = False
        self.quitting = False
        self.stopped_count = 0

    def _write(self, line: str = "") -> None:
        print(line, file=self.out)

    def _lookup(self, frame, name: str):
        if name in frame.f_locals:
            return True, frame.f_locals[name]
        mangled = _mangle(name)
        if mangled in frame.f_locals:
            return True, frame.f_locals[mangled]
        return False, None

    def _stack(self, frame) -> list[str]:
        names: list[str] = []
        current = frame
        while current is not None:
            if current.f_code.co_filename == PROGRAM_FILE:
                names.append(current.f_code.co_name)
            current = current.f_back
        return names

    def _pause(self, frame) -> None:
        self.stopped_count += 1
        self.stop_next = False
        self._write(f"stopped in `{frame.f_code.co_name}` (stop {self.stopped_count})")
        while not self.quitting:
            command = next(self.commands, None)
            if command is None:
                self._write("commands exhausted; continuing")
                return
            parts = command.strip().split(maxsplit=1)
            if not parts:
                continue
            verb = parts[0]
            argument = parts[1].strip() if len(parts) > 1 else ""
            if verb in {"continue", "c"}:
                return
            if verb in {"step", "s"}:
                self.stop_next = True
                return
            if verb == "quit":
                self._write("quitting")
                self.quitting = True
                return
            if verb == "locals":
                visible = {
                    k: v for k, v in frame.f_locals.items() if not k.startswith("__")
                }
                if not visible:
                    self._write("  (no locals)")
                for key in sorted(visible):
                    self._write(f"  {key} = {visible[key]!r}")
                continue
            if verb == "print" and argument:
                found, value = self._lookup(frame, argument)
                self._write(
                    f"  {argument} = {value!r}"
                    if found
                    else f"  `{argument}` is not a local here"
                )
                continue
            if verb == "break" and argument:
                if argument in self.breakpoints:
                    self._write(f"  `{argument}` is already a breakpoint")
                else:
                    self.breakpoints.add(argument)
                    self._write(f"  breakpoint set on `{argument}`")
                continue
            if verb == "delete" and argument:
                self.breakpoints.discard(argument)
                self._write(f"  breakpoint cleared on `{argument}`")
                continue
            if verb == "where":
                self._write("  " + " <- ".join(self._stack(frame)))
                continue
            if verb in {"help", "h", "?"}:
                self._write(HELP.rstrip())
                continue
            self._write(f"  unknown command `{command.strip()}`; `help` lists them")

    def _trace(self, frame, event, arg):
        if event == "call" and frame.f_code.co_filename == PROGRAM_FILE:
            name = frame.f_code.co_name
            if name in self.breakpoints or self.stop_next:
                self._pause(frame)
            if self.quitting:
                raise SystemExit(0)
        return self._trace

    def run(self) -> int:
        import sys

        main = self.namespace.get("main")
        self._write(
            "polyglot debug: function-level breakpoints (generated code carries no source lines)"
        )
        if not callable(main):
            self._write("no `main` to run")
            return 1
        sys.settrace(self._trace)
        try:
            main()
        except SystemExit:
            return 1
        finally:
            sys.settrace(None)
        self._write(f"program finished; {self.stopped_count} stop(s)")
        return 0
