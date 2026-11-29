"""Re-run a program when its file changes.

Standard library only: no `watchdog`, no inotify binding, no thread pool. A
poll on `stat().st_mtime_ns` plus `st_size` is enough for a REPL-like loop on
one file, and it behaves the same on every platform the tool supports. The
clock and the sleep are injected so tests can drive the loop without waiting.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class WatchResult:
    runs: int = 0
    interrupted: bool = False
    missing: bool = False
    stamps: list[tuple[int, int]] = field(default_factory=list)


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def watch(
    path: str,
    run_once,
    *,
    interval: float = 0.25,
    sleep=time.sleep,
    stop=None,
    max_waits: int | None = None,
) -> WatchResult:
    """Run once, then again whenever ``path`` changes.

    ``run_once`` returns an exit code; a failing run does not stop watching — the
    point of the loop is to keep trying while the file is being edited.
    """
    target = Path(path)
    result = WatchResult()
    if stop is None:
        import threading

        stop = threading.Event()
    stamp = _stamp(target)
    if stamp is None:
        result.missing = True
        return result

    while True:
        result.stamps.append(stamp)
        try:
            run_once()
        except KeyboardInterrupt:
            result.interrupted = True
            return result
        result.runs += 1
        waits = 0
        while not stop.is_set():
            sleep(interval)
            waits += 1
            new_stamp = _stamp(target)
            if new_stamp is None:
                result.missing = True
                return result
            if new_stamp != stamp:
                stamp = new_stamp
                break
            if max_waits is not None and waits >= max_waits:
                return result
        if stop.is_set():
            return result
        if max_waits is not None and waits >= max_waits:
            return result


def watch_loop(path: str, run_once, *, interval: float = 0.25) -> int:
    """The CLI entry: prints a line before each run, exits 0 on Ctrl-C."""

    def _run() -> None:
        print(f"--- {path} ---", flush=True)
        sys.stdout.flush()
        try:
            run_once()
        except Exception as error:
            print(f"{type(error).__name__}: {error}", file=sys.stderr)
        sys.stdout.flush()
        sys.stderr.flush()

    try:
        result = watch(path, _run, interval=interval)
    except KeyboardInterrupt:
        return 0
    if result.missing:
        print(f"error: '{path}' does not exist", file=sys.stderr)
        return 1
    return 0
