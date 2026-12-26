"""``polyglot limits``: print the project's known, documented limitations.

Reads ``docs/skipped-items.md`` and turns its table into a queryable list so
the "honest limits" that used to hide in file headers are discoverable from
one command. ``--check`` verifies each row still names a SPEC section or a
precondition, and that every cited SPEC section actually exists in
``SPECIFICATION.md``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Limit:
    item: str
    request: str
    reason: str
    spec: str


def _spec_sections() -> set[str]:
    """Collect section numbers that actually appear in SPECIFICATION.md."""
    path = _ROOT / "SPECIFICATION.md"
    if not path.exists():
        return set()
    text = path.read_text(encoding="utf-8")
    sections: set[str] = set()
    # Collect every section-like number anywhere in the spec, so a cited
    # section that appears in prose (not just a heading) still counts.
    for match in re.finditer(r"\b(\d+(?:\.\d+){1,3})\b", text):
        sections.add(match.group(1))
    return sections


def parse_limits(path: Path | None = None) -> list[Limit]:
    """Parse the two tables in docs/skipped-items.md."""
    if path is None:
        path = _ROOT / "docs" / "skipped-items.md"
    text = path.read_text(encoding="utf-8")
    limits: list[Limit] = []
    # Split into tables: find header rows "| Item | Request | ..."
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith(("| Item |", "| Item|")):
            # skip header + separator
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                row = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if len(row) >= 4 and row[0]:
                    limits.append(
                        Limit(item=row[0], request=row[1], reason=row[2], spec=row[3])
                    )
                i += 1
            continue
        i += 1
    return limits


def render(limits: Iterable[Limit]) -> list[str]:
    out: list[str] = []
    for limit in limits:
        out.append(f"{limit.item}: {limit.request}")
        out.append(f"  why: {limit.reason}")
        out.append(f"  spec: {limit.spec}")
        out.append("")
    return out


def check(limits: Iterable[Limit]) -> list[str]:
    """Return a list of problems; empty means OK."""
    problems: list[str] = []
    sections = _spec_sections()
    for limit in limits:
        if not limit.spec.strip():
            problems.append(f"{limit.item}: missing SPEC/precondition column")
            continue
        # Extract "SPEC X.Y.Z" references.
        cited = re.findall(r"SPEC\s+(\d+(?:\.\d+){0,3})", limit.spec)
        for section in cited:
            if section not in sections:
                problems.append(
                    f"{limit.item}: cited SPEC section {section} not found in SPECIFICATION.md"
                )
    return problems
