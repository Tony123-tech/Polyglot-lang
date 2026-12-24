"""ABI layout model, probe-output parser and diff/suppression logic."""

from __future__ import annotations

import fnmatch
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: C-compatible scalar sizes and alignments for a 64-bit target.
TYPE_LAYOUT: dict[str, tuple[int, int]] = {
    "i8": (1, 1),
    "u8": (1, 1),
    "bool": (1, 1),
    "i16": (2, 2),
    "u16": (2, 2),
    "i32": (4, 4),
    "u32": (4, 4),
    "f32": (4, 4),
    "i64": (8, 8),
    "u64": (8, 8),
    "f64": (8, 8),
    "isize": (8, 8),
    "usize": (8, 8),
    "ptr": (8, 8),
    "i128": (16, 16),
    "u128": (16, 16),
    "int": (4, 4),
}


def _align_up(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


@dataclass(frozen=True)
class FieldLayout:
    name: str
    type: str
    offset: int | None
    size: int | None
    align: int | None


@dataclass(frozen=True)
class StructLayout:
    name: str
    fields: tuple[FieldLayout, ...]
    size: int | None
    align: int | None
    padding: int | None = None
    tail: int | None = None

    def with_derived_padding(self) -> StructLayout:
        if self.padding is not None and self.tail is not None:
            return self
        if self.size is None or not self.fields:
            return self
        if any(f.offset is None or f.size is None for f in self.fields):
            return self
        ordered = sorted(self.fields, key=lambda f: f.offset or 0)
        cursor = 0
        gaps = 0
        for item in ordered:
            assert item.offset is not None and item.size is not None
            if item.offset > cursor:
                gaps += item.offset - cursor
            cursor = max(cursor, item.offset + item.size)
        tail = max(0, self.size - cursor)
        return StructLayout(
            name=self.name,
            fields=self.fields,
            size=self.size,
            align=self.align,
            padding=gaps + tail,
            tail=tail,
        )


@dataclass(frozen=True)
class EnumLayout:
    name: str
    tag_type: str | None
    size: int | None
    align: int | None
    variants: tuple[tuple[str, int], ...]


@dataclass
class LaneSnapshot:
    backend: str
    mode: str = "static"
    structs: dict[str, StructLayout] = field(default_factory=dict)
    enums: dict[str, EnumLayout] = field(default_factory=dict)
    errors: dict[str, dict[str, Any]] = field(default_factory=dict)
    io_codes: dict[str, str] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Diff:
    backend: str
    check: str
    expected: Any
    actual: Any
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "check": self.check,
            "expected": self.expected,
            "actual": self.actual,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class Suppression:
    id: str
    version: int
    backend: str
    check: str
    reason: str
    reference: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "backend": self.backend,
            "check": self.check,
            "reason": self.reason,
            "reference": self.reference,
        }


def compute_struct_layout(name: str, fields: Iterable[tuple[str, str]]) -> StructLayout:
    """Compute a C-compatible layout for one struct from its field list."""
    rows: list[FieldLayout] = []
    offset = 0
    max_align = 1
    for fname, ftype in fields:
        if ftype not in TYPE_LAYOUT:
            raise ValueError(f"unknown ABI field type {ftype!r} in {name}.{fname}")
        size, align = TYPE_LAYOUT[ftype]
        offset = _align_up(offset, align)
        rows.append(
            FieldLayout(
                name=fname,
                type=ftype,
                offset=offset,
                size=size,
                align=align,
            )
        )
        offset += size
        max_align = max(max_align, align)
    total = _align_up(offset, max_align)
    layout = StructLayout(
        name=name,
        fields=tuple(rows),
        size=total,
        align=max_align,
    )
    return layout.with_derived_padding()


def compute_enum_layout(
    name: str,
    tag_type: str,
    variants: Iterable[tuple[str, int]],
) -> EnumLayout:
    if tag_type not in TYPE_LAYOUT:
        raise ValueError(f"unknown enum tag type {tag_type!r} for {name}")
    size, align = TYPE_LAYOUT[tag_type]
    return EnumLayout(
        name=name,
        tag_type=tag_type,
        size=size,
        align=align,
        variants=tuple(variants),
    )


# ---------------------------------------------------------------------------
# Standardised probe-output parser.
# ---------------------------------------------------------------------------


def parse_probe_text(text: str, *, backend: str = "probe") -> LaneSnapshot:
    """Parse the line-oriented output a native probe binary prints.

    Line grammar::

        STRUCT <name> size=<n> align=<n> [padding=<n>] [tail=<n>]
        FIELD <struct> <field> type=<t> offset=<n> size=<n> align=<n>
        ENUM <name> tag=<t> size=<n> align=<n>
        VARIANT <enum> <variant> value=<n>
        ERROR <code> errno=<n> name=<t> recoverable=<true|false>
        IOCODE <code> <Kind>
    """
    struct_meta: dict[str, dict[str, int]] = {}
    fields: dict[str, list[FieldLayout]] = {}
    enum_meta: dict[str, dict[str, Any]] = {}
    variants: dict[str, list[tuple[str, int]]] = {}
    errors: dict[str, dict[str, Any]] = {}
    io_codes: dict[str, str] = {}

    def kv(tokens: list[str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for token in tokens:
            key, sep, value = token.partition("=")
            if not sep:
                raise ValueError(f"malformed key=value token {token!r}")
            out[key] = value
        return out

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        tokens = line.split()
        kind = tokens[0]
        if kind == "STRUCT":
            values = kv(tokens[2:])
            struct_meta[tokens[1]] = {
                key: int(value)
                for key, value in values.items()
                if key in {"size", "align", "padding", "tail"}
            }
            fields.setdefault(tokens[1], [])
        elif kind == "FIELD":
            values = kv(tokens[3:])
            fields.setdefault(tokens[1], []).append(
                FieldLayout(
                    name=tokens[2],
                    type=values["type"],
                    offset=int(values["offset"]),
                    size=int(values["size"]),
                    align=int(values["align"]),
                )
            )
        elif kind == "ENUM":
            values = kv(tokens[2:])
            enum_meta[tokens[1]] = {
                "tag_type": values["tag"],
                "size": int(values["size"]),
                "align": int(values["align"]),
            }
            variants.setdefault(tokens[1], [])
        elif kind == "VARIANT":
            values = kv(tokens[3:])
            variants.setdefault(tokens[1], []).append((tokens[2], int(values["value"])))
        elif kind == "ERROR":
            values = kv(tokens[2:])
            errors[tokens[1]] = {
                "errno": int(values["errno"]),
                "name": values["name"],
                "recoverable": values["recoverable"].lower() == "true",
            }
        elif kind == "IOCODE":
            io_codes[tokens[1]] = tokens[2]
        else:
            raise ValueError(f"unknown probe line kind {kind!r}: {line!r}")

    structs: dict[str, StructLayout] = {}
    for name, meta in struct_meta.items():
        layout = StructLayout(
            name=name,
            fields=tuple(fields.get(name, ())),
            size=meta.get("size"),
            align=meta.get("align"),
            padding=meta.get("padding"),
            tail=meta.get("tail"),
        )
        structs[name] = layout.with_derived_padding()

    enums: dict[str, EnumLayout] = {}
    for name, meta in enum_meta.items():
        enums[name] = EnumLayout(
            name=name,
            tag_type=meta["tag_type"],
            size=meta["size"],
            align=meta["align"],
            variants=tuple(variants.get(name, ())),
        )

    return LaneSnapshot(
        backend=backend,
        mode="probe",
        structs=structs,
        enums=enums,
        errors=errors,
        io_codes=io_codes,
    )


# ---------------------------------------------------------------------------
# Diffing.
# ---------------------------------------------------------------------------


def diff_snapshots(expected: LaneSnapshot, actual: LaneSnapshot) -> list[Diff]:
    """Compare one lane snapshot against the reference; return every mismatch."""
    diffs: list[Diff] = []
    backend = actual.backend

    def report(check: str, exp: Any, act: Any, detail: str) -> None:
        diffs.append(Diff(backend, check, exp, act, detail))

    for name, exp in sorted(expected.structs.items()):
        act = actual.structs.get(name)
        if act is None:
            if name not in actual.skipped:
                report(
                    f"struct.{name}.missing", "present", None, f"lane omitted {name}"
                )
            continue
        exp_fields = {f.name: f for f in exp.fields}
        act_fields = {f.name: f for f in act.fields}
        if sorted(exp_fields) != sorted(act_fields):
            report(
                f"struct.{name}.field_names",
                tuple(sorted(exp_fields)),
                tuple(sorted(act_fields)),
                f"{name}: field names differ",
            )
        for fname in sorted(set(exp_fields) & set(act_fields)):
            ef, af = exp_fields[fname], act_fields[fname]
            if ef.type != af.type:
                report(
                    f"struct.{name}.field.{fname}.type",
                    ef.type,
                    af.type,
                    f"{name}.{fname}: type differs",
                )
        if act.size is None:
            report(
                f"struct.{name}.layout",
                {
                    "size": exp.size,
                    "align": exp.align,
                    "padding": exp.padding,
                    "tail": exp.tail,
                },
                "dynamic",
                f"{name}: lane has no fixed layout",
            )
            continue
        for attr in ("size", "align", "padding", "tail"):
            e_val, a_val = getattr(exp, attr), getattr(act, attr)
            if e_val != a_val:
                report(
                    f"struct.{name}.{attr}",
                    e_val,
                    a_val,
                    f"{name}: {attr} {a_val} != reference {e_val}",
                )
        for fname in sorted(set(exp_fields) & set(act_fields)):
            ef, af = exp_fields[fname], act_fields[fname]
            for attr in ("offset", "size", "align"):
                e_val, a_val = getattr(ef, attr), getattr(af, attr)
                if e_val != a_val:
                    report(
                        f"struct.{name}.field.{fname}.{attr}",
                        e_val,
                        a_val,
                        f"{name}.{fname}: {attr} {a_val} != reference {e_val}",
                    )

    for name, exp in sorted(expected.enums.items()):
        act = actual.enums.get(name)
        if act is None:
            if f"enum.{name}" not in actual.skipped:
                report(f"enum.{name}.missing", "present", None, f"lane omitted {name}")
            continue
        exp_variants = dict(exp.variants)
        act_variants = dict(act.variants)
        if len(exp.variants) != len(act.variants):
            report(
                f"enum.{name}.variants",
                [v[0] for v in exp.variants],
                [v[0] for v in act.variants],
                f"{name}: variant count differs",
            )
        else:
            for (ename, evalue), (aname, avalue) in zip(exp.variants, act.variants):
                if ename != aname or evalue != avalue:
                    report(
                        f"enum.{name}.variant.{ename}",
                        {"name": ename, "value": evalue},
                        {"name": aname, "value": avalue},
                        f"{name}: discriminant table differs at {ename}",
                    )
        if act.size is None:
            report(
                f"enum.{name}.layout",
                {"tag": exp.tag_type, "size": exp.size, "align": exp.align},
                "dynamic",
                f"{name}: lane has no fixed enum layout",
            )
            continue
        for attr in ("tag_type", "size", "align"):
            e_val, a_val = getattr(exp, attr), getattr(act, attr)
            if e_val != a_val:
                report(
                    f"enum.{name}.{attr}",
                    e_val,
                    a_val,
                    f"{name}: {attr} {a_val} != reference {e_val}",
                )
        if exp_variants != act_variants and len(exp.variants) == len(act.variants):
            # Named lookup catches reordering that a positional zip above
            # would describe only as a pair of confusing mismatches.
            for key in sorted(set(exp_variants) | set(act_variants)):
                if exp_variants.get(key) != act_variants.get(key) and not any(
                    d.check == f"enum.{name}.variant.{key}" for d in diffs
                ):
                    report(
                        f"enum.{name}.variant.{key}",
                        exp_variants.get(key),
                        act_variants.get(key),
                        f"{name}: variant {key} value differs",
                    )

    for code, exp in sorted(expected.errors.items()):
        act = actual.errors.get(code)
        if act is None:
            continue  # lanes without a per-lane table are covered by IoError enum
        for attr in ("errno", "name", "recoverable"):
            if exp.get(attr) != act.get(attr):
                report(
                    f"error.{code}.{attr}",
                    exp.get(attr),
                    act.get(attr),
                    f"{code}: {attr} differs",
                )

    if actual.io_codes:
        for code, exp_name in sorted(expected.io_codes.items()):
            act_name = actual.io_codes.get(code)
            if act_name != exp_name:
                report(
                    f"io.{code}",
                    exp_name,
                    act_name,
                    f"IoError {code}: {act_name} != {exp_name}",
                )
    return diffs


# ---------------------------------------------------------------------------
# Versioned suppressions.
# ---------------------------------------------------------------------------

SUPPRESSION_VERSION = 1


def load_suppressions(
    path: Path, *, version: int = SUPPRESSION_VERSION
) -> list[Suppression]:
    """Load and validate versioned suppression entries.

    Every entry must name a backend and a check pattern, and carry a non-empty
    reason and documentation reference.  Entries from another schema version
    are rejected rather than silently ignored.
    """
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("version") != version:
        raise ValueError(
            f"suppression schema version {raw.get('version')!r} != {version}"
        )
    entries: list[Suppression] = []
    seen: set[str] = set()
    for item in raw.get("entries", []):
        try:
            entry = Suppression(
                id=str(item["id"]),
                version=int(item["version"]),
                backend=str(item["backend"]),
                check=str(item["check"]),
                reason=str(item["reason"]),
                reference=str(item["reference"]),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"malformed suppression entry: {item!r}") from error
        if entry.version != version:
            raise ValueError(
                f"suppression {entry.id!r} targets version {entry.version}, not {version}"
            )
        if not entry.id or entry.id in seen:
            raise ValueError(f"duplicate or empty suppression id {entry.id!r}")
        if not entry.reason.strip() or not entry.reference.strip():
            raise ValueError(f"suppression {entry.id!r} needs a reason and reference")
        if not entry.check.strip():
            raise ValueError(f"suppression {entry.id!r} has an empty check pattern")
        seen.add(entry.id)
        entries.append(entry)
    return entries


def apply_suppressions(
    diffs: Iterable[Diff], suppressions: Iterable[Suppression]
) -> tuple[list[Diff], list[Diff], list[Suppression]]:
    """Split diffs into active and suppressed, and report stale suppressions."""
    entries = list(suppressions)
    used: dict[str, int] = {entry.id: 0 for entry in entries}
    active: list[Diff] = []
    suppressed: list[Diff] = []
    for diff in diffs:
        match = next(
            (
                entry
                for entry in entries
                if entry.backend == diff.backend
                and fnmatch.fnmatchcase(diff.check, entry.check)
            ),
            None,
        )
        if match is None:
            active.append(diff)
        else:
            used[match.id] += 1
            suppressed.append(diff)
    stale = [entry for entry in entries if used[entry.id] == 0]
    return active, suppressed, stale
