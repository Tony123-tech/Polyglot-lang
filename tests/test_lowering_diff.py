"""Phase 2: the three-way report compares seams, not trees."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from api import lowering, lowering_diff
from api.cli import main

CASES = Path(__file__).resolve().parent / "cases" / "lowering"
SOURCE = CASES / "r1_surface.poly"


def test_the_canonical_case_has_no_drift() -> None:
    report = lowering_diff.diff(str(SOURCE))
    assert [row.verdict for row in report.rows] == ["match"] * 5
    assert report.drifts == []


def test_every_feature_names_a_kind_the_reference_really_emits() -> None:
    tree = lowering.lower_program(
        __import__(
            "compiler.core.include_expander", fromlist=["load_program"]
        ).load_program(str(SOURCE))
    )
    kinds = {row.feature for row in lowering_diff.diff(str(SOURCE)).rows}
    summary = lowering.summary(tree)
    for feature in lowering_diff.FEATURES:
        assert feature in summary, f"{feature} never appears in the reference tree"
    assert set(lowering_diff.FEATURES) | {lowering_diff.ERASED} == kinds


def test_a_missing_seam_is_drift() -> None:
    verdict, missing = lowering_diff._lane_verdict("no seam here", ("_opt_chain(",), ())
    assert verdict == "drift"
    assert missing == ("_opt_chain(",)


def test_a_present_seam_is_a_match() -> None:
    verdict, missing = lowering_diff._lane_verdict(
        "v = _opt_chain(p, [('field', 'x')])", ("_opt_chain(",), ()
    )
    assert (verdict, missing) == ("match", ())


def test_a_source_without_the_surface_is_not_reported_as_drift(tmp_path: Path) -> None:
    plain = tmp_path / "plain.poly"
    plain.write_text("fn main() -> i64 { 1 }\n", encoding="utf-8")
    report = lowering_diff.diff(str(plain))
    assert {row.verdict for row in report.rows} == {"not-in-source"}


def test_drift_on_one_lane_survives_a_matching_other_lane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(lowering_diff, "_python_text", lambda path: "")
    report = lowering_diff.diff(str(SOURCE))
    rows = {row.feature: row for row in report.rows}
    assert rows["OptionalChain"].python == "drift"
    assert rows["OptionalChain"].rust == "match"
    assert rows["OptionalChain"].verdict == "drift"


def test_an_allowlisted_drift_is_expected_not_fatal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    allowlist = tmp_path / "lowering_allowlist.toml"
    allowlist.write_text(
        "".join(
            f'[[allow]]\nfeature = "{feature}"\nlane = "python"\nreason = "test"\n'
            for feature in (
                "OptionalChain",
                "RecordUpdate",
                "GuardBind",
                "GuardCheck",
            )
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(lowering_diff, "_python_text", lambda path: "")
    report = lowering_diff.diff(str(SOURCE), allowlist=allowlist)
    rows = {row.feature: row for row in report.rows}
    assert rows["OptionalChain"].python == "expected"
    assert rows["OptionalChain"].verdict == "expected"
    assert report.drifts == []


def test_the_bug_record_is_only_written_for_a_drift(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert lowering_diff.bug_record_text(lowering_diff.diff(str(SOURCE))) == ""
    monkeypatch.setattr(lowering_diff, "_python_text", lambda path: "")
    text = lowering_diff.bug_record_text(lowering_diff.diff(str(SOURCE)))
    assert "<!-- BUG: lowering-drift -->" in text
    assert "Fixed: false" in text


def test_the_command_prints_the_table(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lowering", "diff", str(SOURCE)]) == 0
    out = capsys.readouterr().out
    assert "OptionalChain" in out
    assert "match" in out


def test_the_command_reports_drift_as_json_and_exit_one(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lowering_diff, "_python_text", lambda path: "")
    assert main(["lowering", "diff", str(SOURCE), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["drift"] == 4
    assert payload["rows"][0]["python"] == "drift"


def test_the_allowlist_is_read_as_pairs(tmp_path: Path) -> None:
    path = tmp_path / "allow.toml"
    path.write_text(
        '[[allow]]\nfeature = "UnitLiteral"\nlane = "rust"\n'
        '[[allow]]\nfeature = "RecordUpdate"\nlane = "python"\n',
        encoding="utf-8",
    )
    assert lowering_diff.load_allowlist(path) == {
        ("UnitLiteral", "rust"),
        ("RecordUpdate", "python"),
    }
    assert lowering_diff.load_allowlist(tmp_path / "missing.toml") == set()


def test_a_pending_entry_is_accepted_with_its_issue(tmp_path: Path) -> None:
    allowlist = tmp_path / "allow.toml"
    allowlist.write_text(
        '[[allow]]\nfeature = "UnitLiteral"\nlane = "rust"\n'
        'status = "pending"\nissue = "#R2-units"\ntarget = "R2"\n',
        encoding="utf-8",
    )
    entries = lowering_diff.load_entries(allowlist)
    assert entries[0].accepted() is True
    assert entries[0].issue == "#R2-units"
    assert entries[0].target == "R2"


def test_a_blocked_entry_stays_a_drift(tmp_path: Path) -> None:
    allowlist = tmp_path / "allow.toml"
    allowlist.write_text(
        '[[allow]]\nfeature = "GuardBind"\nlane = "python"\n'
        'status = "blocked"\nreason = "not agreed"\n',
        encoding="utf-8",
    )
    assert lowering_diff.load_allowlist(allowlist) == set()


def test_an_unknown_status_is_an_error_worth_reading(tmp_path: Path) -> None:
    allowlist = tmp_path / "allow.toml"
    allowlist.write_text(
        '[[allow]]\nfeature = "UnitLiteral"\nlane = "rust"\nstatus = "maybe"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unknown status"):
        lowering_diff.load_entries(allowlist)


def test_a_duplicate_entry_is_an_error(tmp_path: Path) -> None:
    allowlist = tmp_path / "allow.toml"
    allowlist.write_text(
        '[[allow]]\nfeature = "UnitLiteral"\nlane = "rust"\n'
        '[[allow]]\nfeature = "UnitLiteral"\nlane = "rust"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate"):
        lowering_diff.load_entries(allowlist)


def test_an_unknown_feature_is_an_error(tmp_path: Path) -> None:
    allowlist = tmp_path / "allow.toml"
    allowlist.write_text(
        '[[allow]]\nfeature = "Frobnicate"\nlane = "rust"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unknown feature"):
        lowering_diff.load_entries(allowlist)


def test_one_lane_can_be_read_alone(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lowering", "diff", str(SOURCE), "--lane", "rust"]) == 0
    out = capsys.readouterr().out
    assert "python" not in out.splitlines()[0]
    report = lowering_diff.diff(str(SOURCE), lanes=("rust",))
    assert report.rows[0].python == "skipped"
    assert report.rows[0].rust == "match"


def test_strict_fails_on_an_expected_drift(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    allowlist = tmp_path / "allow.toml"
    allowlist.write_text(
        "".join(
            f'[[allow]]\nfeature = "{feature}"\nlane = "python"\nstatus = "pending"\n'
            for feature in ("OptionalChain", "RecordUpdate", "GuardBind", "GuardCheck")
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(lowering_diff, "_python_text", lambda path: "")
    assert main(["lowering", "diff", str(SOURCE), "--allowlist", str(allowlist)]) == 0
    assert (
        main(
            [
                "lowering",
                "diff",
                str(SOURCE),
                "--allowlist",
                str(allowlist),
                "--strict",
            ]
        )
        == 1
    )
