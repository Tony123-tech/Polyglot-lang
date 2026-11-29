"""Performance regression check against a stored baseline (item 37).

This compares a median wall-clock time against a recorded number on the *same*
machine. It is not a benchmark and not a gate on absolute speed: another host,
another Python build, or a busy CI runner will differ, which is why the shipped
baseline records the machine it came from and why the default tolerance is
generous.

`--record` writes the baseline; `--check` compares. The comparison is a ratio of
medians with a tolerance, and the output always prints both numbers so a
reviewer can see the size of a change instead of only a pass/fail.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path

DEFAULT_BASELINE = Path(__file__).resolve().parent / "perf-baseline.json"
DEFAULT_TOLERANCE = 1.35

WORKLOAD = """\
fn fib(n: i64) -> i64 {
    if n < 2 { n } else { fib(n - 1) + fib(n - 2) }
}

fn sum_loop(n: i64) -> i64 {
    let mut total: i64 = 0;
    for i in 0..n {
        total = total + i;
    }
    total
}

fn main() -> i64 {
    fib(18) + sum_loop(20000)
}
"""


@dataclass(frozen=True)
class Baseline:
    workload: str
    median_seconds: float
    recorded_on: str
    version: str


@dataclass(frozen=True)
class Verdict:
    ok: bool
    baseline_seconds: float
    measured_seconds: float
    tolerance: float

    @property
    def ratio(self) -> float:
        return (
            self.measured_seconds / self.baseline_seconds
            if self.baseline_seconds
            else 0.0
        )

    def render(self) -> list[str]:
        verdict = "within tolerance" if self.ok else "regression"
        return [
            f"perf: {verdict} (ratio {self.ratio:.2f}, tolerance {self.tolerance:.2f})",
            f"  baseline {self.baseline_seconds * 1000:.1f} ms -> measured {self.measured_seconds * 1000:.1f} ms",
            "  same-machine comparison only; absolute numbers are host timings",
        ]


def measure(source: str = WORKLOAD, repeats: int = 5) -> float:
    """Median seconds to compile and run the workload, in this process."""
    from backends import get_backend
    from compiler.core.lexer import lex
    from compiler.core.parser import parse

    backend = get_backend("python", trusted=True)
    samples: list[float] = []
    for _ in range(repeats):
        started = time.perf_counter()
        program = parse(lex(source))
        namespace = backend.compile(program)
        main = namespace.get("main")
        if callable(main):
            main()
        samples.append(time.perf_counter() - started)
    return statistics.median(samples)


def evaluate(
    baseline: Baseline, measured: float, tolerance: float = DEFAULT_TOLERANCE
) -> Verdict:
    ok = measured <= baseline.median_seconds * tolerance
    return Verdict(ok, baseline.median_seconds, measured, tolerance)


def load(path: Path = DEFAULT_BASELINE) -> Baseline:
    data = json.loads(path.read_text(encoding="utf-8"))
    return Baseline(
        workload=str(data["workload"]),
        median_seconds=float(data["median_seconds"]),
        recorded_on=str(data.get("recorded_on", "unknown")),
        version=str(data.get("version", "unknown")),
    )


def record(path: Path = DEFAULT_BASELINE, repeats: int = 5) -> Baseline:
    median = measure(repeats=repeats)
    from api.upgrade import current_version

    baseline = Baseline(
        workload="fib(18) + sum_loop(20000)",
        median_seconds=median,
        recorded_on=f"{platform.system()} {platform.machine()} / Python {platform.python_version()}",
        version=current_version(),
    )
    path.write_text(
        json.dumps(
            {
                "workload": baseline.workload,
                "median_seconds": round(median, 6),
                "recorded_on": baseline.recorded_on,
                "version": baseline.version,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return baseline


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare execution time against a stored baseline."
    )
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE))
    parser.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE)
    parser.add_argument("--repeats", type=int, default=5)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--record", action="store_true")
    group.add_argument("--check", action="store_true")
    group.add_argument("--show", action="store_true")
    args = parser.parse_args(argv)

    path = Path(args.baseline)
    if args.record:
        baseline = record(path, args.repeats)
        print(
            f"recorded {baseline.median_seconds * 1000:.1f} ms on {baseline.recorded_on}"
        )
        return 0
    if args.show:
        if not path.exists():
            print(f"no baseline at {path}", file=sys.stderr)
            return 1
        baseline = load(path)
        print(
            f"{baseline.median_seconds * 1000:.1f} ms ({baseline.workload}) recorded on {baseline.recorded_on}"
        )
        return 0
    if not path.exists():
        print(f"error: no baseline at {path}; run --record first", file=sys.stderr)
        return 1
    verdict = evaluate(load(path), measure(repeats=args.repeats), args.tolerance)
    for line in verdict.render():
        print(line)
    return 0 if verdict.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
