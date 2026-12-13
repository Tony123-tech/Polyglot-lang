"""Audit the version pins this repository declares against the files that use them.

Four questions, each answered by reading files that already exist — no network,
no package index, no new dependency:

1. Does ``requires-python`` agree with the lint floor? A 3.10 promise checked by
   a linter configured for 3.11 is a promise the lint cannot keep.
2. Does every requirement carry a floor or a pin? A bare ``fastapi`` is a *note*
   because the dev extra is allowed to float; ``--strict`` turns notes into
   errors for a caller who wants the wheel to be reproducible.
3. Do two declarations of one project disagree? ``tomli>=2`` in two places and
   ``tomli>=1`` in a third installs whatever resolves and hides the question.
4. Does CI install the toolchains the pins name? Rust reads
   ``rust-toolchain.toml``; the rest of the CI carries literal versions, and a
   literal that disagrees with the pin is the failure this file exists for.

The tool never edits anything and never guesses a "latest" version: a pin is a
decision with a reason in a comment, and this file only checks that the copies
of that decision match.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _compat import toml

ROOT = Path(__file__).resolve().parent.parent

REQUIREMENT_RE = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)"
    r"(?:\[(?P<extras>[^\]]*)\])?"
    r"(?P<specifier>[^;]*)"
    r"(?:;(?P<marker>.*))?$"
)
TOOLCHAIN_RE = re.compile(r'channel\s*=\s*"[^"]+"')
ZIG_RE = re.compile(r"ziglang\.org/download/(?P<version>[0-9][0-9A-Za-z.-]*)/")
PYTARGET_RE = re.compile(r"^py3(?P<minor>[0-9]+)$")


@dataclass(frozen=True)
class Finding:
    """One pin that disagrees with another pin, or a requirement with no floor."""

    severity: str  # "error" or "note"
    subject: str
    message: str

    def render(self) -> str:
        return f"{self.subject}: {self.message}"


@dataclass(frozen=True)
class Requirement:
    """One entry of ``dependencies`` or an extra, with where it was declared."""

    group: str
    raw: str
    name: str
    specifier: str


def load(root: Path) -> dict:
    return toml.loads((root / "pyproject.toml").read_text(encoding="utf-8"))


def requirements(data: dict) -> list[Requirement]:
    """Every declared requirement, in declaration order, tagged with its group."""
    found: list[Requirement] = []
    for raw in data.get("project", {}).get("dependencies", []):
        found.append(_requirement("dependencies", str(raw)))
    for group, entries in (
        data.get("project", {}).get("optional-dependencies", {}).items()
    ):
        for raw in entries:
            found.append(_requirement(f"optional:{group}", str(raw)))
    return found


def _requirement(group: str, raw: str) -> Requirement:
    match = REQUIREMENT_RE.match(raw.strip())
    name = match.group("name").lower() if match else raw.strip().lower()
    specifier = (match.group("specifier") if match else "") or ""
    return Requirement(group, raw, name, specifier.strip())


def floor_of(specifier: str) -> str | None:
    """The lowest version a specifier admits, as a string, or None if unbounded."""
    floors = re.findall(r"(?:>=|==|~=)\s*([0-9][0-9A-Za-z.*-]*)", specifier)
    if not floors:
        return None
    return min(floors, key=_version_key)


def _version_key(version: str) -> tuple:
    parts = re.split(r"[.+-]", version)
    return tuple(int(part) if part.isdigit() else -1 for part in parts)


def python_floor(root: Path, data: dict) -> list[Finding]:
    """`requires-python` against the ruff target floor."""
    findings: list[Finding] = []
    requires = str(data.get("project", {}).get("requires-python", ""))
    floor = re.search(r"[>=^~]=?\s*3[.]([0-9]+)", requires)
    target = str(data.get("tool", {}).get("ruff", {}).get("target-version", ""))
    match = PYTARGET_RE.match(target)
    if floor is None or match is None:
        findings.append(
            Finding(
                "error", "requires-python", f"cannot read a 3.x floor ({requires!r})"
            )
        )
        return findings
    minor = match.group("minor")
    if minor != floor.group(1):
        findings.append(
            Finding(
                "error",
                "requires-python",
                f"declares {requires} but ruff lints as {target}; "
                f"a floor the linter does not parse is a promise it cannot keep",
            )
        )
    return findings


def disagreements(requirements_list: list[Requirement]) -> list[Finding]:
    """One project declared with two different floors."""
    findings: list[Finding] = []
    floors: dict[str, list[tuple[str, str, str]]] = {}
    for requirement in requirements_list:
        floors.setdefault(requirement.name, []).append(
            (requirement.group, requirement.specifier, requirement.raw)
        )
    for name, entries in floors.items():
        distinct = {floor_of(specifier) for _, specifier, _ in entries}
        if len(distinct) == 1:
            continue
        found = sorted(distinct, key=lambda value: (value is None, value or ""))
        where = ", ".join(f"{group} ({raw})" for group, _, raw in entries)
        findings.append(
            Finding(
                "error",
                name,
                f"declared with floors {found} in {where}",
            )
        )
    return findings


def unpinned(requirements_list: list[Requirement]) -> list[Finding]:
    """Requirements with no floor at all, as notes."""
    return [
        Finding(
            "note",
            requirement.name,
            f"no floor in {requirement.group}: {requirement.raw}",
        )
        for requirement in requirements_list
        if floor_of(requirement.specifier) is None
    ]


def toolchains(root: Path) -> list[Finding]:
    """CI literals against the pins that own them."""
    findings: list[Finding] = []
    toolchain_file = root / "rust-toolchain.toml"
    channel: str | None = None
    if toolchain_file.exists():
        match = TOOLCHAIN_RE.search(toolchain_file.read_text(encoding="utf-8"))
        channel = match.group(0).split('"')[1] if match else None
    if channel is None:
        findings.append(
            Finding(
                "error", "rust-toolchain.toml", "no channel line; CI reads this file"
            )
        )
    workflow_dir = root / ".github" / "workflows"
    workflows = sorted(workflow_dir.glob("*.yml")) if workflow_dir.exists() else []
    if not workflows:
        return findings + [
            Finding("note", "workflows", "no workflow files to compare against")
        ]
    zig_versions: list[tuple[str, str]] = []
    for workflow in workflows:
        text = workflow.read_text(encoding="utf-8")
        for match in ZIG_RE.finditer(text):
            zig_versions.append((workflow.name, match.group("version")))
        literal = re.search(r'toolchain:\s*"([0-9][^"]*)"', text)
        if literal is not None and channel is not None and literal.group(1) != channel:
            findings.append(
                Finding(
                    "error",
                    f"{workflow.name} toolchain",
                    f"CI pins {literal.group(1)} but rust-toolchain.toml pins {channel}",
                )
            )
    distinct_zig = {version for _, version in zig_versions}
    if len(distinct_zig) > 1:
        found = ", ".join(f"{name}: {version}" for name, version in zig_versions)
        findings.append(
            Finding("error", "zig", f"workflows install different versions ({found})")
        )
    elif zig_versions:
        findings.append(
            Finding("note", "zig", f"one version, {next(iter(distinct_zig))}")
        )
    return findings


def audit(root: Path = ROOT) -> list[Finding]:
    data = load(root)
    listed = requirements(data)
    return [
        *python_floor(root, data),
        *disagreements(listed),
        *unpinned(listed),
        *toolchains(root),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit dependency and toolchain pins.")
    parser.add_argument(
        "--strict", action="store_true", help="Refuse unpinned requirements"
    )
    parser.add_argument(
        "--json", action="store_true", help="Print the findings as one object"
    )
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)

    findings = audit(args.root)
    errors = [finding for finding in findings if finding.severity == "error"]
    notes = [finding for finding in findings if finding.severity == "note"]
    if args.json:
        print(
            json.dumps(
                {
                    "errors": [finding.render() for finding in errors],
                    "notes": [finding.render() for finding in notes],
                }
            )
        )
    else:
        for finding in errors:
            print(f"error: {finding.render()}")
        for finding in notes:
            print(f"note:  {finding.render()}")
        print(
            f"pins: {len(errors)} error(s), {len(notes)} note(s), "
            f"{len(requirements(load(args.root)))} requirement(s)"
        )
    if errors or (args.strict and notes):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
