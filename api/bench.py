"""Measure the pipeline on this machine and print the numbers.

`polyglot bench` is informational by design: wall-clock ratios on a loaded
laptop or a shared runner say more about the machine than about the compiler,
so nothing here is a pass/fail threshold. What it does report is honest — the
median of real runs, the program, and the iteration count — so two machines can
be compared by running the same command.
"""

from __future__ import annotations

import json
import statistics
import time
from dataclasses import dataclass
from pathlib import Path

SAMPLE = """fn fib(n: i64) -> i64 {
    if n < 2 { n } else { fib(n - 1) + fib(n - 2) }
}
fn main() -> i64 {
    let mut total = 0;
    for i in 0..20 {
        total = total + i;
    }
    fib(12) + total
}
"""


@dataclass(frozen=True)
class Sample:
    name: str
    time_ns: int


def _median_sample(name: str, fn, rounds: int, warmup: int = 0) -> Sample:
    times: list[int] = []
    for _ in range(warmup):
        fn()
    for _ in range(rounds):
        start = time.perf_counter_ns()
        fn()
        times.append(time.perf_counter_ns() - start)
    return Sample(name=name, time_ns=int(statistics.median(times)))


def measure(source: str = SAMPLE, *, rounds: int = 5, warmup: int = 0) -> list[Sample]:
    """Time the front end, the translation, and compile+run separately."""
    from backends.python.translator import Translator
    from compiler.core.lexer import lex
    from compiler.core.parser import parse

    def lex_only():
        lex(source)

    def lex_parse():
        parse(lex(source))

    def translate():
        Translator().translate_program(parse(lex(source)))

    def compile_and_run():
        namespace = Translator().compile_rust(parse(lex(source)))
        namespace["main"]()

    rounds = max(1, rounds)
    warmup = max(0, warmup)
    return [
        _median_sample("lex", lex_only, rounds, warmup),
        _median_sample("lex+parse", lex_parse, rounds, warmup),
        _median_sample("lex+parse+translate", translate, rounds, warmup),
        _median_sample("compile+run", compile_and_run, rounds, warmup),
    ]


def profile_hotspots(source: str = SAMPLE, *, limit: int = 12) -> list[str]:
    """Profile the sample's ``main`` and show only the program's own functions."""
    from api.profile import profile, render
    from backends import get_backend
    from compiler.core.lexer import lex
    from compiler.core.parser import parse

    program = parse(lex(source))
    run = profile(program, get_backend("python", trusted=True))
    return render(run, limit, hotspots=True)


def compare(
    samples: list[Sample], baseline_path: str, *, threshold: float | None = None
) -> list[str]:
    """Compare this run with a `bench --json` file; informational, no verdict."""
    try:
        payload = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
        baseline = {
            item["name"]: float(item["median_ms"]) for item in payload["samples"]
        }
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(f"cannot read baseline {baseline_path}: {error}") from error
    lines = [
        f"bench compare against {baseline_path} (baseline medians, informational)",
        "",
        f"  {'sample':<22}{'baseline ms':>12}{'now ms':>10}{'ratio':>8}",
    ]
    for sample in samples:
        if sample.name not in baseline:
            lines.append(
                f"  {sample.name:<22}{'—':>12}{sample.time_ns / 1_000_000:>10.3f}{'—':>8}"
            )
            continue
        before = baseline[sample.name]
        now = sample.time_ns / 1_000_000
        ratio = now / before if before else float("inf")
        marker = ""
        if threshold is not None and before > 0:
            slowdown = (now - before) / before * 100.0
            if slowdown > threshold:
                marker = f"  regression: +{slowdown:.1f}% exceeds {threshold:g}%"
        lines.append(
            f"  {sample.name:<22}{before:>12.3f}{now:>10.3f}{ratio:>8.2f}x{marker}"
        )
    lines.append("")
    lines.append(
        "a ratio between two runs is a hint, not a verdict; different machines "
        "and different load produce different numbers"
    )
    return lines


def report(samples: list[Sample], *, rounds: int, warmup: int = 0) -> list[str]:
    lines = [
        "polyglot bench — measured here, informational",
        "",
        f"  median of {rounds} runs over a 21-line sample program"
        + (f" ({warmup} warm-up run(s) discarded)" if warmup else ""),
    ]
    for sample in samples:
        lines.append(f"  {sample.name:<22} {sample.time_ns / 1_000_000:>10.3f} ms")
    lines.append("")
    lines.append(
        "these numbers describe this machine; a ratio between two boxes is a hint, "
        "not a verdict"
    )
    return lines
