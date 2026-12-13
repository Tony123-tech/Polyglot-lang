"""The three-way lowering report: one reference, two lane seams.

`api/lowering.py` names the R1 surface in one canonical tree. This module asks
the smaller, answerable question next to it: *does each lane still lower that
surface through the seam it documented?*

The comparison is deliberately **shape-level, not tree-level**. A lane's
desugared output is not the reference tree and never will be — the Python lane
turns `?.` into `_opt_chain(...)` and the Rust lane turns it into a `match`, and
neither is "wrong". What can be checked today is that each lane still routes the
construct through exactly one named seam: the helper, the `match` arm, the
`guard` local, the `with` rewrite. A seam that disappears or changes name is
the signal this report exists to produce.

Three verdicts per feature, per lane:

- `match` — the seam is where it was, and the surface is still erased
  (`10_ms` lowers to a bare `10`, never to a suffixed token).
- `drift` — the reference still names the feature, the lane no longer shows
  its seam. This is the row a bug record is written from.
- `expected` — a drift the allowlist owns, because the lane documents a
  different seam on purpose. Silence would hide it; failing the build would
  forbid it.

Anything the source does not use is `not-in-source`, and a lane that refuses
the program is `lane-error`: a refusal is not drift, and the report says so
instead of inventing a difference.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from api.lowering import lower_program
from api.lowering_adapter import LANES, SURFACES, erased

#: The seam contract lives in `api/lowering_adapter.py` so the diff, the
#: coverage report and the allowlist validator read one table. The diff keeps
#: `FEATURES` as the dict shape its loop wants.
FEATURES: dict[str, dict[str, tuple[str, ...]]] = {
    item.feature: {lane: item.seam(lane) for lane in LANES}
    for item in SURFACES
    if not item.erasure
}

#: Features whose only contract is erasure: the unit suffix must not survive
#: into the generated text. The unit names are read from the reference tree.
ERASED: str = erased()[0]


def _suffix_pattern(unit: str) -> re.Pattern[str]:
    """A numeric literal still carrying `unit` as its suffix (`10_ms`)."""
    return re.compile(rf"\b\d+(?:\.\d+)?_{re.escape(unit)}\b")


@dataclass(frozen=True)
class Row:
    feature: str
    reference: int
    python: str
    rust: str
    verdict: str
    missing: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "feature": self.feature,
            "reference": self.reference,
            "python": self.python,
            "rust": self.rust,
            "verdict": self.verdict,
            "missing": list(self.missing),
        }


@dataclass
class Report:
    path: str
    rows: list[Row] = field(default_factory=list)

    @property
    def drifts(self) -> list[Row]:
        return [row for row in self.rows if row.verdict == "drift"]


def _unit_names(tree: object) -> list[str]:
    names: list[str] = []

    def walk(value: object) -> None:
        if isinstance(value, dict):
            unit = value.get("unit")
            if (
                value.get("kind") == ERASED
                and isinstance(unit, str)
                and unit not in names
            ):
                names.append(unit)
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(tree)
    return names


def _reference_counts(tree: object) -> dict[str, int]:
    counts: dict[str, int] = {}

    def walk(value: object) -> None:
        if isinstance(value, dict):
            kind = value.get("kind")
            if isinstance(kind, str):
                counts[kind] = counts.get(kind, 0) + 1
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(tree)
    return counts


def _python_text(path: str) -> str:
    """The Python lane's emitted module, as source text."""
    import ast

    from backends.python.translator import Translator
    from compiler.core.include_expander import load_program

    program = load_program(path)
    return ast.unparse(Translator().translate_program(program))


def _rust_text(path: str) -> str:
    """The Rust lane's emitted module, as source text."""
    from backends.rust.codegen import RustCodegen
    from compiler.core.include_expander import load_program

    program = load_program(path)
    return RustCodegen().generate(program)


#: A allowlist entry's status decides whether a drift stays a failure:
#: `ok` and `pending` are accepted (documented, or known and scheduled),
#: `blocked` is known and *not* accepted — it reports drift, so the exemption
#: cannot quietly become permanent.
ACCEPTED_STATUSES = frozenset({"ok", "pending"})
KNOWN_STATUSES = ACCEPTED_STATUSES | {"blocked"}


@dataclass(frozen=True)
class AllowEntry:
    feature: str
    lane: str
    status: str = "ok"
    issue: str = ""
    reason: str = ""
    target: str = ""

    def accepted(self) -> bool:
        return self.status in ACCEPTED_STATUSES


def load_entries(path: Path) -> list[AllowEntry]:
    """Every `[[allow]]` entry, with its status validated against the table."""
    if not path.exists():
        return []
    from _compat import toml as tomllib

    data = tomllib.loads(path.read_text(encoding="utf-8"))
    entries: list[AllowEntry] = []
    problems: list[str] = []
    for raw in data.get("allow", []):
        feature = str(raw.get("feature", ""))
        lane = str(raw.get("lane", ""))
        status = str(raw.get("status", "ok"))
        if feature not in FEATURES and feature not in erased():
            problems.append(f"unknown feature {feature!r}")
        if lane not in LANES:
            problems.append(f"unknown lane {lane!r}")
        if status not in KNOWN_STATUSES:
            problems.append(f"unknown status {status!r}")
        if (feature, lane) in {(item.feature, item.lane) for item in entries}:
            problems.append(f"duplicate entry {feature}/{lane}")
        entries.append(
            AllowEntry(
                feature=feature,
                lane=lane,
                status=status,
                issue=str(raw.get("issue", "")),
                reason=str(raw.get("reason", "")),
                target=str(raw.get("target", "")),
            )
        )
    if problems:
        raise ValueError("lowering allowlist: " + "; ".join(problems))
    return entries


def load_allowlist(path: Path) -> set[tuple[str, str]]:
    """`(feature, lane)` pairs a lane documents as an accepted difference."""
    return {
        (entry.feature, entry.lane) for entry in load_entries(path) if entry.accepted()
    }


def _lane_verdict(
    text: str,
    markers: tuple[str, ...],
    absent: tuple[str, ...],
) -> tuple[str, tuple[str, ...]]:
    missing = tuple(marker for marker in markers if marker not in text)
    if missing:
        return "drift", missing
    survived = tuple(token for token in absent if token in text)
    if survived:
        return "drift", survived
    return "match", ()


def diff(
    path: str, *, allowlist: Path | None = None, lanes: tuple[str, ...] = LANES
) -> Report:
    """Compare the reference tree against the lane seams named in `lanes`."""
    reference = lower_program(
        __import__(
            "compiler.core.include_expander", fromlist=["load_program"]
        ).load_program(path)
    )
    counts = _reference_counts(reference)
    units = _unit_names(reference)

    lane_texts: dict[str, str] = {}
    lane_errors: dict[str, str] = {}
    readers = {"python": _python_text, "rust": _rust_text}
    for lane in lanes:
        reader = readers[lane]
        try:
            lane_texts[lane] = reader(path)
        except Exception as error:
            lane_errors[lane] = type(error).__name__

    allowed = load_allowlist(allowlist) if allowlist is not None else set()
    rows: list[Row] = []

    for feature, markers in FEATURES.items():
        present = counts.get(feature, 0)
        if present == 0:
            rows.append(
                Row(
                    feature,
                    0,
                    "not-in-source",
                    "not-in-source",
                    "not-in-source",
                )
            )
            continue
        verdicts: dict[str, str] = {lane: "skipped" for lane in LANES}
        missing: list[str] = []
        for lane in lanes:
            if lane in lane_errors:
                verdicts[lane] = "lane-error"
                continue
            verdict, absent = _lane_verdict(lane_texts[lane], markers[lane], ())
            verdicts[lane] = verdict
            missing.extend(absent)
        rows.append(_row(feature, present, verdicts, tuple(missing), allowed))

    if units:
        hits = {
            lane: [
                match.group(0)
                for unit in units
                for match in _suffix_pattern(unit).finditer(text)
            ]
            for lane, text in lane_texts.items()
        }
        if lane_errors:
            verdicts = {lane: "lane-error" for lane in lane_errors}
        else:
            verdicts = {
                lane: ("drift" if hits[lane] else "match") for lane in lane_texts
            }
        verdicts = {lane: verdicts.get(lane, "skipped") for lane in LANES}
        missing = tuple(
            f"unit suffix survived in {lane}: {', '.join(hits[lane])}"
            for lane in hits
            if hits[lane]
        )
        rows.append(_row(ERASED, 1, verdicts, missing, allowed))

    return Report(path=path, rows=rows)


def _row(
    feature: str,
    present: int,
    verdicts: dict[str, str],
    missing: tuple[str, ...],
    allowed: set[tuple[str, str]],
) -> Row:
    verdicts = {
        lane: (
            "expected" if verdict == "drift" and (feature, lane) in allowed else verdict
        )
        for lane, verdict in verdicts.items()
    }
    python = verdicts.get("python", "lane-error")
    rust = verdicts.get("rust", "lane-error")
    if "drift" in verdicts.values():
        verdict = "drift"
    elif "lane-error" in verdicts.values():
        verdict = "lane-error"
    elif "expected" in verdicts.values():
        verdict = "expected"
    else:
        verdict = "match"
    return Row(feature, present, python, rust, verdict, missing)


def format_report(report: Report, *, lanes: tuple[str, ...] = LANES) -> list[str]:
    """A table a person reads: one row per feature, verdict last."""
    width = max(len("feature"), *(len(row.feature) for row in report.rows))
    heads = "  ".join(f"{lane:<11}" for lane in lanes)
    lines = [f"{'feature':<{width}}  {'ref':>3}  {heads}  verdict"]
    for row in report.rows:
        cells = "  ".join(f"{getattr(row, lane):<11}" for lane in lanes)
        lines.append(
            f"{row.feature:<{width}}  {row.reference:>3}  {cells}  {row.verdict}"
        )
    if report.drifts:
        lines.append("")
        lines.append(
            "drift: the reference still names the feature, the lane seam is gone"
        )
        for row in report.drifts:
            lines.append(f"  {row.feature}: missing {', '.join(row.missing)}")
    return lines


def bug_record_text(report: Report) -> str:
    """The NOTES block a drift would be recorded as, printed rather than written."""
    drifts = report.drifts
    if not drifts:
        return ""
    names = ", ".join(row.feature for row in drifts)
    return (
        "<!-- BUG: lowering-drift -->\n"
        f"- Area: shared lowering, the seams for {names}\n"
        f"- Symptom: `polyglot lowering diff {report.path}` reports drift: the "
        "reference names the feature, and a lane no longer routes it through "
        "its documented seam\n"
        "- Root: a lane changed its desugaring without the reference (or the "
        "seam table) following\n"
        "- Fixed: false\n"
        f"- Note-section: Lowering drift — {names}\n"
        "- Spec-ref: 14.9\n"
        "- Gen-template: none\n"
        "- Template-note: the case model records stdout or an error code, and a "
        "seam change is a source shape, not a run\n"
        "<!-- END BUG -->\n"
    )
