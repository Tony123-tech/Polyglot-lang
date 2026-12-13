"""Golden snapshots: the report is byte-stable, and the files say so."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import lowering_golden


def test_every_canonical_case_has_a_snapshot() -> None:
    cases = lowering_golden.cases()
    assert cases
    for case in cases:
        assert (lowering_golden.CANON / f"{case.stem}.json").exists(), case.stem


def test_the_snapshot_is_what_the_code_says_today() -> None:
    for case in lowering_golden.cases():
        target = lowering_golden.CANON / f"{case.stem}.json"
        assert target.read_text(encoding="utf-8") == lowering_golden.snapshot(case)


def test_the_snapshot_carries_rows_and_a_drift_total() -> None:
    case = next(item for item in lowering_golden.cases() if item.stem == "r1_surface")
    payload = json.loads(lowering_golden.snapshot(case))
    assert payload["case"] == "r1_surface.poly"
    assert payload["drift"] == 0
    assert {row["verdict"] for row in payload["rows"]} == {"match"}


def test_check_mode_passes_on_the_committed_files(capsys) -> None:
    assert lowering_golden.main([]) == 0
    assert "snapshot(s) match" in capsys.readouterr().out
