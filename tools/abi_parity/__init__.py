"""Cross-backend ABI/layout parity checks for Rust/PyO3, C99, Zig and Python.

The package extracts ``sizeof``, ``alignof``, field offsets, padding/tail
bytes, enum discriminants and error-code tables from each lane and compares
them with one canonical schema.  Intentional divergences live in a versioned
suppression file so silent layout drift fails immediately.
"""

from __future__ import annotations

from .layout import (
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
from .spec import (
    IO_ERROR_CODES,
    IO_KIND_TO_CODE,
    canonical_snapshot,
    io_table_from_io_poly,
)

__all__ = [
    "IO_ERROR_CODES",
    "IO_KIND_TO_CODE",
    "Diff",
    "EnumLayout",
    "FieldLayout",
    "LaneSnapshot",
    "StructLayout",
    "Suppression",
    "apply_suppressions",
    "canonical_snapshot",
    "compute_enum_layout",
    "compute_struct_layout",
    "diff_snapshots",
    "io_table_from_io_poly",
    "load_suppressions",
    "parse_probe_text",
]
