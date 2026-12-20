"""Turn the store and one run's counters into a page a human can read.

The report answers the questions a run is asked: what did it cover, where is
the code that keeps breaking, which labels still owe a verification after the
last compiler change, which comparisons did the generator keep losing (the wall
histogram), which seeds are still paying for their budget, and whether the
other emitters agreed. The JSON next to it is the same data for a script.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from tools import fuzz_state


@dataclass
class RunStats:
    """What this run saw, independent of what the store remembers."""

    cases: int = 0
    seconds: float = 0.0
    statuses: dict[str, int] = field(default_factory=dict)
    kinds: dict[str, int] = field(default_factory=dict)
    bugs: list[dict[str, Any]] = field(default_factory=list)
    harvested: int = 0
    parse_errors: int = 0
    known: int = 0
    mode: str = "fast"
    hot_round: bool = False
    scope: tuple[str, ...] = ("base", "python", "ir")
    #: Cases whose hits included a label nobody had reached.
    fresh: int = 0
    #: Mutations that only survived because a parse wall was solved.
    repairs: int = 0
    #: Comparison walls, by ``expected X, got Y`` key.
    walls: dict[str, int] = field(default_factory=dict)
    #: What each differential lane did, by status ("agree", "refused", ...).
    lanes: dict[str, int] = field(default_factory=dict)
    #: Persistent rounds this run actually completed.
    rounds: int = 1

    def rates(self) -> float:
        return self.cases / self.seconds if self.seconds else 0.0


def _walls_section(stats: RunStats) -> list[str]:
    lines = ["", "## Comparison walls", ""]
    if not stats.walls:
        return lines + ["- none hit"]
    rows = sorted(stats.walls.items(), key=lambda item: -item[1])[:12]
    lines += ["| wall | hits |", "| --- | --- |"]
    lines += [f"| `{key}` | {count} |" for key, count in rows]
    return lines


def _lanes_section(stats: RunStats) -> list[str]:
    if not stats.lanes:
        return []
    lines = ["", "## Differential lanes", ""]
    for name, count in sorted(stats.lanes.items(), key=lambda item: -item[1]):
        lines.append(f"- `{name}`: {count}")
    return lines


def _energy_section(cache: fuzz_state.Cache) -> list[str]:
    rows = cache.seed_table(limit=8)
    if not rows:
        return []
    lines = ["", "## Seed energy", "", "| seed | energy |", "| --- | --- |"]
    lines += [f"| `{key}` | {value:.2f} |" for key, value in rows]
    return lines


def render(cache: fuzz_state.Cache, stats: RunStats, artifacts: Path) -> str:
    counts = cache.counts()
    total = len(cache.targets)
    in_scope = len(cache.select(stats.scope))
    lines = [
        "# Fast fuzzer report",
        "",
        f"- mode: `{stats.mode}`"
        + (" (hot round)" if stats.hot_round else "")
        + (f" ({stats.rounds} persistent rounds)" if stats.rounds > 1 else ""),
        f"- cases: {stats.cases} in {stats.seconds:.1f}s ({stats.rates():.0f}/s)",
        f"- labels: {total} discovered, {in_scope} in scope for `{stats.mode}`, "
        f"{cache.coverage(stats.scope):.0%} of them reached",
        "- states: "
        + ", ".join(f"{name}={counts.get(name, 0)}" for name in fuzz_state.STATES),
        f"- runs: {cache.runs}, harvested seeds: {cache.harvested}",
        f"- distinct bugs this run: {len(stats.bugs)} ({stats.known} repeat hits)",
        f"- fresh labels reached: {stats.fresh}, parse walls solved: {stats.repairs}",
        "",
        "## Statuses",
        "",
    ]
    if stats.statuses:
        for name, count in sorted(stats.statuses.items(), key=lambda item: -item[1]):
            lines.append(f"- `{name}`: {count}")
    else:
        lines.append("- none")
    lines += _walls_section(stats)
    lines += _lanes_section(stats)
    lines += ["", "## Bugs found", ""]
    if stats.bugs:
        for bug in stats.bugs:
            lines += [
                f"### `{bug['kind']}` {bug['fingerprint']} ({bug['feature']}, layer {bug['layer']})",
                "",
                f"- {bug['detail']}",
                f"- seed: `{bug['name']}` index {bug['index']} mutations {bug['mutations']}",
                f"- repro: `{bug['path']}`",
                "",
            ]
    else:
        lines.append("- none")
    hot = sorted(
        (target for target in cache.targets.values() if target.bugs),
        key=lambda target: (-target.density, -target.bugs),
    )[:10]
    lines += [
        "",
        "## Bug density",
        "",
        "| label | bugs | cases | density |",
        "| --- | --- | --- | --- |",
    ]
    if hot:
        for target in hot:
            lines.append(
                f"| `{target.key}` | {target.bugs} | {target.cases} | {target.density:.2f} |"
            )
    else:
        lines.append("| — | — | — | — |")
    lines += _energy_section(cache)
    pending = cache.pending()
    lines += ["", f"## Owed verifications ({len(pending)})", ""]
    lines.append(", ".join(f"`{key}`" for key in pending[:12]) if pending else "none")
    lines += ["", f"Artifacts: `{artifacts}`", ""]
    return "\n".join(lines)


def write(cache: fuzz_state.Cache, stats: RunStats, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "report.md"
    path.write_text(render(cache, stats, directory), encoding="utf-8")
    (directory / "stats.json").write_text(
        json.dumps(
            {"run": asdict(stats), "counts": cache.counts()}, indent=2, default=str
        )
        + "\n",
        encoding="utf-8",
    )
    # The wall histogram is written as its own file because the *next* run is
    # the consumer: a generator that knows which comparisons keep failing can
    # bias its next mutations without reading prose.
    (directory / "walls.json").write_text(
        json.dumps(
            {"walls": stats.walls, "cases": stats.cases}, indent=2, sort_keys=True
        )
        + "\n",
        encoding="utf-8",
    )
    return path


__all__ = ["RunStats", "render", "write"]
