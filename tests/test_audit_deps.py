"""The pin audit refuses the disagreement a release would discover.

Every test builds the smallest repository the audit reads — pyproject, the
rust toolchain file, one workflow — and asserts one rule: the python floor, a
project declared twice, a requirement with no floor at all, and the CI literals
that repeat a pin.
"""

from __future__ import annotations

import json
from pathlib import Path

from tools import audit_deps

ROOT = Path(__file__).resolve().parent.parent

PYPROJECT = """\
[project]
name = "sample"
version = "0.0.0"
requires-python = "{requires}"
dependencies = {dependencies}

[project.optional-dependencies]
dev = {dev}

[tool.ruff]
target-version = "{target}"
"""

TOOLCHAIN = """\
[toolchain]
channel = "{channel}"
"""

WORKFLOW = """\
jobs:
  build:
    steps:
{steps}
"""


def build(
    root: Path,
    *,
    requires: str = ">=3.10",
    target: str = "py310",
    dependencies: str = '["lazyscan>=0.6.4"]',
    dev: str = '["pytest>=9.0"]',
    channel: str = "1.97.1",
    workflow: str | None = None,
) -> Path:
    (root / "pyproject.toml").write_text(
        PYPROJECT.format(
            requires=requires, target=target, dependencies=dependencies, dev=dev
        ),
        encoding="utf-8",
    )
    (root / "rust-toolchain.toml").write_text(
        TOOLCHAIN.format(channel=channel), encoding="utf-8"
    )
    if workflow is not None:
        (root / ".github/workflows").mkdir(parents=True)
        (root / ".github/workflows/ci.yml").write_text(workflow, encoding="utf-8")
    return root


def errors(root: Path) -> list[str]:
    return [
        finding.render()
        for finding in audit_deps.audit(root)
        if finding.severity == "error"
    ]


def notes(root: Path) -> list[str]:
    return [
        finding.render()
        for finding in audit_deps.audit(root)
        if finding.severity == "note"
    ]


def test_a_consistent_repository_has_no_errors(tmp_path: Path) -> None:
    assert errors(build(tmp_path)) == []


def test_a_floor_the_linter_does_not_parse_is_an_error(tmp_path: Path) -> None:
    build(tmp_path, requires=">=3.11", target="py310")
    found = errors(tmp_path)
    assert len(found) == 1
    assert "requires-python" in found[0]
    assert "cannot keep" in found[0]


def test_two_floors_for_one_project_are_an_error(tmp_path: Path) -> None:
    build(
        tmp_path,
        dependencies='["tomli>=2.0"]',
        dev='["tomli>=1.0"]',
    )
    found = errors(tmp_path)
    assert len(found) == 1
    assert found[0].startswith("tomli:")
    assert "dependencies" in found[0] and "optional:dev" in found[0]


def test_the_same_floor_twice_is_not_a_disagreement(tmp_path: Path) -> None:
    build(tmp_path, dependencies='["tomli>=2.0"]', dev='["tomli>=2.0"]')
    assert errors(tmp_path) == []


def test_a_bare_requirement_is_a_note(tmp_path: Path) -> None:
    build(tmp_path, dev='["fastapi", "pytest>=9.0"]')
    assert errors(tmp_path) == []
    assert any("fastapi" in note for note in notes(tmp_path))


def test_strict_turns_a_bare_requirement_into_a_failure(
    tmp_path: Path, capsys: object
) -> None:
    build(tmp_path, dev='["fastapi"]')
    assert audit_deps.main(["--strict", "--root", str(tmp_path)]) == 1
    assert audit_deps.main(["--root", str(tmp_path)]) == 0


def test_a_ci_literal_must_equal_the_toolchain_file(tmp_path: Path) -> None:
    build(
        tmp_path,
        channel="1.97.1",
        workflow=WORKFLOW.format(
            steps="      - uses: dtolnay/rust-toolchain@master\n"
            "        with:\n"
            '          toolchain: "1.99.0"\n'
        ),
    )
    found = errors(tmp_path)
    assert len(found) == 1
    assert "1.99.0" in found[0] and "1.97.1" in found[0]


def test_two_zig_versions_in_the_workflows_are_an_error(tmp_path: Path) -> None:
    workflow = WORKFLOW.format(
        steps="      - run: curl ziglang.org/download/0.17.1/zig.tar.xz\n"
        "      - run: curl ziglang.org/download/0.15.2/zig.tar.xz\n"
    )
    build(tmp_path, workflow=workflow)
    found = errors(tmp_path)
    assert len(found) == 1
    assert found[0].startswith("zig:")
    assert "0.15.2" in found[0] and "0.17.1" in found[0]


def test_one_zig_version_is_only_a_note(tmp_path: Path) -> None:
    build(tmp_path, workflow=WORKFLOW.format(steps="      - run: zig 0.17.1\n"))
    assert errors(tmp_path) == []


def test_json_mode_reports_both_severities(tmp_path: Path, capsys) -> None:
    build(tmp_path, dev='["fastapi"]')
    assert audit_deps.main(["--json", "--root", str(tmp_path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["errors"] == []
    assert any("fastapi" in note for note in payload["notes"])


def test_the_repository_itself_has_no_errors() -> None:
    assert errors(ROOT) == [], "a shipped pin disagrees with another pin"
    assert notes(ROOT), "the audit reads no requirement at all"
