"""Measure the suite's two speed switches against each other.

The comparison the switches exist for: the same sample of tests, run twice —
once the way it always ran (an interpreter per CLI call) and once through the
artifact cache and the persistent workers — reporting wall time, the cache's
hit rate and the workers' reuse count.

A benchmark that reports only a duration is not reviewable: a wall time can
move because the machine was busy, because a build warmed up, or because the
work changed. So every number here is paired with what the run itself counted
(`artifact cache: N hit, N miss`, `workers: N request ... N reused`), and the
sample is a fixed list of test ids rather than "whatever pytest found".

    .venv/bin/python tools/bench_suite.py                 # the default sample
    .venv/bin/python tools/bench_suite.py --repeat 2      # two rounds each way
    .venv/bin/python tools/bench_suite.py --modules tests/test_cells.py
    .venv/bin/python tools/bench_suite.py --full          # the whole fast lane

The default sample is chosen to be dominated by CLI spawns in the Python lane,
which is what these switches address. The native/cargo tests are excluded on
purpose: their cost is a compiler build, not an interpreter start, and mixing
the two would make the result say nothing about either.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "bench"

#: CLI-spawn heavy, Python-lane only, and spread across the suite's subjects so
#: a change in one lowering path cannot flatter the result.
DEFAULT_SAMPLE = [
    "tests/test_cells.py",
    "tests/test_block_valued_branches.py",
    "tests/test_combinators.py",
    "tests/test_comprehensions.py",
    "tests/test_derive.py",
    "tests/test_shared_lowering.py",
    "tests/test_return_context.py",
    "tests/test_lane_units.py",
    "tests/test_cast_parity.py",
    "tests/test_conversion_lanes.py",
    "tests/test_int_width_lowering.py",
    "tests/test_pattern_scoping.py",
    "tests/test_empty_suite.py",
    "tests/test_extend_targets.py",
]

CACHE_LINE = re.compile(
    r"artifact cache: (\d+) hit, (\d+) miss, (\d+) failed, (\d+) bypassed"
)
WORKER_LINE = re.compile(
    r"workers: (\d+) request, (\d+) served, (\d+) spawned, (\d+) reused, "
    r"(\d+) restarted, (\d+) fell back, (\d+) verified, (\d+) mismatch"
)
COUNT_LINE = re.compile(r"(\d+) passed(?:, (\d+) failed)?(?:, (\d+) skipped)?")


@dataclass
class Round:
    name: str
    seconds: float
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    cache_bypassed: int = 0
    requests: int = 0
    spawned: int = 0
    reused: int = 0
    fell_back: int = 0
    mismatches: int = 0
    outputs: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "seconds": round(self.seconds, 1),
            "passed": self.passed,
            "failed": self.failed,
            "skipped": self.skipped,
            "cache": {
                "hits": self.cache_hits,
                "misses": self.cache_misses,
                "bypassed": self.cache_bypassed,
                "hit_rate": round(
                    self.cache_hits / (self.cache_hits + self.cache_misses), 3
                )
                if (self.cache_hits + self.cache_misses)
                else 0.0,
            },
            "workers": {
                "requests": self.requests,
                "spawned": self.spawned,
                "reused": self.reused,
                "fell_back": self.fell_back,
                "mismatches": self.mismatches,
            },
        }


def _parse(output: str) -> dict[str, int]:
    found: dict[str, int] = {}
    for line in output.splitlines():
        match = CACHE_LINE.search(line)
        if match:
            found["cache_hits"], found["cache_misses"], _, found["cache_bypassed"] = (
                int(value) for value in match.groups()
            )
        match = WORKER_LINE.search(line)
        if match:
            (
                found["requests"],
                _served,
                found["spawned"],
                found["reused"],
                _restarted,
                found["fell_back"],
                _verified,
                found["mismatches"],
            ) = (int(value) for value in match.groups())
        match = COUNT_LINE.search(line)
        if match and "passed" in line:
            found["passed"] = int(match.group(1))
            found["failed"] = int(match.group(2) or 0)
            found["skipped"] = int(match.group(3) or 0)
    return found


def _toolchain_light_path() -> str:
    """``PATH`` without the directories that provide cargo or zig."""
    import shutil

    keep = []
    seen = set()
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry or entry in seen:
            continue
        seen.add(entry)
        if any(
            (Path(entry) / tool).is_file() for tool in ("cargo", "zig", "rustc")
        ):
            continue
        keep.append(entry)
    return os.pathsep.join(keep)


def run_round(
    name: str,
    targets: list[str],
    *,
    extra: list[str],
    basetemp: str,
    workers: int,
    env: dict[str, str] | None = None,
    quiet: bool = True,
) -> Round:
    command = [
        sys.executable,
        "-m",
        "pytest",
        *targets,
        "-q",
        "-o",
        f"addopts=-m 'not slow and not generated_heavy and not jit and not integration' "
        f"-n {workers} --dist worksteal --basetemp={basetemp}",
        *extra,
    ]
    started = time.perf_counter()
    completed = subprocess.run(
        command,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    seconds = time.perf_counter() - started
    output = completed.stdout + completed.stderr
    counters = _parse(output)
    result = Round(name=name, seconds=seconds, **counters)
    result.outputs = output.splitlines()[-6:]
    if not quiet:
        print("\n".join(result.outputs))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare the suite's speed switches.")
    parser.add_argument(
        "--modules", nargs="*", default=None, help="test paths to sample (default: a fixed list)"
    )
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--workers", type=int, default=2, help="pytest -n")
    parser.add_argument(
        "--basetemp-root",
        default="/tmp/polyglot-bench",
        help="where per-run basetemps go.  Defaults to /tmp because writing test "
        "executables onto the repo's host-mapped filesystem costs ~40s a link "
        "on this VM (see docs/testing.md)",
    )
    parser.add_argument("--full", action="store_true", help="run the whole fast lane")
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument(
        "--no-toolchains",
        action="store_true",
        help="hide cargo and zig from the child's PATH, so the sample measures "
        "CLI spawns in the Python lane instead of compiler builds",
    )
    args = parser.parse_args(argv)

    basetemp_root = args.basetemp_root.rstrip("/")
    targets = ["tests"] if args.full else (args.modules or DEFAULT_SAMPLE)
    OUT.mkdir(parents=True, exist_ok=True)
    child_env = None
    if args.no_toolchains:
        child_env = dict(os.environ)
        child_env["PATH"] = _toolchain_light_path()
    # Three rounds, not two: the cache and the workers are separate changes and
    # a two-round comparison would credit one for the other's work.
    modes = [
        ("plain", ["--no-cache"]),
        ("cache", []),
        ("persistent", ["--persistent-workers", "--worker-verify", "5"]),
    ]
    rounds: list[Round] = []
    for index in range(args.repeat):
        for name, extra in modes:
            rounds.append(
                run_round(
                    f"{name}-{index + 1}",
                    targets,
                    extra=extra,
                    basetemp=f"{basetemp_root}/{name}-{index}",
                    workers=args.workers,
                    env=child_env,
                )
            )

    print(f"{'round':<16}{'wall':>9}{'passed':>8}{'failed':>8}{'cache hit':>11}"
          f"{'reused':>8}{'fell back':>11}")
    for item in rounds:
        hit_rate = (
            f"{item.cache_hits}/{item.cache_hits + item.cache_misses}"
            if item.cache_hits + item.cache_misses
            else "-"
        )
        print(
            f"{item.name:<16}{item.seconds:>8.1f}s{item.passed:>8}{item.failed:>8}"
            f"{hit_rate:>11}{item.reused:>8}{item.fell_back:>11}"
        )

    def median(name: str) -> float | None:
        values = sorted(r.seconds for r in rounds if r.name.startswith(name))
        return values[len(values) // 2] if values else None

    baseline = median("plain")
    if baseline:
        for name in ("cache", "persistent"):
            value = median(name)
            if value:
                print(
                    f"median wall: {name} {value:.0f}s vs plain {baseline:.0f}s "
                    f"({baseline / value:.2f}x)"
                )

    payload = {
        "targets": targets,
        "rounds": [item.as_dict() for item in rounds],
    }
    destination = args.json or (OUT / "suite-bench.json")
    destination.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"wrote {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
