"""Turn the store and one run's counters into a page a human can read.

A page can carry many runs. `report.md` is cumulative: every run appends a
section, the totals at the top cover all of them, and the machine-readable list
next to it (`report-runs.json`) is what the next run merges into. A page an
older compiler wrote is not guessed at — it is kept as `report.md.bak` and the
new page starts clean, so a format change can never silently mangle history.

The report answers the questions a run is asked: what did it cover, where is
the code that keeps breaking, which labels still owe a verification after the
last compiler change, which comparisons did the generator keep losing (the wall
histogram), which seeds are still paying for their budget, and whether the
other emitters agreed. The JSON next to it is the same data for a script.
"""

from __future__ import annotations

import json
import time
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
    #: How often each diagnostic appeared behind a wall key. One node can be
    #: refused for different reasons (`EMethod` on a wrapper, or on a receiver
    #: with no type at all), and only the counts tell which hole is the big one.
    wall_kinds: dict[str, dict[str, int]] = field(default_factory=dict)
    #: Cases that asked another lane to lower the program without building it.
    emit_cases: int = 0
    #: What those asks answered, by "lane: outcome" ("c99: ok", "c99: refused").
    emit_outcomes: dict[str, int] = field(default_factory=dict)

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
            lowering.append((key.removeprefix(LOWERING_PREFIX), count))
        else:
            other.append((key, count))
    return lowering, other


def _coverage_section(cache: fuzz_state.Cache, stats: RunStats) -> list[str]:
    front = cache.coverage(stats.scope)
    verified = cache.verified_coverage(stats.scope)
    in_scope_targets = cache.select(stats.scope)
    reached = len(in_scope_targets) - len(
        [t for t in in_scope_targets if t.state == fuzz_state.UNCOVERED]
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
    if stats.emit_cases:
        parts = ", ".join(
            f"{key} {count}" for key, count in sorted(stats.emit_outcomes.items())
        )
        lines.append(
            f"\n- {stats.emit_cases} cases asked another lane to lower the program "
            f"without building it ({parts or 'no answer recorded'}); a label reached "
            "that way counts as front-end coverage and not as a comparison."
        )
    return lines


#: Where a node with no lowering has to be fixed, by the kind of hole it is.
LOWERING_FILE = "compiler/lowering/lower.py"
EMITTER_FILE = "compiler/lowering/codegen/python_lane.py"
TYPING_FILE = "compiler/types/framework.py"


def _gap_kind(node: str, detail: str) -> tuple[str, str]:
    """(category, file to edit) for one refused node.

    Four kinds of refusal wear the same message. `lowering` means the AST node
    never became IR. `by-design` means the front end already rejects the program
    with its own diagnostic, so the lane agreeing is not a gap. `typing` means
    the node arrived with no type on it, so no pass below the front end could
    have decided anything: the hole is in the shared type pass, not in a lane.
    Everything else is a real emitter hole, and the three named kinds are work
    items in three different files.
    """
    # Order matters: a detail that names a missing lowering wins over a
    # by-design tail, because the missing lowering is the actionable hole.
    if "reached the lane unsupported" in detail:
        return "lowering", LOWERING_FILE
    if "never resolved" in detail:
        return "typing", TYPING_FILE
    if "by design" in detail or "cannot assign to immutable" in detail:
        return "by-design", "—"
    return "emitter", EMITTER_FILE


def _dominant_reason(stats: RunStats, key: str) -> tuple[str, str]:
    """The diagnostic that explains most refusals of *key*, plus the rest.

    A wall key drops the detail, so one node gathers several reasons at once.
    The row names the one behind the most refusals, and the second element says
    what the other categories were — `EMethod` is mostly a receiver with no
    type, but a wrapper receiver shows up there too, and a backlog that blamed
    only one of them would send the reader to the wrong file.
    """
    details = stats.wall_kinds.get(key) or {}
    if not details:
        return stats.wall_detail.get(key, ""), ""
    dominant = max(details.items(), key=lambda item: item[1])[0]
    node = key.removeprefix(LOWERING_PREFIX)
    home, _ = _gap_kind(node, dominant)
    others: dict[str, int] = {}
    for detail, count in details.items():
        category, _ = _gap_kind(node, detail)
        if category != home:
            others[category] = others.get(category, 0) + count
    mix = " + ".join(
        f"{name} {count}" for name, count in sorted(others.items(), key=lambda i: -i[1])
    )
    return dominant, mix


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
            "never produced the node, `typing` carried no type on the receiver "
            "so no pass below the front end could decide, `by-design` is a "
            "program the front end already rejects — the first three are work "
            "items, in three different files.",
            "",
            "| # | node | refusals | category | edit | why |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for rank, (node, count) in enumerate(lowering[:12], start=1):
            key = f"{LOWERING_PREFIX}{node}"
            detail, mix = _dominant_reason(stats, key)
            # Heuristic: detail is "<kind> at <location>: <message>"; keep
            # the message part for the table cell.
            reason = detail.split(" at ", 1)[-1]
            reason = reason.split(": ", 1)[-1] if ": " in reason else reason
            category, path = _gap_kind(node, detail)
            if mix:
                category = f"{category} ({mix})"
            lines.append(
                f"| {rank} | `{node}` | {count} | {category} | `{path}` | "
                f"{_cell(reason)} |"
            )
        lines += [
            "",
            "Each row is one branch, annotation, or type rule away from turning "
            "its refusals into differential evidence, which is why the rows are "
            "ordered by count and not by node name.",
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
    shown = ", ".join(f"`{key}`" for key in pending[:12])
    if pending and len(pending) > 12:
        shown += f" (and {len(pending) - 12} more)"
    lines.append(shown if pending else "none")
    lines += ["", f"Artifacts: `{artifacts}`", ""]
    return "\n".join(lines)


#: The machine-readable list of runs behind `report.md`. The page is rebuilt
#: from this every time, so a run never has to parse prose to merge itself in.
RUNS_FILE = "report-runs.json"
REPORT_FILE = "report.md"
RUNS_SCHEMA = 1

#: How many runs keep their full section. The totals and the run list still
#: cover every run; past this depth the prose is what gets dropped, not the
#: numbers, because a 40-run page is read for its first and last entries.
DETAIL_RUNS = 12


def _load_runs(path: Path) -> tuple[list[dict[str, Any]], str]:
    """The runs a page already has, and a problem worth printing if any."""
    if not path.is_file():
        return [], ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return [], f"report runs unreadable ({error}); starting a new page"
    if not isinstance(data, dict):
        return [], "report runs are not a JSON object; starting a new page"
    if data.get("schema") != RUNS_SCHEMA:
        return [], "report runs were written by another schema; starting a new page"
    runs = data.get("runs")
    if not isinstance(runs, list):
        return [], "report runs have no list; starting a new page"
    return [run for run in runs if isinstance(run, dict)], ""


def _demote(body: str) -> list[str]:
    """One heading level down, so a run sits under the page's own headings."""
    lines: list[str] = []
    for line in body.strip().splitlines():
        # Markdown only defines six heading levels; do not grow past H6.
        if line.startswith("#") and not line.startswith("######"):
            line = "#" + line
        lines.append(line)
    return lines


def _body(cache: fuzz_state.Cache, stats: RunStats, directory: Path) -> str:
    """The run's own page, minus its title: the section this run contributes."""
    text = render(cache, stats, directory)
    lines = text.splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    return "\n".join(lines).strip()


def _run_record(
    cache: fuzz_state.Cache, stats: RunStats, body: str, number: int
) -> dict[str, Any]:
    counts = cache.counts()
    known = len(cache.targets)
    statuses = dict(sorted(stats.statuses.items(), key=lambda item: -item[1]))
    return {
        "number": number,
        "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "mode": stats.mode + (" (hot round)" if stats.hot_round else ""),
        "cases": stats.cases,
        "seconds": round(stats.seconds, 1),
        "labels": {"covered": counts.get("covered", 0), "known": known},
        "state": counts,
        "statuses": statuses,
        "fresh": stats.fresh,
        "harvested": stats.harvested,
        "fingerprints": sorted(
            {
                str(bug.get("fingerprint", ""))
                for bug in stats.bugs
                if bug.get("fingerprint")
            }
        ),
        "body": body,
    }


def _format_duration(seconds: float) -> str:
    """Human-readable duration; avoids `0m` for short runs."""
    if seconds < 60:
        return f"{seconds:.0f}s"
    minutes = int(seconds // 60)
    remainder = int(seconds % 60)
    if remainder:
        return f"{minutes}m {remainder}s"
    return f"{minutes}m"


def _totals(runs: list[dict[str, Any]]) -> list[str]:
    cases = sum(int(run.get("cases", 0)) for run in runs)
    seconds = sum(float(run.get("seconds", 0.0)) for run in runs)
    last = runs[-1] if runs else {}
    labels = last.get("labels", {})
    bugs: set[str] = set()
    for run in runs:
        bugs.update(str(item) for item in run.get("fingerprints", []))
    state = last.get("state", {})
    harvested = sum(int(run.get("harvested", 0)) for run in runs)
    return [
        "## Totals",
        "",
        "| runs | cases | time | latest labels (covered / known) | distinct bugs | harvested seeds |",
        "| --- | --- | --- | --- | --- | --- |",
        f"| {len(runs)} | {cases} | {_format_duration(seconds)} | "
        f"{labels.get('covered', 0)} / {labels.get('known', 0)} | {len(bugs)} | {harvested} |",
        "",
        "Label states are the store's own tallies after the newest run: "
        f"{state.get('uncovered', 0)} uncovered, {state.get('covered', 0)} covered, "
        f"{state.get('known_bug', 0)} known-bug, {state.get('fixed', 0)} fixed.",
    ]


def _index(runs: list[dict[str, Any]]) -> list[str]:
    lines = [
        "## Runs",
        "",
        "Newest first. Every run keeps its own section below; the totals above "
        "cover all of them.",
        "",
        "| # | saved | mode | cases | fresh labels | bugs |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for run in reversed(runs):
        mode = str(run.get("mode", "")).replace("|", "\\|")
        lines.append(
            f"| {run.get('number', '?')} | {run.get('saved_at', '')} | `{mode}` | "
            f"{run.get('cases', 0)} | {run.get('fresh', 0)} | "
            f"{len(run.get('fingerprints', []))} |"
        )
    return lines


def render_page(runs: list[dict[str, Any]], *, note: str = "") -> str:
    """The whole page: totals, the run list, then the newest sections."""
    lines = [
        "# Fuzz reports",
        "",
        "One page for the whole campaign. Each run appends a section here; the "
        "totals cover every run, and nothing a run found is lost when the next "
        "one starts.",
        "",
    ]
    if note:
        lines += [f"- {note}", ""]
    lines += _totals(runs)
    lines += [""]
    lines += _index(runs)
    for run in reversed(runs):
        body = str(run.get("body", "")).strip()
        if not body:
            lines += [
                "",
                f"## Run {run.get('number', '?')} — {run.get('mode', '')} · "
                f"{run.get('cases', 0)} cases · {run.get('saved_at', '')}",
                "",
                "_Older than the last "
                f"{DETAIL_RUNS} runs: its numbers stay in the tables above._",
            ]
            continue
        lines += [
            "",
            f"## Run {run.get('number', '?')} — {run.get('mode', '')} · "
            f"{run.get('cases', 0)} cases · {run.get('saved_at', '')}",
            "",
        ]
        lines += _demote(body)
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def write(
    cache: fuzz_state.Cache,
    stats: RunStats,
    directory: Path,
    *,
    append: bool = True,
    page: bool = True,
) -> Path:
    """Merge this run into `report.md`, or replace the page when *append* is off.

    *page* off means "run, but do not touch the page": the store, the counters
    and the wall histogram are still written, because those are what the next
    run reads.
    """
    directory.mkdir(parents=True, exist_ok=True)
    runs_path = directory / RUNS_FILE
    page_path = directory / REPORT_FILE
    if not page:
        return _write_sidecars(cache, stats, directory, page_path)
    runs, problem = _load_runs(runs_path)
    # A page from an older compiler has no run list behind it; its prose cannot
    # be merged into the new shape, so it is kept, not guessed at.
    note = ""
    if not append:
        runs = []
        problem = ""
        if page_path.is_file():
            page_path.replace(page_path.with_suffix(".md.bak"))
            note = "the previous page was kept as `report.md.bak`"
    elif problem:
        note = problem
        if page_path.is_file():
            page_path.replace(page_path.with_suffix(".md.bak"))
            note += "; the previous page was kept as `report.md.bak`"
        runs = []
    elif page_path.is_file() and not runs_path.is_file():
        note = (
            "the previous page could not be merged into this one and was kept as "
            "`report.md.bak`"
        )
        page_path.replace(page_path.with_suffix(".md.bak"))
        runs = []

    number = (max((int(run.get("number", 0)) for run in runs), default=0)) + 1
    runs.append(_run_record(cache, stats, _body(cache, stats, directory), number))
    for old in runs[:-DETAIL_RUNS]:
        if old.get("body"):
            old["body"] = ""
    runs_path.write_text(
        json.dumps({"schema": RUNS_SCHEMA, "runs": runs}, indent=2) + "\n",
        encoding="utf-8",
    )
    page_path.write_text(render_page(runs, note=note or problem), encoding="utf-8")
    return _write_sidecars(cache, stats, directory, page_path)


def _write_sidecars(
    cache: fuzz_state.Cache,
    stats: RunStats,
    directory: Path,
    page_path: Path,
) -> Path:
    """The JSON next to the page: the same run, for a script."""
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
    # `kinds` is the same histogram split by the diagnostic behind it: the
    # backlog row can then say "typing, with a by-design tail" instead of
    # blaming one reason for a node refused for two.
    (directory / "walls.json").write_text(
        json.dumps(
            {
                "walls": stats.walls,
                "kinds": {
                    key: dict(sorted(seen.items(), key=lambda item: -item[1]))
                    for key, seen in sorted(stats.wall_kinds.items())
                },
                "cases": stats.cases,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return page_path


__all__ = [
    "DETAIL_RUNS",
    "REPORT_FILE",
    "RUNS_FILE",
    "RunStats",
    "render",
    "render_page",
    "write",
]
