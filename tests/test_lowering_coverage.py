"""The coverage page is generated, so a stale page is a test failure."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import lowering_adapter
from tools import lowering_coverage


def test_the_page_matches_the_table() -> None:
    assert lowering_coverage.TARGET.read_text(encoding="utf-8") == (
        lowering_coverage.render()
    )


def test_every_surface_is_listed() -> None:
    text = lowering_coverage.render()
    for feature in lowering_adapter.features():
        assert f"`{feature}`" in text


def test_the_page_claims_the_contract_not_the_tree() -> None:
    text = lowering_coverage.render()
    assert "erasure" in text
    assert "No gaps" in text


def test_check_mode_fails_on_a_stale_page(tmp_path, monkeypatch) -> None:
    stale = tmp_path / "lowering-coverage.md"
    stale.write_text("old\n", encoding="utf-8")
    monkeypatch.setattr(lowering_coverage, "TARGET", stale)
    assert lowering_coverage.main(["--check"]) == 1
