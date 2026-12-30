"""`polyglot debug`: a REPL debugger over the Python backend's compiled module.

Tracing uses the host trace hook. The translator stamps each generated Python
statement with the `.poly` line it came from, so breakpoint/panic/trace output
can name the original source line; when a backend or a hand-built namespace
carries no line map the debugger prints the generated line and says so.

Inspection is by name (`print x`, `locals`), not by expression. Evaluating an
arbitrary expression inside a live frame would run host Python in a session that
is meant to be a Polyglot session; a name lookup cannot.

The debugger also exposes the hooks the CLI flags are built on:

* ``--break-on-panic`` stops on the frame that raised a runtime failure;
* ``--watch-locals`` re-renders locals whenever a line changes them;
* ``--trace-calls`` logs function entry/return with indentation;
* ``--profile`` reports cProfile timings after the run;
* ``--record FILE`` writes a deterministic JSONL trace that ``replay`` can
  render without re-running the program.
"""

from __future__ import annotations

import cProfile
import io
import json
import pstats
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, TextIO

PROGRAM_FILE = "<polyglot>"
TRACE_FORMAT = "polyglot-trace/v1"
_SENSITIVE_NAME = re.compile(
    r"(?i)(pass(word|wd)?|secret|token|api[_-]?key|auth|credential|cookie|private[_-]?key)"
)


def _trace_text(name: str, value: Any) -> str:
    """Render a trace value, hiding sensitive arguments and results."""
    if _SENSITIVE_NAME.search(str(name)):
        return "<redacted>"
    return repr(value)


def _trace_arguments(args: Mapping[str, Any]) -> str:
    return ", ".join(
        f"{name}={_trace_text(name, value)}" for name, value in args.items()
    )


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


def _is_runtime_failure(error: BaseException) -> bool:
    """Recognise the translator's located runtime failure without an import."""
    if type(error).__name__ == "RuntimeFailure":
        return True
    if getattr(error, "runtime_code", None) == "E002":
        return True
    return getattr(error, "code", None) == "E002" and hasattr(error, "line")


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value)
    except (TypeError, ValueError):
        return repr(value)
    return value


class Debugger:
    def __init__(
        self,
        namespace: dict,
        commands: Iterable[str],
        out: TextIO,
        breakpoints: Iterable[str] = (),
        *,
        break_on_panic: bool = False,
        watch_locals: bool = False,
        trace_calls: bool = False,
        profile: bool = False,
        record: str | Path | None = None,
        source_map: Any = None,
    ) -> None:
        self.namespace = namespace
        self.commands = iter(commands)
        self.out = out
        self.breakpoints = set(breakpoints)
        self.break_on_panic = break_on_panic
        self.watch_locals = bool(watch_locals)
        self.trace_calls = bool(trace_calls)
        self.profile = bool(profile)
        self.record_path = Path(record) if record is not None else None
        self.source_map = source_map
        self.stop_next = False
        self.quitting = False
        self.stopped_count = 0
        self._watch_snapshots: dict[int, dict[str, str]] = {}
        self._paused_panics: set[int] = set()
        self._saw_panic = False
        self._events: list[dict[str, Any]] = []
        self._profile: cProfile.Profile | None = None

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

    def _mapped_location(self, frame) -> tuple[int, int | None]:
        """Return ``(poly_line, poly_col)`` for a generated frame."""
        line = int(getattr(frame, "f_lineno", 0) or 0)
        mapped = line
        column: int | None = None
        source_map = self.source_map
        if source_map is not None:
            try:
                if hasattr(source_map, "map_line"):
                    result = source_map.map_line(line)
                elif isinstance(source_map, Mapping):
                    result = source_map.get(line)
                else:
                    result = None
            except Exception:
                result = None
            if isinstance(result, Mapping):
                mapped = int(result.get("line", line))
                if result.get("col") is not None:
                    column = int(result["col"])
            elif isinstance(result, (tuple, list)) and result:
                mapped = int(result[0])
                if len(result) > 1 and result[1] is not None:
                    column = int(result[1])
            elif isinstance(result, int):
                mapped = result
        return mapped, column

    def _location_suffix(self, frame) -> str:
        line, column = self._mapped_location(frame)
        if line <= 0:
            return ""
        if column is not None:
            return f" at line {line}, column {column}"
        return f" at line {line}"

    def _program_args(self, frame) -> dict[str, Any]:
        code = frame.f_code
        count = code.co_argcount + code.co_kwonlyargcount
        names = code.co_varnames[:count]
        return {name: frame.f_locals.get(name) for name in names}

    def _record_event(self, event: str, frame=None, **fields: Any) -> None:
        if self.record_path is None:
            return
        entry: dict[str, Any] = {"event": event, "format": TRACE_FORMAT}
        if frame is not None:
            line, column = self._mapped_location(frame)
            entry.update(
                {
                    "function": frame.f_code.co_name,
                    "line": line,
                    "column": column,
                }
            )
        entry.update(fields)
        self._events.append(entry)

    def _flush_record(self) -> None:
        if self.record_path is None:
            return
        self.record_path.parent.mkdir(parents=True, exist_ok=True)
        with self.record_path.open("w", encoding="utf-8") as handle:
            for entry in self._events:
                handle.write(json.dumps(entry, sort_keys=True) + "\n")

    def _pause(self, frame, *, reason: str = "") -> None:
        self.stopped_count += 1
        self.stop_next = False
        suffix = self._location_suffix(frame)
        if reason:
            self._write(
                f"stopped in `{frame.f_code.co_name}`{suffix} ({reason}) "
                f"(stop {self.stopped_count})"
            )
        else:
            self._write(
                f"stopped in `{frame.f_code.co_name}`{suffix} "
                f"(stop {self.stopped_count})"
            )
        self._record_event(
            "stop",
            frame,
            reason=reason,
            ordinal=self.stopped_count,
        )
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

    def _watch(self, frame) -> None:
        visible = {
            k: repr(v)
            for k, v in frame.f_locals.items()
            if not k.startswith("__") and not k.startswith("_polyglot")
        }
        key = id(frame)
        previous = self._watch_snapshots.get(key)
        if previous is None:
            self._watch_snapshots[key] = visible
            return
        changed = sorted(
            name for name, value in visible.items() if previous.get(name) != value
        )
        for name in changed:
            self._write(f"watch: {name} = {visible[name]}")
            self._record_event(
                "watch",
                frame,
                name=name,
                value=_jsonable(frame.f_locals.get(name)),
            )
        self._watch_snapshots[key] = visible

    def _trace_call(self, frame) -> None:
        depth = max(0, len(self._stack(frame)) - 1)
        args = _trace_arguments(self._program_args(frame))
        self._write(f"{'  ' * depth}call {frame.f_code.co_name}({args})")

    def _trace_return(self, frame, value) -> None:
        depth = max(0, len(self._stack(frame)) - 1)
        self._write(f"{'  ' * depth}return {frame.f_code.co_name} -> {value!r}")

    def _trace(self, frame, event, arg):
        if frame.f_code.co_filename != PROGRAM_FILE:
            return None
        name = frame.f_code.co_name
        if name.startswith("_") and name != "_main":
            # Runtime helpers injected by the translator share the generated
            # filename; keeping them out of call traces keeps user calls clear.
            return self._trace
        if event == "call":
            self._record_event(
                "call",
                frame,
                args={k: _jsonable(v) for k, v in self._program_args(frame).items()},
            )
            if self.trace_calls:
                self._trace_call(frame)
            if self.watch_locals:
                self._watch_snapshots[id(frame)] = {
                    k: repr(v)
                    for k, v in frame.f_locals.items()
                    if not k.startswith("__") and not k.startswith("_polyglot")
                }
            if name in self.breakpoints or self.stop_next:
                self._pause(frame)
            if self.quitting:
                raise SystemExit(0)
            return self._trace
        if event == "line":
            self._record_event("line", frame, generated_line=frame.f_lineno)
            if self.watch_locals:
                self._watch(frame)
            return self._trace
        if event == "return":
            self._record_event("return", frame, value=_jsonable(arg))
            if self.trace_calls:
                self._trace_return(frame, arg)
            self._watch_snapshots.pop(id(frame), None)
            return self._trace
        if event == "exception":
            error = arg[1] if isinstance(arg, tuple) and len(arg) > 1 else None
            if isinstance(error, BaseException) and _is_runtime_failure(error):
                self._saw_panic = True
                self._record_event(
                    "panic",
                    frame,
                    message=str(error),
                    exception=type(error).__name__,
                )
                if self.break_on_panic and id(error) not in self._paused_panics:
                    self._paused_panics.add(id(error))
                    self._pause(frame, reason=f"panic: {error}")
                    if self.quitting:
                        raise SystemExit(0)
            return self._trace
        return self._trace

    def _print_profile(self) -> None:
        if self._profile is None:
            return
        from api.profile import ProfileRun, collect, render

        stats = pstats.Stats(self._profile, stream=io.StringIO())
        run = ProfileRun(
            entries=sorted(collect(stats), key=lambda entry: -entry.tottime),
            elapsed=stats.total_tt,
            result=None,
            total_calls=int(stats.total_calls),
        )
        for line in render(run):
            self._write(line)

    def run(self) -> int:
        import sys

        main = self.namespace.get("main")
        if self.source_map is not None:
            self._write(
                "polyglot debug: source lines mapped from the generated code; "
                "function-level breakpoints"
            )
        else:
            self._write(
                "polyglot debug: function-level breakpoints; this namespace "
                "carries no source lines without a source map"
            )
        if not callable(main):
            self._write("no `main` to run")
            return 1
        if self.profile:
            self._profile = cProfile.Profile()
            self._profile.enable()
        sys.settrace(self._trace)
        try:
            main()
        except SystemExit:
            return 1
        except Exception as error:
            if self._saw_panic:
                self._write(f"runtime failure: {error}")
                return 1
            raise
        finally:
            sys.settrace(None)
            if self._profile is not None:
                self._profile.disable()
            self._flush_record()
        if self._profile is not None:
            self._print_profile()
        self._write(f"program finished; {self.stopped_count} stop(s)")
        return 0


def replay_trace(path: str | Path, out: TextIO | None = None) -> list[str]:
    """Render a recorded JSONL trace deterministically.

    Replay never executes the program again; it only formats the events that
    ``--record`` captured. Returning the lines makes it usable from tests and
    from the CLI without duplicating the formatting.
    """
    import sys

    stream = out if out is not None else sys.stdout
    lines: list[str] = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        entry = json.loads(raw)
        event = entry.get("event", "?")
        function = entry.get("function", "?")
        line = entry.get("line")
        where = f" at line {line}" if line else ""
        if event == "call":
            args = entry.get("args") or {}
            lines.append(f"call {function}({_trace_arguments(args)}){where}")
        elif event == "return":
            lines.append(f"return {function} -> {entry.get('value')!r}{where}")
        elif event == "line":
            lines.append(f"line {line} in {function}")
        elif event == "stop":
            reason = entry.get("reason") or ""
            suffix = f" ({reason})" if reason else ""
            lines.append(f"stop in {function}{where}{suffix}")
        elif event == "panic":
            lines.append(f"panic in {function}{where}: {entry.get('message')}")
        elif event == "watch":
            name = entry.get("name")
            lines.append(
                f"watch: {name} = {_trace_text(str(name), entry.get('value'))}"
            )
    for line in lines:
        print(line, file=stream)
    return lines
