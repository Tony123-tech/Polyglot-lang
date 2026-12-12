"""Validate the machine-readable bug records in NOTES.md.

Each defect that reached a commit carries a `<!-- BUG: id -->` block (format in
docs/bug-records.md) beside the narrative that explains it. This tool checks the
blocks are well formed, that ids are unique, that `Fixed` agrees with
`Fix-commit`, and that every `Note-section` names a heading that exists — so a
record can never point at a section somebody renamed.

Usage:
    python tools/bug_index.py                 # table, exit 1 on findings
    python tools/bug_index.py --check         # findings only
    python tools/bug_index.py --json build/bugs.json
    python tools/bug_index.py --notes PATH
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NOTES = ROOT / "NOTES.md"
NOTES_DOC = ROOT / "docs" / "bug-records.md"

OPEN = re.compile(r"^<!-- BUG: (.*) -->$")
ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FIELD_LINE = re.compile(r"^- ([A-Za-z][A-Za-z-]*): (.*)$")
HASH = re.compile(r"^[0-9a-f]{7,40}$")
TEMPLATE = re.compile(r"^[a-z][a-z0-9_]*$")
HEADING = re.compile(r"^## (.+)$")

REQUIRED = ("Area", "Symptom", "Root", "Fixed", "Note-section", "Gen-template")
CLOSER = "<!-- END BUG -->"


@dataclass
class Finding:
    where: str
    message: str

    def render(self) -> str:
        return f"bug-index: {self.where}: {self.message}"


@dataclass
class Record:
    id: str
    line: int
    fields: dict[str, str] = field(default_factory=dict)

    def templates(self) -> list[str]:
        value = self.fields["Gen-template"]
        if value == "none":
            return []
        return [part.strip() for part in value.split(",") if part.strip()]

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "line": self.line,
            **{
                key.lower().replace("-", "_"): value
                for key, value in self.fields.items()
            },
            "gen_templates": self.templates(),
        }


def parse(text: str) -> tuple[list[Record], list[Finding], list[str]]:
    """Return (records, structural findings, headings)."""
    records: list[Record] = []
    findings: list[Finding] = []
    headings: list[str] = []
    current: Record | None = None

    for number, line in enumerate(text.splitlines(), 1):
        heading = HEADING.match(line)
        if heading:
            headings.append(heading.group(1))

        opener = OPEN.match(line)
        if opener:
            if current is not None:
                findings.append(
                    Finding(f"line {number}", "open block inside an open block")
                )
            current = Record(id=opener.group(1).strip(), line=number)
            continue

        if line.strip() == CLOSER:
            if current is None:
                findings.append(
                    Finding(f"line {number}", "END BUG without an open block")
                )
                continue
            records.append(current)
            current = None
            continue

        if current is None:
            continue
        if not line.strip():
            continue
        field = FIELD_LINE.match(line)
        if field is None:
            findings.append(
                Finding(
                    f"line {number}", "a record line must be '- Key: value' or blank"
                )
            )
            continue
        key, value = field.group(1), field.group(2).strip()
        if key in current.fields:
            findings.append(Finding(f"line {number}", f"duplicate field {key!r}"))
            continue
        if not value:
            findings.append(Finding(f"line {number}", f"empty value for {key!r}"))
            continue
        current.fields[key] = value

    if current is not None:
        findings.append(Finding(f"line {current.line}", "block is never closed"))
    return records, findings, headings


def validate(
    records: list[Record], headings: list[str], findings: list[Finding]
) -> None:
    seen: dict[str, int] = {}
    for record in records:
        where = f"{record.id} (line {record.line})"
        if not ID.match(record.id):
            findings.append(Finding(where, "id is not lowercase kebab case"))
        if record.id in seen:
            findings.append(
                Finding(where, f"duplicate id, first used on line {seen[record.id]}")
            )
        seen.setdefault(record.id, record.line)

        for key in REQUIRED:
            if key not in record.fields:
                findings.append(Finding(where, f"missing required field {key!r}"))

        fixed = record.fields.get("Fixed")
        if fixed not in {"true", "false"}:
            findings.append(Finding(where, "Fixed must be 'true' or 'false'"))
        commit = record.fields.get("Fix-commit")
        if fixed == "true":
            if commit is None:
                findings.append(
                    Finding(where, "Fixed is true but Fix-commit is missing")
                )
            elif not HASH.match(commit):
                findings.append(
                    Finding(where, f"Fix-commit {commit!r} is not a commit hash")
                )
        elif fixed == "false" and commit is not None:
            findings.append(
                Finding(where, "Fixed is false but a Fix-commit is recorded")
            )

        section = record.fields.get("Note-section")
        if section is not None and section not in headings:
            findings.append(
                Finding(where, f"Note-section {section!r} is not a heading in NOTES.md")
            )

        templates = record.fields.get("Gen-template")
        note = record.fields.get("Template-note")
        if templates is not None:
            if templates == "none":
                # `none` is a claim that no case is derivable, so it has to say
                # why: an unexplained gap is indistinguishable from an oversight.
                if note is None:
                    findings.append(
                        Finding(
                            where,
                            "Gen-template is 'none' but Template-note is missing",
                        )
                    )
            elif note is not None:
                findings.append(
                    Finding(where, "Template-note belongs only to Gen-template none")
                )
            if templates == "none":
                pass
            elif not templates.strip():
                findings.append(Finding(where, "Gen-template is empty"))
            else:
                for name in (part.strip() for part in templates.split(",")):
                    if not name:
                        findings.append(
                            Finding(where, "Gen-template has an empty entry")
                        )
                    elif not TEMPLATE.match(name):
                        findings.append(
                            Finding(where, f"template {name!r} is not snake_case")
                        )


def load(path: Path) -> tuple[list[Record], list[Finding]]:
    records, findings, headings = parse(path.read_text(encoding="utf-8"))
    validate(records, headings, findings)
    return records, findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--notes", type=Path, default=NOTES, help="the file holding the blocks"
    )
    parser.add_argument("--json", type=Path, help="write the records as JSON")
    parser.add_argument(
        "--check", action="store_true", help="validate only, print no table"
    )
    args = parser.parse_args(argv)

    records, findings = load(args.notes)
    for finding in findings:
        print(finding.render(), file=sys.stderr)

    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "notes": str(args.notes.relative_to(ROOT))
            if args.notes.is_relative_to(ROOT)
            else str(args.notes),
            "records": [
                record.as_dict() for record in sorted(records, key=lambda item: item.id)
            ],
        }
        args.json.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    if findings:
        print(
            f"bug-index: {len(findings)} finding(s) in {len(records)} record(s)",
            file=sys.stderr,
        )
        return 1

    if not args.check:
        width = max((len(record.id) for record in records), default=10)
        for record in sorted(records, key=lambda item: item.id):
            status = "fixed" if record.fields.get("Fixed") == "true" else "OPEN"
            templates = ", ".join(record.templates()) or "-"
            print(
                f"{record.id:<{width}}  {status:<5}  "
                f"{record.fields.get('Area', '?'):<46}  {templates}"
            )
    print(f"bug-index: {len(records)} record(s) hold")

    if not NOTES_DOC.is_file():
        print("bug-index: docs/bug-records.md is missing", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
