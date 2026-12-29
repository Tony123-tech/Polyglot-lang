"""Conservative cloud-side fuzz loop.

This driver keeps the local Mac workflow in one place without depending on an
external ``gen_fuzz.py``:

* copy the trackable ``fuzz_seeds/*`` files into ``build/fuzz/seeds`` without
  deleting anything already there;
* evaluate the seed directory through the normal oracle path so coverage is
  recorded even when a single-coverage probe cannot capture a label;
* run a slow Grammarinator round (default 30 cases, one worker, unbounded case
  count, minimized candidates) with ``build/fuzz/seeds`` as starting seeds;
* every third round, clear global coverage and re-evaluate the full corpus;
* sleep between rounds and append every command, result and coverage summary to
  ``fuzz_loop_final.txt``;
* watch swap pressure and fall back to one worker plus a longer nap when the
  host is paging.

Suspects and ``false_diag`` cases are written to ``build/fuzz/cases`` or the
backend artifact directory by the normal fuzzer.  This loop deliberately does
not replay them: run ``fast_fuzz --replay`` separately after the loop stops.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import fast_fuzz, fuzz_corpus, fuzz_targets, fuzz_timeouts

REPO = Path(__file__).resolve().parent.parent
BUILD = REPO / "build" / "fuzz"
DEFAULT_SEEDS = REPO / "fuzz_seeds"
DEFAULT_SEED_TARGET = BUILD / "seeds"
DEFAULT_CORPUS = BUILD / "corpus"
DEFAULT_CACHE = BUILD / "coverage.json"
DEFAULT_ARTIFACTS = BUILD
DEFAULT_LOG = REPO / "fuzz_loop_final.txt"


def copy_seeds(source: Path, target: Path) -> int:
    """Copy ``source`` files into ``target``; keep unrelated target files."""
    source = Path(source)
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    if not source.is_dir():
        return 0
    copied = 0
    for path in sorted(source.iterdir()):
        if not path.is_file():
            continue
        destination = target / path.name
        if destination.exists() and destination.read_bytes() == path.read_bytes():
            copied += 1
            continue
        shutil.copy2(path, destination)
        copied += 1
    return copied


def sync_seeds_to_corpus(seeds_dir: Path) -> int:
    """Harvest parseable seed files into the mutable corpus (deduplicated)."""
    seeds_dir = Path(seeds_dir)
    if not seeds_dir.is_dir():
        return 0
    added = 0
    for path in sorted(seeds_dir.glob("*.poly")):
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if not source.strip() or fuzz_targets.parse_error(source):
            continue
        fuzz_corpus.harvest(REPO, source, f"seed_{path.stem}")
        added += 1
    return added


def _append(log_path: Path, text: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(text)
        if not text.endswith("\n"):
            handle.write("\n")


def _run_logged(command: Sequence[str], log_path: Path) -> int:
    """Run one command, appending its command line, output and exit code."""
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    _append(log_path, f"\n[{started}] $ {' '.join(str(part) for part in command)}")
    finished = subprocess.run(
        list(command),
        cwd=REPO,
        check=False,
        capture_output=True,
        text=True,
    )
    output = (finished.stdout or "") + (finished.stderr or "")
    if output:
        _append(log_path, output.rstrip())
    _append(log_path, f"exit={finished.returncode}")
    return finished.returncode


def grammarinator_command(args: Any, workers: int) -> list[str]:
    command = [
        sys.executable,
        str(REPO / "tools" / "fast_fuzz.py"),
        "--backend",
        args.backend,
        "--cases",
        str(args.cases),
        "--workers",
        str(workers),
        "--keep-going",
        "--seed-dir",
        str(args.seed_target),
        "--cache",
        str(args.cache),
        "--artifacts",
        str(args.artifacts),
    ]
    if args.minimize:
        command.append("--minimize")
    if args.bias:
        command.append("--bias-for-missing-coverage")
    return command


def clear_coverage_command(args: Any) -> list[str]:
    return [
        sys.executable,
        str(REPO / "tools" / "fast_fuzz.py"),
        "--clear-coverage",
        "--cache",
        str(args.cache),
    ]


def corpus_command(args: Any, directory: Path | None = None) -> list[str]:
    target = directory or args.corpus_dir
    return [
        sys.executable,
        str(REPO / "tools" / "fast_fuzz.py"),
        "--corpus-dir",
        str(target),
        "--cache",
        str(args.cache),
        "--artifacts",
        str(args.artifacts),
    ]


def missing_command(args: Any) -> list[str]:
    return [
        sys.executable,
        str(REPO / "tools" / "fast_fuzz.py"),
        "--missing-labels",
        "--cache",
        str(args.cache),
    ]


def pressure(args: Any) -> tuple[bool, float, int]:
    """Return ``(paging, swap_fraction, effective_workers)``."""
    swap = fuzz_timeouts.swap_fraction()
    paging = swap >= fuzz_timeouts.SWAP_THRESHOLD
    available = fast_fuzz.available_memory_mb()
    workers = max(1, args.workers)
    if paging or (available is not None and available < fast_fuzz.LOW_MEMORY_MB):
        workers = 1
    return paging, swap, workers


def run_loop(args: Any) -> int:
    log_path = Path(args.log)
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    _append(
        log_path,
        f"=== fuzz loop start {started} ===\n"
        f"seeds={args.seeds_dir} -> {args.seed_target}\n"
        f"cases={args.cases} workers={args.workers} "
        f"sleep={args.sleep}s replay_every={args.replay_every} "
        f"rounds={args.rounds or 'until interrupted'}\n"
        "note: suspects / false_diag replay is separate; do not replay inside "
        "the long fuzz loop",
    )
    copied = copy_seeds(args.seeds_dir, args.seed_target)
    synced = sync_seeds_to_corpus(args.seed_target)
    _append(
        log_path,
        f"seeds: copied/preserved={copied}, synced_to_corpus={synced} -> "
        f"{args.seed_target}",
    )
    # Establish initial coverage from the starting examples through the oracle,
    # not only from a single-coverage label probe.
    _run_logged(corpus_command(args, args.seed_target), log_path)

    round_no = 0
    try:
        while args.rounds <= 0 or round_no < args.rounds:
            round_no += 1
            paging, swap, workers = pressure(args)
            note = f"\n=== round {round_no} === swap={swap:.0%} workers={workers}"
            if paging:
                note += " (paging: load reduced, longer nap after this round)"
            _append(log_path, note)
            _run_logged(grammarinator_command(args, workers), log_path)
            if round_no % max(1, args.replay_every) == 0:
                _append(
                    log_path,
                    f"=== round {round_no}: clear coverage and re-evaluate full corpus ===",
                )
                sync_seeds_to_corpus(args.seed_target)
                _run_logged(clear_coverage_command(args), log_path)
                _run_logged(corpus_command(args), log_path)
            _run_logged(missing_command(args), log_path)
            if args.rounds > 0 and round_no >= args.rounds:
                break
            nap = float(args.sleep) * (2.0 if paging else 1.0)
            _append(log_path, f"sleep {nap:g}s")
            time.sleep(nap)
    except KeyboardInterrupt:
        _append(log_path, "interrupted by user; stopping loop")
    _append(log_path, f"=== fuzz loop stop {time.strftime('%Y-%m-%d %H:%M:%S')} ===")
    print(f"fuzz loop log: {log_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fuzz_loop",
        description="Conservative cloud-side Grammarinator fuzz loop.",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=0,
        metavar="N",
        help="round count (0 = run until interrupted)",
    )
    parser.add_argument("--cases", type=int, default=30, metavar="N")
    parser.add_argument("--workers", type=int, default=1, metavar="N")
    parser.add_argument(
        "--backend",
        choices=("grammarinator", "inhouse"),
        default="grammarinator",
    )
    parser.add_argument("--minimize", action="store_true", default=True)
    parser.add_argument("--no-minimize", dest="minimize", action="store_false")
    parser.add_argument(
        "--bias",
        action="store_true",
        help="pass --bias-for-missing-coverage to the backend",
    )
    parser.add_argument("--sleep", type=float, default=40.0, metavar="SECONDS")
    parser.add_argument(
        "--replay-every",
        type=int,
        default=3,
        metavar="N",
        help="every Nth round clear coverage and re-evaluate corpus",
    )
    parser.add_argument("--seeds-dir", type=Path, default=DEFAULT_SEEDS)
    parser.add_argument("--seed-target", type=Path, default=DEFAULT_SEED_TARGET)
    parser.add_argument("--corpus-dir", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--artifacts", type=Path, default=DEFAULT_ARTIFACTS)
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run_loop(args)


if __name__ == "__main__":
    raise SystemExit(main())
