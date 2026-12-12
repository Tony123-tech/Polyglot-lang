"""The shared lowering observer: one IR tree, named R1 nodes, no codegen hook."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from api import lowering
from api.cli import _load_program, main

CASES = Path(__file__).resolve().parent / "cases" / "lowering"
SOURCE = CASES / "r1_surface.poly"
SNAPSHOT = CASES / "r1_surface.summary.json"


def _tree() -> dict:
    return lowering.lower_program(_load_program(str(SOURCE)))


def _find(tree: object, kind: str) -> list[dict]:
    found: list[dict] = []

    def walk(value: object) -> None:
        if isinstance(value, dict):
            if value.get("kind") == kind:
                found.append(value)
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(tree)
    return found


def test_the_r1_surface_keeps_one_name_per_node() -> None:
    tree = _tree()
    for kind in (
        "OptionalChain",
        "RecordUpdate",
        "GuardBind",
        "GuardCheck",
        "UnitLiteral",
        "RecordLiteral",
    ):
        assert _find(tree, kind), kind


def test_a_unit_literal_keeps_its_base_value_and_erases_the_dimension() -> None:
    node = _find(_tree(), "UnitLiteral")[0]
    assert node["value"] == 10
    assert node["unit"] == "ms"
    assert set(node) == {"kind", "value", "unit", "span"}


def test_the_summary_matches_the_snapshot() -> None:
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert lowering.summary(_tree()) == expected


def test_the_same_source_lowers_to_the_same_tree() -> None:
    assert json.dumps(_tree(), sort_keys=True) == json.dumps(_tree(), sort_keys=True)


def test_render_prints_one_line_per_node() -> None:
    lines = lowering.render(_tree())
    assert lines[0].startswith("Program")
    assert any(line.strip().startswith("OptionalChain") for line in lines)


def test_the_command_prints_the_tree(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lowering", str(SOURCE)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Program")
    assert "UnitLiteral" in out


def test_the_command_prints_a_json_summary(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lowering", str(SOURCE), "--json", "--summary"]) == 0
    counts = json.loads(capsys.readouterr().out)
    assert counts["OptionalChain"] == 1
    assert counts["UnitLiteral"] == 1


def test_the_command_prints_one_json_tree(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lowering", str(SOURCE), "--json"]) == 0
    tree = json.loads(capsys.readouterr().out)
    assert tree["kind"] == "Program"
    assert isinstance(tree["items"], list)
