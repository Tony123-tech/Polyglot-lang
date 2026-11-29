"""Measure the pipeline on this machine and print the numbers.

`polyglot bench` is informational by design: wall-clock ratios on a loaded
laptop or a shared runner say more about the machine than about the compiler,
so nothing here is a pass/fail threshold. What it does report is honest — the
median of real runs, the program, and the iteration count — so two machines can
be compared by running the same command.
"""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass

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


def _median_sample(name: str, fn, rounds: int) -> Sample:
    times: list[int] = []
    for _ in range(rounds):
        start = time.perf_counter_ns()
        fn()
        times.append(time.perf_counter_ns() - start)
    return Sample(name=name, time_ns=int(statistics.median(times)))


def measure(source: str = SAMPLE, *, rounds: int = 5) -> list[Sample]:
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
    return [
        _median_sample("lex", lex_only, rounds),
        _median_sample("lex+parse", lex_parse, rounds),
        _median_sample("lex+parse+translate", translate, rounds),
        _median_sample("compile+run", compile_and_run, rounds),
    ]


def report(samples: list[Sample], *, rounds: int) -> list[str]:
    lines = [
        "polyglot bench — measured here, informational",
        "",
        f"  median of {rounds} runs over a 21-line sample program",
    ]
    for sample in samples:
        lines.append(f"  {sample.name:<22} {sample.time_ns / 1_000_000:>10.3f} ms")
    lines.append("")
    lines.append(
        "these numbers describe this machine; a ratio between two boxes is a hint, "
        "not a verdict"
    )
    return lines
