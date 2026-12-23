"""The campaign's long memory: one page that keeps every batch, not the last.

A fuzz run used to leave a report that described *that* run. Run it again and
the previous round's cases, labels and bugs were simply gone from the page, so
the only way to read a 100,000-case campaign was to remember the earlier
numbers yourself. This module keeps the arithmetic instead: each finished batch
is folded into a history, and the page carries the totals plus the batch list,
so `50,000` then `50,000` reads as `100,000` on one page.

Three rules hold the merge honest:

* a label keeps the best state it ever reached — once `covered`, a later run
  that happens not to touch it cannot take that away;
* a bug is one row per fingerprint, first sighting wins, later batches only
  add hits, so a flaky-looking repeat cannot inflate the bug list;
* the coverage figure is recomputed from the union of labels, never added.
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Bumped when the on-disk shape changes in a way that a merge cannot repair.
#: 3 moved the harvested seeds from a count to a hash-keyed set.
SCHEMA = 3

#: The schemas a page can be read from. 2 kept seeds as a bare count; the
#: harvest list arrived in 3, and an old page is upgraded rather than dropped,
#: because the cases and bugs in it are still true.
READABLE = (2, 3)

#: Worst to best. A merge keeps the higher rank, which is what "once covered,
#: always covered" means in practice.
STATE_RANK = {"uncovered": 0, "pending_revalidate": 1, "covered": 2}


def compiler_version(root: Path | None = None) -> str:
    """The version in `pyproject.toml`, which is what a report is pinned to."""
    path = (root or Path(__file__).resolve().parent.parent) / "pyproject.toml"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return "unknown"
    for line in text.splitlines():
        if line.startswith("version"):
            _, _, value = line.partition("=")
            return value.strip().strip('"')
    return "unknown"


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


@dataclass
class History:
    """Every batch this campaign has run, and the union of what they found."""

    schema: int = SCHEMA
    compiler_version: str = ""
    created_at: str = ""
    updated_at: str = ""
    cases: int = 0
    seconds: float = 0.0
    labels: dict[str, str] = field(default_factory=dict)
    bugs: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Harvested seeds, keyed by content hash so the same program kept twice in
    #: two runs is one seed. Each value carries where it came from.
    seeds: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: A schema-2 page counted seeds without naming them; those stay counted.
    legacy_seeds: int = 0
    batches: list[dict[str, Any]] = field(default_factory=list)

    def seed_total(self) -> int:
        """Named seeds plus the ones a schema-2 page only counted."""
        return len(self.seeds) + self.legacy_seeds

    def coverage(self) -> float:
        """The share of known labels already covered."""
        if not self.labels:
            return 0.0
        covered = sum(1 for state in self.labels.values() if state == "covered")
        return covered / len(self.labels)

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "compiler_version": self.compiler_version,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "cases": self.cases,
            "seconds": round(self.seconds, 2),
            "labels": self.labels,
            "bugs": self.bugs,
            "seeds": self.seeds,
            "legacy_seeds": self.legacy_seeds,
            "batches": self.batches,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> History:
        seeds, legacy_seeds = _seeds_from_json(data.get("seeds", 0))
        legacy_seeds += int(data.get("legacy_seeds", 0) or 0)
        return cls(
            schema=int(data.get("schema", 0)),
            compiler_version=str(data.get("compiler_version", "")),
            created_at=str(data.get("created_at", "")),
            updated_at=str(data.get("updated_at", "")),
            cases=int(data.get("cases", 0)),
            seconds=float(data.get("seconds", 0.0)),
            labels={str(k): str(v) for k, v in dict(data.get("labels", {})).items()},
            bugs={str(k): dict(v) for k, v in dict(data.get("bugs", {})).items()},
            seeds=seeds,
            legacy_seeds=legacy_seeds,
            batches=[dict(item) for item in data.get("batches", [])],
        )


def _seeds_from_json(value: Any) -> tuple[dict[str, dict[str, Any]], int]:
    """Read the seed list, upgrading a schema-2 count into a legacy total."""
    if isinstance(value, dict):
        return {str(k): dict(v) for k, v in value.items()}, 0
    return {}, int(value or 0)


def load(path: Path) -> tuple[History | None, str | None]:
    """Read a history, or say why there is none to continue.

    A missing file is not a problem — that is the first batch. A file that
    cannot be read or comes from another schema is a problem worth naming, and
    the caller decides whether to start over.
    """
    if not path.is_file():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, f"{path} is unreadable; starting a new history"
    if not isinstance(data, dict):
        return None, f"{path} is not a history object; starting a new history"
    if int(data.get("schema", 0)) not in READABLE:
        return None, (
            f"{path} was written with schema {data.get('schema')}, "
            f"this driver reads {READABLE[-1]}; starting a new history"
        )
    history = History.from_json(data)
    history.schema = SCHEMA
    return history, None


def record(
    history: History,
    batch: dict[str, Any],
    *,
    labels: dict[str, str],
    bugs: list[dict[str, Any]],
    seeds: dict[str, str] | int,
) -> list[str]:
    """Fold one finished batch into *history*, answering what was new in it.

    The returned notes are what a caller prints: the labels this batch was the
    first to cover, and the bugs it was the first to find. Everything else is
    a count moving forward.
    """
    now = _stamp()
    history.created_at = history.created_at or now
    history.updated_at = now
    new_labels: list[str] = []
    for name, state in labels.items():
        previous = history.labels.get(name)
        if previous is None:
            new_labels.append(name)
        if previous is None or STATE_RANK.get(state, 0) > STATE_RANK.get(previous, 0):
            history.labels[name] = state
    new_bugs: list[str] = []
    index = len(history.batches) + 1
    for bug in bugs:
        fingerprint = str(bug.get("fingerprint", ""))
        if not fingerprint:
            continue
        row = history.bugs.get(fingerprint)
        if row is None:
            history.bugs[fingerprint] = {
                "kind": bug.get("kind", ""),
                "feature": bug.get("feature", ""),
                "detail": bug.get("detail", ""),
                "first_batch": index,
                "first_seen": now,
                "hits": 1,
            }
            new_bugs.append(fingerprint)
        else:
            row["hits"] = int(row.get("hits", 1)) + 1
    history.cases += int(batch.get("cases", 0))
    history.seconds += float(batch.get("seconds", 0.0))
    new_seeds: list[str] = []
    if isinstance(seeds, dict):
        for digest, name in seeds.items():
            if digest in history.seeds:
                continue
            history.seeds[digest] = {
                "name": str(name),
                "batch": index,
                "first_seen": now,
            }
            new_seeds.append(digest)
    else:
        history.legacy_seeds += int(seeds)
    history.batches.append(
        {
            **batch,
            "batch": index,
            "saved_at": now,
            "new_labels": len(new_labels),
            "new_bugs": len(new_bugs),
            "cases_total": history.cases,
        }
    )
    return (
        [f"label {name}" for name in new_labels]
        + [f"bug {fingerprint}" for fingerprint in new_bugs]
        + [f"seed {digest}" for digest in new_seeds]
    )


def mark_replay(
    history: History, verdicts: dict[str, str], *, when: str | None = None
) -> tuple[int, int, int]:
    """Record what a replay said about the bugs the page lists.

    A page that only ever grows cannot answer "did the fix land": the bug keeps
    its row and its hits, so a fixed defect looks exactly like a live one. This
    updates the rows a replay could re-prove — `fixed` when the case now agrees,
    `confirmed` while it still fails — and leaves a fingerprint nobody has seen
    alone. Answers `(confirmed, fixed, unknown)`.
    """
    now = when or _stamp()
    confirmed = fixed = unknown = 0
    for fingerprint, verdict in verdicts.items():
        row = history.bugs.get(fingerprint)
        if row is None:
            unknown += 1
            continue
        if verdict == "fixed":
            row["status"] = "fixed"
            fixed += 1
        else:
            row["status"] = "confirmed"
            confirmed += 1
        row["replayed_at"] = now
    history.updated_at = now
    return confirmed, fixed, unknown


def _clip(detail: str, width: int = 60) -> str:
    """One cell of a table cannot hold a whole log: keep the head of it."""
    flat = " ".join(detail.split()).replace("|", "\\|")
    return flat if len(flat) <= width else flat[: width - 1] + "\u2026"


def _table(rows: list[list[str]], header: list[str]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |"]
    lines.append("| " + " | ".join("---" for _ in header) + " |")
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return lines


def _bug_line(history: History) -> str:
    """`distinct bugs`, with the still-open count once a replay has closed one.

    A campaign that fixed its only defect used to keep reading `distinct bugs:
    **1**` for ever, so the header could not answer the one question a reader
    has after a fix: is anything still open?
    """
    total = len(history.bugs)
    open_count = sum(1 for bug in history.bugs.values() if bug.get("status") != "fixed")
    if total == 0 or open_count == total:
        return f"- distinct bugs: **{total}**"
    return f"- distinct bugs: **{total}** ({open_count} still open)"


def render(history: History) -> str:
    """The page: totals first, then the batches that made them."""
    covered = sum(1 for state in history.labels.values() if state == "covered")
    lines = [
        "# Fuzz campaign",
        "",
        f"- compiler: `{history.compiler_version}` (history schema {history.schema})",
        f"- started: {history.created_at or 'n/a'}, last batch: "
        f"{history.updated_at or 'n/a'}",
        f"- batches: {len(history.batches)}",
        f"- cases: **{history.cases}** in {history.seconds:.0f}s",
        f"- labels: **{len(history.labels)}** known, {covered} covered "
        f"({history.coverage():.0%})",
        _bug_line(history),
        f"- harvested seeds: {history.seed_total()}",
        "",
        "## Batches",
        "",
    ]
    if history.batches:
        lines += _table(
            [
                [
                    str(batch.get("batch", "")),
                    str(batch.get("status", "")),
                    str(batch.get("mode", "")),
                    str(batch.get("cases", "")),
                    str(batch.get("cases_total", "")),
                    str(batch.get("new_labels", "")),
                    str(batch.get("new_bugs", "")),
                    str(batch.get("saved_at", ""))[:19],
                ]
                for batch in history.batches
            ],
            [
                "#",
                "status",
                "mode",
                "cases",
                "total",
                "+labels",
                "+bugs",
                "saved",
            ],
        )
    else:
        lines.append("- none yet")
    lines += ["", f"## Bugs ({len(history.bugs)})", ""]
    if history.bugs:
        lines += _table(
            [
                [
                    f"`{fingerprint}`",
                    str(row.get("kind", "")),
                    str(row.get("feature", "")),
                    str(row.get("first_batch", "")),
                    str(row.get("hits", 1)),
                    str(row.get("status", "open")),
                    _clip(str(row.get("detail", ""))),
                ]
                for fingerprint, row in sorted(
                    history.bugs.items(), key=lambda item: item[1].get("first_batch", 0)
                )
            ],
            [
                "fingerprint",
                "kind",
                "feature",
                "first batch",
                "hits",
                "status",
                "detail",
            ],
        )
    else:
        lines.append("- none")
    lines += ["", f"## Labels ({len(history.labels)})", ""]
    if history.labels:
        by_state: dict[str, list[str]] = {}
        for name, state in history.labels.items():
            by_state.setdefault(state, []).append(name)
        for state in sorted(by_state, key=lambda name: -STATE_RANK.get(name, 0)):
            names = sorted(by_state[state])
            sample = ", ".join(f"`{name}`" for name in names[:6])
            more = f" (+{len(names) - 6} more)" if len(names) > 6 else ""
            lines.append(f"- **{state}**: {sample}{more}")
    else:
        lines.append("- none")
    lines += ["", f"## Harvested seeds ({history.seed_total()})", ""]
    if history.seeds:
        for digest, row in sorted(
            history.seeds.items(), key=lambda item: str(item[1].get("first_seen", ""))
        ):
            lines.append(
                f"- `{digest}` {row.get('name', '')} (batch {row.get('batch', '?')})"
            )
    elif not history.legacy_seeds:
        lines.append("- none")
    if history.legacy_seeds:
        lines.append(f"- plus {history.legacy_seeds} counted by an older page")
    return "\n".join(lines) + "\n"


def save(path: Path, history: History, *, backup: bool = True) -> Path:
    """Write the history and its page, atomically, keeping one backup.

    A run that is interrupted mid-write must not leave a half page behind, so
    the JSON is written beside the target and renamed over it, and the previous
    page is copied to `.bak` first — the campaign's own answer to "I ran it and
    the numbers look wrong".
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(history.to_json(), indent=2) + "\n", encoding="utf-8")
    temp.replace(path)
    page = path.parent / "reports.md"
    if backup and page.is_file():
        shutil.copy2(page, page.with_suffix(".md.bak"))
    page_temp = page.with_suffix(".md.tmp")
    page_temp.write_text(render(history), encoding="utf-8")
    page_temp.replace(page)
    return page


def summary_line(history: History, batch: dict[str, Any]) -> str:
    """The one line a finished batch prints, for a terminal that is scrolling."""
    opener = "report started" if len(history.batches) == 1 else "report appended"
    added = (
        f"new labels: +{batch['new_labels']}, new bugs: +{batch['new_bugs']}"
        if batch.get("new_labels") or batch.get("new_bugs")
        else "no new discoveries this batch"
    )
    return (
        f"{opener} | total cases: {history.cases} | "
        f"labels: {len(history.labels)} ({history.coverage():.0%}) | "
        f"bugs: {len(history.bugs)} | {added}"
    )


__all__ = [
    "SCHEMA",
    "STATE_RANK",
    "History",
    "compiler_version",
    "load",
    "mark_replay",
    "record",
    "render",
    "save",
    "summary_line",
]
