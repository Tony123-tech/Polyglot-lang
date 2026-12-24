"""Tests for the cross-backend ABI parity checker and layout diff parser."""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import pytest

from tools.abi_parity.layout import (
    Diff,
    EnumLayout,
    FieldLayout,
    LaneSnapshot,
    StructLayout,
    Suppression,
    apply_suppressions,
    compute_enum_layout,
    compute_struct_layout,
    diff_snapshots,
    load_suppressions,
    parse_probe_text,
)
from tools.abi_parity.spec import (
    IO_ERROR_CODES,
    IO_KIND_TO_CODE,
    canonical_snapshot,
    io_table_from_io_poly,
)
from tools.check_abi_parity import SUPPRESSIONS, run_check

SAMPLE_PROBE = """\
# probe output
STRUCT Mixed size=24 align=8
FIELD Mixed tag type=u8 offset=0 size=1 align=1
FIELD Mixed value type=i64 offset=8 size=8 align=8
FIELD Mixed flag type=u8 offset=16 size=1 align=1
STRUCT Point size=16 align=8
FIELD Point x type=i64 offset=0 size=8 align=8
FIELD Point y type=i64 offset=8 size=8 align=8
ENUM Colour tag=int size=4 align=4
VARIANT Colour Red value=0
VARIANT Colour Green value=1
VARIANT Colour Blue value=2
ERROR E001 errno=22 name=invalid_argument recoverable=true
IOCODE E001 NotFound
IOCODE E004 UnexpectedEof
"""


def test_probe_parser_reads_layout_and_derives_padding():
    snapshot = parse_probe_text(SAMPLE_PROBE, backend="c99")
    merged = snapshot.structs["Mixed"]
    assert merged.size == 24
    assert merged.align == 8
    assert merged.padding == 14
    assert merged.tail == 7
    assert merged.fields[1].offset == 8
    assert snapshot.structs["Point"].padding == 0
    assert snapshot.enums["Colour"].variants == (
        ("Red", 0),
        ("Green", 1),
        ("Blue", 2),
    )
    assert snapshot.errors["E001"]["name"] == "invalid_argument"
    assert snapshot.io_codes["E004"] == "UnexpectedEof"


def test_probe_parser_keeps_explicit_padding_tokens():
    text = (
        "STRUCT Point size=16 align=8 padding=0 tail=0\n"
        "FIELD Point x type=i64 offset=0 size=8 align=8\n"
        "FIELD Point y type=i64 offset=8 size=8 align=8\n"
    )
    layout = parse_probe_text(text).structs["Point"]
    assert layout.padding == 0 and layout.tail == 0


def test_probe_parser_rejects_unknown_line_kind():
    with pytest.raises(ValueError, match="unknown probe line kind"):
        parse_probe_text("BOGUS thing\n")


def _copy_snapshot(snapshot: LaneSnapshot) -> LaneSnapshot:
    return LaneSnapshot(
        backend=snapshot.backend,
        mode=snapshot.mode,
        structs=dict(snapshot.structs),
        enums=dict(snapshot.enums),
        errors=dict(snapshot.errors),
        io_codes=dict(snapshot.io_codes),
    )


def _checks(diffs: list[Diff]) -> set[str]:
    return {diff.check for diff in diffs}


def test_diff_detects_field_offset_size_align_and_padding_drift():
    expected = canonical_snapshot()
    actual = _copy_snapshot(expected)
    actual.backend = "probe"
    layout = actual.structs["Mixed"]
    drifted_fields = list(layout.fields)
    drifted_fields[0] = dataclasses.replace(drifted_fields[0], offset=4, type="u32")
    actual.structs["Mixed"] = dataclasses.replace(
        layout,
        fields=tuple(drifted_fields),
        size=32,
        align=16,
        padding=20,
        tail=7,
    )
    checks = _checks(diff_snapshots(expected, actual))
    assert "struct.Mixed.size" in checks
    assert "struct.Mixed.align" in checks
    assert "struct.Mixed.padding" in checks
    assert "struct.Mixed.field.tag.offset" in checks
    assert "struct.Mixed.field.tag.type" in checks


def test_diff_detects_enum_tag_and_discriminant_drift():
    expected = canonical_snapshot()
    actual = _copy_snapshot(expected)
    actual.backend = "probe"
    actual.enums["Colour"] = EnumLayout(
        name="Colour",
        tag_type="u8",
        size=1,
        align=1,
        variants=(("Red", 0), ("Green", 2), ("Blue", 1)),
    )
    checks = _checks(diff_snapshots(expected, actual))
    assert "enum.Colour.tag_type" in checks
    assert "enum.Colour.size" in checks
    assert "enum.Colour.align" in checks
    assert "enum.Colour.variant.Green" in checks


def test_diff_detects_error_and_iocode_drift():
    expected = canonical_snapshot()
    actual = _copy_snapshot(expected)
    actual.backend = "probe"
    actual.errors["E004"] = {
        "errno": 5,
        "name": "wrong",
        "recoverable": False,
    }
    actual.io_codes["E004"] = "Interrupted"
    checks = _checks(diff_snapshots(expected, actual))
    assert "error.E004.errno" in checks
    assert "error.E004.name" in checks
    assert "error.E004.recoverable" in checks
    assert "io.E004" in checks


def test_dynamic_lane_checks_one_layout_entry_and_still_checks_fields():
    expected = canonical_snapshot()
    actual = _copy_snapshot(expected)
    actual.backend = "python"
    layout = actual.structs["Point"]
    actual.structs["Point"] = StructLayout(
        name="Point",
        fields=tuple(
            FieldLayout(f.name, f.type, None, None, None) for f in layout.fields
        ),
        size=None,
        align=None,
    )
    checks = _checks(diff_snapshots(expected, actual))
    assert "struct.Point.layout" in checks
    assert "struct.Point.field.x.type" not in checks


def test_unsuppressed_drift_is_active_and_matched_suppression_is_removed():
    expected = canonical_snapshot()
    actual = _copy_snapshot(expected)
    actual.backend = "c99"
    layout = actual.structs["Point"]
    actual.structs["Point"] = dataclasses.replace(layout, size=24)
    diffs = diff_snapshots(expected, actual)
    entry = Suppression(
        id="test-1",
        version=1,
        backend="c99",
        check="struct.Point.size",
        reason="test",
        reference="docs/test.md",
    )
    active, suppressed, stale = apply_suppressions(diffs, [entry])
    assert not active
    assert [diff.check for diff in suppressed] == ["struct.Point.size"]
    assert not stale

    wildcard = dataclasses.replace(entry, id="test-2", check="struct.Point.*")
    active2, suppressed2, stale2 = apply_suppressions(diffs, [wildcard])
    assert not active2 and suppressed2 and not stale2

    other = dataclasses.replace(entry, id="test-3", check="struct.Other.*")
    active3, _, stale3 = apply_suppressions(diffs, [other])
    assert active3 and [item.id for item in stale3] == ["test-3"]


def test_suppression_loader_rejects_wrong_version_and_missing_fields(tmp_path: Path):
    bad_version = tmp_path / "v2.json"
    bad_version.write_text('{"version": 2, "entries": []}', encoding="utf-8")
    with pytest.raises(ValueError, match="version"):
        load_suppressions(bad_version)

    missing_reason = tmp_path / "missing.json"
    missing_reason.write_text(
        '{"version": 1, "entries": [{"id": "x", "version": 1, '
        '"backend": "c99", "check": "struct.*", "reason": "", '
        '"reference": "docs/ffi.md"}]}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="reason"):
        load_suppressions(missing_reason)


def test_suppressions_are_valid_and_reference_existing_docs():
    entries = load_suppressions(SUPPRESSIONS)
    assert entries
    root = Path(__file__).resolve().parent.parent
    for entry in entries:
        target = entry.reference.split("#", 1)[0]
        assert (root / target).is_file(), entry.reference
    skipped = (root / "docs" / "skipped-items.md").read_text(encoding="utf-8")
    assert "abi-1" in skipped and "abi-2" in skipped


def test_io_error_table_matches_io_poly_and_fault_kind_map():
    table = io_table_from_io_poly()
    assert table == IO_ERROR_CODES
    assert set(table) == {f"E{index:03d}" for index in range(1, 9)}
    assert IO_KIND_TO_CODE["OutOfMemory"] == "E008"
    assert IO_KIND_TO_CODE["Interrupted"] == "E005"
    assert IO_KIND_TO_CODE["UnexpectedEof"] == "E004"
    assert IO_KIND_TO_CODE["WouldBlock"] == "E007"


def test_compute_layout_matches_reference_shapes():
    mixed = compute_struct_layout(
        "Mixed", (("tag", "u8"), ("value", "i64"), ("flag", "u8"))
    )
    assert (mixed.size, mixed.align, mixed.padding, mixed.tail) == (24, 8, 14, 7)
    wide = compute_struct_layout("WidePoint", (("x", "i128"), ("y", "i128")))
    assert (wide.size, wide.align, wide.padding, wide.tail) == (32, 16, 0, 0)
    enum = compute_enum_layout("Colour", "int", (("Red", 0), ("Green", 1)))
    assert (enum.size, enum.align) == (4, 4)


def test_smoke_check_is_clean_with_versioned_suppressions():
    report = run_check(smoke=True, compile_probes=False)
    assert report["ok"], report
    assert report["active_diffs"] == []
    assert report["stale_suppressions"] == []
    assert report["suppressed_diffs"]
    for lane in ("python", "c99", "rust", "zig"):
        assert lane in report["lanes"]


@pytest.mark.skipif(
    shutil.which("cc") is None and shutil.which("gcc") is None,
    reason="no C compiler on PATH",
)
def test_full_check_compiles_the_c99_probe_cleanly():
    report = run_check(smoke=False, compile_probes=True)
    assert report["ok"], report
    assert report["lanes"]["c99"]["mode"] in {"probe", "static"}
