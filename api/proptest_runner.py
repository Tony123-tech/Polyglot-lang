"""A killable worker for `polyglot test --generate --timeout / --parallel`.

The in-process property runner cannot interrupt itself: Python has no portable
way to stop a thread that is inside a loop. That is why a function containing a
loop was skipped rather than run — a skip is honest, a hang is not.

This module gives the run a process to kill:

* the parent shards the cases and starts one child per shard, each in its own
  session so a deadline can kill the whole group (a child that spawned helpers
  does not outlive the deadline);
* a shard that misses its deadline is killed and reported as timed out, which is
  an outcome rather than a crash;
* with `--parallel` the same mechanism gives real parallelism, because the
  shards are separate processes instead of threads that the GIL would serialise.

The child writes its share as JSON to a file and exits; the parent merges the
payloads back into one `Report` so the printed output does not depend on how
the run was split.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from api.proptest import Report, from_payload, plan, run_cases, to_payload
from backends import get_backend


@dataclass
class DistributedRun:
    """A merged report plus the shards that failed to finish."""

    report: Report
    timed_out: list[int] = field(default_factory=list)
    crashed: dict[int, str] = field(default_factory=dict)

    @property
    def failed(self) -> bool:
        return bool(self.timed_out or self.crashed) or self.report.failed > 0


def _worker_main(argv: list[str]) -> int:
    path, index, count, out_path = argv[0], int(argv[1]), int(argv[2]), argv[3]
    include_loops = "--include-loops" in argv
    name_filter = None
    if "--filter" in argv:
        name_filter = argv[argv.index("--filter") + 1]

    from compiler.core.include_expander import load_program

    program = load_program(path)
    namespace = get_backend("python", trusted=True).compile(program)

    # The plan is built without running anything, so a case that never returns
    # is still only one shard's problem; the shard is a slice of the same list
    # every worker builds, which is what makes the split deterministic.
    planned = plan(program, name_filter=name_filter, run_looping=include_loops)
    shard = planned.cases[index::count]
    outcomes = run_cases(namespace, shard, planned.declared, fail_fast=False)
    report = Report(outcomes, planned.considered, planned.skipped)
    payload = to_payload(report)
    # The position each outcome had in the whole list, so the merge can restore
    # the order a serial run would have printed rather than the shard order.
    payload["order"] = [index + position * count for position in range(len(outcomes))]
    Path(out_path).write_text(json.dumps(payload), encoding="utf-8")
    return 0


def _kill_group(process: subprocess.Popen[str]) -> None:
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        process.kill()


def run_distributed(
    path: str,
    *,
    timeout: float | None,
    parallel: int,
    name_filter: str | None = None,
    include_loops: bool | None = None,
) -> DistributedRun:
    """Run the generated cases in child processes, with a deadline.

    `include_loops` defaults to whether a deadline exists: a run that can be
    killed may probe a loop, a run that cannot must still skip it.
    """
    if parallel < 1:
        raise ValueError(f"parallel must be at least 1, got {parallel}")
    if include_loops is None:
        include_loops = timeout is not None

    # Compile once in the parent before any child starts. A source error is a
    # five-line diagnostic from the checker, and a child that dies on it would
    # reduce that to an exit code; compiling here keeps the message the same as
    # the in-process path.
    from compiler.core.include_expander import load_program

    get_backend("python", trusted=True).compile(load_program(path))

    shards = parallel
    processes: list[subprocess.Popen[str]] = []
    outputs: list[Path] = []
    run = DistributedRun(Report([], [], {}))

    with tempfile.TemporaryDirectory(prefix="polyglot-proptest-") as scratch:
        for index in range(shards):
            out_path = Path(scratch) / f"shard-{index}.json"
            outputs.append(out_path)
            argv = [
                sys.executable,
                "-m",
                "api.proptest_runner",
                path,
                str(index),
                str(shards),
                str(out_path),
            ]
            if include_loops:
                argv.append("--include-loops")
            if name_filter:
                argv.extend(["--filter", name_filter])
            processes.append(
                subprocess.Popen(
                    argv,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    start_new_session=True,
                )
            )

        for index, process in enumerate(processes):
            try:
                _stdout, stderr = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                _kill_group(process)
                process.communicate()
                run.timed_out.append(index)
                continue
            if process.returncode != 0:
                run.crashed[index] = (
                    (stderr or "").strip().splitlines()[-1:]
                    and ((stderr or "").strip().splitlines()[-1])
                    or f"exit code {process.returncode}"
                )

        ordered: list[tuple[int, object]] = []
        considered: list[str] = []
        skipped: dict[str, str] = {}
        for out_path in outputs:
            if not out_path.exists():
                continue
            payload = json.loads(out_path.read_text(encoding="utf-8"))
            shard_report = from_payload(payload)
            positions = payload.get("order", list(range(len(shard_report.outcomes))))
            ordered.extend(zip(positions, shard_report.outcomes))
            for name in shard_report.considered:
                if name not in considered:
                    considered.append(name)
            skipped.update(shard_report.skipped)
        ordered.sort(key=lambda pair: pair[0])
        run.report = Report([outcome for _at, outcome in ordered], considered, skipped)
    return run


def main(argv: list[str] | None = None) -> int:
    return _worker_main(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
