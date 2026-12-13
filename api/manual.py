"""Look one topic up in the manual: an error code, a SPEC clause, or a heading.

`polyglot explain` prints what a code means and how to fix it; this module
answers the neighbouring question — *where in the manual is this written down?*
Three kinds of topic are recognised, each resolved from the repository's own
files rather than from a hand-kept index that would drift:

- ``E003``: the explainer entry, which is the same data `explain` prints, plus
  the page that documents it.
- ``14.6``: the clause, quoted from ``SPECIFICATION.md`` up to the next heading
  of the same level.
- anything else: a heading-weighted search across the entry documents and
  ``docs/*.md``. A heading that contains the term outranks a line that merely
  mentions it, because the reader who types ``guard`` wants §14.1 before a
  passing reference in a changelog entry.

Search reads Markdown as text on purpose: the manual is prose, and a parser for
it would be a second thing to keep in step with the first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

CODE_RE = re.compile(r"^(?P<code>E[0-9]{3})$", re.IGNORECASE)
CLAUSE_RE = re.compile(r"^(?P<number>[0-9]+(?:[.][0-9]+)*)$")

#: Heading for a numbered clause, as SPECIFICATION.md writes them: `### 14.6 …`.
SECTION_RE = re.compile(r"^#{2,4} (?P<number>[0-9]+(?:[.][0-9]+)*) ")
HEADING_RE = re.compile(r"^(?P<level>#{1,6}) (?P<title>.*)$")

#: Entry documents first, then the numbered docs; a reader who types a word in
#: the README's vocabulary expects the README near the top.
ENTRY_DOCUMENTS = (
    "SPECIFICATION.md",
    "README.md",
    "GUIDE.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
)


@dataclass(frozen=True)
class Match:
    """One line worth showing, with the heading it sits under."""

    path: str
    line: int
    heading: str
    text: str
    rank: int

    def render(self) -> str:
        """One line, with the heading shown once whether it matched or not."""
        where = f"{self.path}:{self.line}"
        if self.text == self.heading:
            return f"  {where}  §{self.heading}"
        head = f"§{self.heading} " if self.heading else ""
        return f"  {where}  {head}{self.text.strip()}"


@dataclass(frozen=True)
class Clause:
    """A SPEC clause quoted up to the next heading of the same level."""

    number: str
    path: str
    line: int
    heading: str
    body: list[str]


def kind_of(topic: str) -> str:
    """Return ``code``, ``clause`` or ``text`` for what the reader typed."""
    stripped = topic.strip()
    if CODE_RE.match(stripped):
        return "code"
    if CLAUSE_RE.match(stripped):
        return "clause"
    return "text"


def documents(root: Path) -> list[Path]:
    """The Markdown a topic may be found in, in reading order."""
    found = [root / name for name in ENTRY_DOCUMENTS if (root / name).exists()]
    docs = sorted((root / "docs").glob("*.md"))
    return found + docs


def clause(root: Path, number: str) -> Clause | None:
    """Quote ``number`` from SPECIFICATION.md, or return None.

    ``14`` matches `## 14. …`, ``14.6`` matches `### 14.6 …`; the body stops at
    the next heading of the same or a higher level, so a section does not leak
    its subsections into the quote.
    """
    path = root / "SPECIFICATION.md"
    if not path.exists():
        return None
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        match = SECTION_RE.match(line)
        if match is None or match.group("number") != number:
            continue
        level = len(match.group(0).split(" ", 1)[0])
        body: list[str] = []
        for following in lines[index + 1 :]:
            head = HEADING_RE.match(following)
            if head is not None and len(head.group("level")) <= level:
                break
            body.append(following)
        while body and not body[-1].strip():
            body.pop()
        return Clause(
            number=number,
            path="SPECIFICATION.md",
            line=index + 1,
            heading=line.lstrip("# ").strip(),
            body=body,
        )
    return None


def search(topic: str, root: Path, limit: int = 12) -> list[Match]:
    """Every line mentioning ``topic``, headings first, capped at ``limit``.

    Within one rank the files keep their reading order and the lines their
    position, so two runs of the same query print the same answer and a diff of
    the output is a diff of the manual.
    """
    term = topic.strip().casefold()
    if not term:
        return []
    matches: list[Match] = []
    for path in documents(root):
        relative = str(path.relative_to(root))
        heading = ""
        seen_here = 0
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            head = HEADING_RE.match(line)
            if head is not None:
                heading = head.group("title").strip()
                if term in heading.casefold():
                    matches.append(Match(relative, number, heading, heading, rank=0))
                    seen_here += 1
                continue
            if term in line.casefold() and seen_here < 3:
                matches.append(Match(relative, number, heading, line, rank=1))
                seen_here += 1
    matches.sort(key=lambda match: (match.rank, match.path, match.line))
    return matches[:limit]
