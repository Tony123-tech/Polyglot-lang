"""The exporter must refuse malformed signatures, not crash on them.

A library author edits one type token at a time; the exporter is the tool that
tells them whether that signature can cross. This fuzzes the token it judges,
not the whole grammar: every case must end as a clean `ValueError` (the
contract refused it) or a written artifact, never as an internal exception.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from api.ffi_export import export_file

TYPES = [
    "i64",
    "String",
    "Vec<i64>",
    "Option<i64>",
    "Result<i64, i64>",
    "&i64",
    "&mut i64",
    "[i64]",
    "[i64; 3]",
    "(i64, i64)",
    "dyn Trait",
    "fn(i64) -> i64",
    "Missing",
    "Vec<String>",
    "Vec<Vec<i64>>",
]


def _source(returned: str, parameter: str) -> str:
    return (
        "pub fn probe(value: " + parameter + ") -> " + returned + " {\n    loop {}\n}\n"
    )


@pytest.mark.parametrize("returned", TYPES)
def test_every_return_type_is_a_clean_answer(tmp_path: Path, returned: str) -> None:
    source = tmp_path / "probe.poly"
    source.write_text(_source(returned, "i64"), encoding="utf-8")
    try:
        export_file(source, tmp_path / "out", ("python", "c99"))
    except ValueError as error:
        # Refused by the FFI contract: the message names a stable code.
        assert "FFI" in str(error) or "not exportable" in str(error)


@pytest.mark.parametrize("parameter", TYPES)
def test_every_parameter_type_is_a_clean_answer(tmp_path: Path, parameter: str) -> None:
    source = tmp_path / "probe.poly"
    source.write_text(_source("i64", parameter), encoding="utf-8")
    try:
        export_file(source, tmp_path / "out", ("python", "c99"))
    except ValueError as error:
        assert "FFI" in str(error) or "not exportable" in str(error)
