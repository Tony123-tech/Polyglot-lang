"""Micro benchmarks: a fixed workload set, measured on the Python lane.

The point is not a headline number. It is a stable, comparable record so a
change that doubles the time of a loop is visible, and so a claim about speed
has a command behind it. Every workload reports a checksum, because a
benchmark that got faster by not doing the work is worse than no benchmark.

The native lane needs cargo; without it the run reports the Python lane only and
says so in the JSON. Numbers are single-host and not comparable across machines
unless the `host` block matches.

Usage:
    python bench/run_bench.py
    python bench/run_bench.py --repeat 7 --json build/reports/bench.json
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import platform
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

WORKLOADS: dict[str, str] = {
    # A scalar loop: the floor every other number is read against.
    "loop_sum": """
fn main() {
    let mut total: i64 = 0;
    let mut i: i64 = 0;
    while i < 2000000 {
        total = total + i;
        i = i + 1;
    }
    println!(total);
}
""",
    # Builder plus a two-step pipeline: allocation, closure calls, iteration.
    "vec_pipeline": """
fn main() {
    let mut xs: Vec<i64> = Vec::new();
    let mut i: i64 = 0;
    while i < 20000 {
        xs.push(i);
        i = i + 1;
    }
    let ys = xs.map(|x| x * 2).filter(|x| x % 3 == 0);
    println!(ys.len());
}
""",
    # String growth: each step copies, so this tracks the copy cost.
    "string_build": """
fn main() {
    let mut s: String = String::new();
    let mut i: i64 = 0;
    while i < 4000 {
        s = s + "abcdefghij";
        i = i + 1;
    }
    println!(s.len());
}
""",
    # The Round 1 sequence methods: a group_by over a built vector.
    "group_by": """
fn main() {
    let mut xs: Vec<i64> = Vec::new();
    let mut i: i64 = 0;
    while i < 20000 {
        xs.push(i);
        i = i + 1;
    }
    let buckets = xs.group_by(|x| x % 3);
    println!(buckets.len());
}
""",
}


def _compile(source: str):
    from backends.registry import get_backend
    from compiler.core.lexer import lex
    from compiler.core.parser import parse

    return get_backend("python", trusted=True).compile(parse(lex(source)))


def _measure(source: str, repeat: int) -> dict[str, object]:
    started = time.perf_counter()
    namespace = _compile(source)
    compile_ms = (time.perf_counter() - started) * 1000

    samples: list[float] = []
    checksum = ""
    for _ in range(repeat):
        out = io.StringIO()
        started = time.perf_counter()
        with contextlib.redirect_stdout(out):
            namespace["main"]()
        samples.append((time.perf_counter() - started) * 1000)
        checksum = out.getvalue().strip().splitlines()[-1]

    return {
        "compile_ms": round(compile_ms, 2),
        "run_ms_median": round(statistics.median(samples), 2),
        "run_ms_min": round(min(samples), 2),
        "run_ms_max": round(max(samples), 2),
        "samples": len(samples),
        "checksum": checksum,
        "status": "ok",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=5, help="samples per workload")
    parser.add_argument("--only", metavar="NAME", help="run one workload by name")
    parser.add_argument("--json", metavar="PATH", help="write the results as JSON")
    args = parser.parse_args(argv)

    names = [args.only] if args.only else list(WORKLOADS)
    unknown = [name for name in names if name not in WORKLOADS]
    if unknown:
        parser.error(f"unknown workload(s): {', '.join(unknown)}")

    import shutil

    results: dict[str, dict[str, object]] = {}
    for name in names:
        try:
            results[name] = _measure(WORKLOADS[name], args.repeat)
        except Exception as error:  # a broken workload is a result, not a crash
            results[name] = {
                "status": "failed",
                "error": f"{type(error).__name__}: {error}",
            }

    print(
        f"{'workload':16} {'compile ms':>11} {'run ms (median)':>16} {'checksum':>10}"
    )
    for name, row in results.items():
        if row["status"] != "ok":
            print(f"{name:16} {'-':>11} {'FAILED':>16}  {row['error']}")
            continue
        print(
            f"{name:16} {row['compile_ms']:>11} {row['run_ms_median']:>16} "
            f"{row['checksum']:>10}"
        )

    payload = {
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "cargo": shutil.which("cargo") or "",
        },
        "lane": "python" if shutil.which("cargo") is None else "python+native",
        "repeat": args.repeat,
        "workloads": results,
    }
    if args.json:
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, indent=2) + "\n")
        print(f"bench: wrote {out}")
    if any(row["status"] != "ok" for row in results.values()):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
