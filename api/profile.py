"""`polyglot profile`: cProfile around the Python backend's execution.

The compile phase is deliberately outside the profile: translation is a fixed
per-file cost and profiling it would drown the program's own functions. What is
measured is ``main()`` and everything it calls through the translated module.

Generated functions execute with the filename ``<polyglot>``; that is how this
module can tell a program function from the runtime helpers the translator
injects into every module.
"""

from __future__ import annotations

import cProfile
import io
import pstats
from dataclasses import dataclass

PROGRAM_MARKER = "<polyglot>"

NOISE_NAMES = frozenset(
    {
        "<method 'disable' of '_lsprof.Profiler' objects>",
        "<built-in method builtins.exec>",
        "<built-in method builtins.compile>",
        "<built-in method _io.open_code>",
        "<built-in method marshal.loads>",
    }
)


@dataclass(frozen=True)
class Entry:
    name: str
    calls: int
    tottime: float
    cumtime: float
    program: bool

    @property
    def label(self) -> str:
        return "program" if self.program else "runtime"


@dataclass(frozen=True)
class ProfileRun:
    entries: list[Entry]
    elapsed: float
    result: object
    total_calls: int

    @property
    def program_entries(self) -> list[Entry]:
        return [entry for entry in self.entries if entry.program]


def collect(stats: pstats.Stats) -> list[Entry]:
    """Turn a pstats object into entries, dropping profiler plumbing."""
    entries: list[Entry] = []
    for (filename, _line, name), (
        _cc,
        calls,
        tottime,
        cumtime,
        _callers,
    ) in stats.stats.items():
        if name in NOISE_NAMES or name.startswith("<built-in method builtins."):
            continue
        if filename == "~" and name == "<built-in method builtins.isinstance>":
            continue
        entries.append(
            Entry(
                name=name,
                calls=calls,
                tottime=tottime,
                cumtime=cumtime,
                program=filename == PROGRAM_MARKER,
            )
        )
    return entries


def profile(program, backend) -> ProfileRun:
    """Compile, run ``main`` under cProfile, and return the timing entries."""
    namespace = backend.compile(program)
    main = namespace.get("main")
    profiler = cProfile.Profile()
    profiler.enable()
    try:
        result = main() if callable(main) else None
    finally:
        profiler.disable()
    stats = pstats.Stats(profiler, stream=io.StringIO())
    entries = collect(stats)
    elapsed = stats.total_tt
    return ProfileRun(
        entries=sorted(entries, key=lambda entry: -entry.tottime),
        elapsed=elapsed,
        result=result,
        total_calls=int(stats.total_calls),
    )


def _ms(seconds: float) -> str:
    return f"{seconds * 1000:.2f}"


def render(run: ProfileRun, limit: int = 12, *, hotspots: bool = False) -> list[str]:
    """Render the timing table; the note is part of the output on purpose.

    With ``hotspots`` only the program's own functions are shown, sorted by
    self time: the runtime helpers the translator injects are omitted because
    they are not what the user can change.
    """
    program = sorted(run.program_entries, key=lambda entry: -entry.tottime)
    runtime = sorted(
        (e for e in run.entries if not e.program), key=lambda e: -e.tottime
    )
    lines = [
        f"profile: {run.total_calls} calls, {_ms(run.elapsed)} ms measured (Python backend, cProfile)",
        "",
        f"  {'function':<28}{'calls':>8}{'self ms':>10}{'total ms':>10}  kind",
    ]
    rows = (
        program[:limit]
        if hotspots
        else program[:limit] + runtime[: max(0, limit - len(program))]
    )
    for entry in rows:
        lines.append(
            f"  {entry.name[:28]:<28}{entry.calls:>8}{_ms(entry.tottime):>10}{_ms(entry.cumtime):>10}  {entry.label}"
        )
    if not rows:
        lines.append("  (no entries: the program body was too short to sample)")
    if hotspots and rows:
        lines.insert(1, "hotspots: program functions only, ordered by self time")
    lines += [
        "",
        "self time excludes callees; total time includes them. Instrumentation overhead is",
        "included and absolute numbers are host timings, not a benchmark. `runtime` rows are",
        "the helpers the translator injects, so a program function that never appears there",
        "means its work was attributed to a helper it calls.",
    ]
    if run.result is not None:
        lines.append(f"main() = {run.result}")
    return lines
