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
    #: Harvested seeds as content hash -> stamp, so the campaign can tell one
    #: program kept in two runs from two programs.
    seed_hashes: dict[str, str] = field(default_factory=dict)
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
    #: Cases whose lane refusal was credited as front-end coverage (explore mode).
    exempt: int = 0
    #: The first diagnostic behind each wall key, so the backlog can say why.
    wall_detail: dict[str, str] = field(default_factory=dict)

    def rates(self) -> float:
        return self.cases / self.seconds if self.seconds else 0.0


LOWERING_PREFIX = "python: no lowering for "


def _cell(text: str, limit: int = 70) -> str:
    """One table cell: no pipes, no newlines, bounded length."""
    flat = " ".join(text.split()).replace("|", "\\|")
    return flat[:limit] + ("…" if len(flat) > limit else "")


def _split_walls(
    stats: RunStats,
) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    """The wall histogram, split into missing lowerings and everything else.

    The two are different work. A ``no lowering for X`` wall is a backend item:
    the node exists in the IR and the emitter has no branch for it. Any other
    wall is a front-end disagreement — the two sides of a comparison in the
    generator, not a hole in an emitter.
    """
    lowering: list[tuple[str, int]] = []
    other: list[tuple[str, int]] = []
    for key, count in sorted(stats.walls.items(), key=lambda item: -item[1]):
        if key.startswith(LOWERING_PREFIX):
            lowering.append((key[len(LOWERING_PREFIX) :], count))
        else:
            other.append((key, count))
    return lowering, other


def _coverage_section(cache: fuzz_state.Cache, stats: RunStats) -> list[str]:
    front = cache.coverage(stats.scope)
    verified = cache.verified_coverage(stats.scope)
    reached = len(cache.select(stats.scope)) - len(
        [t for t in cache.select(stats.scope) if t.state == fuzz_state.UNCOVERED]
    )
    lines = [
        "",
        "## Coverage",
        "",
        "| measure | share | what it means |",
        "| --- | --- | --- |",
        f"| front-end | {front:.0%} ({reached} labels) | a case walked the builder that owns the label |",
        f"| differential | {verified:.0%} | two emitters then agreed on it, against this compiler |",
        f"| gap | {front - verified:.0%} | reached, but no lane has confirmed it yet |",
    ]
    if stats.exempt:
        lines.append(
            f"\n- {stats.exempt} cases were credited as front-end coverage after a "
            "lane refusal (explore mode); they are not differential evidence."
        )
    return lines


#: Where a node with no lowering has to be fixed, by the kind of hole it is.
LOWERING_FILE = "compiler/lowering/lower.py"
EMITTER_FILE = "compiler/lowering/codegen/python_lane.py"


def _gap_kind(node: str, detail: str) -> tuple[str, str]:
    """(category, file to edit) for one refused node.

    Three kinds of refusal wear the same message. `lowering` means the AST node
    never became IR. `by-design` means the front end already rejects the program
    with its own diagnostic, so the lane agreeing is not a gap. Everything else
    is a real emitter hole, and that is the only category worth a work item.
    """
    if "reached the lane unsupported" in detail:
        return "lowering", LOWERING_FILE
    if "by design" in detail or "cannot assign to immutable" in detail:
        return "by-design", "—"
    return "emitter", EMITTER_FILE


def _backlog_section(cache: fuzz_state.Cache, stats: RunStats) -> list[str]:
    """The work list: every node the Python lane was asked to lower and could not."""
    lowering, other = _split_walls(stats)
    lines = ["", "## Backend backlog", ""]
    if not lowering:
        lines.append("- no missing lowerings were hit this run")
    else:
        total = sum(count for _node, count in lowering)
        lines += [
            "Nodes the Python lane was asked to lower, most expensive first "
            f"({total} refusals this run). The category says which pass owns "
            "the hole: `emitter` has the node and no branch for it, `lowering` "
            "never produced the node, `by-design` is a program the front end "
            "already rejects — only the first two are work items.",
            "",
            "| # | node | refusals | category | edit | why |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for rank, (node, count) in enumerate(lowering[:12], start=1):
            detail = stats.wall_detail.get(f"{LOWERING_PREFIX}{node}", "")
            reason = detail.split(" at ", 1)[-1]
            reason = reason.split(": ", 1)[-1] if ": " in reason else reason
            category, path = _gap_kind(node, detail)
            lines.append(
                f"| {rank} | `{node}` | {count} | {category} | `{path}` | "
                f"{_cell(reason)} |"
            )
        lines += [
            "",
            "Each row is one emitter branch away from turning its refusals into "
            "differential evidence, which is why the rows are ordered by count "
            "and not by node name.",
        ]
    lines += ["", "## Comparison walls", ""]
    if other:
        lines += ["| wall | hits |", "| --- | --- |"]
        lines += [f"| `{key}` | {count} |" for key, count in other[:12]]
    else:
        lines.append("- none outside the lowering gap")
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
        f"{cache.coverage(stats.scope):.0%} reached, "
        f"{cache.verified_coverage(stats.scope):.0%} differentially confirmed",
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
    lines += _coverage_section(cache, stats)
    lines += _backlog_section(cache, stats)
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
