"""Keep the specification's entry numbers unique and its version claims true.

`SPECIFICATION.md` grows by appending. An entry number is an identifier, not an
ordinal: it is what `NOTES.md`, the change log, the tests and the code comments
cite, so an entry that has shipped never moves and a later addition takes the
next free number. That convention is what lets section 10 hold 333 entries in an
order that no longer sorts — and it is also why the file can grow a duplicate
number without anything noticing, which is what happened to `9.9.2`: the
annotation rule and the CLI floor check were both written as 9.9.2, so a reader
following the citation landed on the wrong paragraph.

The convention is stated in section 0. This tool checks the two things the
convention can be checked against:

* no entry number appears twice;
* every claim about "this document's title" names the version the title holds.

Out-of-order numbers are expected and are reported only with `--list`: 10.x is
read in the order the work landed, not the order the numbers sort.
"""

from __future__ import annotations

import argparse
import itertools
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = REPO / "SPECIFICATION.md"

#: `## 10. Known Limitations` — a chapter heading.
_CHAPTER = re.compile(r"^## (\d+)\. ")
#: `- **10.87** ...` or `- **11.1.1** ...` — one numbered entry.
_ENTRY = re.compile(r"^- \*\*(\d+(?:\.\d+)+)\*\*")
#: `# polyglot-lang Specification v0.5.0`
_TITLE = re.compile(r"Specification v(\d+\.\d+\.\d+)")
#: `... version in this document's title is v0.4.0.`
_TITLE_CLAIM = re.compile(r"this document's title is v(\d+\.\d+\.\d+)")


def _version(number: str) -> tuple[int, ...]:
    return tuple(int(part) for part in number.split("."))


def scan(
    text: str,
) -> tuple[str | None, list[tuple[int, str]], list[tuple[int, str, str]]]:
    """Return the title version, every entry (line, number), and version claims.

    A claim is `(line, claimed, title)` so a caller can print both sides; a
    claim is only interesting when the two disagree, which the caller decides.
    """
    lines = text.splitlines()
    title = None
    for line in lines[:5]:
        found = _TITLE.search(line)
        if found:
            title = found.group(1)
            break
    entries: list[tuple[int, str]] = []
    claims: list[tuple[int, str, str]] = []
    for index, line in enumerate(lines, 1):
        found = _ENTRY.match(line)
        if found:
            entries.append((index, found.group(1)))
            continue
        found = _TITLE_CLAIM.search(line)
        if found and title is not None:
            claims.append((index, found.group(1), title))
    return title, entries, claims


def duplicates(entries: list[tuple[int, str]]) -> dict[str, list[int]]:
    """Numbers written more than once, with every line that writes them."""
    seen: dict[str, list[int]] = {}
    for line, number in entries:
        seen.setdefault(number, []).append(line)
    return {number: lines for number, lines in seen.items() if len(lines) > 1}


def out_of_order(entries: list[tuple[int, str]]) -> list[tuple[str, str, int]]:
    """Adjacent pairs whose numbers descend, as `(earlier, later, line)`."""
    steps: list[tuple[str, str, int]] = []
    for (_, first), (line, second) in itertools.pairwise(entries):
        if _version(first) >= _version(second):
            steps.append((first, second, line))
    return steps


def check(path: Path = SPEC) -> list[str]:
    """Every finding the convention can be checked against, as sentences."""
    text = path.read_text(encoding="utf-8")
    title, entries, claims = scan(text)
    findings: list[str] = []
    if title is None:
        findings.append("the title carries no version: expected `Specification vX.Y.Z`")
    for number, lines in sorted(duplicates(entries).items()):
        where = ", ".join(str(line) for line in lines)
        findings.append(
            f"entry {number} is written {len(lines)} times (lines {where}); "
            "a later addition takes the next free number instead"
        )
    for line, claimed, actual in claims:
        if claimed != actual:
            findings.append(
                f"line {line} says this document's title is v{claimed}, "
                f"but the title is v{actual}"
            )
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="spec_order", description=__doc__.splitlines()[0]
    )
    parser.add_argument(
        "--check", action="store_true", help="exit non-zero on a finding"
    )
    parser.add_argument(
        "--list", action="store_true", help="also list out-of-order entries"
    )
    parser.add_argument("--path", type=Path, default=SPEC)
    args = parser.parse_args(argv)

    text = args.path.read_text(encoding="utf-8")
    title, entries, _claims = scan(text)
    findings = check(args.path)
    if args.list:
        steps = out_of_order(entries)
        print(f"entries: {len(entries)}, out of numeric order: {len(steps)}")
        for first, second, line in steps:
            print(f"  line {line}: {first} then {second}")
    if findings:
        for finding in findings:
            print(f"spec-order: {finding}")
        return 1
    print(
        f"spec-order: {len(entries)} entries, no duplicate numbers, "
        f"title v{title} consistent"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
