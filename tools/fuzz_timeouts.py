"""How long a lane may take, and what a timeout is allowed to be called.

Every budget in this toolchain is wall clock, and a wall clock is a property of
the machine as much as of the program.  A 50 000-case sweep on an 8 GB M1
reported 3195 `c99_hang` candidates; every one of them replayed as `agree`, and
the corpus was fine.  The box was swapping, the C binary was queued behind a
dozen `clang` processes, and a two-second budget turned "slow host" into "bug".

So the budget is a policy, not a constant, and it lives here:

* **Per lane.**  A Python lane that finishes in three milliseconds and a `cc`
  build that needs a second are not the same measurement.  Each lane has a
  floor (nothing legitimate is faster to *time out*) and a ceiling (nothing
  legitimate is slower to *finish*).
* **Dynamic.**  A program whose Python lane took 700 ms is not going to run its
  C translation in 2 s; the budget is ``MULTIPLIER`` times the baseline that
  lane has actually shown, floored and capped.
* **The baseline is remembered.**  Workers append one sample in
  ``timings.jsonl`` every few dozen cases, and the next run folds those into an
  exponential moving average per lane, so a host that is uniformly slow raises
  its own budgets instead of reporting a hang per case.
* **A timeout is a label, not a verdict.**  ``confirmed_kind`` says what a
  timeout may be *called* once it survived a re-run with the pool stopped:
  ``timeout_compile`` for a compiler that never returned, ``true_infinite_loop``
  for a program that never finished.  A timeout that does not survive is either
  ``timeout_swap`` (the host was paging) or ``timeout_cleared`` (the host was
  merely busy), and neither is a bug.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Lane:
    """One timing domain: a floor, a ceiling, and the name a hang gets."""

    floor: float
    ceiling: float
    kind: str


#: The lanes this harness measures.  ``python`` is the in-process lane;
#: ``c99_compile`` and ``zig_compile`` are compiler invocations, which are
#: minutes-not-milliseconds operations on a cold cache.
LANES: dict[str, Lane] = {
    "python": Lane(floor=0.25, ceiling=3.0, kind="lane_hang"),
    "c99_compile": Lane(floor=20.0, ceiling=90.0, kind="timeout_compile"),
    "c99_run": Lane(floor=2.0, ceiling=30.0, kind="true_infinite_loop"),
    "zig_compile": Lane(floor=60.0, ceiling=240.0, kind="timeout_compile"),
    "zig_run": Lane(floor=2.0, ceiling=30.0, kind="true_infinite_loop"),
}

#: How much slower than its own baseline a lane is allowed to be.  A 100 ms
#: program that has taken a second has been descheduled, not looped.
MULTIPLIER = 20.0

#: Above this fraction of swap used, a cleared timeout is blamed on paging.
#: An 8 GB Mac under a fuzz sweep sits at 80%; an idle server at 0%.
SWAP_THRESHOLD = 0.2

ALPHA = 0.3


def lane(name: str) -> Lane:
    """The policy for *name*, refusing a lane nobody defined."""
    try:
        return LANES[name]
    except KeyError:  # pragma: no cover - a programming error, not user input
        raise ValueError(f"unknown lane {name!r}") from None


def budget(
    name: str,
    *,
    observed: float | None = None,
    baseline: float | None = None,
) -> float:
    """The seconds *name* gets, given what this case and this host have shown.

    ``observed`` is this case's own measurement (the Python lane's duration is a
    good proxy for its C translation), ``baseline`` is the host's moving average
    for the lane.  Either may be missing; the floor then decides.
    """
    policy = lane(name)
    shown = [value for value in (observed, baseline) if value is not None]
    sample = max(shown) if shown else 0.0
    scaled = sample * MULTIPLIER
    return min(policy.ceiling, max(policy.floor, scaled))


def confirmed_kind(name: str) -> str:
    """What a re-confirmed timeout in *name* is filed as."""
    return lane(name).kind


# ---------------------------------------------------------------------------
# Swap pressure: was the host paging while this case ran?
# ---------------------------------------------------------------------------


def swap_fraction() -> float:
    """Share of swap in use, 0 when the host has none or cannot be asked."""
    try:
        if Path("/proc/meminfo").exists():
            return _linux_swap_fraction()
        if os.uname().sysname == "Darwin":
            return _darwin_swap_fraction()
    except (OSError, ValueError, AttributeError):
        return 0.0
    return 0.0


def _linux_swap_fraction() -> float:
    total = free = 0
    for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
        if line.startswith("SwapTotal:"):
            total = int(line.split()[1])
        elif line.startswith("SwapFree:"):
            free = int(line.split()[1])
    if total <= 0:
        return 0.0
    return max(0.0, min(1.0, (total - free) / total))


def _darwin_swap_fraction() -> float:
    # `vm.swapusage: total = 4096.00M  used = 3395.62M  free = 700.38M`
    finished = subprocess.run(
        ["sysctl", "-n", "vm.swapusage"],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    total = used = 0.0
    for token in finished.stdout.replace("=", " ").split():
        if token.endswith("M"):
            value = float(token[:-1])
            if total == 0.0:
                total = value
            elif used == 0.0:
                used = value
    if total <= 0:
        return 0.0
    return max(0.0, min(1.0, used / total))


def swap_in_use(threshold: float = SWAP_THRESHOLD) -> bool:
    """True when a cleared timeout is better explained by paging than by luck."""
    return swap_fraction() >= threshold


# ---------------------------------------------------------------------------
# Per-lane baselines, folded from the samples the workers leave behind
# ---------------------------------------------------------------------------


def timings_path(root: Path) -> Path:
    return root / "timings.json"


def samples_path(root: Path) -> Path:
    return root / "timings.jsonl"


def baselines(root: Path) -> dict[str, float]:
    """The per-lane averages the last runs established."""
    path = timings_path(root)
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(loaded, dict):
        return {}
    return {
        str(name): float(value)
        for name, value in loaded.items()
        if isinstance(value, (int, float)) and name in LANES
    }


def record_sample(root: Path, name: str, seconds: float) -> None:
    """Append one measurement for the next run to fold in.

    A line under the pipe buffer is atomic enough for a pool of workers to
    append to without a lock, which is why this is JSONL and not JSON.
    """
    if name not in LANES:
        return
    try:
        with samples_path(root).open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps({"lane": name, "seconds": round(seconds, 4)}) + "\n"
            )
    except OSError:
        return


def fold_samples(root: Path, alpha: float = ALPHA) -> dict[str, float]:
    """Fold `timings.jsonl` into `timings.json` and empty the log.

    The moving average is per lane, so one slow compile cannot inflate the
    budget for the Python lane and hide a real loop behind a generous clock.
    """
    known = baselines(root)
    samples = _read_samples(samples_path(root))
    if not samples:
        return known
    for name, values in samples.items():
        average = sum(values) / len(values)
        previous = known.get(name)
        known[name] = (
            average if previous is None else (alpha * average + (1 - alpha) * previous)
        )
    try:
        timings_path(root).write_text(
            json.dumps(
                {name: round(value, 4) for name, value in known.items()}, indent=2
            )
            + "\n",
            encoding="utf-8",
        )
    except OSError:
        return known
    try:
        samples_path(root).unlink()
    except OSError:
        pass
    return known


def _read_samples(path: Path) -> dict[str, list[float]]:
    collected: dict[str, list[float]] = {}
    try:
        lines: Iterable[str] = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return collected
    for line in lines:
        try:
            body: Any = json.loads(line)
            name = str(body["lane"])
            seconds = float(body["seconds"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
        if name in LANES and seconds >= 0:
            collected.setdefault(name, []).append(seconds)
    return collected


def describe(
    name: str, *, observed: float | None = None, baseline: float | None = None
) -> str:
    """The one-line explanation a report row can carry."""
    seconds = budget(name, observed=observed, baseline=baseline)
    return f"{name} budget {seconds:g}s (floor {lane(name).floor:g}s, multiplier {MULTIPLIER:g})"


__all__ = [
    "ALPHA",
    "LANES",
    "MULTIPLIER",
    "SWAP_THRESHOLD",
    "Lane",
    "baselines",
    "budget",
    "confirmed_kind",
    "describe",
    "fold_samples",
    "lane",
    "record_sample",
    "samples_path",
    "swap_fraction",
    "swap_in_use",
    "timings_path",
]
