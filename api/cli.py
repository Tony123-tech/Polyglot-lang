"""
Polyglot command-line interface.

Subcommands:
    new   Create a starter project directory.
    explain  Explain an error code with a wrong/right example.
    run   Compile and execute a source file.
    window Open a std:gui App in a native platform window.
    build Compile only and produce an artifact when applicable.
    check Parse, translate, and run termination checks without executing.
    compile  (compatibility) Compile and print exported names.
    exec  Compile and execute with JSON timing/memory metadata.
    visualizer  Serve the interactive AST/monomorphization visualizer.
    telemetry  Show recorded compile/cache/hotpatch telemetry (aliases: timings, cache, hotpatch).
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import inspect
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import warnings
from pathlib import Path
from typing import Any

# The console script's sys.path[0] is the venv's bin directory, so sibling
# top-level packages (`tools`, `backends`) are only importable when the source
# tree happens to be the working directory.  Anchor them to this package.
_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from api.fix import FixRefused, apply_edits, resolve_edits
from api.frames import code_frame, ownership_frames
from api.visualizer import fix_hint
from api.workspace import (
    ManifestError,
)
from api.workspace import (
    load as load_workspace,
)
from api.workspace import (
    scaffold as scaffold_workspace,
)
from backends import UntrustedCompileError, get_backend
from compiler.analysis.array_lengths import ArrayLengthError, check_array_lengths
from compiler.analysis.builtin_macros import expand_builtin_macros
from compiler.analysis.bytes import expand_byte_strings
from compiler.analysis.const_fold import ConstFoldError, fold_constants
from compiler.analysis.definite_assignment import check_definite_assignment
from compiler.analysis.foundations_check import check_foundations
from compiler.analysis.interpolation import expand_inline_args
from compiler.analysis.termination import TerminationError
from compiler.core.ast_nodes import Program
from compiler.core.include_expander import (
    IncludeCycleError,
    IncludeNotFoundError,
    expand_includes,
    load_program,
)
from compiler.core.lexer import lex
from compiler.core.parser import parse, parse_recovering

# The most recently read program text.  Errors raised deep inside a command
# reach ``main``'s generic handler without a source argument; keeping the text
# here lets --error-format=json produce the same exact fix edits as the LSP.
_LAST_SOURCE: str = ""
_LAST_SOURCE_PATH: str | None = None


def _read_source(path: str) -> str:
    global _LAST_SOURCE, _LAST_SOURCE_PATH
    _LAST_SOURCE = Path(path).read_text(encoding="utf-8")
    _LAST_SOURCE_PATH = str(path)
    return _LAST_SOURCE


def _read_stdin_source() -> str:
    global _LAST_SOURCE, _LAST_SOURCE_PATH
    _LAST_SOURCE = sys.stdin.read()
    _LAST_SOURCE_PATH = "<stdin>"
    return _LAST_SOURCE


_LAST_SYMBOLS: dict[str, str] = {}


def _remember_symbols(program: Program) -> Program:
    global _LAST_SYMBOLS
    _LAST_SYMBOLS = dict(getattr(program, "symbols", {}) or {})
    return program


def _parse_program(source: str, path: str | None = None) -> Program:
    from compiler.analysis.cfg import filter_items

    program = expand_byte_strings(expand_inline_args(parse(lex(source))))
    program = fold_constants(filter_items(expand_builtin_macros(program, file=path)))
    if path is not None:
        program = _remember_symbols(expand_includes(program, path))
    program = check_array_lengths(program)
    check_foundations(program)
    check_definite_assignment(program, source=path)
    return program


def _load_program(path: str) -> Program:
    """Load a file while retaining its text for structured diagnostics.

    ``load_program`` keeps the established E005/E006 behaviour for missing or
    cyclic includes; the extra read only feeds the structured fix-hint payload.
    """
    program = check_array_lengths(_remember_symbols(load_program(path)))
    check_foundations(program)
    _read_source(path)
    return program


#: Language chosen for diagnostic blocks. ``None`` means "ask the resolver",
#: which reads ``POLYGLOT_LANG`` and then the catalog default.
_DIAG_LANG: str | None = None


def _diag_lang() -> str:
    """The language diagnostics print in: ``--lang``, env, then the default."""
    from api.i18n import resolve_lang

    return resolve_lang(_DIAG_LANG)


def _format_five_line(error: Exception) -> str:
    """Format an error for the terminal in the resolved language."""
    block = _format_five_line_english(error)
    from api.diag_lang import render

    localised = render(block, _diag_lang())
    return block if localised is None else localised


def _format_five_line_english(error: Exception) -> str:
    """Format an error with disclosure redaction applied."""
    from api.diag_tools import redact_diagnostic_text

    return redact_diagnostic_text(_format_five_line_english_raw(error))


def _format_five_line_english_raw(error: Exception) -> str:
    """Format an error using the toolchain five-line/six-line format."""
    if isinstance(error, (TerminationError, IncludeCycleError, IncludeNotFoundError)):
        return error.format()

    # Any error that owns a code and a `format()` producing the shared block
    # should print that block: the parser and lexer now do, so a syntax error
    # carries E003 instead of a codeless `error:` line.
    formatter = getattr(error, "format", None)
    if callable(formatter):
        rendered = formatter()
        if isinstance(rendered, str) and rendered.startswith("error["):
            return rendered

    message = str(error).strip() or error.__class__.__name__
    if message.startswith(("error:", "error[")):
        return message

    for attr in ("message", "msg"):
        value = getattr(error, attr, None)
        if isinstance(value, str):
            value = value.strip()
            if value.startswith(("error:", "error[")):
                return value

    line = getattr(error, "line", None)
    col = getattr(error, "col", None)
    if line is None:
        line = getattr(error, "source_line", None)
    if col is None:
        col = getattr(error, "source_col", None)
    if line is None:
        line = getattr(error, "rust_line", None)
    if col is None:
        col = getattr(error, "rust_col", None)

    reason = message.splitlines()[0] if message else error.__class__.__name__
    help_text = "fix the reported error and try again"
    note = error.__class__.__name__
    runtime_failure = getattr(error, "runtime_failure", False)
    # A class that declares a code is asking to be printed with it. Before,
    # only runtime failures were read, so `WasmUnavailableError.code = "E013"`
    # and the c99 / wasm / jit refusals printed codelessly while SPEC 14.9 and
    # `docs/backend-matrix.md` promised a code.
    code = getattr(error, "runtime_code", None) or getattr(error, "code", None)
    # A Python exception that reaches the CLI has no code only because the
    # language check did not catch it first. Surface it as E003 with a
    # language-shaped headline instead of leaking `name 'x' is not defined`
    # and `note: NameError`; keep the host text in `hint` so it is still
    # debuggable. This is the last line of defence, not a licence to skip a
    # check at the point where the span is still known.
    # Only NameError and AttributeError are unambiguously a missed language
    # check. TypeError is also how the runtime guards report a violated
    # invariant ("Condvar::wait needs a Mutex guard"), and rewriting that to a
    # generic E003 headline hides the one sentence the user needs.
    if code is None and isinstance(
        error, (NameError, AttributeError, UnboundLocalError)
    ):
        code = "E003"
        note = "a check that should have run before execution did not recognise this"
        if isinstance(error, (NameError, UnboundLocalError)):
            reason = "unknown name: the identifier was never declared"
            help_text = "declare the binding with `let`, or fix the spelling"
        else:
            reason = "unknown method or field on this value"
            help_text = "check the member name against the value's methods and fields"
    # A cell's runtime borrow state reports a conflict as a host phrase
    # ("already borrowed"); the two lanes word it identically, so the CLI can
    # name the rule once instead of letting `note: RuntimeError` through.
    if (
        code is None
        and isinstance(error, RuntimeError)
        and message.strip()
        in {
            "already borrowed",
            "already mutably borrowed",
            "already locked",
        }
    ):
        mutable = message.strip() != "already mutably borrowed"
        code = "E009"
        reason = (
            "cannot borrow the cell mutably: another borrow is still held"
            if mutable
            else "cannot borrow the cell: it is already mutably borrowed"
        )
        help_text = "end the earlier guard first (let it drop), then take the borrow"
        note = "interior mutability is checked when the guard is taken"

    # An async function returns an awaitable in both backends, so arithmetic on
    # its result is a misuse, not an interpreter failure. Say what to do with
    # the value instead of printing `unsupported operand type(s) for +:
    # 'coroutine' and 'int'` under `note: TypeError`.
    if code is None and isinstance(error, TypeError) and "coroutine" in message.lower():
        code = "E003"
        reason = "the value is an awaitable, not the async function's result"
        help_text = (
            "await the call, or hand it to `asyncio.run` when the call is the "
            "whole program's work"
        )
        note = "async functions return an awaitable in both backends"
    if isinstance(error, FileNotFoundError):
        help_text = "check that the path exists and is readable"
    elif isinstance(
        error,
        (IncludeCycleError, IncludeNotFoundError, ConstFoldError, ArrayLengthError),
    ):
        help_text = getattr(error, "help_text", help_text)
    elif isinstance(error, UntrustedCompileError):
        help_text = "run compilation in a trusted context"
    elif "parse" in note.lower() or "syntax" in note.lower():
        help_text = "check the source syntax near the reported location"
    if runtime_failure:
        # Runtime guards ship their own fix hint and a stable note.
        help_text = getattr(error, "help_text", help_text)
        note = "runtime failure"
    elif code is None and error.__class__.__name__ in {
        "AssertionError",
        "KeyError",
        "IndexError",
        "MemoryError",
        "NotImplementedError",
        "RecursionError",
    }:
        reason = "internal compiler error: the compiler stopped unexpectedly"
        help_text = (
            "attach a minimal reproduction: the smallest .poly file and the "
            "exact command that failed"
        )
        note = "internal error; no internal state is shown"

    loc = (
        f"at: line {line}, column {col}"
        if line is not None and col is not None
        else "at: <unknown>"
    )
    head = f"error[{code}]: {reason}" if code else f"error: {reason}"
    return f"{head}\n  reason: {reason}\n  help: {help_text}\n  note: {note}\n  {loc}"


def _error_payload(error: Exception, source_text: str | None = None) -> dict[str, Any]:
    """Build a machine-readable diagnostic payload, including any fix hint."""
    if source_text is None:
        source_text = _LAST_SOURCE
    text = str(error).strip()
    first_line = text.splitlines()[0] if text else error.__class__.__name__
    code = getattr(error, "runtime_code", None) or getattr(error, "code", None)
    if code is None:
        match = re.search(r"error\[(E\d+)\]", text)
        code = match.group(1) if match else None
    message = re.sub(r"^error(?:\[E\d+\])?:\s*", "", first_line)

    line = getattr(error, "line", None)
    col = getattr(error, "col", None)
    if line is None:
        line = getattr(error, "source_line", None)
    if col is None:
        col = getattr(error, "source_col", None)
    if line is None:
        line = getattr(error, "rust_line", None)
    if col is None:
        col = getattr(error, "rust_col", None)

    span = getattr(error, "span", None)
    source = getattr(error, "source_path", None)
    if source is None:
        source = getattr(error, "source_line_text", None)

    hint = fix_hint(error, source_text)
    docs_url = None
    if isinstance(code, str):
        docs_url = f"https://polyglot-lang.dev/docs/error-codes.md#{code}"
    from api.diag_tools import redact_diagnostic_text, relative_path

    message = redact_diagnostic_text(message)
    autofixable = bool(hint is not None and getattr(hint, "edits", None))
    labels = [
        {"kind": "primary", "text": message},
        {
            "kind": "help",
            "text": redact_diagnostic_text(getattr(hint, "message", "") or ""),
        },
    ]
    shown_source = relative_path(source) if source is not None else None
    return {
        "schema_version": 1,
        "code": code,
        "message": message,
        "line": line,
        "col": col,
        "span": list(span) if span is not None else None,
        "source": shown_source,
        "file": relative_path(source or _LAST_SOURCE_PATH),
        "fix": hint.to_dict() if hint is not None else None,
        "autofixable": autofixable,
        "labels": labels,
        "related": [],
        "docs_url": docs_url,
    }


def _error_frames(error: Exception, source: str) -> str:
    """Source frames for the text format: one caret, or the ownership path.

    The frame is an addition, never a replacement: the five lines keep their
    shape so the pinned formats and `polyglot explain` stay stable, and a frame
    is only drawn when the offsets actually address the text in hand.
    """
    if not source:
        return ""
    if getattr(error, "code", None) == "E009":
        return ownership_frames(error, source)
    span = getattr(error, "span", None)
    if not isinstance(span, (tuple, list)) or len(span) != 2:
        return ""
    start, end = span
    if not isinstance(start, int) or not isinstance(end, int):
        return ""
    return code_frame(source, start, end)


def _print_error(
    error: Exception, *, verbose: bool, error_format: str = "text"
) -> None:
    if verbose:
        from compiler.analysis.symbols import demangle

        text = "".join(
            traceback.format_exception(type(error), error, error.__traceback__)
        )
        print(demangle(text, _LAST_SYMBOLS), file=sys.stderr, end="")
        return
    payload = _error_payload(error)
    import os

    log = os.environ.get("POLYGLOT_DIAG_LOG")
    if log:
        try:
            with open(log, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload) + "\n")
        except OSError:
            pass
    if error_format == "json":
        print(json.dumps(payload), file=sys.stderr)
        return
    if error_format == "sarif":
        from api.sarif import for_error

        print(
            json.dumps(for_error(payload, source_path=_LAST_SOURCE_PATH)),
            file=sys.stderr,
        )
        return
    if error_format == "short":
        first = _format_five_line(error).splitlines()[0]
        where = ""
        if payload.get("file"):
            where = f" ({payload['file']}:{payload.get('line') or 1}:{payload.get('col') or 1})"
        print(first + where, file=sys.stderr)
        return
    print(_format_five_line(error), file=sys.stderr)
    frames = _error_frames(error, _LAST_SOURCE)
    if frames:
        print(frames, file=sys.stderr)
    _print_next_step(error)


def _print_next_step(error: Exception) -> None:
    """Print the next command and, for E009, the suggested patch without applying it."""
    code = getattr(error, "code", None)
    if not isinstance(code, str) or not re.fullmatch(r"E0(?:0[1-9]|1[0-9])", code):
        return
    if code != "E009" or not _LAST_SOURCE:
        return
    hint = fix_hint(error, _LAST_SOURCE)
    if hint is None or not hint.edits:
        return
    import difflib

    try:
        fixed = apply_edits(_LAST_SOURCE, hint.edits)
    except (FixRefused, ValueError, TypeError, IndexError, KeyError):
        return
    if fixed == _LAST_SOURCE:
        return
    print("  suggested patch (not applied):", file=sys.stderr)
    for line in difflib.unified_diff(
        _LAST_SOURCE.splitlines(),
        fixed.splitlines(),
        fromfile="before",
        tofile="after",
        lineterm="",
        n=1,
    ):
        print(f"    {line}", file=sys.stderr)


def _run_main(namespace: dict[str, Any]) -> Any:
    """Call the program's `main`, driving an async one to completion.

    `async fn main` answers a coroutine; dropping it made the reference print
    a coroutine repr and a "never awaited" warning while the lane ran the same
    program to its end. The entry point drives it instead, so an async program
    answers the same output on both paths.
    """
    main = namespace.get("main")
    if not callable(main):
        return None
    result = main()
    if not inspect.iscoroutine(result):
        return result
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(result)
    finally:
        loop.close()


def _jsonable_result(value: Any) -> Any:
    """Convert a program return value into something ``json.dumps`` accepts."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else repr(value)
    if isinstance(value, dict):
        return {str(key): _jsonable_result(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable_result(item) for item in value]
    text = repr(value)
    return text if len(text) <= 4000 else text[:4000] + "..."


def _peak_memory_bytes() -> int | None:
    """Return the runner's peak resident set size in bytes."""
    try:
        import resource
    except ImportError:  # pragma: no cover - Windows
        return None
    usage = resource.getrusage(resource.RUSAGE_SELF)
    value = int(usage.ru_maxrss)
    if value <= 0:
        return None
    # macOS reports bytes; Linux and the BSDs report kibibytes.
    if sys.platform != "darwin":
        value *= 1024
    return value


def _write_exec_payload(path: str | None, payload: dict[str, Any]) -> None:
    if not path:
        return
    try:
        Path(path).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def cmd_exec(args: argparse.Namespace) -> int:
    """Compile + execute with structured timing, memory, and diagnostics."""
    started = time.perf_counter()
    source = _read_stdin_source() if args.stdin else _read_source(args.file)
    # `run` and `build` expand include! before compiling; exec must match them,
    # otherwise any program using include! fails here with E003 IncludeDecl.
    source_path = None if args.stdin else args.file
    payload: dict[str, Any] = {
        "ok": False,
        "backend": args.backend,
        "compile_ms": None,
        "run_ms": None,
        "total_ms": None,
        "peak_memory_bytes": None,
        "return_value": None,
        "diagnostics": [],
    }
    exit_code = 0
    compile_started: float | None = None
    run_started: float | None = None
    try:
        program = _parse_program(source, source_path)
        backend = get_backend(
            args.backend,
            trusted=True,
            target_width=args.target_width,
        )
        compile_started = time.perf_counter()
        namespace = backend.compile(program)
        payload["compile_ms"] = round((time.perf_counter() - compile_started) * 1000, 3)

        run_started = time.perf_counter()
        result = _run_main(namespace)
        payload["run_ms"] = round((time.perf_counter() - run_started) * 1000, 3)
        payload["return_value"] = _jsonable_result(result)
        payload["ok"] = True
    except Exception as error:
        from api.visualizer import diagnostic

        if compile_started is not None and payload["compile_ms"] is None:
            payload["compile_ms"] = round(
                (time.perf_counter() - compile_started) * 1000, 3
            )
        if run_started is not None and payload["run_ms"] is None:
            payload["run_ms"] = round((time.perf_counter() - run_started) * 1000, 3)
        phase = (
            "parse"
            if type(error).__name__ in {"LexError", "ParseError"}
            else args.backend
        )
        payload["diagnostics"] = [diagnostic(error, source, phase=phase)]
        _print_error(
            error,
            verbose=args.verbose,
            error_format=args.error_format,
        )
        exit_code = 1
    finally:
        payload["total_ms"] = round((time.perf_counter() - started) * 1000, 3)
        payload["peak_memory_bytes"] = _peak_memory_bytes()
        _write_exec_payload(args.result_file, payload)
    return exit_code


def _typecheck_help(diagnostic) -> str:
    """The `help:` line for an inference diagnostic, by what it refused."""
    if getattr(diagnostic, "origin", "") == "condition":
        return (
            "give the condition a `bool`: compare its operands, or add an `else` branch"
        )
    if getattr(diagnostic, "origin", "") == "conversion":
        return "unwrap the value first (`unwrap()`, `?`, or `match`) and convert the number"
    return "make the value match the declared type at this operand"


def _precheck_types(program) -> None:
    """Report the inference findings `check` trusts before any translation.

    `run` and `check` share this so a bad operand never reaches a host
    `TypeError` on one path while the other exits cleanly.
    """
    from compiler.types.framework import typecheck_assignment_diagnostics
    from runtime.diagnostics import PillarError

    diagnostics = typecheck_assignment_diagnostics(program)
    if not diagnostics:
        return
    first = diagnostics[0]
    raise PillarError(
        "E003",
        first.message,
        reason=first.message,
        help_text=_typecheck_help(first),
        line=first.line,
        col=first.col,
    )


def _run_file(args: argparse.Namespace) -> None:
    program = _load_program(args.file)
    _precheck_types(program)
    backend = get_backend(args.backend, trusted=True, target_width=args.target_width)
    namespace = backend.compile(program)
    result = _run_main(namespace)
    # The WASM host prints through imports, so its captured output is flushed
    # here; a real terminal sees the same order as the other backends.
    captured = namespace.get("__stdout")
    if isinstance(captured, list) and captured:
        sys.stdout.write("".join(str(chunk) for chunk in captured))
    if result is not None:
        print(result)


def _run_with_limits(callback, timeout: float | None, memory_limit: int | None) -> int:
    """Run `callback` with an optional wall-clock timeout and address-space cap."""
    import signal

    old_handler = None
    armed = False
    old_memory = None
    if timeout and hasattr(signal, "SIGALRM"):
        old_handler = signal.getsignal(signal.SIGALRM)

        def _timed_out(signum, frame):
            raise TimeoutError(f"execution exceeded {timeout} second(s)")

        signal.signal(signal.SIGALRM, _timed_out)
        signal.setitimer(signal.ITIMER_REAL, float(timeout))
        armed = True
    if memory_limit:
        try:
            import resource

            old_memory = resource.getrlimit(resource.RLIMIT_AS)
            limit = int(memory_limit) * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, old_memory[1]))
        except (ImportError, OSError, ValueError):
            old_memory = None
    try:
        return int(callback())
    except TimeoutError as error:
        print(f"error: {error}", file=sys.stderr)
        return 124
    except MemoryError:
        print("error: memory limit exceeded", file=sys.stderr)
        return 137
    finally:
        if armed:
            signal.setitimer(signal.ITIMER_REAL, 0)
            if old_handler is not None:
                signal.signal(signal.SIGALRM, old_handler)
        if old_memory is not None:
            try:
                import resource

                resource.setrlimit(resource.RLIMIT_AS, old_memory)
            except (ImportError, OSError, ValueError):
                pass


def cmd_run(args: argparse.Namespace) -> int:
    stdin_mode = getattr(args, "stdin", False)
    eval_code = getattr(args, "eval", None)
    if stdin_mode or eval_code is not None:
        source = sys.stdin.read() if stdin_mode else str(eval_code)
        if "fn main" not in source and not source.lstrip().startswith("include!"):
            source = "fn main() -> i64 {\n" + source + "\n0\n}\n"
        with tempfile.NamedTemporaryFile(
            "w", suffix=".poly", delete=False, encoding="utf-8"
        ) as handle:
            handle.write(source)
            temp_name = handle.name
        try:
            inner = argparse.Namespace(**vars(args))
            inner.file = temp_name
            inner.stdin = False
            inner.eval = None
            inner.quiet = True
            return cmd_run(inner)
        finally:
            Path(temp_name).unlink(missing_ok=True)
    if not getattr(args, "file", None):
        print("error: run needs a FILE (or --stdin/--eval)", file=sys.stderr)
        return 2
    timeout = getattr(args, "timeout", None)
    memory = getattr(args, "memory_limit", None)
    if timeout or memory:
        return _run_with_limits(lambda: _cmd_run_core(args), timeout, memory)
    return _cmd_run_core(args)


def _cmd_run_core(args: argparse.Namespace) -> int:
    if getattr(args, "benchmark", False):
        from time import perf_counter

        program = _load_program(args.file)
        backend = get_backend(
            args.backend, trusted=True, target_width=args.target_width
        )
        namespace = backend.compile(program)
        entry = namespace.get("main")
        if not callable(entry):
            print(f"error: {args.file} has no main()", file=sys.stderr)
            return 1
        samples: list[float] = []
        for _ in range(args.rounds):
            start = perf_counter()
            entry()
            samples.append((perf_counter() - start) * 1000)
        samples.sort()
        median = samples[len(samples) // 2]
        print(
            f"benchmark: {args.rounds} runs, min {samples[0]:.2f} ms, "
            f"median {median:.2f} ms, max {samples[-1]:.2f} ms (Python backend)"
        )
        print("host timing, not a cross-backend comparison")
        return 0
    if getattr(args, "coverage", False):
        from api.coverage import measure_entry, render

        program = _load_program(args.file)
        report = measure_entry(program)
        for line in render(report, Path(args.file).name, mode="entry"):
            print(line)
        return 0
    if getattr(args, "watch", False):
        from api.watch import watch_loop

        def run_once() -> None:
            try:
                _run_file(args)
            except Exception as error:
                _print_error(error, verbose=getattr(args, "verbose", False))

        return watch_loop(args.file, run_once, interval=args.interval)
    if getattr(args, "time", False) or getattr(args, "stats", False):
        started = time.perf_counter()
        load_started = started
        program = _load_program(args.file)
        load_ms = (time.perf_counter() - load_started) * 1000
        _precheck_types(program)
        compile_started = time.perf_counter()
        backend = get_backend(
            args.backend, trusted=True, target_width=args.target_width
        )
        namespace = backend.compile(program)
        compile_ms = (time.perf_counter() - compile_started) * 1000
        run_started = time.perf_counter()
        result = _run_main(namespace)
        run_ms = (time.perf_counter() - run_started) * 1000
        captured = namespace.get("__stdout")
        if isinstance(captured, list) and captured:
            sys.stdout.write("".join(str(chunk) for chunk in captured))
        if result is not None:
            print(result)
        print(
            f"time: load {load_ms:.2f} ms, compile {compile_ms:.2f} ms, "
            f"run {run_ms:.2f} ms, total {(time.perf_counter() - started) * 1000:.2f} ms",
            file=sys.stderr,
        )
        return 0
    _run_file(args)
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    import ssl

    from api.doctor import doctor_report, inspect_tools

    lines, ok = doctor_report()
    env_info: dict[str, Any] = {
        "proxy": {
            key: "<redacted>"
            for key in (
                "HTTP_PROXY",
                "HTTPS_PROXY",
                "NO_PROXY",
                "http_proxy",
                "https_proxy",
            )
            if os.environ.get(key)
        },
        "ssl_cert_file": bool(os.environ.get("SSL_CERT_FILE")),
        "ssl_default_paths": bool(ssl.get_default_verify_paths().cafile),
    }
    try:
        usage = shutil.disk_usage(Path.cwd())
        env_info["disk_free_mb"] = round(usage.free / (1024 * 1024), 1)
    except OSError:
        env_info["disk_free_mb"] = None
    try:
        page = os.sysconf("SC_PAGE_SIZE")
        pages = os.sysconf("SC_PHYS_PAGES")
        env_info["memory_mb"] = round(page * pages / (1024 * 1024), 1)
    except (ValueError, OSError, AttributeError):
        env_info["memory_mb"] = None
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "schema_version": 1,
                    "ok": ok,
                    "tools": [
                        {
                            "name": name,
                            "lane": lane,
                            "version": version,
                            "available": version is not None,
                        }
                        for name, lane, version in inspect_tools()
                    ],
                    "environment": env_info,
                }
            )
        )
        return 0 if ok else 1
    for line in lines:
        print(line)
    print(
        "environment: "
        f"disk_free_mb={env_info['disk_free_mb']} "
        f"memory_mb={env_info['memory_mb']} "
        f"proxy={','.join(env_info['proxy']) or 'none'} "
        f"ssl_certs={'yes' if env_info['ssl_default_paths'] or env_info['ssl_cert_file'] else 'unknown'}"
    )
    if getattr(args, "fix", False):
        missing = [name for name, _, version in inspect_tools() if version is None]
        if not missing:
            print("doctor --fix: nothing to fix")
        else:
            hints = {
                "cargo": "install Rust from https://rustup.rs",
                "rustc": "install Rust from https://rustup.rs",
                "zig": "install Zig 0.17.1 from https://ziglang.org/download/",
                "cc": "install a C compiler (clang or gcc)",
                "wasmtime": "install wasmtime from https://wasmtime.dev/",
                "valgrind": "install valgrind with your package manager",
            }
            for name in missing:
                print(
                    f"  fix {name}: {hints.get(name, 'install it with your package manager')}"
                )
    return 0 if ok else 1


def cmd_cache(args: argparse.Namespace) -> int:
    """Report on and manage the polyglot cache directory."""
    import os

    root = Path(
        os.environ.get("POLYGLOT_CACHE_DIR") or (Path.cwd() / "build" / "cache")
    )
    try:
        resolved = root.resolve()
    except OSError:
        resolved = root
    if resolved in {Path("/"), Path.home().resolve()}:
        print(f"error: refusing to manage unsafe cache path {root}", file=sys.stderr)
        return 2
    if getattr(args, "clear", False):
        if root.exists():
            shutil.rmtree(root)
        print(f"cleared {root}")
        return 0
    if getattr(args, "verify", False):
        broken = []
        if root.exists():
            for path in root.rglob("*"):
                if path.is_file() and not os.access(path, os.R_OK):
                    broken.append(path)
        print(
            f"cache verify: {'ok' if not broken else f'{len(broken)} unreadable entry(s)'}"
        )
        return 0 if not broken else 1
    if getattr(args, "prune", False):
        # Remove entries older than --days (default 7).
        import time as _time

        days = getattr(args, "days", 7)
        cutoff = _time.time() - days * 86400
        removed = 0
        if root.exists():
            for path in root.rglob("*"):
                try:
                    if path.is_file() and path.stat().st_mtime < cutoff:
                        path.unlink()
                        removed += 1
                except OSError:
                    pass
        print(f"pruned {removed} file(s) older than {days} days")
        return 0
    # stats (default)
    if not root.exists():
        print(f"cache: {root} does not exist")
        print("Rebuild reasons: (none)")
        return 0
    files = [p for p in root.rglob("*") if p.is_file()]
    total = sum(p.stat().st_size for p in files)
    oldest = min((p.stat().st_mtime for p in files), default=None)
    import time as _time

    print(f"cache root: {root}")
    print(f"files: {len(files)}")
    print(f"size: {total} bytes")
    if oldest is not None:
        print(f"oldest: {_time.ctime(oldest)}")
    print("Rebuild reasons: (none)")
    return 0


def cmd_ffi_check(args: argparse.Namespace) -> int:
    """Check every `pub fn` against the foreign-call contract (docs/ffi.md)."""
    from compiler.analysis.ffi_surface import check_source

    path = Path(args.file)
    if not path.exists():
        print(f"error: {path} does not exist", file=sys.stderr)
        return 2
    try:
        findings = check_source(path.read_text(encoding="utf-8"))
    except Exception as error:  # the parse is the user's input, not our bug
        print(f"error: {error}", file=sys.stderr)
        return 2
    if getattr(args, "json", False):
        print(
            json.dumps(
                [
                    {"code": f.code, "item": f.item, "message": f.message}
                    for f in findings
                ],
                indent=2,
            )
        )
    else:
        for finding in findings:
            print(f"{finding.code} {finding.item}: {finding.message}")
        print(f"{path}: {len(findings)} finding(s)")
    return 1 if findings else 0


def cmd_export(args: argparse.Namespace) -> int:
    """Write a callable artifact per backend and report refusals."""
    from api.ffi_export import export_file, run_c99

    raw_backends = getattr(args, "single_backend", None) or args.backends
    backends = tuple(part.strip() for part in raw_backends.split(",") if part.strip())
    unknown = sorted(set(backends) - {"python", "c99", "zig"})
    if unknown:
        print(f"error: unknown backend(s): {', '.join(unknown)}", file=sys.stderr)
        return 2
    if getattr(args, "explain_types", False):
        mappings = {
            "python": [
                ("i64", "int"),
                ("f64", "float"),
                ("bool", "bool"),
                ("String", "str"),
                ("Vec<T>", "list"),
            ],
            "c99": [
                ("i64", "int64_t"),
                ("f64", "double"),
                ("bool", "bool"),
                ("String", "const char*"),
                ("Vec<T>", "array"),
            ],
            "zig": [
                ("i64", "i64"),
                ("f64", "f64"),
                ("bool", "bool"),
                ("String", "[]const u8"),
                ("Vec<T>", "slice"),
            ],
        }
        for backend in backends:
            print(f"{backend}:")
            for source_type, target_type in mappings.get(backend, []):
                print(f"  {source_type} -> {target_type}")
        return 0
    out_dir = Path(args.out_dir) if args.out_dir else None
    if getattr(args, "check", False):
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        try:
            result = export_file(Path(args.file), tmp, backends)
        except Exception as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    else:
        if out_dir is None:
            out_dir = Path(args.file).parent
        try:
            result = export_file(Path(args.file), out_dir, backends)
        except Exception as error:  # the source is the user's input, not our bug
            print(f"error: {error}", file=sys.stderr)
            return 2
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "stem": result.stem,
                    "written": {k: str(v) for k, v in result.written.items()},
                    "refused": result.refused,
                },
                indent=2,
            )
        )
    else:
        verb = "would write" if getattr(args, "check", False) else "wrote"
        for name, path in result.written.items():
            print(f"{verb} {name}: {path}")
        for name, reason in result.refused.items():
            print(f"refused {name}: {reason}", file=sys.stderr)
    if getattr(args, "run", False):
        if "c99" not in result.written:
            print("error: --run needs the c99 backend", file=sys.stderr)
            return 2
        try:
            completed = run_c99(
                result, main_path=Path(args.main) if args.main else None
            )
        except Exception as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        if completed.stdout:
            print(completed.stdout, end="")
        if completed.stderr:
            print(completed.stderr, end="", file=sys.stderr)
        return 0 if completed.returncode == 0 else completed.returncode
    return 0 if result.ok else 1


def cmd_lint(args: argparse.Namespace) -> int:
    if getattr(args, "cross_file", False):
        from api.lint_project import render as render_project
        from api.lint_project import scan

        report = scan(Path(args.file))
        for line in render_project(report):
            print(line, file=sys.stderr)
        return 0

    if getattr(args, "fix", False):
        from api.lint_fix import apply_file

        for line in apply_file(Path(args.file)):
            print(line, file=sys.stderr)
        return 0

    from api.lint import lint, render

    program = load_program(args.file)
    warnings = lint(
        program,
        dead_code=not getattr(args, "inline_only", False),
        inline=not getattr(args, "no_inline", False),
    )
    for line in render(warnings):
        print(line, file=sys.stderr)
    if not warnings:
        print("no warnings", file=sys.stderr)
    return 0


def cmd_hoist(args: argparse.Namespace) -> int:
    from api.hoist import apply_hoists, find_hoists

    source = _read_source(args.file)
    program = load_program(args.file)
    hoists = find_hoists(program, source)
    if not hoists:
        print("nothing to hoist", file=sys.stderr)
        return 1 if getattr(args, "check", False) else 0
    for hoist in hoists:
        print(
            f"{args.file}:{hoist.loop_line}: `{hoist.name}` does not depend on the "
            f"loop; move it above the loop (declared at line {hoist.line})",
            file=sys.stderr,
        )
    if getattr(args, "apply", False):
        Path(args.file).write_text(apply_hoists(source, hoists), encoding="utf-8")
        print(f"{args.file}: hoisted {len(hoists)} binding(s)", file=sys.stderr)
    return 1 if getattr(args, "check", False) else 0


def cmd_why(args: argparse.Namespace) -> int:
    from api.why import build_trace, render

    if getattr(args, "inference", None):
        from api.inference import render as render_inference

        program = load_program(args.inference)
        for line in render_inference(program, args.inference):
            print(line)
        return (
            1
            if any(
                "conflict" in line for line in render_inference(program, args.inference)
            )
            else 0
        )
    if not args.file:
        print(
            "error: pass a file, a code such as E017, or --file <path> for the "
            "inference walk",
            file=sys.stderr,
        )
        return 2
    code_argument = args.file.strip().upper()
    if re.fullmatch(r"E\d{3}", code_argument) and not Path(args.file).exists():
        # `why E017` used to be read as a path and fail with E006, which made
        # the command unusable for the question it is named after. A code that
        # names no file is an explanation request, not an include.
        return cmd_explain(
            argparse.Namespace(
                code=code_argument,
                example=False,
                wiki=False,
                out=None,
                json=False,
                lang=getattr(args, "lang", None),
            )
        )
    error = _check_only(args.file)
    if error is None:
        print(f"{args.file}: no diagnostic")
        return 0
    print(_format_five_line(error), file=sys.stderr)
    if getattr(error, "code", None) != "E001":
        print(
            f"trace: only E001 has a reconstructed type trace ({getattr(error, 'code', '?')})",
            file=sys.stderr,
        )
        return 1
    program = load_program(args.file)
    for line in render(build_trace(program, error)):
        print(line)
    return 1


def cmd_rename(args: argparse.Namespace) -> int:
    from api.refactor import RenameRefused, rename_project

    try:
        result = rename_project(
            Path(args.root),
            args.old,
            args.new,
            force=args.force,
            dry_run=args.check,
        )
    except RenameRefused as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for path, count in result.files.items():
        print(f"{path}: {count} occurrence(s)")
    print(
        f"{'would rename' if args.check else 'renamed'} {result.total} occurrence(s)"
        f" of `{args.old}` to `{args.new}`"
    )
    return 0


def cmd_profile(args: argparse.Namespace) -> int:
    from api.profile import profile, render

    program = load_program(args.file)
    backend = get_backend(getattr(args, "backend", "python"), trusted=True)
    run = profile(program, backend)
    for line in render(run, limit=args.limit, hotspots=args.hotspots):
        print(line)
    if getattr(args, "flame", False):
        print("flame (text):")
        for line in render(run, limit=args.limit, hotspots=args.hotspots):
            if "%" in line or "ms" in line:
                print("  " + line)
    if getattr(args, "memory", False):
        import tracemalloc

        print("memory: tracemalloc snapshot (Python objects only)")
        tracemalloc.start()
        snapshot = tracemalloc.take_snapshot()
        for stat in snapshot.statistics("lineno")[:5]:
            print(f"  {stat}")
        tracemalloc.stop()
    return 0


def cmd_fmt(args: argparse.Namespace) -> int:
    """Whitespace-only formatting with the LSP's own rules (SPEC 10.183)."""
    from api.formatting import INDENT, format_lines

    unit = INDENT
    config = getattr(args, "config", None)
    if config:
        try:
            payload = json.loads(Path(config).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            print(f"error: cannot read {config}: {error}", file=sys.stderr)
            return 2
        indent = payload.get("indent") if isinstance(payload, dict) else None
        if not isinstance(indent, int) or not 1 <= indent <= 8:
            print(
                'error: config needs {"indent": 1..8}, spaces per level',
                file=sys.stderr,
            )
            return 2
        unit = " " * indent
    status = 0
    for name in args.files:
        path = Path(name)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as error:
            print(f"error: {name}: {error}", file=sys.stderr)
            status = 2
            continue
        formatted = format_lines(text, 0, max(0, len(text.splitlines()) - 1), unit)
        if formatted == text:
            continue
        if getattr(args, "diff", False):
            import difflib

            for line in difflib.unified_diff(
                text.splitlines(),
                formatted.splitlines(),
                fromfile=f"a/{name}",
                tofile=f"b/{name}",
                lineterm="",
            ):
                print(line)
            status = 1
            continue
        if getattr(args, "check", False):
            print(f"{name}: would reformat")
            status = 1
            continue
        path.write_text(formatted, encoding="utf-8")
        print(f"formatted {name}")
    return status


def cmd_graph(args: argparse.Namespace) -> int:
    from api.callgraph import build, render_dot, render_json, render_text, write

    program = load_program(args.file)
    graph = build(program)
    fmt = getattr(args, "format", "text")
    if fmt == "dot":
        text = render_dot(graph, Path(args.file).stem)
        if args.out:
            Path(args.out).write_text(text + "\n", encoding="utf-8")
            print(f"wrote {args.out}")
        else:
            print(text)
        return 0
    if fmt == "json":
        print(render_json(graph))
        return 0
    if args.out:
        write(Path(args.out), graph, Path(args.file).name)
        print(f"wrote {args.out}")
        return 0
    for line in render_text(graph):
        print(line)
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    from api.astdiff import diff_programs, render

    before = load_program(args.before)
    after = load_program(args.after)
    if getattr(args, "animate", False):
        from api.astdiff_html import write

        out = Path(args.out or "ast-diff.html")
        write(
            out,
            _read_source(args.before),
            _read_source(args.after),
            Path(args.before).name,
            Path(args.after).name,
        )
        print(f"wrote {out}")
        return 0
    for line in render(
        diff_programs(before, after), Path(args.before).name, Path(args.after).name
    ):
        print(line)
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    from api.proptest import generate, render

    if getattr(args, "coverage", False):
        from api.coverage import measure, render_html, to_json
        from api.coverage import render as render_coverage

        program = load_program(args.file)
        report = measure(program)
        name = Path(args.file).name
        if getattr(args, "json", False):
            print(json.dumps(to_json(report, name), sort_keys=True))
        elif getattr(args, "html", False):
            out = Path(args.out or "coverage.html")
            out.write_text(render_html(report, name), encoding="utf-8")
            print(f"wrote {out}")
        else:
            for line in render_coverage(report, name):
                print(line)
        return 0 if report.tests else 2
    if getattr(args, "stub", False):
        from api.stubs import render as render_stubs

        program = load_program(args.file)
        lines = render_stubs(program)
        if args.out:
            Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
            print(f"wrote {args.out}")
        else:
            for line in lines:
                print(line)
        return 0
    if not args.generate:
        print(
            "error: only the generated mode exists; pass --generate",
            file=sys.stderr,
        )
        return 2
    timeout = getattr(args, "timeout", None)
    parallel = getattr(args, "parallel", 1)
    if timeout is not None or parallel > 1:
        from api.proptest_runner import run_distributed

        run = run_distributed(
            args.file,
            timeout=timeout,
            parallel=parallel,
            name_filter=getattr(args, "filter", None),
        )
        for line in render(run.report):
            print(line)
        for index in run.timed_out:
            print(f"  TIMEOUT shard {index}: killed after {timeout:g}s")
        for index, detail in sorted(run.crashed.items()):
            print(f"  CRASH shard {index}: {detail}")
        if timeout is not None:
            print(
                f"deadline {timeout:g}s per shard; a shard that missed it was killed "
                f"with its process group, so a looping function is a timeout here "
                f"rather than a skip",
            )
        return 1 if run.failed else 0
    program = load_program(args.file)
    backend = get_backend("python", trusted=True)
    namespace = backend.compile(program)
    report = generate(
        program,
        namespace,
        fail_fast=getattr(args, "fail_fast", False),
        name_filter=getattr(args, "filter", None),
    )
    for line in render(report):
        print(line)
    return 1 if report.failed else 0


def cmd_migrate(args: argparse.Namespace) -> int:
    from api.migrate import migrate, render, render_rules

    if args.list:
        for line in render_rules():
            print(line)
        return 0
    source = _read_source(args.file)
    migration = migrate(source, args.from_version, args.to_version, args.rule)
    wrote = False
    if migration.total and not (args.dry_run or args.check):
        Path(args.file).write_text(migration.changed_source, encoding="utf-8")
        wrote = True
    for line in render(migration, args.file, wrote=wrote):
        print(line)
    if args.check and migration.total:
        return 1
    return 0


def cmd_refactor(args: argparse.Namespace) -> int:
    if getattr(args, "rename", None):
        return _refactor_rename(args)

    from api.refactor_suggest import render, suggest

    program = load_program(args.file)
    if getattr(args, "apply", False):
        from api.refactor_apply import apply_file

        for line in apply_file(Path(args.file)):
            print(line)
        return 0
    for line in render(suggest(program)):
        print(line)
    return 0


def _refactor_rename(args: argparse.Namespace) -> int:
    """Rename one binding, then prove the edit kept the program's shape.

    A rename is the one refactoring whose correctness can be checked rather
    than argued: the scope walk says which identifiers belong together, and
    running it again on the new text says whether the edit kept them together.
    So the file is only written when that second walk agrees.
    """
    from compiler.analysis.rename import plan

    name, _, new_name = str(args.rename).partition("=")
    if not name or not new_name:
        print("error: --rename wants NAME=NEW", file=sys.stderr)
        return 2
    if not getattr(args, "at", None):
        print("error: --rename needs --at LINE:COLUMN", file=sys.stderr)
        return 2
    try:
        line_text, _, column_text = str(args.at).partition(":")
        line, column = int(line_text), int(column_text)
    except ValueError:
        print("error: --at wants LINE:COLUMN", file=sys.stderr)
        return 2

    path = Path(args.file)
    text = path.read_text(encoding="utf-8")
    outcome = plan(text, line, column, new_name)
    if outcome.binding is not None and outcome.binding.name != name:
        print(
            f"error: {line}:{column} is `{outcome.binding.name}`, not `{name}`",
            file=sys.stderr,
        )
        return 2
    if not outcome.ok:
        for problem in outcome.problems:
            print(f"error: {problem}", file=sys.stderr)
        return 1

    for line_text_out in outcome.diff_lines(text):
        print(line_text_out)
    if not args.apply:
        print(f"{len(outcome.edits)} edit(s); nothing written (add --apply)")
        return 0
    path.write_text(outcome.text, encoding="utf-8")
    print(f"renamed `{name}` to `{new_name}` in {len(outcome.edits)} place(s)")
    return 0


def cmd_game(args: argparse.Namespace) -> int:
    from api.game import find, levels, play

    if args.list:
        for level in levels():
            print(f"{level.number}. {level.title}")
        return 0
    try:
        level = find(args.level)
    except KeyError:
        print(f"error: no level {args.level}; try --list", file=sys.stderr)
        return 2
    return 0 if play(level, iter(lambda: input("> "), "")) else 1


def cmd_parity(args: argparse.Namespace) -> int:
    if getattr(args, "matrix", False):
        backends = ["python", "native", "c99", "zig", "wasm", "jit"]
        print("parity matrix: backend availability on this host")
        print(f"{'backend':10s} {'available':12s} notes")
        rows: list[tuple[str, str, str]] = []
        for name in backends:
            try:
                from backends import get_backend

                get_backend(name, trusted=True)
                available = "yes"
                note = ""
            except Exception as error:
                available = "no"
                note = (
                    str(error).strip().splitlines()[0]
                    if str(error).strip()
                    else type(error).__name__
                )
            rows.append((name, available, note))
            print(f"{name:10s} {available:12s} {note}")
        if getattr(args, "generate_docs", False):
            target = (
                Path(__file__).resolve().parent.parent
                / "docs"
                / "backends"
                / "parity.md"
            )
            lines = [
                "# Backend parity matrix",
                "",
                "Generated by `polyglot parity --matrix --generate-docs`.",
                "",
                "| Backend | Available on this host | Notes |",
                "| --- | --- | --- |",
            ]
            for name, available, note in rows:
                lines.append(f"| {name} | {available} | {note or ''} |")
            lines += [
                "",
                "See `docs/backends/*.md` for per-backend details and",
                "`docs/seams.md` for the test seams.",
                "",
            ]
            target.write_text("\n".join(lines), encoding="utf-8")
            print(f"wrote {target}")
        print("features: see docs/backends/parity.md for the backend matrix")
        return 0
    if not getattr(args, "file", None):
        print("error: parity needs a file (or --matrix)", file=sys.stderr)
        return 2
    from api.parity import compare, render, run_native, run_python

    program = load_program(args.file)
    report = compare(run_python(program), run_native(program))
    if getattr(args, "json", False):
        payload = {
            "ok": report.ok,
            "comparable": report.comparable,
            "python": {
                "exit_status": report.python.exit_status,
                "stdout": report.python.stdout,
                "error_code": report.python.error_code,
                "unavailable": report.python.unavailable,
            },
            "native": {
                "exit_status": report.native.exit_status,
                "stdout": report.native.stdout,
                "error_code": report.native.error_code,
                "unavailable": report.native.unavailable,
            },
            "mismatches": [
                {
                    "field": item.field,
                    "python": item.python_value,
                    "native": item.native_value,
                }
                for item in report.mismatches
            ],
        }
        print(json.dumps(payload))
        if not report.comparable:
            return 2
        return 0 if report.ok else 1
    if getattr(args, "report", False):
        from api.parity_report import write

        out = Path(args.out or "parity-report.html")
        write(out, report, Path(args.file).name)
        print(f"wrote {out}")
        return 0 if report.ok else 1
    lines = render(report)
    only = getattr(args, "only", None)
    if only:
        lines = [line for line in lines if only in line]
    if getattr(args, "fail_fast", False) and not report.ok:
        lines = lines[:1]
    for line in lines:
        print(line)
    if not report.comparable:
        return 2
    return 0 if report.ok else 1


def cmd_debug(args: argparse.Namespace) -> int:
    from api.debugger import Debugger

    replay = getattr(args, "replay", None)
    if replay:
        from api.debugger import replay_trace

        replay_trace(replay, sys.stdout)
        return 0
    if not getattr(args, "file", None):
        print("error: debug needs a file (or --replay TRACE)", file=sys.stderr)
        return 2
    if getattr(args, "watch", False):
        from api.watch import watch

        inner = argparse.Namespace(**{**vars(args), "watch": False})
        result = watch(args.file, lambda: cmd_debug(inner))
        if result.missing:
            print(f"error: {args.file} does not exist", file=sys.stderr)
            return 2
        return 0
    program = load_program(args.file)
    backend = get_backend("python", trusted=True)
    namespace = backend.compile(program)
    if args.commands:
        commands = Path(args.commands).read_text(encoding="utf-8").splitlines()
    else:
        commands = sys.stdin.read().splitlines()
    source_map = getattr(backend, "last_source_map", None)
    if source_map is None:
        source_map = getattr(backend, "source_map", None)
    debugger = Debugger(
        namespace,
        commands,
        sys.stdout,
        breakpoints=args.breakpoint or [],
        break_on_panic=getattr(args, "break_on_panic", False),
        watch_locals=getattr(args, "watch_locals", False),
        trace_calls=getattr(args, "trace_calls", False),
        profile=getattr(args, "profile", False),
        record=getattr(args, "record", None),
        source_map=source_map,
    )
    return debugger.run()


def cmd_docs(args: argparse.Namespace) -> int:
    source_path = getattr(args, "generate", None)
    if not source_path and getattr(args, "search", None):
        term = str(args.search).lower()
        root = Path(__file__).resolve().parent.parent / "docs"
        found = 0
        for path in sorted(root.rglob("*.md")):
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for number, line in enumerate(lines, 1):
                if term in line.lower():
                    print(
                        f"{path.relative_to(root.parent)}:{number}: {line.strip()[:160]}"
                    )
                    found += 1
                    if found >= 80:
                        return 0
        return 0 if found else 1
    if source_path and getattr(args, "json", False):
        from api.apidoc import as_json

        print(as_json(Path(source_path).read_text(encoding="utf-8")))
        return 0
    if source_path and getattr(args, "coverage", False):
        from api.apidoc import coverage_line

        print(coverage_line(Path(source_path).read_text(encoding="utf-8")))
        return 0
    if source_path and getattr(args, "index", False):
        from api.apidoc import index_lines as doc_index_lines

        for line in doc_index_lines(Path(source_path).read_text(encoding="utf-8")):
            print(line)
        return 0
    if source_path and getattr(args, "search", None):
        from api.apidoc import search

        matches = search(
            Path(source_path).read_text(encoding="utf-8"), str(args.search)
        )
        for line in matches:
            print(line)
        return 0 if matches else 1
    if source_path and getattr(args, "test", False):
        from api.apidoc import examples, run_examples

        source = Path(source_path).read_text(encoding="utf-8")
        blocks = examples(source)
        failures = run_examples(source)
        for line, body in blocks:
            print(f"example at line {line}: {len(body.splitlines())} lines")
        for line, failure in failures:
            print(f"FAIL example at line {line}: {failure}")
        if not blocks:
            print("no documented examples")
            return 0
        print(f"{len(blocks) - len(failures)}/{len(blocks)} examples ran")
        return 1 if failures else 0
    if source_path:
        from api.apidoc import build

        out = Path(args.out or "docs/api.md")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(build(Path(args.generate), args.title), encoding="utf-8")
        print(f"wrote {out}")
        return 0

    from api.docs_server import export_static, index_lines, serve, watch_listing

    if getattr(args, "export", None):
        try:
            written = export_static(out=args.export)
        except FileNotFoundError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        print(f"wrote {len(written)} file(s) to {args.export}")
        return 0
    if getattr(args, "open", False) and not getattr(args, "serve", False):
        print("error: --open goes with --serve", file=sys.stderr)
        return 2
    if getattr(args, "watch", False) and not getattr(args, "serve", False):
        try:
            for line in watch_listing():
                print(line, flush=True)
        except KeyboardInterrupt:
            pass
        return 0
    if not getattr(args, "serve", False):
        print("docs/")
        for line in index_lines():
            print(line)
        print("serve them with: polyglot docs --serve")
        return 0
    return serve(
        port=args.port,
        host=args.host,
        open_browser=getattr(args, "open", False),
    )


def cmd_upgrade(args: argparse.Namespace) -> int:
    from api.upgrade import current_version, latest_version, report

    current = current_version()
    latest = (
        None
        if getattr(args, "offline", False)
        else latest_version("polyglot-lang", timeout=args.timeout)
    )
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "schema_version": 1,
                    "current": current,
                    "latest": latest,
                    "up_to_date": latest == current,
                }
            )
        )
        return 0
    lines = report(current, latest)
    for line in lines:
        print(line)
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    from api.bench import measure, report

    warmup = getattr(args, "warmup", 0)
    if warmup < 0:
        print("error: --warmup must not be negative", file=sys.stderr)
        return 2
    samples = measure(rounds=args.rounds, warmup=warmup)
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "rounds": args.rounds,
                    "warmup": warmup,
                    "backend": getattr(args, "backend", "python"),
                    "samples": [
                        {"name": sample.name, "median_ms": sample.time_ns / 1_000_000}
                        for sample in samples
                    ],
                }
            )
        )
        return 0
    for line in report(samples, rounds=args.rounds, warmup=warmup):
        print(line)
    regressed = False
    if getattr(args, "compare", None):
        from api.bench import compare

        try:
            compared = compare(
                samples,
                args.compare,
                threshold=getattr(args, "regression_threshold", None),
            )
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        for line in compared:
            print(line)
            if "exceeds" in line:
                regressed = True
    if regressed:
        return 1
    if getattr(args, "profile", False):
        from api.bench import profile_hotspots

        for line in profile_hotspots():
            print(line)
    return 0


def cmd_window(args: argparse.Namespace) -> int:
    from api.gui_window import WindowError, run_window
    from runtime.gui_presenter import PresenterError

    try:
        result = run_window(
            args.file,
            frames=getattr(args, "frames", None),
            capture=getattr(args, "capture", None),
            timeout_ms=getattr(args, "timeout_ms", 50),
        )
    except (WindowError, PresenterError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except Exception as error:  # a source diagnostic, not a crash
        _print_error(error, verbose=getattr(args, "verbose", False))
        return 1
    print(
        f"window: {result.frames} frame(s), {len(result.events)} event(s)"
        + (", closed by the user" if result.closed_by_user else "")
    )
    if getattr(args, "capture", None):
        print(args.capture)
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    source_path = Path(args.file)
    if getattr(args, "all", False):
        from api.ffi_export import export_file

        out_dir = Path(args.out_dir) if args.out_dir else source_path.parent
        try:
            result = export_file(source_path, out_dir, ("python", "c99", "zig"))
        except Exception as error:  # the source is the user's input, not our bug
            print(f"error: {error}", file=sys.stderr)
            return 2
        for path in result.written.values():
            print(str(path))
        for name, reason in result.refused.items():
            print(f"refused {name}: {reason}", file=sys.stderr)
        return 0 if result.ok else 1

    opt_level = getattr(args, "opt_level", 0)
    dump_ir = getattr(args, "dump_ir", None)
    if opt_level and not dump_ir:
        print("error: --opt-level requires --dump-ir", file=sys.stderr)
        return 2
    if dump_ir:
        from dataclasses import asdict

        from compiler.ir.framework import (
            ir_eliminate_dead_blocks,
            ir_fold_constant_expressions,
            ir_lower_ast_to_hir,
            ir_lower_hir_to_mir,
        )

        source = source_path.read_text(encoding="utf-8")
        hir = ir_lower_ast_to_hir(source)
        if opt_level >= 1:
            hir = ir_fold_constant_expressions(hir).module
        if dump_ir == "hir":
            print(json.dumps(asdict(hir), indent=2, default=str, sort_keys=True))
            return 0
        mir = ir_lower_hir_to_mir(hir)
        if opt_level >= 1:
            mir = ir_fold_constant_expressions(mir).module
        if opt_level >= 2:
            mir = ir_eliminate_dead_blocks(mir).module
        print(json.dumps(asdict(mir), indent=2, default=str, sort_keys=True))
        return 0

    program = _load_program(str(source_path))
    _precheck_types(program)
    backend_name = args.backend
    _build_started = time.perf_counter() if getattr(args, "timings", False) else None

    if backend_name == "python":
        get_backend("python", trusted=True).compile(program)
        print(str(source_path))
        if _build_started is not None:
            print(
                f"build: {(time.perf_counter() - _build_started) * 1000:.2f} ms",
                file=sys.stderr,
            )
        return 0

    if backend_name == "wasm":
        from backends.wasm.codegen import WasmCodegen

        codegen = WasmCodegen()
        wat = codegen.generate(program)
        out_dir = Path(args.out_dir) if args.out_dir else source_path.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        dest = out_dir / f"{source_path.stem}.wat"
        dest.write_text(wat, encoding="utf-8")
        if getattr(args, "emit_wasm", False):
            import wasmtime

            binary = out_dir / f"{source_path.stem}.wasm"
            binary.write_bytes(wasmtime.wat2wasm(wat))
            print(str(binary))
        if getattr(args, "emit_source_map", False):
            map_path = out_dir / f"{source_path.stem}.map.json"
            map_path.write_text(
                json.dumps(
                    {
                        "source": str(source_path),
                        "module": str(dest),
                        "functions": codegen.source_map,
                    },
                    indent=2,
                    sort_keys=True,
                )
                + "\n",
                encoding="utf-8",
            )
            print(str(map_path))
        print(str(dest))
        if _build_started is not None:
            print(
                f"build: {(time.perf_counter() - _build_started) * 1000:.2f} ms",
                file=sys.stderr,
            )
        return 0

    backend = get_backend(backend_name, trusted=True)
    module_name = source_path.stem
    extension = backend.build(
        program,
        module_name=module_name,
        incremental=getattr(args, "incremental", False),
        cache_scope=str(source_path.resolve()),
    )
    out_dir = Path(args.out_dir) if args.out_dir else source_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    # On macOS, Python imports extension modules from ``.so`` files. Cargo
    # produces a ``.dylib``; the copied artifact gets the importable suffix.
    suffix = extension.suffix
    if sys.platform == "darwin" and suffix == ".dylib":
        suffix = ".so"
    dest = out_dir / f"{source_path.stem}{suffix}"
    shutil.copy2(extension, dest)
    print(str(dest))
    if _build_started is not None:
        print(
            f"build: {(time.perf_counter() - _build_started) * 1000:.2f} ms",
            file=sys.stderr,
        )
    return 0


def cmd_repl(args: argparse.Namespace) -> int:
    from api.repl import repl_loop

    history = getattr(args, "history", None)
    if isinstance(history, str) and not history.strip():
        history = ".polyglot_history"
    return repl_loop(
        load=list(getattr(args, "load", []) or []),
        history=history or None,
        backend=getattr(args, "backend", "python"),
    )


def cmd_lsp(args: argparse.Namespace) -> int:
    from api.lsp import main as lsp_main

    log_path = args.log
    if getattr(args, "trace", False) and not log_path:
        log_path = "-"
    return lsp_main(port=args.port, log_path=log_path)


def cmd_visualizer(args: argparse.Namespace) -> int:
    if getattr(args, "diff", None):
        from api.astdiff_html import write as write_diff

        before, after = args.diff
        out = Path(getattr(args, "out", None) or "ast-diff.html")
        write_diff(
            out,
            _read_source(before),
            Path(after).read_text(encoding="utf-8"),
            Path(before).name,
            Path(after).name,
        )
        print(f"wrote {out}")
        return 0
    if getattr(args, "export", None):
        if not args.file:
            print("error: --export needs a source file", file=sys.stderr)
            return 2
        from api.visualizer_export import write_svg

        out = Path(getattr(args, "out", None) or "ast.svg")
        try:
            write_svg(out, _read_source(args.file), Path(args.file).name)
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        print(f"wrote {out}")
        return 0
    if getattr(args, "explain", False):
        if not args.file:
            print("error: --explain needs a source file", file=sys.stderr)
            return 2
        from api.visualizer_export import write_explain

        out = Path(getattr(args, "out", None) or "ast-explain.html")
        write_explain(out, _read_source(args.file), Path(args.file).name)
        print(f"wrote {out}")
        return 0

    from api.visualizer_server import serve

    return serve(
        host=args.host,
        port=args.port,
        open_browser=args.open_browser,
        verbose=args.verbose,
        theme=getattr(args, "theme", "dark"),
    )


def cmd_check(args: argparse.Namespace) -> int:
    if getattr(args, "diff", None) and not getattr(args, "file", None):
        from api.diag_tools import changed_poly_files

        try:
            files = changed_poly_files(args.diff)
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        if not files:
            print("check --diff: no changed .poly files")
            return 0
        status = 0
        for name in files:
            inner = argparse.Namespace(**{**vars(args), "file": name, "diff": None})
            code = cmd_check(inner)
            status = code if status == 0 else max(status, code)
        return status
    if not getattr(args, "file", None):
        print("error: check needs a FILE (or --diff COMMIT)", file=sys.stderr)
        return 2
    if getattr(args, "watch", False):
        from api.watch import watch

        inner = argparse.Namespace(**{**vars(args), "watch": False})
        result = watch(
            args.file,
            lambda: cmd_check(inner),
            interval=getattr(args, "interval", 0.25),
        )
        if result.missing:
            print(f"error: {args.file} does not exist", file=sys.stderr)
            return 2
        return 0
    if getattr(args, "fix", False):
        fixed = cmd_fix(
            argparse.Namespace(
                file=args.file,
                verbose=getattr(args, "verbose", False),
                cross_backend=False,
            )
        )
        if fixed != 0:
            return fixed
    from api.i18n import I18nError

    try:
        lang = _lang_of(args)
    except I18nError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    from api.diag_tools import (
        diagnostic_key,
        is_ignored,
        load_baseline,
        parse_ignore,
        save_baseline,
    )

    ignore_rules = parse_ignore(Path(args.file).parent)
    baseline_path = getattr(args, "baseline_file", None) or ".polyglot-baseline.json"
    use_baseline = bool(getattr(args, "baseline", False))
    baseline_keys = load_baseline(baseline_path) if use_baseline else set()

    def _suppressed(error: Exception) -> bool:
        payload = _error_payload(error)
        if is_ignored(args.file, payload.get("code"), ignore_rules):
            return True
        if use_baseline:
            key = diagnostic_key(payload, args.file)
            if getattr(args, "save_baseline", False):
                baseline_keys.add(key)
                save_baseline(baseline_keys, baseline_path)
                return True
            if key in baseline_keys:
                return True
        return False

    beginner = getattr(args, "beginner", False)
    if getattr(args, "all_errors", False):
        source = _read_source(args.file)
        program, errors = parse_recovering(lex(source))
        if errors:
            for error in errors:
                print(_format_five_line(error), file=sys.stderr)
                if beginner:
                    from api.beginner import explain

                    for line in explain(error, lang):
                        print(line, file=sys.stderr)
            return 1
    else:
        program = load_program(args.file)
        _read_source(args.file)
    # Reassignment is a place the whole-program inferrer can answer without the
    # known reference/trait false positives, so `check` reports it before the
    # translator turns it into a host TypeError.
    from compiler.types.framework import typecheck_assignment_diagnostics
    from runtime.diagnostics import PillarError

    assignment_diagnostics = typecheck_assignment_diagnostics(program)
    if assignment_diagnostics:
        first = assignment_diagnostics[0]
        error = PillarError(
            "E003",
            first.message,
            reason=first.message,
            help_text=_typecheck_help(first),
            line=first.line,
            col=first.col,
        )
        if _suppressed(error):
            return 0
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "diagnostics": [_error_payload(error)]}))
        elif getattr(args, "error_format", "text") in {"sarif", "short"}:
            _print_error(
                error,
                verbose=False,
                error_format=getattr(args, "error_format", "text"),
            )
        else:
            print(_format_five_line(error), file=sys.stderr)
        return 1
    # Translation/codegen runs termination checks for #[terminates] functions.
    from backends.python.translator import Translator

    try:
        Translator(strict_names=True).translate_program(program)
    except Exception as error:
        if _suppressed(error):
            return 0
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "diagnostics": [_error_payload(error)]}))
            return 1
        if getattr(args, "error_format", "text") in {"sarif", "short"}:
            _print_error(
                error,
                verbose=False,
                error_format=getattr(args, "error_format", "text"),
            )
            return 1
        if getattr(args, "quiet", False):
            print(_format_five_line(error).splitlines()[0], file=sys.stderr)
            return 1
        if not beginner:
            raise
        from api.beginner import explain

        _print_error(
            error,
            verbose=getattr(args, "verbose", False),
            error_format=getattr(args, "error_format", "text"),
        )
        for line in explain(error, lang):
            print(line, file=sys.stderr)
        return 1
    strict = bool(getattr(args, "strict", False))
    try:
        from _compat import toml as _toml

        data = _toml.loads(Path("polyglot.toml").read_text(encoding="utf-8"))
        warnings_cfg = data.get("warnings")
        level = None
        if isinstance(warnings_cfg, dict):
            level = str(
                warnings_cfg.get("level") or warnings_cfg.get("lint") or ""
            ).lower()
        elif isinstance(warnings_cfg, str):
            level = warnings_cfg.lower()
        if level in {"deny", "error"}:
            strict = True
        elif level == "allow":
            strict = False
    except (OSError, ValueError):
        pass
    if strict:
        from api.lint import lint, render

        program_for_lint = program
        try:
            warnings_list = lint(program_for_lint)
        except (AttributeError, TypeError, ValueError):
            warnings_list = []
        if warnings_list:
            for line in render(warnings_list):
                print(line, file=sys.stderr)
            if getattr(args, "json", False):
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "file": str(args.file),
                            "warnings": len(warnings_list),
                        }
                    )
                )
            return 1
    if getattr(args, "json", False):
        print(json.dumps({"ok": True, "file": str(args.file)}))
    return 0


def _check_only(path: str) -> Exception | None:
    """Run the `check` pipeline and return the first error, or None."""
    try:
        program = load_program(path)
        from backends.python.translator import Translator

        Translator().translate_program(program)
    except Exception as error:
        return error
    return None


def cmd_tour(args: argparse.Namespace) -> int:
    """Run the documented five-minute tour and compare each expected output."""
    from api.tour import run as run_tour

    return run_tour()


def cmd_limits(args: argparse.Namespace) -> int:
    """Print the project's known, documented limitations."""
    from api.limits import check, parse_limits, render

    limits = parse_limits()
    if getattr(args, "check", False):
        problems = check(limits)
        if problems:
            for problem in problems:
                print(problem, file=sys.stderr)
            print(f"limits: {len(problems)} problem(s)", file=sys.stderr)
            return 1
        print(f"limits: {len(limits)} entries, all cited SPEC sections present")
        return 0
    if getattr(args, "json", False):
        import json

        payload = [
            {"item": l.item, "request": l.request, "reason": l.reason, "spec": l.spec}
            for l in limits
        ]
        print(json.dumps(payload, indent=2))
        return 0
    for line in render(limits):
        print(line)
    print(f"{len(limits)} known limitation(s); see docs/skipped-items.md")
    return 0


def cmd_fix(args: argparse.Namespace) -> int:
    """Apply the edits the compiler produced for the first error in a file."""
    if getattr(args, "cross_backend", False):
        from api.crossbackend import probe, render

        program = load_program(args.file)

        def run_python(program) -> None:
            namespace: dict[str, Any] = get_backend("python", trusted=True).compile(
                program
            )
            entry = namespace.get("main")
            if callable(entry):
                entry()

        def compile_native(program) -> None:
            get_backend("native", trusted=True).compile(program)

        result = probe(program, run_python, compile_native)
        for line in render(result):
            print(line)
        if result.unavailable:
            return 2
        return 1 if result.differs or not result.python_ok else 0
    path = args.file
    source = _read_source(path)
    error = _check_only(path)
    if error is None:
        print(f"{path}: nothing to fix, the file checks clean")
        return 0

    hint = fix_hint(error, source)
    edits = list(hint.edits) if hint is not None else []
    if not edits:
        _print_error(error, verbose=getattr(args, "verbose", False))
        print(
            f"{path}: no safe edit for this error; the message above is the suggestion",
            file=sys.stderr,
        )
        code = getattr(error, "code", None)
        if code:
            print(
                f"  next: polyglot explain {code}  (wrong and fixed example)",
                file=sys.stderr,
            )
        return 1

    try:
        fixed = apply_edits(source, edits)
    except FixRefused as refusal:
        _print_error(error, verbose=getattr(args, "verbose", False))
        print(f"{path}: refusing to rewrite the file ({refusal})", file=sys.stderr)
        return 1

    if getattr(args, "check", False):
        _print_error(error, verbose=getattr(args, "verbose", False))
        for edit in resolve_edits(source, edits):
            print(f"{path}: would {edit.describe(source)}")
        return 1

    # A replacement that no longer parses is a bad edit, not a fixed file: keep
    # the original bytes and say so.
    try:
        parse(lex(fixed))
    except Exception as parse_error:
        _print_error(error, verbose=getattr(args, "verbose", False))
        print(
            f"{path}: refusing to rewrite the file, the edit would not parse: "
            f"{parse_error}",
            file=sys.stderr,
        )
        return 1

    Path(path).write_text(fixed, encoding="utf-8")
    for edit in resolve_edits(source, edits):
        print(f"{path}: fixed {edit.describe(source)}")

    remaining = _check_only(path)
    if remaining is not None:
        print(f"{path}: still failing after the fix", file=sys.stderr)
        _print_error(remaining, verbose=getattr(args, "verbose", False))
        return 1
    return 0


def cmd_compile(args: argparse.Namespace) -> int:
    """Compatibility command used by api.executor and existing tooling."""
    if args.stdin:
        source = _read_stdin_source()
        source_path = None
    else:
        source = _read_source(args.file)
        source_path = args.file
    program = _parse_program(source, source_path)
    backend = get_backend(args.backend, trusted=args.trusted)
    namespace = backend.compile(program)
    for name in sorted(namespace):
        if not name.startswith("_"):
            print(name)
    return 0


def cmd_telemetry(args: argparse.Namespace) -> int:
    """Print the session telemetry snapshot as JSON or aligned text."""
    from api.telemetry import (
        compare_with,
        format_comparison,
        format_terminal,
        save_baseline,
        snapshot,
    )

    payload = snapshot()
    saved_as = getattr(args, "save_as", None)
    compare_name = getattr(args, "compare", None)
    if saved_as:
        save_baseline(saved_as)
    comparison = compare_with(compare_name) if compare_name else None

    if args.json:
        output = dict(payload)
        if saved_as:
            output["baseline_saved_as"] = saved_as
        if comparison is not None:
            output["comparison"] = comparison
        print(json.dumps(output, sort_keys=True))
    else:
        color = args.color and not os.environ.get("NO_COLOR")
        print(format_terminal(payload, section=args.section, color=color))
        if comparison is not None:
            print()
            print(format_comparison(comparison, color=color))
        elif saved_as:
            print()
            print(f"Saved telemetry baseline '{saved_as}'.")
    return 0


def _add_error_format(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--error-format",
        choices=["text", "human", "json", "sarif", "short"],
        default="text",
        help="Diagnostic format: text|human|json|sarif|short (default: text)",
    )


_TEMPLATES: dict[str, str] = {
    "hello": """// {name}: starts here.
//
//   polyglot run main.poly
//   polyglot test main.poly --generate

fn main() -> i64 {
    print("hello from {name}\n");
    0
}
""",
    "counter": """// {name}: a counted loop.
//
//   polyglot run main.poly --benchmark

fn main() -> i64 {
    let mut total: i64 = 0;
    for i in 0..5 {
        total = total + i;
        print("{name}: step\n");
    }
    total
}
""",
    "math": """// {name}: two functions with explicit types.
//
//   polyglot run main.poly
//   polyglot check main.poly

fn add(a: i64, b: i64) -> i64 { a + b }

fn twice(x: i64) -> i64 { add(x, x) }

fn main() -> i64 {
    print("twice(3) =", twice(3));
    twice(3)
}
""",
    "ffi": """// {name}: a pub fn exported to Python/C99/Zig.
//
//   polyglot export main.poly --out-dir out/
//   polyglot ffi-check main.poly

pub fn add(a: i64, b: i64) -> i64 { a + b }

fn main() -> i64 { add(1, 2) }
""",
    "gui": """// {name}: a small std:gui app.
//
//   polyglot run main.poly
//   polyglot window main.poly

fn main() -> i64 { 0 }
""",
    "llm": """// {name}: calls the llm module.
//
//   polyglot run main.poly

include!(\"std:llm\")

fn main() -> i64 { 0 }
""",
    "selenium": """// {name}: browser automation starter.
//
//   polyglot run main.poly

include!(\"std:selenium\")

fn main() -> i64 { 0 }
""",
    "http": """// {name}: http client starter.
//
//   polyglot run main.poly

include!(\"std:http\")

fn main() -> i64 { 0 }
""",
}


_STARTER_MAIN = """// {name}: your first Polyglot program.
//
// Run it:
//   polyglot run main.poly
//
// Compile it to a native Python extension later:
//   polyglot build main.poly --backend native
//
// Edit the function below, then run again. Types are explicit and
// bindings are immutable unless you write `let mut`.

fn greet(name: String) -> String {
    name
}

fn main() -> i64 {
    println!("hello, {}", greet("world"));
    0
}
"""

_STARTER_README = """# {name}

A Polyglot project created with `polyglot new`.

## Run

```sh
polyglot run main.poly
```

## Next steps

- Edit `main.poly`. Bindings are immutable unless declared with `let mut`.
- Print values with `println!`; the value returned by `main()` is printed too.
- Add code from another file with `include!("other.poly");` at the top level.
- Read errors with `polyglot explain E001`.
- Read `GUIDE.md` in the repository for a full beginner walkthrough.
"""

_STARTER_TUTORIAL = """# {name} — tutorial

Four short steps. Each one is a command you can run as written, from this
directory.

## 1. Run the program

```sh
polyglot run main.poly
```

It prints `hello, world` and then `0`, the value `main` returns.

## 2. Change it

Open `main.poly` and change `greet` or the argument. Bindings are immutable
unless you write `let mut`, and every value's type is explicit.

## 3. Read one error, then fix it

`exercises/cast.poly` is broken **on purpose**: line 5 declares `x: i64` but
initialises it with `1 as usize` (the two comment lines above it are fine).
Nothing else in that file is wrong.

```sh
polyglot check exercises/cast.poly   # error[E001] with a source frame
polyglot fix   exercises/cast.poly   # inserts ` as i64`, then checks again
```

`polyglot fix` only writes an edit the compiler produced; the message itself
is the explanation, and `polyglot explain E001` repeats it with a wrong and a
fixed example.

## 4. Try an idea without saving a file

```sh
polyglot repl
```

One statement per line; bindings from one line are visible on the next.

## 5. Keep it running while you edit

```sh
polyglot run main.poly --watch
```

The file is re-checked and re-run on every save. A broken edit prints its
diagnostic and the loop keeps going; Ctrl-C leaves cleanly.
"""

_STARTER_EXERCISE = """// This file is broken on purpose. Line 5 says `i64` but initialises with
// `1 as usize`. Run `polyglot check exercises/cast.poly` to see E001, then
// `polyglot fix exercises/cast.poly` to apply the cast the message offers.
fn main() -> i64 {
    let x: i64 = 1 as usize;
    x
}
"""


def cmd_new(args: argparse.Namespace) -> int:
    """Create a starter project directory with a runnable main.poly."""
    if getattr(args, "list_templates", False):
        print("templates:")
        for key in sorted(_TEMPLATES) + ["starter"]:
            print(f"  {key}")
        return 0
    if not getattr(args, "name", None):
        print("error: new needs a project name", file=sys.stderr)
        return 2
    target = Path(args.name)
    if getattr(args, "workspace", False):
        return _new_workspace(target)
    if target.exists() and any(target.iterdir()):
        print(f"error: '{target}' already exists and is not empty", file=sys.stderr)
        return 1
    target.mkdir(parents=True, exist_ok=True)
    name = target.resolve().name
    template = getattr(args, "template", "hello") or "hello"
    body = _TEMPLATES.get(template, _STARTER_MAIN)
    (target / "main.poly").write_text(body.replace("{name}", name), encoding="utf-8")
    (target / "README.md").write_text(
        _STARTER_README.replace("{name}", name), encoding="utf-8"
    )
    if getattr(args, "minimal", False):
        (target / "README.md").unlink(missing_ok=True)
    else:
        (target / ".gitignore").write_text("build/\n__pycache__/\n", encoding="utf-8")
        tests_dir = target / "tests"
        tests_dir.mkdir(exist_ok=True)
        (tests_dir / "smoke.poly").write_text(
            "fn main() -> i64 { 0 }\n", encoding="utf-8"
        )
    if getattr(args, "tutorial", False):
        (target / "TUTORIAL.md").write_text(
            _STARTER_TUTORIAL.replace("{name}", name), encoding="utf-8"
        )
        exercises = target / "exercises"
        exercises.mkdir(exist_ok=True)
        (exercises / "cast.poly").write_text(_STARTER_EXERCISE, encoding="utf-8")
    print(f"Created {target}")
    print("Next:")
    print(f"  cd {target}")
    print("  polyglot run main.poly")
    if getattr(args, "tutorial", False):
        print("  open TUTORIAL.md for the guided tour")
    return 0


def _new_workspace(target: Path) -> int:
    if target.exists() and any(target.iterdir()):
        print(f"error: '{target}' already exists and is not empty", file=sys.stderr)
        return 1
    target.mkdir(parents=True, exist_ok=True)
    members = scaffold_workspace(target)
    print(f"Created workspace {target}")
    print("Members:")
    for member in members:
        print(f"  {member.name}: {member.entry.relative_to(target)}")
    print("Next:")
    print(f"  cd {target}")
    print("  polyglot workspace check")
    return 0


def cmd_workspace(args: argparse.Namespace) -> int:
    """Read `polyglot.toml` and act on the members it names."""
    root = Path(getattr(args, "root", ".") or ".")
    try:
        workspace = load_workspace(root)
    except ManifestError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.action == "list":
        for member in workspace.members:
            try:
                shown = member.entry.relative_to(workspace.root)
            except ValueError:
                shown = member.entry
            print(f"{member.name}  {shown}")
        return 0
    from backends.python.translator import Translator

    failures = 0
    for member in workspace.members:
        try:
            program = load_program(member.entry)
            Translator().translate_program(program)
        except Exception as error:
            failures += 1
            line = _format_five_line(error).splitlines()[0]
            print(f"{member.name}: failed")
            print(f"  {line}", file=sys.stderr)
        else:
            print(f"{member.name}: ok")
    if failures:
        print(f"error: {failures} of {len(workspace.members)} members failed")
        return 1
    return 0


_ERROR_EXPLAINERS: dict[str, dict[str, str]] = {
    "E001": {
        "title": "type mismatch",
        "meaning": (
            "Two integer types met, such as usize and i64. Polyglot never "
            "converts between integer types implicitly."
        ),
        "wrong": "xs.len()",
        "fixed": "xs.len() as i64",
        "tip": "The diagnostic already prints the cast to add after `as`.",
    },
    "E002": {
        "title": "termination could not be proved",
        "meaning": (
            "A #[terminates] function calls itself with an argument that does "
            "not decrease, so the checker cannot prove it stops."
        ),
        "wrong": "fn f(n: i64) -> i64 { if n > 0 { f(n + 1) } else { 0 } }",
        "fixed": "fn f(n: i64) -> i64 { if n > 0 { f(n - 1) } else { 0 } }",
        "tip": "Drop the attribute if the function is not meant to be proved.",
    },
    "E003": {
        "title": "translation error (unsupported construct)",
        "meaning": "The construct is valid Polyglot but has no lowering for this backend.",
        "wrong": "polyglot run demo.poly --backend zig   # demo.poly declares a struct",
        "fixed": "polyglot run demo.poly --backend python",
        "tip": "Zig lowering covers a small subset; see docs/advanced.md.",
    },
    "E004": {
        "title": "generated Rust failed to compile",
        "meaning": (
            "The native backend produced Rust that rustc rejected. This is a "
            "compiler bug, not a problem in your program."
        ),
        "wrong": "polyglot build broken.poly --backend native   # rustc rejects the output",
        "fixed": "polyglot check broken.poly   # confirm the front end accepts it, then report",
        "tip": "Include the source and the rustc message when filing the issue.",
    },
    "E005": {
        "title": "cyclic include",
        "meaning": "A file includes itself through a chain of include! calls.",
        "wrong": 'a.poly: include!("b.poly");\nb.poly: include!("a.poly");',
        "fixed": 'a.poly: include!("shared.poly");\n'
        'b.poly: include!("shared.poly");   // keep the graph one-directional',
        "tip": "Includes are spliced at item position and are not de-duplicated.",
    },
    "E006": {
        "title": "missing include file",
        "meaning": "The path in include! does not resolve from the including file.",
        "wrong": 'include!("maths.poly");  // file is maths/ops.poly',
        "fixed": 'include!("maths/ops.poly");',
        "tip": "Paths are relative to the file that contains the include!.",
    },
    "E007": {
        "title": "unsupported native pattern",
        "meaning": (
            "The native backend cannot lower this pattern, for example a Box "
            "pattern in a match arm."
        ),
        "wrong": "match x { Box(v) => v, _ => 0 }",
        "fixed": "match x { Some(v) => v, None => 0 }",
        "tip": "Rewrite the pattern, or use the Python backend for that program.",
    },
    "E008": {
        "title": "invalid integer literal",
        "meaning": "The literal has a malformed digit, separator or suffix.",
        "wrong": "let x = 1__000;",
        "fixed": "let x = 1_000;",
        "tip": "Separators go between digits, never next to each other.",
    },
    "E009": {
        "title": "ownership violation",
        "meaning": (
            "An owned value (String, Vec, struct or enum) was moved, dropped, or "
            "borrowed: it is used after a move, used or released after drop(x), "
            "dropped twice, or moved/assigned while a borrow on it is still live. "
            "Integers, floats, bool, char and references are copied, so this "
            "never applies to them."
        ),
        "wrong": "fn take(s: String) -> i64 { s.len() as i64 }\n"
        "fn main() -> i64 {\n"
        '    let text = String::from("hi");\n'
        "    take(text);\n"
        '    println!("{}", text);\n'
        "    0\n"
        "}",
        "fixed": "fn take(s: String) -> i64 { s.len() as i64 }\n"
        "fn main() -> i64 {\n"
        '    let text = String::from("hi");\n'
        "    take(text.clone());\n"
        '    println!("{}", text);\n'
        "    0\n"
        "}",
        "tip": (
            "The message prints both lines: where the value moved, was dropped, "
            "or got borrowed, and where it was used again."
        ),
    },
    "E011": {
        "title": "private across an import",
        "meaning": (
            "A declaration in another `.poly` file was used without `pub`. "
            "Visibility is checked at the import boundary; inside its own file "
            "a private function is callable as usual."
        ),
        "wrong": "// utils.poly\nfn secret() -> i64 { 1 }\n"
        "// main.poly\nimport utils;\nfn main() -> i64 { secret() }",
        "fixed": "// utils.poly\npub fn secret() -> i64 { 1 }\n"
        "// main.poly\nimport utils;\nfn main() -> i64 { secret() }",
        "tip": (
            "Mark the declaration `pub`, or call it from inside the file that "
            "declares it."
        ),
    },
    "E010": {
        "title": "lock-order inversion",
        "meaning": (
            "Functions and structs can declare `#[lock(rank = N)]`. A function "
            "may only call functions of the same or a lower rank; calling a "
            "higher rank while holding a lower one can deadlock."
        ),
        "wrong": "#[lock(rank = 1)]\n"
        "fn outer() -> i64 { inner() }\n"
        "#[lock(rank = 2)]\n"
        "fn inner() -> i64 { 1 }",
        "fixed": "#[lock(rank = 2)]\n"
        "fn outer() -> i64 { inner() }\n"
        "#[lock(rank = 1)]\n"
        "fn inner() -> i64 { 1 }",
        "tip": "Rank 1 is acquired last; give the callee a lower rank than the caller.",
    },
    "E013": {
        "title": "not available on the wasm backend",
        "meaning": (
            "The WASM module is a compute island: it imports only four printing "
            "functions and has no file system, sockets, process state, clock or "
            "randomness. A call that needs any of those cannot run there."
        ),
        "wrong": 'fn main() -> i64 { fs::read("data.txt") }',
        "fixed": (
            "// run this part on the Python or native backend, or pass the "
            "bytes in\nfn main() -> i64 { 0 }"
        ),
        "tip": "Move host I/O outside the WASM module and pass data through arguments.",
    },
    "E017": {
        "title": "units of measure do not match",
        "meaning": (
            "A unit is part of the type: `+`, `-`, `%`, comparison and `as` only "
            "accept operands whose dimensions agree, and a scale difference needs "
            "an explicit conversion."
        ),
        "wrong": "fn main() { let d: f64<m> = 2.0 m; let t: f64<s> = 3.0 s; let v = d + t; }",
        "fixed": "fn main() { let d: f64<m> = 2.0 m; let t: f64<s> = 3.0 s; let v = d / t; }",
        "tip": "Convert with `as` before combining different units, for example `d as f64<s>`.",
    },
    "E016": {
        "title": "record update names an unknown field",
        "meaning": (
            "`with` builds a new value from a base record and overwrites the named "
            "fields, so every name must exist on the base type."
        ),
        "wrong": "struct P { x: i64 }\nfn main() { let p = P { x: 1 }; let q = p with { y: 2 }; }",
        "fixed": "struct P { x: i64, y: i64 }\nfn main() { let p = P { x: 1, y: 0 }; let q = p with { y: 2 }; }",
        "tip": "Use a field the base type declares, or add it to the struct first.",
    },
    "E015": {
        "title": "trailing block has no callable parameter",
        "meaning": (
            "A trailing block is passed as the last argument, so the final parameter "
            "of the callee must be a callable (a closure or a method reference)."
        ),
        "wrong": 'fn twice(n: i64) -> i64 { n * 2 }\nfn main() { println!("{}", twice { 3 }); }',
        "fixed": 'fn apply(n: i64, f: |i64| -> i64) -> i64 { f(n) }\nfn main() { println!("{}", apply(3) { |x| x * 2 }); }',
        "tip": "Pass the closure where the signature declares it, or add the parameter the call needs.",
    },
    "E014": {
        "title": "a `guard` must exit the scope, or `?.` needs an `Option`",
        "meaning": (
            "A `guard` statement must leave the enclosing scope when its condition "
            "fails; otherwise execution falls through to the code that expects the "
            "checked value. The same code is used when `?.` is applied to a value "
            "that is not an `Option`: a chain steps through an `Option`, so a plain "
            "value has nothing to step through."
        ),
        "wrong": 'fn main(o: Option<i64>) -> i64 { guard let v = o else { println!("none"); }; v }',
        "fixed": "fn main(o: Option<i64>) -> i64 { guard let v = o else { return 0 }; v }",
        "tip": (
            "Write `return`, `break`, `continue` or `panic!` as the last step of the "
            "else block; for `?.`, write `.` on a plain value, or wrap it in "
            "`Option::Some(value)`."
        ),
    },
    "E012": {
        "title": "ambiguous import",
        "meaning": (
            "Two imported files both export the same `pub` name, so an unqualified "
            "use cannot pick one. Each imported file has its own name space."
        ),
        "wrong": "// a.poly: pub fn parse() -> i64 { 1 }\n"
        "// b.poly: pub fn parse() -> i64 { 2 }\n"
        "import a;\nimport b;\nfn main() -> i64 { parse() }",
        "fixed": "import a;\nimport b;\nfn main() -> i64 { a::parse() }",
        "tip": "Qualify the call with the file stem: `a::parse`.",
    },
    "E018": {
        "title": "a collectable value would borrow from linear memory",
        "meaning": (
            "SPEC 16 splits memory in two: the borrow-checked linear region and "
            "the collected region behind `Gc<T>`. A collected object may own "
            "another collected object, but it may not borrow from the linear "
            "region, because the borrow ends on a path the collector cannot see."
        ),
        "wrong": "struct Node { next: &i64 }\n"
        "fn main() -> i64 { let g: Gc<Node> = Gc::new(Node { next: &1 }); 0 }",
        "fixed": "struct Node { next: Gc<Node> }\n"
        "fn main() -> i64 {\n"
        "    let g: Gc<Node> = Gc::new(Node { next: Gc::new(Node { next: Gc::new(1) }) });\n"
        "    0\n"
        "}",
        "tip": (
            "Store an owned `Gc<T>` in a collected field; keep the borrow in a "
            "local binding for the call that needs it."
        ),
    },
    "E019": {
        "title": "read of an uninitialized binding",
        "meaning": (
            "A `let` without a value starts uninitialized. The checker follows "
            "each path: an `if` without an `else`, a loop body that may not run, "
            "or a branch that leaves early can still reach the read without an "
            "assignment, so the read is an error instead of a wrong runtime value."
        ),
        "wrong": "fn main() -> i64 {\n"
        "    let mut x: i64;\n"
        "    if false { x = 1; }\n"
        "    x\n"
        "}",
        "fixed": "fn main() -> i64 { let mut x: i64 = 0; x }",
        "tip": (
            "Initialize the binding where it is declared, or assign it on every "
            "path that reaches the read."
        ),
    },
}


def _lowering_diff(args: argparse.Namespace, paths: list[str]) -> int:
    """Three-way report: reference tree against both lane seams."""
    from api import lowering_diff

    if len(paths) != 1:
        print(
            "error: `lowering diff` takes one file: polyglot lowering diff main.poly",
            file=sys.stderr,
        )
        return 2
    allowlist = getattr(args, "allowlist", None)
    lanes = tuple(getattr(args, "lane", None) or lowering_diff.LANES)
    unknown = [lane for lane in lanes if lane not in lowering_diff.LANES]
    if unknown:
        print(
            f"error: `lowering diff` reads the observer lanes {', '.join(lowering_diff.LANES)}; "
            f"{', '.join(unknown)} belong to `lowering emit`",
            file=sys.stderr,
        )
        return 2
    report = lowering_diff.diff(
        paths[0],
        allowlist=Path(allowlist) if allowlist else None,
        lanes=lanes,
    )
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "path": report.path,
                    "lanes": list(lanes),
                    "rows": [row.as_dict() for row in report.rows],
                    "drift": len(report.drifts),
                    "expected": [
                        row.feature for row in report.rows if row.verdict == "expected"
                    ],
                },
                indent=2,
            )
        )
    else:
        for line in lowering_diff.format_report(report, lanes=lanes):
            print(line)
    if getattr(args, "emit_record", False) and report.drifts:
        print()
        print(lowering_diff.bug_record_text(report))
    failing = report.drifts or (
        getattr(args, "strict", False)
        and any(row.verdict == "expected" for row in report.rows)
    )
    return 1 if failing else 0


def _lowering_emit(args: argparse.Namespace, paths: list[str]) -> int:
    """Emit code for one lane from the shared lowering IR.

    The lane is named, never guessed: a program is lowered once and each target
    prints its own text, or refuses with E002 and says which node it cannot
    spell. `--out` writes the text to a file; without it the text is stdout.
    """
    from compiler.lowering import driver
    from compiler.lowering.codegen.base import NotLowered

    if len(paths) != 1:
        print(
            "error: `lowering emit` takes one file: polyglot lowering emit main.poly --lane c99",
            file=sys.stderr,
        )
        return 2
    lane = (getattr(args, "lane", None) or ["python"])[-1]
    if lane not in driver.LANE_CLASSES:
        print(
            f"error: unknown lane {lane!r}; known lanes: {', '.join(sorted(driver.LANE_CLASSES))}",
            file=sys.stderr,
        )
        return 2
    path = Path(paths[0])
    source = path.read_text(encoding="utf-8")
    module = driver.lower_text(source)
    try:
        text = driver.emit(module, lane, source_name=path.name)
    except NotLowered as error:
        print(f"error[E002]: {error}", file=sys.stderr)
        gaps = driver.gaps(module)
        if gaps:
            print(
                "note: the shared IR still has holes here: "
                + ", ".join(f"{name}({count})" for name, count in gaps.items()),
                file=sys.stderr,
            )
        return 1
    out = getattr(args, "out", None)
    if out:
        Path(out).write_text(text, encoding="utf-8")
        print(f"wrote {out} ({len(text.splitlines())} lines, lane {lane})")
        return 0
    sys.stdout.write(text)
    return 0


def _lowering_lanes(args: argparse.Namespace) -> int:
    """Print what each lane can emit, before anybody runs one."""
    from compiler.lowering import driver

    if getattr(args, "json", False):
        print(
            json.dumps(
                {name: driver.capabilities(name) for name in driver.LANE_CLASSES},
                indent=2,
            )
        )
        return 0
    for name in sorted(driver.LANE_CLASSES):
        print(f"{name}:")
        for feature, sentence in driver.capabilities(name).items():
            print(f"  {feature:12s} {sentence}")
        print()
    return 0


def _lowering_gaps(args: argparse.Namespace, paths: list[str]) -> int:
    """Report the nodes the shared IR does not model yet, by AST class name."""
    from compiler.lowering import driver

    if len(paths) != 1:
        print("error: `lowering gaps` takes one file", file=sys.stderr)
        return 2
    module = driver.lower_text(Path(paths[0]).read_text(encoding="utf-8"))
    gaps = driver.gaps(module)
    if getattr(args, "json", False):
        print(json.dumps(gaps, indent=2, sort_keys=True))
        return 0
    if not gaps:
        print("no gaps: every node in this program has an IR home")
        return 0
    for name, count in gaps.items():
        print(f"{count:5d}  {name}")
    return 0


def cmd_lowering(args: argparse.Namespace) -> int:
    """Print the canonical lowering tree — an observer, not a code source.

    `polyglot lowering diff <file>` shares this command because it answers the
    next question about the same tree; the positional list is read here rather
    than through a second parser so `lowering <file>` keeps working.
    """
    from api import lowering

    paths: list[str] = list(getattr(args, "path", []) or [])
    if paths and paths[0] == "diff":
        return _lowering_diff(args, paths[1:])
    if paths and paths[0] == "emit":
        return _lowering_emit(args, paths[1:])
    if paths and paths[0] == "lanes":
        return _lowering_lanes(args)
    if paths and paths[0] == "gaps":
        return _lowering_gaps(args, paths[1:])
    if len(paths) != 1:
        print(
            "error: name one file, or `diff <file>`: polyglot lowering main.poly",
            file=sys.stderr,
        )
        return 2
    program = _load_program(paths[0])
    tree = lowering.lower_program(program)
    if getattr(args, "summary", False):
        counts = lowering.summary(tree)
        if getattr(args, "json", False):
            print(json.dumps(counts, indent=2, sort_keys=True))
            return 0
        for kind, count in counts.items():
            print(f"{count:5d}  {kind}")
        return 0
    if getattr(args, "json", False):
        print(json.dumps(tree, indent=2, ensure_ascii=False, sort_keys=False))
        return 0
    for line in lowering.render(tree):
        print(line)
    return 0


def cmd_symbols(args: argparse.Namespace) -> int:
    """Print the mangled-name table for imported modules."""
    program = _load_program(args.path)
    table = getattr(program, "symbols", {}) or {}
    if getattr(args, "json", False):
        print(json.dumps(table, indent=2, sort_keys=True))
        return 0
    if not table:
        print("no imported symbols")
        return 0
    for mangled in sorted(table):
        print(f"{mangled} -> {table[mangled]}")
    return 0


def _lang_of(args: argparse.Namespace) -> str:
    """Resolve `--lang`, then POLYGLOT_LANG, then the shipped default.

    An unknown name raises :class:`api.i18n.I18nError`; the command that owns
    the flag turns that into exit 2 with the available catalogs listed.
    """
    from api.i18n import resolve_lang

    return resolve_lang(getattr(args, "lang", None))


_BUILT_PARSER: argparse.ArgumentParser | None = None
_SUBCOMMAND_PARSERS: dict[str, argparse.ArgumentParser] = {}


def cmd_help(args: argparse.Namespace) -> int:
    """Print the root help or one subcommand's help (`polyglot help run`)."""
    topic = getattr(args, "topic", None)
    if not topic:
        if _BUILT_PARSER is not None:
            _BUILT_PARSER.print_help()
        return 0
    sub = _SUBCOMMAND_PARSERS.get(topic)
    if sub is None:
        print(f"error: unknown command '{topic}'", file=sys.stderr)
        return 2
    sub.print_help()
    return 0


def cmd_reproduce(args: argparse.Namespace) -> int:
    """Write a minimal repro file for one error code."""
    code = (getattr(args, "code", None) or "").upper()
    if not code:
        print("error: reproduce needs an error code such as E009", file=sys.stderr)
        return 2
    entry = _ERROR_EXPLAINERS.get(code)
    if entry is None:
        print(f"error: unknown code '{code}'", file=sys.stderr)
        return 1
    snippet = entry.get("wrong", "")
    if not snippet.endswith("\n"):
        snippet += "\n"
    out = Path(getattr(args, "out", None) or f"repro_{code}.poly")
    out.write_text(
        f"// Minimal repro for {code}: {entry['title']}\n" + snippet, encoding="utf-8"
    )
    print(f"wrote {out}")
    return 0


def cmd_diagnostics(args: argparse.Namespace) -> int:
    """Aggregate recorded diagnostics (codes and files)."""
    from api.diag_tools import diagnostic_stats

    stats = diagnostic_stats(getattr(args, "log", None))
    if getattr(args, "json", False):
        print(json.dumps(stats))
        return 0
    if stats["total"] == 0:
        print("diagnostics: no recorded history")
        print("set POLYGLOT_DIAG_LOG=<file.jsonl> to record diagnostics")
        return 0
    print(f"diagnostics: {stats['total']} recorded")
    print("by code:")
    for code, count in stats["codes"]:
        print(f"  {code}: {count}")
    print("by file:")
    for name, count in stats["files"][:20]:
        print(f"  {name}: {count}")
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    """Scaffold a starter in an existing directory."""
    target = Path(getattr(args, "path", None) or ".")
    if (target / "main.poly").exists():
        print(f"error: '{target}' already has main.poly", file=sys.stderr)
        return 1
    target.mkdir(parents=True, exist_ok=True)
    name = target.resolve().name
    template = getattr(args, "template", None) or "hello"
    body = _TEMPLATES.get(template, _STARTER_MAIN)
    (target / "main.poly").write_text(body.replace("{name}", name), encoding="utf-8")
    if not getattr(args, "minimal", False):
        (target / "README.md").write_text(
            _STARTER_README.replace("{name}", name), encoding="utf-8"
        )
        (target / ".gitignore").write_text("build/\n__pycache__/\n", encoding="utf-8")
        (target / "polyglot.toml").write_text(
            f'[project]\nname = "{name}"\n', encoding="utf-8"
        )
    print(f"Initialized {target}")
    print("Next:")
    print("  polyglot run main.poly")
    return 0


def cmd_clean(args: argparse.Namespace) -> int:
    """Remove local build cache and temporary test trees."""
    targets = [Path("build/cache"), Path("build/pytest-tmp"), Path(".pytest_cache")]
    removed = 0
    for path in targets:
        if not path.exists():
            continue
        if getattr(args, "dry_run", False):
            print(f"would remove {path}")
            removed += 1
            continue
        shutil.rmtree(path, ignore_errors=True)
        print(f"removed {path}")
        removed += 1
    if removed == 0:
        print("clean: nothing to remove")
    return 0


def cmd_shell_completions(args: argparse.Namespace) -> int:
    """Print a completion script for the named shell."""
    shell = getattr(args, "shell", "bash")
    commands = (
        "run check build new init explain doc docs doctor cache clean "
        "fmt lint parity bench profile version help reproduce diagnostics"
    )
    if shell == "bash":
        print(
            "_polyglot_complete() {\n"
            '  local cur="${COMP_WORDS[COMP_CWORD]}"\n'
            f'  COMPREPLY=($(compgen -W "{commands}" -- "$cur"))\n'
            "}\ncomplete -F _polyglot_complete polyglot"
        )
    elif shell == "zsh":
        print(
            "#compdef polyglot\n_arguments '1:command:("
            + " ".join(commands.split())
            + ")'"
        )
    elif shell == "fish":
        for cmd in commands.split():
            print(f"complete -c polyglot -n '__fish_use_subcommand' -a {cmd}")
    else:
        print(
            "Register-ArgumentCompleter -Native -CommandName polyglot "
            "-ScriptBlock { param($wordToComplete) @('"
            + "','".join(commands.split())
            + '\') | Where-Object { $_ -like "$wordToComplete*" } }'
        )
    return 0


def cmd_self_update(args: argparse.Namespace) -> int:
    """Explain how to update the installed package or binary."""
    print("polyglot self-update does not replace files automatically.")
    print("pip:  pip install -U polyglot-lang")
    print("uv:   uv add polyglot-lang@latest")
    print("binary distribution: download the new release for this platform")
    return 0


def cmd_version(args: argparse.Namespace) -> int:
    """Print version and environment information."""
    if getattr(args, "json", False):
        import sys as _sys

        print(
            json.dumps(
                {
                    "name": "polyglot-lang",
                    "version": "0.5.0",
                    "python": _sys.version.split()[0],
                    "tools": {
                        tool: shutil.which(tool)
                        for tool in ("cargo", "rustc", "zig", "cc", "wasmtime")
                    },
                }
            )
        )
    else:
        print("polyglot-lang 0.5.0")
    return 0


def cmd_man(args: argparse.Namespace) -> int:
    """Print a small man page (troff) for polyglot."""
    print(
        '.TH POLYGLOT 1 "2026" "polyglot 0.5.0" "User Commands"\n'
        ".SH NAME\npolyglot \\- compile and run Polyglot programs\n"
        ".SH SYNOPSIS\n.B polyglot\n[OPTIONS] COMMAND [ARGS]\n"
        ".SH DESCRIPTION\nPolyglot is a small language with Python and native backends.\n"
        ".SH COMMANDS\nrun, check, build, new, init, explain, doc, doctor, cache, "
        "clean, fmt, lint, parity, bench, profile, help, reproduce, diagnostics\n"
        ".SH SEE ALSO\ndocs/cli.md\n"
    )
    return 0


def cmd_explain(args: argparse.Namespace) -> int:
    """Print a short fix-oriented explanation for an error code."""
    if getattr(args, "search", None):
        term = str(args.search).lower()
        matches = [
            f"{key}: {entry['title']}"
            for key, entry in _ERROR_EXPLAINERS.items()
            if term
            in " ".join(
                [
                    key,
                    entry.get("title", ""),
                    entry.get("meaning", ""),
                    entry.get("wrong", ""),
                    entry.get("fixed", ""),
                    entry.get("tip", ""),
                ]
            ).lower()
        ]
        if not matches:
            print(f"error: no error code mentions '{args.search}'", file=sys.stderr)
            return 1
        for line in matches:
            print(line)
        return 0
    if getattr(args, "examples", False):
        code = args.code.upper() if args.code else None
        if code is None:
            print("error: --examples needs a code", file=sys.stderr)
            return 2
        root = Path(__file__).resolve().parent.parent
        found = 0
        for rel in ("docs/bug-records.md", "NOTES.md", "docs/error-codes.md"):
            path = root / rel
            if not path.is_file():
                continue
            for number, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), 1
            ):
                if re.search(rf"\b{re.escape(code)}\b", line):
                    print(f"{rel}:{number}: {line.strip()[:200]}")
                    found += 1
                    if found >= 40:
                        break
            if found >= 40:
                break
        if found == 0:
            print(f"no recorded examples for {code}")
        return 0
    if getattr(args, "example", False):
        code = args.code.upper() if args.code else None
        if code is None:
            print("error: --example needs a code", file=sys.stderr)
            return 2
        entry = _ERROR_EXPLAINERS.get(code)
        if entry is None:
            print(f"error: unknown code '{code}'", file=sys.stderr)
            return 1
        mult = code in {"E005", "E006", "E011", "E012"}
        command = code in {"E003", "E004"}
        lines = [f"{code}: {entry['title']} — snippet", "", "wrong:"]
        lines.extend(f"  {line}" for line in entry["wrong"].splitlines())
        lines.append("fixed:")
        lines.extend(f"  {line}" for line in entry["fixed"].splitlines())
        lines.append("")
        if mult:
            lines.append(
                "This snippet spans more than one file; the comment lines name "
                "the files it belongs to."
            )
        elif command:
            lines.append(
                "This snippet is a command line, not a program: it reproduces the "
                "code only when run against a file with the named shape."
            )
        else:
            lines.append(
                "The snippet is the fragment the diagnostic quotes, not a whole "
                "program; wrap it in the declarations it mentions."
            )
        for line in lines:
            print(line)
        return 0
    if getattr(args, "wiki", False):
        from api.error_wiki import write as write_wiki

        out = Path(args.out or "docs/error-codes.html")
        write_wiki(out, _ERROR_EXPLAINERS)
        print(f"wrote {out}")
        return 0
    code = args.code.upper() if args.code else None
    from api.i18n import I18nError, is_english, label, translated_explainer

    try:
        lang = _lang_of(args)
    except I18nError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    if getattr(args, "json", False):
        if code is None:
            payload = {
                "codes": [
                    {
                        "code": key,
                        "title": (
                            entry["title"]
                            if is_english(lang)
                            else translated_explainer(lang, key, entry)["title"]
                        ),
                    }
                    for key, entry in _ERROR_EXPLAINERS.items()
                ]
            }
            print(json.dumps(payload))
            return 0
        entry = _ERROR_EXPLAINERS.get(code)
        if entry is None:
            print(json.dumps({"error": f"unknown code '{code}'"}))
            return 1
        if not is_english(lang):
            try:
                entry = translated_explainer(lang, code, entry)
            except I18nError as error:
                print(json.dumps({"error": str(error)}))
                return 2
        print(
            json.dumps(
                {
                    "code": code,
                    "lang": lang,
                    "title": entry["title"],
                    "meaning": entry["meaning"],
                    "wrong": entry["wrong"],
                    "fixed": entry["fixed"],
                    "tip": entry["tip"],
                    "partial": not is_english(lang),
                }
            )
        )
        return 0
    if code is None:
        print(label(lang, "codes"))
        for key, entry in _ERROR_EXPLAINERS.items():
            title = entry["title"]
            if not is_english(lang):
                title = translated_explainer(lang, key, entry)["title"]
            print(f"  {key}  {title}")
        print()
        print(f"  {label(lang, 'hint')}")
        return 0
    entry = _ERROR_EXPLAINERS.get(code)
    if entry is not None and not is_english(lang):
        from api.i18n import I18nError

        try:
            entry = translated_explainer(lang, code, entry)
        except I18nError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
    if entry is None:
        print(f"error: unknown code '{code}'", file=sys.stderr)
        print("known codes: " + ", ".join(_ERROR_EXPLAINERS), file=sys.stderr)
        return 1
    print(f"{code}: {entry['title']}")
    print()
    print(f"  {label(lang, 'meaning')} {entry['meaning']}")
    print()
    print(f"  {label(lang, 'wrong')}")
    for line in entry["wrong"].splitlines():
        print(f"    {line}")
    print(f"  {label(lang, 'fixed')}")
    for line in entry["fixed"].splitlines():
        print(f"    {line}")
    print()
    print(f"  {label(lang, 'tip')} {entry['tip']}")
    if not is_english(lang):
        print()
        print(f"  {label(lang, 'partial')}")
    return 0


def cmd_doc(args: argparse.Namespace) -> int:
    """Point at the manual page for a topic: a code, a clause, or a heading.

    The three kinds share one entry point because the reader does not
    distinguish them either: `polyglot doc E003`, `polyglot doc 14.6` and
    `polyglot doc guard` are the same question — "where is this written down?"
    """
    from api import manual
    from api.i18n import I18nError, is_english, label, translated_explainer

    root = Path(__file__).resolve().parent.parent
    if getattr(args, "stdlib", False):
        from api.stdlib_docs import generate

        out_dir = Path(args.out) if getattr(args, "out", None) else None
        written = generate(out_dir)
        print(f"wrote {len(written)} stdlib docs")
        return 0
    topic = (getattr(args, "topic", None) or "").strip()
    if not topic:
        print(
            "error: name a topic: an error code (E003), a SPEC clause (14.6), "
            "or a word from the manual",
            file=sys.stderr,
        )
        return 2
    try:
        lang = _lang_of(args)
    except I18nError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    kind = manual.kind_of(topic)

    if kind == "code":
        code = topic.upper()
        entry = _ERROR_EXPLAINERS.get(code)
        if entry is None:
            print(f"error: unknown code '{code}'", file=sys.stderr)
            print("known codes: " + ", ".join(_ERROR_EXPLAINERS), file=sys.stderr)
            return 1
        if not is_english(lang):
            try:
                entry = translated_explainer(lang, code, entry)
            except I18nError as error:
                print(f"error: {error}", file=sys.stderr)
                return 2
        if getattr(args, "json", False):
            print(
                json.dumps(
                    {
                        "topic": topic,
                        "kind": "code",
                        "code": code,
                        "lang": lang,
                        "title": entry["title"],
                        "meaning": entry["meaning"],
                        "tip": entry["tip"],
                        "page": "docs/error-codes.md",
                    }
                )
            )
            return 0
        print(f"{code}  {entry['title']}")
        print()
        print(f"  {label(lang, 'meaning')} {entry['meaning']}")
        print(f"  {label(lang, 'tip')} {entry['tip']}")
        print()
        print(f"  see: docs/error-codes.md — polyglot explain {code} --example")
        return 0

    if kind == "clause":
        section = manual.clause(root, topic)
        if section is None:
            print(f"error: SPECIFICATION.md has no clause {topic}", file=sys.stderr)
            print(
                "  headings look like 14.6; polyglot doc 14 lists 14.x", file=sys.stderr
            )
            return 1
        body = (
            section.body if getattr(args, "full", False) else section.body[: args.lines]
        )
        if getattr(args, "json", False):
            print(
                json.dumps(
                    {
                        "topic": topic,
                        "kind": "clause",
                        "number": section.number,
                        "heading": section.heading,
                        "path": section.path,
                        "line": section.line,
                        "body": body,
                        "truncated": body != section.body,
                    }
                )
            )
            return 0
        print(f"{section.heading}  ({section.path}:{section.line})")
        print()
        for line in body:
            print(f"  {line}".rstrip())
        if body != section.body:
            print()
            print(
                f"  … {len(section.body) - len(body)} more line(s); --full prints all"
            )
        return 0

    matches = manual.search(topic, root, limit=args.limit)
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "topic": topic,
                    "kind": "text",
                    "matches": [
                        {
                            "path": match.path,
                            "line": match.line,
                            "heading": match.heading,
                            "text": match.text,
                        }
                        for match in matches
                    ],
                }
            )
        )
        return 0
    if not matches:
        print(f"error: nothing in the manual mentions '{topic}'", file=sys.stderr)
        print(
            "  polyglot docs lists the pages; polyglot explain lists the codes",
            file=sys.stderr,
        )
        return 1
    print(f"{len(matches)} match(es) for '{topic}':")
    print()
    for match in matches:
        print(match.render())
    if len(matches) >= args.limit:
        print()
        print(f"  (capped at {args.limit}; --limit raises it)")
    return 0


_COMMAND_GROUPS = """\
Core:
  new          Create a starter project
  run          Compile and execute a file
  check        Parse, translate and check without running
  doctor       Check that the toolchain and environment are ready

Tools:
  build        Compile a file to an artifact (`compile` is the compatibility form)
  fmt          Format .poly source files (conservative Tier 1 formatter)
  lint         Report dead code and inline suggestions
  fix          Apply the compiler's fix hint (never a guess)
  explain      Explain an error code with a wrong/right example
  why          Explain a diagnostic or a typed binding
  doc          Look up an error code, SPEC clause or word in the docs
  docs         Browse, serve or generate the documentation
  test         Generate boundary cases or coverage for a file
  profile      Profile main() and its callees
  graph        Print the call graph
  diff         Compare two files by declaration shape
  parity       Compare backends on one file
  debug        Step through a program with breakpoints
  repl         Interactive prompt (`:type expr` shows a type)
  tour         Run the five-minute tour from docs/tour.md
  migrate      Migrate a file between language versions
  rename       Lexical cross-file rename
  refactor     Safe extraction suggestions
  hoist        Suggest loop-invariant let hoists

Backends and exports:
  exec         Compile and execute with JSON metadata
  export       Write Python/C99/Zig bindings for the pub surface
  ffi          Check the FFI export surface
  window       Open a std:gui App in a native OS window
  visualizer   Serve the AST/monomorphization web UI (alias: gui)
  lowering     Observe or emit the shared IR
  symbols      List imported symbols and their source names
  workspace    List or check polyglot.toml workspace members
  bench        Run the benchmark workloads

Experimental and maintenance:
  lsp          Start the language server
  telemetry    Show session telemetry (aliases: timings, cache, hotpatch)
  game         Run the bundled game demo
  upgrade      Check the package index for a newer version
  limits       List the project's known, documented limitations

Naming: `doc` looks up a topic; `docs` serves or generates the manual.
`window` opens a GUI app; `visualizer`/`gui` opens the AST web UI.
`build` produces an artifact; `compile` is the compatibility entry used by
`api.executor`.
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="polyglot",
        description=(
            "Compile and run a Rust-like language with two backends: "
            "a Python transpiler (no native dependencies) and a native "
            "PyO3/Rust extension backend (requires a Rust toolchain)."
        ),
        epilog=(
            "Command groups:\n\n" + _COMMAND_GROUPS + "\nExamples:\n"
            "  polyglot run hello.poly\n"
            "  polyglot run hello.poly --backend native\n"
            "  polyglot build hello.poly --out-dir out/\n"
            "  polyglot check hello.poly\n"
            "  polyglot doctor\n"
            "\nFirst time? Run `polyglot doctor`."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--cfg",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Configuration value for #[cfg(...)] and cfg!(...); repeatable",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        dest="global_quiet",
        help="Suppress non-error output",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        dest="global_verbose",
        help="Print debug detail",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        dest="global_no_color",
        help="Disable colour (also NO_COLOR)",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        dest="global_debug",
        help="Enable internal debug logging and full tracebacks",
    )
    parser.add_argument(
        "--disable-telemetry",
        action="store_true",
        dest="global_disable_telemetry",
        help="Disable session telemetry collection",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="global_json",
        help="Request JSON output where supported",
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    run_p = sub.add_parser(
        "run",
        aliases=["r"],
        help="Compile and execute a file",
        description=(
            "Compile a .poly file and execute it. Prints the result of "
            "main() when it returns a value."
        ),
        epilog=(
            "Examples:\n"
            "  polyglot run hello.poly\n"
            "  polyglot run hello.poly --backend native"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    run_p.add_argument("file", nargs="?", help="Path to the .poly file")
    run_p.add_argument(
        "--stdin", action="store_true", help="Read the program from standard input"
    )
    run_p.add_argument(
        "--eval",
        default=None,
        metavar="CODE",
        help="Run one inline statement or expression",
    )
    run_p.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Stop the program after SECONDS (POSIX)",
    )
    run_p.add_argument(
        "--memory-limit",
        type=int,
        default=None,
        dest="memory_limit",
        metavar="MB",
        help="Limit the address space to MB megabytes",
    )
    run_p.add_argument(
        "--lang",
        default=None,
        help=(
            "Language for the printed diagnostic (see i18n/*.yaml; default en, "
            "override with POLYGLOT_LANG or --lang zh-Hant)"
        ),
    )

    run_p.add_argument(
        "--backend",
        # `bytecode` is phase 1 of the seventh backend: it runs the subset it
        # models and refuses the rest at compile time.
        choices=["python", "native", "wasm", "jit", "zig", "c99", "bytecode"],
        default="python",
        help=(
            "Backend to use (default: python). `jit` emits AArch64 machine "
            "code directly and requires macOS on Apple Silicon; `c99` emits a C "
            "translation unit and needs a C compiler on PATH."
        ),
    )
    run_p.add_argument(
        "--target-width",
        type=int,
        dest="target_width",
        default=None,
        help="Simulate a 32- or 64-bit usize/isize target (Python backend only)",
    )
    run_p.add_argument(
        "--verbose", action="store_true", help="Print full tracebacks on error"
    )
    _add_error_format(run_p)
    run_p.add_argument(
        "--watch",
        action="store_true",
        help="Re-run the program whenever the file changes (Ctrl-C to stop)",
    )
    run_p.add_argument(
        "--benchmark",
        action="store_true",
        help="Run main() N times with --rounds and print min/median/max wall time.",
    )
    run_p.add_argument(
        "--rounds",
        type=int,
        default=5,
        metavar="N",
        help="Runs for --benchmark (default: 5)",
    )
    run_p.add_argument(
        "--coverage",
        action="store_true",
        help="Run main() once and report which declared functions it reached.",
    )
    run_p.add_argument(
        "--time",
        "--stats",
        dest="time",
        action="store_true",
        help="Print load/compile/run timings to stderr",
    )
    run_p.add_argument(
        "--interval",
        type=float,
        default=0.25,
        metavar="SECONDS",
        help="Polling interval for --watch (default: 0.25)",
    )
    run_p.set_defaults(func=cmd_run)

    new_p = sub.add_parser(
        "new",
        help="Create a starter project",
        description=(
            "Create a directory with a runnable main.poly and a short README. "
            "The generated project runs immediately with `polyglot run main.poly`."
        ),
        epilog=(
            "Examples:\n  polyglot new myapp\n  cd myapp && polyglot run main.poly"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    new_p.add_argument(
        "name", nargs="?", help="Directory to create for the new project"
    )
    new_p.add_argument(
        "--list-templates",
        action="store_true",
        dest="list_templates",
        help="List the available starter templates and exit",
    )
    new_p.add_argument(
        "--template",
        choices=tuple(_TEMPLATES) + ("starter",),
        default="starter",
        help="Which main.poly to write (default hello; `starter` is the tutorial program)",
    )
    new_p.add_argument(
        "--workspace",
        action="store_true",
        help=(
            "Write a polyglot.toml workspace with core/ and app/ members instead "
            "of a single main.poly"
        ),
    )
    new_p.add_argument(
        "--minimal",
        action="store_true",
        help="Write only main.poly; omit README.md.",
    )
    new_p.add_argument(
        "--tutorial",
        action="store_true",
        help=(
            "Also write TUTORIAL.md and exercises/cast.poly. main.poly stays "
            "runnable; the exercise is broken on purpose and the tutorial says "
            "which line and what to do."
        ),
    )
    new_p.set_defaults(func=cmd_new)

    workspace_p = sub.add_parser(
        "workspace",
        help="List or check the members of a polyglot.toml workspace",
        description=(
            "Read polyglot.toml in the current directory (or --root) and act on "
            "the members it names. `list` prints each member and its entry file; "
            "`check` translates every entry and reports per member."
        ),
        epilog=(
            "Examples:\n  polyglot new myws --workspace\n"
            "  cd myws && polyglot workspace check"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    workspace_p.add_argument("action", choices=("list", "check"))
    workspace_p.add_argument(
        "--root",
        default=".",
        help="Directory holding polyglot.toml (default: the current directory)",
    )
    workspace_p.set_defaults(func=cmd_workspace)

    explain_p = sub.add_parser(
        "explain",
        help="Explain an error code with a wrong/right example",
        description=(
            "Print what a stable error code means and how to fix it. "
            "Omit the code to list every code."
        ),
        epilog=("Examples:\n  polyglot explain\n  polyglot explain E001"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    explain_p.add_argument(
        "code",
        nargs="?",
        default=None,
        help="Error code such as E001 (omit to list all codes)",
    )
    explain_p.add_argument(
        "--lang",
        default=None,
        help=(
            "Message language (see i18n/*.yaml; default en, override with "
            "POLYGLOT_LANG or --lang zh-Hant)"
        ),
    )
    explain_p.add_argument(
        "--example",
        action="store_true",
        help="Print the recorded wrong/fixed snippet only",
    )
    explain_p.add_argument(
        "--search",
        default=None,
        metavar="TERM",
        help="Search error codes and explanations for TERM",
    )
    explain_p.add_argument(
        "--examples",
        action="store_true",
        help="List recorded historical examples for the code",
    )
    explain_p.add_argument(
        "--wiki", action="store_true", help="Write the static error-code page"
    )
    explain_p.add_argument("--out", default=None, metavar="FILE")
    explain_p.add_argument(
        "--json", action="store_true", help="Print the explanation as one JSON object"
    )
    explain_p.set_defaults(func=cmd_explain)

    doc_p = sub.add_parser(
        "doc",
        help="Find a code, a SPEC clause or a heading in the manual",
        description=(
            "Answer where a topic is written down: an error code prints its "
            "meaning and tip, a clause number quotes SPECIFICATION.md, and any "
            "other word searches the entry documents and docs/*.md with headings "
            "ranked first."
        ),
        epilog=(
            "Examples:\n  polyglot doc E003\n  polyglot doc 14.6\n"
            "  polyglot doc guard --limit 3"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    doc_p.add_argument(
        "topic",
        nargs="?",
        default=None,
        help="An error code (E003), a SPEC clause (14.6) or a word (guard)",
    )
    doc_p.add_argument(
        "--lang",
        default=None,
        help="Message language for a code lookup (default en or POLYGLOT_LANG)",
    )
    doc_p.add_argument(
        "--limit",
        type=int,
        default=12,
        metavar="N",
        help="Matches to print (default: 12)",
    )
    doc_p.add_argument(
        "--lines",
        type=int,
        default=40,
        metavar="N",
        help="Body lines to quote from a clause (default: 40)",
    )
    doc_p.add_argument("--full", action="store_true", help="Quote the whole clause")
    doc_p.add_argument("--json", action="store_true", help="Print one JSON object")
    doc_p.add_argument(
        "--stdlib",
        action="store_true",
        help="Generate docs/stdlib/*.md from stdlib/*.poly",
    )
    doc_p.add_argument("--out", default=None, metavar="DIR")
    doc_p.set_defaults(func=cmd_doc)

    lowering_p = sub.add_parser(
        "lowering",
        help="Print the canonical lowering tree of a program",
        description=(
            "Print the one IR tree the shared lowering layer will compare "
            "against: the R1 surface appears as OptionalChain, RecordUpdate, "
            "GuardBind, GuardCheck and UnitLiteral, and every other node keeps "
            "its AST name. This observes only; no backend reads this tree."
        ),
        epilog=(
            "Examples:\n  polyglot lowering main.poly\n"
            "  polyglot lowering main.poly --summary\n"
            "  polyglot lowering main.poly --json | jq .items"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    lowering_p.add_argument(
        "path",
        nargs="*",
        help="Entry .poly file, or `diff <file>`",
    )
    lowering_p.add_argument(
        "--summary",
        action="store_true",
        help="Print one count per node kind instead of the tree",
    )
    lowering_p.add_argument("--json", action="store_true", help="Emit JSON")
    lowering_p.add_argument(
        "--allowlist",
        default=None,
        metavar="FILE",
        help="TOML list of (feature, lane) drifts this lane documents",
    )
    lowering_p.add_argument(
        "--emit-record",
        action="store_true",
        help="Print the NOTES bug block a drift would be recorded as",
    )
    lowering_p.add_argument(
        "--lane",
        action="append",
        choices=("python", "c99", "zig", "rust"),
        help="Lane to read or emit (repeatable); `emit` uses the last one",
    )
    lowering_p.add_argument(
        "--out",
        default=None,
        metavar="FILE",
        help="With `emit`, write the text here instead of stdout",
    )
    lowering_p.add_argument(
        "--strict",
        action="store_true",
        help="Also fail on a drift the allowlist calls expected",
    )
    lowering_p.set_defaults(func=cmd_lowering)

    symbols_p = sub.add_parser(
        "symbols",
        help="List mangled import symbols and the names they came from",
        description=(
            "Show the name space of every imported file: the mangled identifier "
            "the compiler uses and the `file::name` form the author wrote."
        ),
        epilog="Examples:\n  polyglot symbols main.poly",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    symbols_p.add_argument("path", help="Entry .poly file")
    symbols_p.add_argument("--json", action="store_true", help="Emit JSON")
    symbols_p.set_defaults(func=cmd_symbols)

    window_p = sub.add_parser(
        "window",
        help="Open a std:gui App in a native window",
        description=(
            "Compile a .poly file on the Python lane, call its top-level "
            "`app() -> App`, and drive the result in a platform window. "
            "The presenter uses render_content() so the OS owns the frame; "
            "Escape closes the window."
        ),
        epilog=(
            "Examples:\n"
            "  polyglot window examples/gui/window.poly\n"
            "  polyglot window examples/gui/window.poly --frames 1 --capture build/window.ppm"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    window_p.add_argument("file", help="Path to the .poly file")
    window_p.add_argument(
        "--frames",
        type=int,
        default=None,
        metavar="N",
        help="Present N frames, then close (for smoke tests)",
    )
    window_p.add_argument(
        "--capture",
        default=None,
        metavar="PATH",
        help="Write the final render() to a PPM file",
    )
    window_p.add_argument(
        "--verbose",
        action="store_true",
        help="print a traceback when the source itself fails",
    )
    window_p.add_argument(
        "--timeout-ms",
        type=int,
        default=50,
        dest="timeout_ms",
        help="Milliseconds to wait for one event (default: 50)",
    )
    window_p.set_defaults(func=cmd_window)

    build_p = sub.add_parser(
        "build",
        help="Compile a file",
        description=(
            "Compile a .poly file. The native backend produces a Python "
            "extension module, the wasm backend writes a .wat module, and "
            "both print the artifact path. `--all` exports the pub surface "
            "for python, c99 and zig in one command."
        ),
        epilog=(
            "Examples:\n"
            "  polyglot build hello.poly\n"
            "  polyglot build hello.poly --out-dir out/\n"
            "  polyglot build library.poly --all --out-dir out/"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    build_p.add_argument("file", help="Path to the .poly file")
    build_p.add_argument(
        "--lang",
        default=None,
        help=(
            "Language for the printed diagnostic (see i18n/*.yaml; default en, "
            "override with POLYGLOT_LANG or --lang zh-Hant)"
        ),
    )

    build_p.add_argument(
        "--all",
        action="store_true",
        help=(
            "Export the pub surface for python, c99 and zig at once "
            "(writes <stem>.py, <stem>.c/.h and <stem>.zig)"
        ),
    )
    build_p.add_argument(
        "--backend",
        choices=["python", "native", "wasm", "zig"],
        default="native",
        help="Backend to use (default: native)",
    )
    build_p.add_argument(
        "--target",
        dest="target",
        default=None,
        help="Target triple (reserved; not yet implemented)",
    )
    build_p.add_argument(
        "--out-dir",
        dest="out_dir",
        default=None,
        help="Directory for the built extension (default: source directory)",
    )
    build_p.add_argument(
        "--dump-ir",
        dest="dump_ir",
        choices=["hir", "mir"],
        default=None,
        help="Print the lowered HIR or MIR as JSON and exit",
    )
    build_p.add_argument(
        "--opt-level",
        dest="opt_level",
        type=int,
        choices=[0, 1, 2],
        default=0,
        help="Optimization passes for --dump-ir (0 none, 1 fold, 2 fold and dead blocks)",
    )
    build_p.add_argument(
        "--emit-wasm",
        dest="emit_wasm",
        action="store_true",
        help=(
            "Also write a binary <stem>.wasm next to the .wat artifact "
            "(assembled with wasmtime.wat2wasm)"
        ),
    )
    build_p.add_argument(
        "--emit-source-map",
        dest="emit_source_map",
        action="store_true",
        help=(
            "Write <stem>.map.json next to the .wat artifact: Polyglot "
            "function name to source line/column (wasm backend)"
        ),
    )
    build_p.add_argument(
        "--incremental",
        action="store_true",
        help=(
            "Reuse per-function Rust compilation fragments when rebuilding "
            "the native backend (faster edit/rebuild cycles)"
        ),
    )
    build_p.add_argument(
        "--verbose", action="store_true", help="Print full tracebacks on error"
    )
    build_p.add_argument(
        "--timings", action="store_true", help="Print compile timings to stderr"
    )
    _add_error_format(build_p)
    build_p.set_defaults(func=cmd_build)

    check_p = sub.add_parser(
        "check",
        aliases=["chk"],
        help="Parse, translate, and check termination",
        description=(
            "Parse a .poly file, translate it to the Python backend, and "
            "run termination checks. Does not execute the program."
        ),
        epilog=("Examples:\n  polyglot check hello.poly"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    check_p.add_argument("file", nargs="?", help="Path to the .poly file")
    check_p.add_argument(
        "--diff",
        default=None,
        metavar="COMMIT",
        help="Check only .poly files changed since COMMIT",
    )
    check_p.add_argument(
        "--baseline",
        action="store_true",
        help="Report only diagnostics not present in the baseline file",
    )
    check_p.add_argument(
        "--save-baseline",
        action="store_true",
        dest="save_baseline",
        help="Record current diagnostics in the baseline file",
    )
    check_p.add_argument(
        "--baseline-file",
        default=None,
        dest="baseline_file",
        metavar="FILE",
        help="Baseline path (default: .polyglot-baseline.json)",
    )
    check_p.add_argument(
        "--lang",
        default=None,
        help=(
            "Language for the printed diagnostic and --beginner text "
            "(see i18n/*.yaml; default en, override with POLYGLOT_LANG or "
            "--lang zh-Hant)"
        ),
    )
    check_p.add_argument(
        "--fix",
        action="store_true",
        help="Apply the first safe fix the compiler produced, then re-check.",
    )
    check_p.add_argument(
        "--watch",
        action="store_true",
        help="Re-check whenever the file changes (Ctrl-C to stop)",
    )
    check_p.add_argument(
        "--quiet",
        action="store_true",
        help="Print only the one-line error, without help or notes.",
    )
    check_p.add_argument(
        "--json",
        action="store_true",
        help="Print one JSON object with ok and diagnostics on stdout.",
    )
    check_p.add_argument(
        "--beginner",
        action="store_true",
        help="Add a plain-language paragraph after each diagnostic",
    )
    check_p.add_argument(
        "--verbose", action="store_true", help="Print full tracebacks on error"
    )
    check_p.add_argument(
        "--all-errors",
        action="store_true",
        help="Recover after syntax errors and report every top-level error",
    )
    check_p.add_argument(
        "--strict",
        action="store_true",
        help="Treat lint warnings as errors (warnings become a non-zero exit)",
    )
    _add_error_format(check_p)
    check_p.set_defaults(func=cmd_check)

    doctor_p = sub.add_parser(
        "doctor",
        help="Report which tools this machine has",
        description=(
            "Probe the interpreter and the optional toolchains, print what was "
            "found, and exit 0 when the Python lane works — the other lanes are "
            "optional."
        ),
    )
    doctor_p.add_argument("--json", action="store_true", help="Print JSON")
    doctor_p.add_argument(
        "--fix", action="store_true", help="Print installation hints for missing tools"
    )
    doctor_p.set_defaults(func=cmd_doctor)

    cache_p = sub.add_parser(
        "cache",
        help="Show cache statistics or clear/prune the cache",
        description=(
            "Report on the cache directory (POLYGLOT_CACHE_DIR, default "
            "build/cache). `--clear` removes it; `--prune` removes files older "
            "than --days."
        ),
        epilog=(
            "Examples:\n  polyglot cache\n  polyglot cache --stats\n"
            "  polyglot cache --prune --days 7\n  polyglot cache --clear"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cache_p.add_argument(
        "--stats", action="store_true", help="Print statistics (default)"
    )
    cache_p.add_argument(
        "--clear", action="store_true", help="Remove the cache directory"
    )
    cache_p.add_argument(
        "--verify", action="store_true", help="Check that cache entries are readable"
    )
    cache_p.add_argument("--prune", action="store_true", help="Remove old entries")
    cache_p.add_argument(
        "--days", type=int, default=7, help="Age threshold for --prune (default: 7)"
    )
    cache_p.add_argument("--json", action="store_true", help="Print JSON")
    cache_p.add_argument(
        "--color", action="store_true", help="Use ANSI colors in text output"
    )
    cache_p.add_argument(
        "--save-as",
        dest="save_as",
        metavar="NAME",
        default=None,
        help="Save the current snapshot under NAME",
    )
    cache_p.add_argument(
        "--compare",
        dest="compare",
        metavar="NAME",
        default=None,
        help="Compare the current snapshot with a saved baseline",
    )
    cache_p.add_argument(
        "--section",
        choices=["all", "telemetry", "timings", "cache", "hotpatch"],
        default="cache",
        help="Section to render (default: cache)",
    )
    cache_p.set_defaults(func=cmd_cache)

    limits_p = sub.add_parser(
        "limits",
        help="List the project's known, documented limitations",
        description=(
            "Print every row in docs/skipped-items.md as a queryable list, "
            "with its reason and SPEC reference. `--check` verifies each "
            "citation against SPECIFICATION.md."
        ),
        epilog=(
            "Examples:\n  polyglot limits\n  polyglot limits --check\n"
            "  polyglot limits --json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    limits_p.add_argument(
        "--check", action="store_true", help="Verify each cited SPEC section exists"
    )
    limits_p.add_argument(
        "--json", action="store_true", help="Print the list as one JSON array"
    )
    limits_p.set_defaults(func=cmd_limits)

    bench_p = sub.add_parser(
        "bench",
        help="Measure the pipeline on this machine",
        description=(
            "Time lex, parse, translation, and compile+run over a small sample. "
            "The numbers are informational: no CI gate compares wall-clock ratios."
        ),
    )
    bench_p.add_argument(
        "--json", action="store_true", help="Print the medians as one JSON object"
    )
    bench_p.add_argument(
        "--rounds",
        "--iterations",
        dest="rounds",
        type=int,
        default=5,
        metavar="N",
        help="Runs per measurement; the median is printed (default: 5)",
    )
    bench_p.add_argument(
        "--warmup",
        type=int,
        default=0,
        metavar="N",
        help="Runs discarded before measuring each sample (default: 0)",
    )
    bench_p.add_argument(
        "--profile",
        action="store_true",
        help="Also print the sample's hotspots from cProfile",
    )
    bench_p.add_argument(
        "--compare",
        default=None,
        metavar="FILE",
        help="Compare medians with a previous `bench --json` file",
    )
    bench_p.add_argument(
        "--regression-threshold",
        type=float,
        default=None,
        dest="regression_threshold",
        metavar="PERCENT",
        help="With --compare, fail when a sample slows down more than PERCENT",
    )
    bench_p.add_argument(
        "--backend",
        choices=["python", "native", "c99", "zig", "wasm", "jit"],
        default="python",
        help="Backend label for recorded results (default: python)",
    )
    bench_p.set_defaults(func=cmd_bench)

    ffi_p = sub.add_parser(
        "ffi-check",
        help="Check every pub fn against the foreign-call contract",
        description=(
            "A pub fn is the export surface. This refuses signatures a Python, "
            "C or Zig caller cannot receive: references, generics, enums, "
            "non-repr(C) structs. The contract is docs/ffi.md."
        ),
    )
    ffi_p.add_argument("file")
    ffi_p.add_argument("--json", action="store_true")
    ffi_p.set_defaults(func=cmd_ffi_check)

    export_p = sub.add_parser(
        "export",
        help="Write a callable Python module, C source/header or Zig source",
        description=(
            "Exports the `pub fn` surface as files another language can call. "
            "Each backend writes only what it can represent and reports the rest; "
            "the capability matrix is in docs/ffi.md."
        ),
    )
    export_p.add_argument("file")
    export_p.add_argument(
        "--out-dir", default="build/ffi", help="Directory for the artifacts"
    )
    export_p.add_argument(
        "--backends", default="python,c99,zig", help="Comma-separated backend list"
    )
    export_p.add_argument(
        "--backend",
        dest="single_backend",
        default=None,
        help="Alias for --backends with one backend",
    )
    export_p.add_argument(
        "--explain-types",
        dest="explain_types",
        action="store_true",
        help="Print the type mapping for the selected backends",
    )
    export_p.add_argument("--json", action="store_true")
    export_p.add_argument(
        "--run",
        action="store_true",
        help="compile the C99 artifacts with a main and execute them",
    )
    export_p.add_argument(
        "--main",
        default=None,
        metavar="FILE",
        help="C main to compile with --run (default: a generated smoke main)",
    )
    export_p.add_argument(
        "--check",
        action="store_true",
        help="Validate the export surface without writing files",
    )
    export_p.set_defaults(func=cmd_export)

    lint_p = sub.add_parser(
        "lint",
        help="Static warnings: unused bindings, uncalled functions, inline hints",
        description=(
            "Warnings only; the exit code stays 0. Each check is a bounded AST "
            "reading and the limits are documented in api/lint.py."
        ),
    )
    lint_p.add_argument("file")
    lint_p.add_argument(
        "--cross-file",
        action="store_true",
        help="Treat the argument as a root and decide uncalled functions over every file",
    )
    lint_p.add_argument(
        "--no-inline",
        action="store_true",
        help="Skip the #[inline] suggestions",
    )
    lint_p.add_argument(
        "--inline-only",
        action="store_true",
        help="Only the #[inline] suggestions",
    )
    lint_p.add_argument(
        "--fix",
        action="store_true",
        help="Apply the safe fixes (unused literal bindings, #[inline] hints) and re-check",
    )
    lint_p.set_defaults(func=cmd_lint)

    hoist_p = sub.add_parser(
        "hoist",
        help="Find loop-invariant bindings and move them above the loop",
        description=(
            "Prints what it would hoist; --apply rewrites the file in place, "
            "--check exits 1 when anything could be hoisted."
        ),
    )
    hoist_p.add_argument("file")
    hoist_p.add_argument("--apply", action="store_true", help="Rewrite the file")
    hoist_p.add_argument(
        "--check", action="store_true", help="Exit 1 when a hoist is available"
    )
    hoist_p.set_defaults(func=cmd_hoist)

    why_p = sub.add_parser(
        "why",
        help="Explain how the first diagnostic was reached",
        description=(
            "For E001, reconstructs the shortest honest explanation from the "
            "diagnostic and the AST; other codes print the standard block."
        ),
    )
    why_p.add_argument("file", nargs="?")
    why_p.add_argument(
        "--file",
        dest="inference",
        default=None,
        metavar="PATH",
        help="Print the reconstructed inference walk for every typed binding",
    )
    why_p.set_defaults(func=cmd_why)

    rename_p = sub.add_parser(
        "rename",
        help="Rename an identifier across the project",
        description=(
            "Token-driven rename over every .poly file under --root. Refuses "
            "keywords, invalid names, and collisions unless --force is given."
        ),
    )
    rename_p.add_argument("old")
    rename_p.add_argument("new")
    rename_p.add_argument(
        "--root", default=".", help="Directory to search (default: .)"
    )
    rename_p.add_argument(
        "--check",
        "--dry-run",
        dest="check",
        action="store_true",
        help="Report occurrences without writing (--dry-run is the same flag)",
    )
    rename_p.add_argument(
        "--force", action="store_true", help="Allow the new name to already exist"
    )
    rename_p.set_defaults(func=cmd_rename)

    profile_p = sub.add_parser(
        "profile",
        help="cProfile the Python backend and print a per-function table",
        description=(
            "Profiles main() and everything it calls after compilation, so the "
            "fixed translation cost is not part of the measurement."
        ),
    )
    profile_p.add_argument("file")
    profile_p.add_argument(
        "--limit", type=int, default=12, help="Rows to print (default: 12)"
    )
    profile_p.add_argument(
        "--hotspots",
        action="store_true",
        help="Show only the program's own functions, ordered by self time.",
    )
    profile_p.add_argument(
        "--backend",
        choices=["python", "native"],
        default="python",
        help="Backend to profile (default: python)",
    )
    profile_p.add_argument(
        "--flame", action="store_true", help="Print a text flame-style summary"
    )
    profile_p.add_argument(
        "--memory", action="store_true", help="Print a Python memory snapshot summary"
    )
    profile_p.add_argument("--json", action="store_true", help="Print JSON")
    profile_p.set_defaults(func=cmd_profile)

    refactor_p = sub.add_parser(
        "refactor",
        help="Refactoring suggestions, or a safe extraction applied",
        description=(
            "Suggests loop-to-for rewrites and repeated statement sequences worth "
            "extracting. --apply rewrites only an extract candidate whose block "
            "declares every name it uses, and only after the edited file checks; "
            "anything else is refused by name."
        ),
    )
    refactor_p.add_argument("file")
    refactor_p.add_argument(
        "--rename",
        metavar="NAME=NEW",
        help=(
            "rename one scope-bound name (a local, parameter, catch name or "
            "generic) at --at; the result is re-parsed and re-walked before "
            "anything is written"
        ),
    )
    refactor_p.add_argument(
        "--at",
        metavar="LINE:COLUMN",
        help="the 1-based position of the name to rename (required with --rename)",
    )
    refactor_p.add_argument(
        "--apply",
        action="store_true",
        help=(
            "write the file: a safe extract candidate, or the single rename named "
            "by --rename"
        ),
    )
    refactor_p.set_defaults(func=cmd_refactor)

    game_p = sub.add_parser(
        "game",
        help="Terminal learning levels",
        description="Plain-text levels; level 1 asks for the fix to an E001 width mismatch.",
    )
    game_p.add_argument("--level", type=int, default=1)
    game_p.add_argument("--list", action="store_true")
    game_p.set_defaults(func=cmd_game)

    fmt_p = sub.add_parser(
        "fmt",
        help="Normalise indentation and trailing whitespace without touching syntax",
        description=(
            "Applies the same whitespace rules as `textDocument/formatting`: "
            "four spaces per brace level by default, trailing whitespace removed. "
            "Nothing else is rewritten."
        ),
    )
    fmt_p.add_argument("files", nargs="+", metavar="FILE")
    fmt_p.add_argument(
        "--check", action="store_true", help="Report files that would change"
    )
    fmt_p.add_argument(
        "--diff", action="store_true", help="Print the unified diff (no writes)"
    )
    fmt_p.add_argument(
        "--config", default=None, metavar="FILE", help='JSON {"indent": 1..8}'
    )
    fmt_p.set_defaults(func=cmd_fmt)
    graph_p = sub.add_parser(
        "graph",
        help="Print the call graph, or write it as SVG",
        description=(
            "Extracts calls between declarations and lays functions out in columns by "
            "distance from a root. With --out, writes a dependency-free SVG."
        ),
    )
    graph_p.add_argument("file")
    graph_p.add_argument("--out", default=None, metavar="FILE")
    graph_p.add_argument(
        "--format",
        choices=("text", "dot", "json", "svg"),
        default="text",
        help="text summary, Graphviz dot, JSON, or an SVG written to --out",
    )
    graph_p.set_defaults(func=cmd_graph)

    diff_p = sub.add_parser(
        "diff",
        help="Structural diff between two files (signatures and types, not lines)",
        description=(
            "Compares declarations by shape: parameter and return types, "
            "modifiers, struct fields, enum variants, constant values, and body "
            "size. Comments and formatting are not compared."
        ),
    )
    diff_p.add_argument("before")
    diff_p.add_argument("after")
    diff_p.add_argument(
        "--animate", action="store_true", help="Write the AST diff animation page"
    )
    diff_p.add_argument("--out", default=None, metavar="FILE")
    diff_p.set_defaults(func=cmd_diff)

    test_p = sub.add_parser(
        "test",
        help="Generate boundary-value cases from function signatures",
        description=(
            "No oracle: the cases check termination, the declared return type, "
            "and that a default call repeats. Loops and recursion are skipped."
        ),
    )
    test_p.add_argument("file")
    test_p.add_argument(
        "--generate",
        action="store_true",
        help="Generate the property cases",
    )
    test_p.add_argument("--stub", action="store_true", help="Emit empty #[test] stubs")
    test_p.add_argument(
        "--coverage",
        action="store_true",
        help="Run the #[test] functions and report which functions they called",
    )
    test_p.add_argument(
        "--fail-fast",
        action="store_true",
        help="Stop the generated run after the first failing case",
    )
    test_p.add_argument(
        "--json",
        action="store_true",
        help="Print --coverage results as one JSON object",
    )
    test_p.add_argument(
        "--html",
        action="store_true",
        help="Write --coverage results as a standalone HTML page (--out, default coverage.html)",
    )
    test_p.add_argument(
        "--filter",
        default=None,
        metavar="NAME",
        help="Only generate cases for functions whose name contains NAME",
    )
    test_p.add_argument("--out", default=None, metavar="FILE")
    test_p.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help=(
            "Run the cases in killable child processes and kill a shard that "
            "misses this deadline; a looping function becomes a timeout instead "
            "of a skip"
        ),
    )
    test_p.add_argument(
        "--parallel",
        type=int,
        default=1,
        metavar="N",
        help="Split the cases across N child processes (default: 1)",
    )
    test_p.set_defaults(func=cmd_test)

    migrate_p = sub.add_parser(
        "migrate",
        help="Apply versioned AST rewrite rules to a file",
        description=(
            "Rules are selected by --from/--to and applied in order; each rewrite "
            "is re-checked with the translator and dropped if it does not compile."
        ),
    )
    migrate_p.add_argument("file", nargs="?")
    migrate_p.add_argument(
        "--from", dest="from_version", default="0.4", metavar="VERSION"
    )
    migrate_p.add_argument("--to", dest="to_version", default="0.5", metavar="VERSION")
    migrate_p.add_argument("--rule", default=None, help="Apply one rule by id")
    migrate_p.add_argument("--list", action="store_true", help="List the rule set")
    migrate_p.add_argument(
        "--dry-run", action="store_true", help="Print without writing"
    )
    migrate_p.add_argument(
        "--check", action="store_true", help="Exit 1 when changes are pending"
    )
    migrate_p.set_defaults(func=cmd_migrate)

    parity_p = sub.add_parser(
        "parity",
        help="Run a file on the Python and native backends and compare outputs",
        description=(
            "Compares stdout, exit status, error code and main() value. A missing "
            "toolchain is reported as unavailable with exit 2, not as a mismatch."
        ),
    )
    parity_p.add_argument("file", nargs="?", default=None)
    parity_p.add_argument(
        "--json", action="store_true", help="Print the comparison as one JSON object"
    )
    parity_p.add_argument(
        "--report",
        action="store_true",
        help="Write a standalone HTML report instead of text",
    )
    parity_p.add_argument(
        "--matrix",
        action="store_true",
        help="Print a backend availability matrix (no file needed)",
    )
    parity_p.add_argument("--out", default=None, metavar="FILE")
    parity_p.add_argument(
        "--fail-fast",
        action="store_true",
        dest="fail_fast",
        help="Stop at the first mismatch",
    )
    parity_p.add_argument(
        "--only", default=None, metavar="FEATURE", help="Filter to a feature name"
    )
    parity_p.add_argument(
        "--backend",
        default=None,
        metavar="A,B",
        help="Backend list (accepted for compatibility)",
    )
    parity_p.add_argument(
        "--generate-docs",
        action="store_true",
        dest="generate_docs",
        help="With --matrix, write the backend table to docs/backends/parity.md",
    )
    parity_p.set_defaults(func=cmd_parity)

    debug_p = sub.add_parser(
        "debug",
        help="Start a REPL debugger with function-level breakpoints",
        description=(
            "Trace and inspect a program with mapped .poly source lines when a "
            "source map is available. Breakpoints are function-level. Inspection "
            "is by name: `locals` and `print <name>`; arbitrary expressions are "
            "not evaluated."
        ),
    )
    debug_p.add_argument("file", nargs="?")
    debug_p.add_argument("--break", dest="breakpoint", action="append", metavar="FN")
    debug_p.add_argument("--commands", default=None, metavar="FILE")
    debug_p.add_argument(
        "--watch",
        action="store_true",
        help="Re-run the debugger whenever the file changes (use with --commands)",
    )
    debug_p.add_argument(
        "--break-on-panic",
        dest="break_on_panic",
        action="store_true",
        help="Stop in the debugger on the frame that raises a runtime failure",
    )
    debug_p.add_argument(
        "--watch-locals",
        dest="watch_locals",
        action="store_true",
        help="Print locals whenever a source line changes them",
    )
    debug_p.add_argument(
        "--trace-calls",
        dest="trace_calls",
        action="store_true",
        help="Log function entry and return with call depth",
    )
    debug_p.add_argument(
        "--profile",
        action="store_true",
        help="Collect cProfile timings while debugging and report them at exit",
    )
    debug_p.add_argument(
        "--record",
        default=None,
        metavar="FILE",
        help="Write the session's call/line/stop trace as JSONL to FILE",
    )
    debug_p.add_argument(
        "--replay",
        default=None,
        metavar="FILE",
        help="Render a trace previously written by --record without running the program",
    )
    debug_p.set_defaults(func=cmd_debug)

    docs_p = sub.add_parser(
        "docs",
        help="List the documentation, or serve it on loopback",
        description=(
            "Without --serve, lists docs/*.md. With --serve, starts the standard "
            "library http.server on 127.0.0.1 and never leaves the docs directory."
        ),
    )
    docs_p.add_argument(
        "--generate",
        default=None,
        metavar="PATH",
        help="Build the API reference from /// comments",
    )
    docs_p.add_argument("--out", default=None, metavar="FILE")
    docs_p.add_argument("--title", default="Polyglot API")
    docs_p.add_argument(
        "--json",
        action="store_true",
        help="With --generate, print the collected items as JSON.",
    )
    docs_p.add_argument(
        "--coverage",
        action="store_true",
        help="With --generate, print how many declarations carry a /// block.",
    )
    docs_p.add_argument(
        "--index",
        action="store_true",
        help="With --generate, print one line per documented item.",
    )
    docs_p.add_argument(
        "--search",
        metavar="TERM",
        help="With --generate, list documented items whose doc mentions TERM.",
    )
    docs_p.add_argument(
        "--test",
        action="store_true",
        help="With --generate, run the ```polyglot examples in the docs.",
    )
    docs_p.add_argument(
        "--serve",
        action="store_true",
        help="Start the local HTTP server (Ctrl-C to stop)",
    )
    docs_p.add_argument(
        "--port",
        type=int,
        default=8766,
        metavar="N",
        help="Port to bind; 0 chooses a free one (default: 8766)",
    )
    docs_p.add_argument(
        "--host",
        default="127.0.0.1",
        help="Interface to bind (default: 127.0.0.1; loopback only)",
    )
    docs_p.add_argument(
        "--open",
        action="store_true",
        help="With --serve, open the docs page in the browser",
    )
    docs_p.add_argument(
        "--export",
        default=None,
        metavar="DIR",
        help="Write a self-contained static bundle of docs/*.md into DIR",
    )
    docs_p.add_argument(
        "--watch",
        action="store_true",
        help="List docs/*.md and re-list whenever a file changes (Ctrl-C to stop)",
    )
    docs_p.set_defaults(func=cmd_docs)

    upgrade_p = sub.add_parser(
        "upgrade",
        help="Check the package index and print the upgrade command",
        description=(
            "Reads the version in pyproject.toml, asks the index once with a "
            "timeout, and prints the pip command. It never installs anything."
        ),
    )
    upgrade_p.add_argument(
        "--timeout",
        type=float,
        default=5.0,
        metavar="SECONDS",
        help="Index request timeout (default: 5)",
    )
    upgrade_p.add_argument(
        "--check", action="store_true", help="Only check (upgrade never installs)"
    )
    upgrade_p.add_argument(
        "--offline",
        action="store_true",
        help="Do not contact the package index",
    )
    upgrade_p.add_argument("--json", action="store_true", help="Print JSON")
    upgrade_p.set_defaults(func=cmd_upgrade)

    fix_p = sub.add_parser(
        "fix",
        help="Apply the compiler's fix hint to a file",
        description=(
            "Run the checks, take the first diagnostic's fix hint, and apply "
            "the edits it carries. Only edits the compiler produced are written; "
            "an error without an edit is reported and left alone."
        ),
        epilog=(
            "Examples:\n  polyglot fix hello.poly\n  polyglot fix hello.poly --check"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    fix_p.add_argument("file", help="Path to the .poly file to fix in place")
    fix_p.add_argument(
        "--lang",
        default=None,
        help=(
            "Language for the printed diagnostic (see i18n/*.yaml; default en, "
            "override with POLYGLOT_LANG or --lang zh-Hant)"
        ),
    )

    fix_p.add_argument(
        "--cross-backend",
        action="store_true",
        help="Report when Python accepts the file but native rejects it",
    )
    fix_p.add_argument(
        "--check",
        action="store_true",
        help="Report the edit that would be applied without writing the file",
    )
    fix_p.add_argument(
        "--verbose", action="store_true", help="Print full tracebacks on error"
    )
    fix_p.set_defaults(func=cmd_fix)

    tour_p = sub.add_parser(
        "tour",
        help="Run the five-minute tour step by step",
        description=(
            "Run each runnable program in docs/tour.md on the Python backend "
            "and compare its output with the expected block."
        ),
    )
    tour_p.set_defaults(func=cmd_tour)

    repl_p = sub.add_parser(
        "repl",
        help="Start an interactive session",
        description=(
            "Read one statement per line, compile it with the same front end as "
            "`check`, and run it in a namespace that keeps its bindings. A line "
            "that fails to compile prints a diagnostic and the session continues. "
            "Ctrl-D ends the session."
        ),
        epilog=("Examples:\n  polyglot repl\n  echo 'let x = 1;' | polyglot repl"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    repl_p.add_argument(
        "--history",
        nargs="?",
        const=".polyglot_history",
        default=None,
        metavar="FILE",
        help="Append submitted lines to FILE (default .polyglot_history)",
    )
    repl_p.add_argument(
        "--load",
        action="append",
        default=[],
        metavar="FILE",
        help="Compile a file into the session namespace before reading input",
    )
    repl_p.add_argument(
        "--backend",
        choices=("python", "native"),
        default="python",
        help="Evaluation backend: python (default) or native (incremental Rust rebuilds)",
    )
    repl_p.set_defaults(func=cmd_repl)

    lsp_p = sub.add_parser(
        "lsp",
        help="Run the language server over stdio",
        description=(
            "Start a JSON-RPC language server on stdin/stdout with document "
            "sync, go-to-definition, and completion."
        ),
    )
    lsp_p.add_argument(
        "--port",
        type=int,
        default=None,
        metavar="N",
        help="Listen on 127.0.0.1:N instead of stdio (0 picks a free port)",
    )
    lsp_p.add_argument(
        "--log",
        default=None,
        metavar="FILE",
        help="Append a transcript of requests and notifications to FILE",
    )
    lsp_p.add_argument(
        "--trace",
        action="store_true",
        help="Write the JSON-RPC transcript to stderr",
    )
    lsp_p.set_defaults(func=cmd_lsp)

    exec_p = sub.add_parser(
        "exec",
        help="Compile and execute with machine-readable metrics",
        description=(
            "Compile and execute a program, printing its output. When "
            "--result-file is given, structured timing, peak memory, return "
            "value, and diagnostics are written to that path as JSON. Used by "
            "the visualizer's /api/run endpoint, which never executes user "
            "code inside the HTTP server."
        ),
        epilog=(
            "Examples:\n"
            "  polyglot exec --stdin --backend python --result-file out.json\n"
            "  polyglot exec hello.poly --backend native"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    exec_src = exec_p.add_mutually_exclusive_group(required=True)
    exec_src.add_argument("file", nargs="?", help="Path to the .poly file")
    exec_src.add_argument("--stdin", action="store_true")
    exec_p.add_argument(
        "--backend",
        choices=["python", "native", "wasm", "jit", "zig", "c99"],
        default="python",
        help="Backend to use (default: python)",
    )
    exec_p.add_argument(
        "--target-width",
        type=int,
        dest="target_width",
        default=None,
        help="Simulate a 32- or 64-bit usize/isize target (Python backend only)",
    )
    exec_p.add_argument(
        "--result-file",
        dest="result_file",
        default=None,
        help="Write structured execution metadata (JSON) to this path",
    )
    exec_p.add_argument(
        "--verbose", action="store_true", help="Print full tracebacks on error"
    )
    _add_error_format(exec_p)
    exec_p.set_defaults(func=cmd_exec)

    visualizer_p = sub.add_parser(
        "visualizer",
        aliases=["gui"],
        help="Serve the interactive AST and monomorphization visualizer",
        description=(
            "Start a local, dependency-free web UI that visualizes the AST, "
            "the monomorphization pass, E001-E008 diagnostics, and side-by-side "
            "Python/native execution. The server binds to 127.0.0.1 by default "
            "and runs submitted programs as trusted local code."
        ),
        epilog=(
            "Examples:\n"
            "  polyglot visualizer\n"
            "  polyglot visualizer --port 9000 --no-open"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    visualizer_p.add_argument(
        "--host",
        default="127.0.0.1",
        help="Interface to bind (default: 127.0.0.1)",
    )
    visualizer_p.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Port to bind; use 0 to choose a free port (default: 8765)",
    )
    visualizer_p.add_argument(
        "--no-open",
        dest="open_browser",
        action="store_false",
        help="Do not open a web browser automatically",
    )
    visualizer_p.add_argument(
        "--verbose", action="store_true", help="Log every HTTP request"
    )
    visualizer_p.add_argument(
        "--theme",
        choices=("dark", "light", "auto"),
        default="dark",
        help="Page palette: dark (default), light, or auto (follow the system)",
    )
    visualizer_p.add_argument(
        "file",
        nargs="?",
        metavar="FILE",
        help="Source file for --export svg or --explain",
    )
    visualizer_p.add_argument(
        "--export",
        choices=("svg",),
        default=None,
        help="Write a static drawing of the AST instead of serving the page",
    )
    visualizer_p.add_argument(
        "--diff",
        nargs=2,
        default=None,
        metavar=("BEFORE", "AFTER"),
        help="Write the AST diff page for two programs",
    )
    visualizer_p.add_argument(
        "--explain",
        action="store_true",
        help="Write a page pairing each diagnostic with the nodes on its line",
    )
    visualizer_p.add_argument(
        "--out",
        default=None,
        metavar="FILE",
        help="Output path for --export, --diff or --explain",
    )
    visualizer_p.set_defaults(func=cmd_visualizer, open_browser=True)

    compile_p = sub.add_parser(
        "compile",
        help="Compatibility compile command",
        description="Compile and print the exported names. Used by api.executor.",
    )
    compile_p.add_argument(
        "--backend",
        choices=["python", "native", "wasm", "jit", "zig", "c99"],
        required=True,
    )
    src = compile_p.add_mutually_exclusive_group(required=True)
    src.add_argument("--stdin", action="store_true")
    src.add_argument("--file", type=str)
    compile_p.add_argument("--trusted", action="store_true")
    compile_p.add_argument("--verbose", action="store_true")
    _add_error_format(compile_p)
    compile_p.set_defaults(func=cmd_compile)

    def add_telemetry_arguments(
        command_parser: argparse.ArgumentParser, *, section: str
    ) -> None:
        command_parser.add_argument(
            "--section",
            choices=["all", "telemetry", "timings", "cache", "hotpatch"],
            default=section,
            help="Section to render (default: %(default)s)",
        )
        command_parser.add_argument(
            "--json", action="store_true", help="Print the JSON snapshot"
        )
        command_parser.add_argument(
            "--color", action="store_true", help="Use ANSI colors in text output"
        )
        command_parser.add_argument(
            "--save-as",
            dest="save_as",
            metavar="NAME",
            default=None,
            help="Save the current snapshot as a named baseline",
        )
        command_parser.add_argument(
            "--compare",
            dest="compare",
            metavar="NAME",
            default=None,
            help="Compare the current snapshot with a saved baseline",
        )
        command_parser.set_defaults(func=cmd_telemetry, section=section)

    telemetry_p = sub.add_parser(
        "telemetry",
        help="Show recorded session telemetry",
        description=(
            "Render compile timings, cache metrics, monomorphization counts, "
            "and explicit hotpatch activity from this CLI session."
        ),
    )
    add_telemetry_arguments(telemetry_p, section="all")
    telemetry_p.add_argument(
        "--disable-telemetry",
        action="store_true",
        dest="disable_telemetry",
        help="Disable session telemetry collection",
    )

    for alias, alias_section in (
        ("timings", "telemetry"),
        ("hotpatch", "hotpatch"),
    ):
        alias_p = sub.add_parser(
            alias,
            help=f"Alias for telemetry --section {alias_section}",
            description=f"Alias for `polyglot telemetry --section {alias_section}`.",
        )
        add_telemetry_arguments(alias_p, section=alias_section)

    self_update_p = sub.add_parser("self-update", help="Show how to update Polyglot")
    self_update_p.set_defaults(func=cmd_self_update)

    version_p = sub.add_parser("version", help="Print version information")
    version_p.add_argument("--json", action="store_true")
    version_p.set_defaults(func=cmd_version)

    reproduce_p = sub.add_parser(
        "reproduce",
        help="Write a minimal repro file for an error code",
    )
    reproduce_p.add_argument("code")
    reproduce_p.add_argument("--out", default=None, metavar="FILE")
    reproduce_p.set_defaults(func=cmd_reproduce)

    diagnostics_p = sub.add_parser(
        "diagnostics",
        help="Aggregate recorded diagnostics",
    )
    diagnostics_p.add_argument("action", nargs="?", default="stats", choices=("stats",))
    diagnostics_p.add_argument("--log", default=None, metavar="FILE")
    diagnostics_p.add_argument("--json", action="store_true")
    diagnostics_p.set_defaults(func=cmd_diagnostics)

    init_p = sub.add_parser(
        "init",
        help="Initialize a Polyglot project in an existing directory",
    )
    init_p.add_argument("path", nargs="?", default=".")
    init_p.add_argument(
        "--template",
        choices=tuple(_TEMPLATES) + ("starter",),
        default="hello",
    )
    init_p.add_argument("--minimal", action="store_true")
    init_p.set_defaults(func=cmd_init)

    clean_p = sub.add_parser("clean", help="Remove build cache and temporary files")
    clean_p.add_argument("--dry-run", action="store_true", dest="dry_run")
    clean_p.set_defaults(func=cmd_clean)

    completions_p = sub.add_parser(
        "shell-completions",
        help="Print a shell completion script",
    )
    completions_p.add_argument("shell", choices=("bash", "zsh", "fish", "powershell"))
    completions_p.set_defaults(func=cmd_shell_completions)

    man_p = sub.add_parser("man", help="Print a man page")
    man_p.set_defaults(func=cmd_man)

    help_p = sub.add_parser("help", help="Show help for a subcommand")
    help_p.add_argument("topic", nargs="?", default=None)
    help_p.set_defaults(func=cmd_help)

    # The grouped epilog is the command list; the alphabetical one argparse
    # builds from each parser's `help` duplicates it, so it is cleared here.
    sub._choices_actions.clear()
    global _BUILT_PARSER, _SUBCOMMAND_PARSERS
    _BUILT_PARSER = parser
    _SUBCOMMAND_PARSERS = dict(sub.choices)
    return parser


def _extract_cfg(argv: list[str]) -> tuple[list[str], list[str]]:
    """Pull ``--cfg VALUE`` out of argv wherever it appears.

    The option belongs to the build, not to one subcommand, so accepting it
    only before the subcommand would be an arbitrary restriction.
    """
    rest: list[str] = []
    values: list[str] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--cfg":
            if index + 1 >= len(argv):
                break
            values.append(argv[index + 1])
            index += 2
            continue
        if token.startswith("--cfg="):
            values.append(token[len("--cfg=") :])
            index += 1
            continue
        rest.append(token)
        index += 1
    return rest, values


def _close_abandoned_coroutines(error: BaseException | None = None) -> None:
    """Close awaitables a failed program left in its frames, quietly.

    A misuse such as arithmetic on an awaitable abandons the coroutine it
    created. Destroying it at interpRebter shutdown would print
    `RuntimeWarning: coroutine 'work' was never awaited` after the diagnostic,
    which reads like a second problem. `close` is idempotent, so the frames on
    the failing traceback are walked and every awaitable in them closed, then
    anything still unreferenced is collected under a filter.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        tb = error.__traceback__ if error is not None else None
        while tb is not None:
            frame = tb.tb_frame
            for value in list(frame.f_locals.values()):
                if inspect.isawaitable(value):
                    closer = getattr(value, "close", None)
                    if callable(closer):
                        try:
                            closer()
                        except (RuntimeError, ValueError, TypeError, AttributeError, OSError):  # noqa: S110 - closing twice is legal
                            # A coroutine that is already finished or closed raises
                            # here; either state is the one this cleanup wanted,
                            # so the exception carries no information.
                            pass
            tb = tb.tb_next
        gc.collect()


def _recent_file() -> Path:
    return Path.home() / ".cache" / "polyglot" / "recent.json"


def _recent_commands() -> list[str]:
    try:
        data = json.loads(_recent_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [str(item) for item in data][-10:] if isinstance(data, list) else []


def _remember_command(argv: list[str]) -> None:
    if not argv:
        return
    text = " ".join(argv)
    if len(text) > 200:
        text = text[:197] + "..."
    entries = _recent_commands()
    if entries and entries[-1] == text:
        return
    entries.append(text)
    path = _recent_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(entries[-10:]), encoding="utf-8")
    except OSError:
        pass


#: Building the parser costs more than running a small program. Every help
#: string goes through gettext, and each lookup stats a dozen locale paths, so
#: on a slow filesystem 625 `stat` calls accounted for 0.60 s of a 0.65 s
#: `run` (cProfile, a four-line source). A process that invokes `main()` once
#: pays it once and cannot do better; a *long-lived* caller — the test worker,
#: or a harness that calls `main()` per case — pays it per case unless the
#: parser is built once.
#:
#: Reuse is safe here for a reason a reader can check: `prog` is the literal
#: "polyglot" rather than a value derived from `sys.argv[0]`, and `parse_args`
#: builds a fresh `Namespace` on every call, so a reused parser answers exactly
#: what a fresh one answers. The opt-in flag exists so the default stays the
#: old behaviour and so a test can assert both paths agree.
_ENV_REUSE_PARSER = "POLYGLOT_REUSE_PARSER"
_PARSER_CACHE: list[argparse.ArgumentParser] = []
#: How many times this process actually built one. Exposed for the test
#: runner's report: "reused the parser" is only believable as a count.
_PARSER_BUILDS = 0


def parser_build_count() -> int:
    """How many parsers this process built, not how many times it asked."""
    return _PARSER_BUILDS


def parser_for_run() -> argparse.ArgumentParser:
    """The parser ``main`` uses: freshly built unless ``POLYGLOT_REUSE_PARSER=1``."""
    global _PARSER_BUILDS
    if os.environ.get(_ENV_REUSE_PARSER) != "1":
        _PARSER_BUILDS += 1
        return build_parser()
    if not _PARSER_CACHE:
        _PARSER_BUILDS += 1
        _PARSER_CACHE.append(build_parser())
    return _PARSER_CACHE[0]


def main(argv: list[str] | None = None) -> int:
    # The host interpreter floor (SPEC 9.9) is checked before argument parsing
    # so an unsupported Python never reaches the lexer or a decorator that
    # fails with a confusing `NameError`.
    from diagnostics.host import UnsupportedInterpreterError, require_supported_python

    try:
        require_supported_python()
    except UnsupportedInterpreterError as error:
        print(f"error: {error.message}", file=sys.stderr)
        print(f"  help: {error.help_text}", file=sys.stderr)
        return 2

    raw_argv = argv if argv is not None else sys.argv[1:]
    if "--version" in raw_argv or "-V" in raw_argv:
        verbose = (
            "--verbose" in raw_argv or "--version" in raw_argv and "verbose" in raw_argv
        )
        from pathlib import Path as _Path

        commit = "unknown"
        try:
            probe = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=str(_Path(__file__).resolve().parent.parent),
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if probe.returncode == 0 and probe.stdout.strip():
                commit = probe.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
        built = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ",
            time.gmtime(_Path(__file__).stat().st_mtime),
        )
        if "--json" in raw_argv:
            import sys as _sys

            payload = {
                "name": "polyglot-lang",
                "version": "0.5.0",
                "commit": commit,
                "build_time": built,
                "python": _sys.version.split()[0],
                "tools": {
                    tool: shutil.which(tool)
                    for tool in ("cargo", "rustc", "zig", "cc", "wasmtime")
                },
            }
            print(json.dumps(payload))
            return 0
        print("polyglot-lang 0.5.0")
        if verbose or "--verbose" in raw_argv:
            import sys as _sys

            print(f"commit: {commit}")
            print(f"build: {built}")
            print(f"python: {_sys.version.split()[0]}")
            # toolchain probes
            for tool in ("cargo", "rustc", "zig", "cc", "wasmtime"):
                path = shutil.which(tool)
                print(f"{tool}: {path if path else 'not found'}")
            from backends import get_backend

            for name in ("python", "native", "c99", "zig", "wasm", "jit"):
                try:
                    get_backend(name, trusted=True)
                    print(f"backend {name}: available")
                except Exception as error:
                    print(f"backend {name}: unavailable ({error})")
        return 0
    parser = parser_for_run()
    argv, cfg_values = _extract_cfg(raw_argv)
    from compiler.analysis.cfg import configure, parse_assignment

    values: dict[str, str] = {}
    for text in cfg_values:
        key, value = parse_assignment(text)
        values[key] = value
    configure(values)
    if not argv:
        parser.print_help()
        recent = _recent_commands()
        if recent:
            print()
            print("Recent commands:")
            for entry in recent[-5:]:
                print(f"  polyglot {entry}")
        print()
        print("First time? Run `polyglot doctor`.")
        return 0
    args = parser.parse_args(argv)
    if getattr(args, "global_no_color", False):
        os.environ["NO_COLOR"] = "1"
    if getattr(args, "global_debug", False):
        os.environ["POLYGLOT_DEBUG"] = "1"
        args.verbose = True
    if getattr(args, "global_disable_telemetry", False) or getattr(
        args, "disable_telemetry", False
    ):
        os.environ["POLYGLOT_DISABLE_TELEMETRY"] = "1"
    if getattr(args, "global_quiet", False) and hasattr(args, "quiet"):
        args.quiet = True
    if getattr(args, "global_verbose", False):
        args.verbose = True
    if getattr(args, "global_json", False) and hasattr(args, "json"):
        args.json = True
    _remember_command(argv)
    global _DIAG_LANG
    _DIAG_LANG = getattr(args, "lang", None)
    try:
        return int(args.func(args))
    except UntrustedCompileError as error:
        _print_error(
            error,
            verbose=getattr(args, "verbose", False),
            error_format=getattr(args, "error_format", "text"),
        )
        _close_abandoned_coroutines(error)
        return 2 if args.command == "compile" else 1
    except BrokenPipeError:
        # `polyglot ... | head` closes the pipe while output is still being
        # written. The work is already done, so report the shell convention
        # (141) and keep the interpreter from printing a shutdown traceback.
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
        except (OSError, AttributeError):
            pass
        return 141
    except Exception as error:
        if args.command == "check" and getattr(args, "json", False):
            print(json.dumps({"ok": False, "diagnostics": [_error_payload(error)]}))
            return 1
        if args.command == "check" and getattr(args, "quiet", False):
            print(_format_five_line(error).splitlines()[0], file=sys.stderr)
            return 1
        _print_error(
            error,
            verbose=getattr(args, "verbose", False),
            error_format=getattr(args, "error_format", "text"),
        )
        if args.command == "compile" and isinstance(error, UntrustedCompileError):
            return 2
        _close_abandoned_coroutines(error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
