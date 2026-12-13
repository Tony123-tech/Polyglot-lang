"""Turn the store and one run's counters into a page a human can read.

The report answers the three questions a run is asked: what did it cover, where
is the code that keeps breaking, and which labels still owe a verification after
the last compiler change. The JSON next to it is the same data for a script.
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

    def rates(self) -> float:
        return self.cases / self.seconds if self.seconds else 0.0


def render(cache: fuzz_state.Cache, stats: RunStats, artifacts: Path) -> str:
    counts = cache.counts()
    total = len(cache.targets)
    in_scope = len(cache.select(stats.scope))
    lines = [
        "# Fast fuzzer report",
        "",
        f"- mode: `{stats.mode}`" + (" (hot round)" if stats.hot_round else ""),
        f"- cases: {stats.cases} in {stats.seconds:.1f}s ({stats.rates():.0f}/s)",
        f"- labels: {total} discovered, {in_scope} in scope for `{stats.mode}`, "
        f"{cache.coverage(stats.scope):.0%} of them reached",
        "- states: "
        + ", ".join(f"{name}={counts.get(name, 0)}" for name in fuzz_state.STATES),
        f"- runs: {cache.runs}, harvested seeds: {cache.harvested}",
        f"- distinct bugs this run: {len(stats.bugs)} ({stats.known} repeat hits)",
        "",
        "## Statuses",
        "",
    ]
    if stats.statuses:
        for name, count in sorted(stats.statuses.items(), key=lambda item: -item[1]):
            lines.append(f"- `{name}`: {count}")
    else:
        lines.append("- none")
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
    return path


__all__ = ["RunStats", "render", "write"]
