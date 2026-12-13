"""The seam table is data now, so its shape is a test rather than a comment."""

from __future__ import annotations

from pathlib import Path

import pytest

from api import lowering, lowering_adapter


def test_every_lane_has_an_entry_on_every_seam_surface() -> None:
    for surface in lowering_adapter.SURFACES:
        if surface.erasure:
            continue
        for lane in lowering_adapter.LANES:
            assert surface.seam(lane), f"{surface.feature} has no {lane} seam"


def test_erasure_surfaces_carry_no_seam() -> None:
    for surface in lowering_adapter.SURFACES:
        if not surface.erasure:
            continue
        assert all(surface.seam(lane) == () for lane in lowering_adapter.LANES)


def test_the_reference_kind_is_a_node_the_observer_emits() -> None:
    assert set(lowering_adapter.features()) <= set(lowering.NODE_NAMES.values()) | {
        "UnitLiteral"
    }


def test_a_feature_the_table_does_not_know_raises() -> None:
    with pytest.raises(KeyError):
        lowering_adapter.surface("Frobnicate")
    with pytest.raises(KeyError):
        lowering_adapter.seam("OptionalChain", "zig")


def test_versions_is_serializable_and_ordered() -> None:
    payload = lowering_adapter.versions()
    assert [item["feature"] for item in payload] == list(lowering_adapter.features())
    assert payload[0]["seams"] == {
        "python": ["_opt_chain("],
        "rust": ["Option::None => Option::None"],
    }


def test_the_canonical_case_exercises_every_seam_surface() -> None:
    case = Path(__file__).resolve().parent / "cases" / "lowering" / "r1_surface.poly"
    tree = lowering.lower_program(
        __import__(
            "compiler.core.include_expander", fromlist=["load_program"]
        ).load_program(str(case))
    )
    counts = lowering.summary(tree)
    for surface in lowering_adapter.SURFACES:
        assert counts.get(surface.feature, 0) >= 1, surface.feature
