"""Per-lane ABI probes for C99, Rust/PyO3, Zig and the Python reference."""

from __future__ import annotations

import re

_NONWORD_RE = re.compile(r"\W+")
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from backends.c99.codegen import CCodeGen
from backends.rust.codegen import RustCodegen
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tools.abi_contract.contract import _DEFAULT_STRUCTS
from zig.backend import ZigCodegen

from .layout import (
    TYPE_LAYOUT,
    EnumLayout,
    FieldLayout,
    LaneSnapshot,
    StructLayout,
    compute_enum_layout,
    compute_struct_layout,
    parse_probe_text,
)
from .spec import (
    IO_ERROR_CODES,
    PROBE_ENUMS,
    io_table_from_io_poly,
    probe_program,
    reference_lane_snapshot,
)

_TYPE_TO_C = {
    "i8": "int8_t",
    "u8": "uint8_t",
    "i16": "int16_t",
    "u16": "uint16_t",
    "i32": "int32_t",
    "u32": "uint32_t",
    "i64": "long long",
    "u64": "unsigned long long",
    "isize": "ptrdiff_t",
    "usize": "size_t",
    "f32": "float",
    "f64": "double",
    "bool": "uint8_t",
}
_C_TO_TYPE = {
    "int8_t": "i8",
    "uint8_t": "u8",
    "int16_t": "i16",
    "uint16_t": "u16",
    "int32_t": "i32",
    "uint32_t": "u32",
    "long long": "i64",
    "unsigned long long": "u64",
    "ptrdiff_t": "isize",
    "size_t": "usize",
    "float": "f32",
    "double": "f64",
    "bool": "bool",
}


class LaneError(RuntimeError):
    """A lane failed to emit or build its probe."""


@dataclass(frozen=True)
class LaneResult:
    snapshot: LaneSnapshot
    details: tuple[str, ...] = ()


def _parse_probe_source(source: str):
    return parse(lex(source))


def _run(
    command: list[str], *, cwd: Path, env: dict[str, str], timeout: int
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise LaneError(f"{command[0]}: {type(error).__name__}: {error}") from error


# ---------------------------------------------------------------------------
# C99 lane.
# ---------------------------------------------------------------------------

_C_STRUCT = re.compile(
    r"typedef\s+struct(?:\s+__attribute__\(\(packed\)\))?\s*\{(?P<body>[^}]*)\}\s+pg_(?P<name>\w+)\s*;",
    re.DOTALL,
)
_C_ENUM = re.compile(
    r"typedef\s+enum\s*\{(?P<body>[^}]*)\}\s+pg_(?P<name>\w+)\s*;",
    re.DOTALL,
)


def _extract_c(
    source: str, expected_structs: list[str], expected_enums: list[str]
) -> LaneSnapshot:
    structs: dict[str, StructLayout] = {}
    for match in _C_STRUCT.finditer(source):
        name = match.group("name")
        if name not in expected_structs:
            continue
        fields: list[tuple[str, str]] = []
        for item in match.group("body").split(";"):
            item = item.strip()
            if not item:
                continue
            # Longest type token first: "long long x" and "uint8_t tag".
            ctype, _, fname = item.rpartition(" ")
            fname = fname.strip()
            ctype = ctype.strip()
            if ctype not in _C_TO_TYPE or not fname:
                raise LaneError(f"c99: cannot map struct field {item!r} in {name}")
            fields.append((fname, _C_TO_TYPE[ctype]))
        structs[name] = compute_struct_layout(name, fields)

    enums: dict[str, EnumLayout] = {}
    for match in _C_ENUM.finditer(source):
        name = match.group("name")
        if name not in expected_enums:
            continue
        variants = []
        for index, item in enumerate(match.group("body").split(",")):
            item = item.strip()
            if not item:
                continue
            prefix = f"pg_{name}_"
            if not item.startswith(prefix):
                raise LaneError(f"c99: unexpected enum variant {item!r} in {name}")
            variants.append((item[len(prefix) :], index))
        enums[name] = compute_enum_layout(name, "int", variants)
    return LaneSnapshot(
        backend="c99",
        mode="static",
        structs=structs,
        enums=enums,
    )


def _c_probe_main(
    struct_names: list[str],
    enum_names: list[str],
    source_fields: dict[str, list[tuple[str, str]]],
) -> str:
    align_types: list[str] = ["int"]
    for name in struct_names:
        align_types.append(f"pg_{name}")
        for _fname, ftype in source_fields[name]:
            align_types.append(_TYPE_TO_C[ftype])
    for name in enum_names:
        align_types.append(f"pg_{name}")
    lines = ["#include <stddef.h>", "#include <stdio.h>"]
    for ctype in sorted(set(align_types)):
        suffix = _NONWORD_RE.sub("_", ctype)
        lines.append(f"struct pg_align_{suffix} {{ char c; {ctype} x; }};")
    lines.append("int main(void) {")
    for name in struct_names:
        suffix = _NONWORD_RE.sub("_", f"pg_{name}")
        lines.append(
            f'  printf("STRUCT {name} size=%zu align=%zu\\n", '
            f"sizeof(pg_{name}), offsetof(struct pg_align_{suffix}, x));"
        )
        for fname, ftype in source_fields[name]:
            ctype = _TYPE_TO_C[ftype]
            tsuffix = _NONWORD_RE.sub("_", ctype)
            lines.append(
                f'  printf("FIELD {name} {fname} type={ftype} offset=%zu size=%zu align=%zu\\n", '
                f"offsetof(pg_{name}, {fname}), sizeof(((pg_{name} *)0)->{fname}), "
                f"offsetof(struct pg_align_{tsuffix}, x));"
            )
    for name in enum_names:
        suffix = _NONWORD_RE.sub("_", f"pg_{name}")
        lines.append(
            f'  printf("ENUM {name} tag=int size=%zu align=%zu\\n", '
            f"sizeof(pg_{name}), offsetof(struct pg_align_{suffix}, x));"
        )
        for variant in PROBE_ENUMS[name]:
            lines.append(
                f'  printf("VARIANT {name} {variant} value=%d\\n", '
                f"(int)pg_{name}_{variant});"
            )
    lines.append("  return 0;")
    lines.append("}")
    return "\n".join(lines) + "\n"


def c99_lane(
    *,
    workdir: Path,
    env: dict[str, str],
    skip_structs: tuple[str, ...],
    compile_probe: bool,
) -> LaneResult:
    source = probe_program(skip_structs=skip_structs)
    program = _parse_probe_source(source)
    generated = CCodeGen(program=program).emit()
    struct_names = [
        name for name in sorted(_DEFAULT_STRUCTS) if name not in skip_structs
    ]
    enum_names = sorted(PROBE_ENUMS)
    source_fields = {name: list(_DEFAULT_STRUCTS[name]) for name in struct_names}
    snapshot = _extract_c(generated, struct_names, enum_names)
    if not compile_probe:
        return LaneResult(snapshot=snapshot, details=("c99: static extraction",))

    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if cc is None:
        snapshot.mode = "static"
        snapshot.notes.append("no C compiler on PATH; static extraction used")
        return LaneResult(
            snapshot=snapshot, details=("c99: static extraction (no cc)",)
        )

    probe_source = (
        generated + "\n" + _c_probe_main(struct_names, enum_names, source_fields)
    )
    workdir.mkdir(parents=True, exist_ok=True)
    c_file = workdir / "abi_probe.c"
    binary = workdir / "abi_probe"
    c_file.write_text(probe_source, encoding="utf-8")
    built = _run(
        [cc, "-std=c99", str(c_file), "-o", str(binary), "-lm"],
        cwd=workdir,
        env=env,
        timeout=120,
    )
    if built.returncode != 0:
        raise LaneError(f"c99 probe compile failed:\n{built.stderr.strip()}")
    ran = _run([str(binary)], cwd=workdir, env=env, timeout=30)
    if ran.returncode != 0:
        raise LaneError(f"c99 probe exited {ran.returncode}:\n{ran.stderr.strip()}")
    snapshot = parse_probe_text(ran.stdout, backend="c99")
    return LaneResult(snapshot=snapshot, details=("c99: compiled probe",))


# ---------------------------------------------------------------------------
# Rust/PyO3 lane.
# ---------------------------------------------------------------------------


def _extract_rust_definitions(
    source: str, struct_names: list[str], enum_names: list[str]
) -> tuple[dict[str, list[tuple[str, str]]], dict[str, list[str]]]:
    lines = source.splitlines()
    structs: dict[str, list[tuple[str, str]]] = {}
    enums: dict[str, list[str]] = {}
    for index, line in enumerate(lines):
        stripped = line.strip()
        for keyword, target in (("struct ", structs), ("enum ", enums)):
            if not stripped.startswith(keyword):
                continue
            rest = stripped[len(keyword) :].strip()
            name = rest.split("{", 1)[0].split()[0].strip()
            if keyword == "struct " and name not in struct_names:
                continue
            if keyword == "enum " and name not in enum_names:
                continue
            # Find the repr attribute in the block directly above the declaration.
            block: list[str] = []
            back = index - 1
            while back >= 0 and lines[back].strip():
                block.append(lines[back].strip())
                back -= 1
            if "#[repr(C)]" not in block and "#[repr(C, packed)]" not in block:
                raise LaneError(f"rust: {keyword.strip()} {name} is missing #[repr(C)]")
            body: list[str] = []
            cursor = index + 1
            while cursor < len(lines) and lines[cursor].strip() != "}":
                body.append(lines[cursor].strip())
                cursor += 1
            if keyword == "struct ":
                fields: list[tuple[str, str]] = []
                for row in body:
                    if not row or row.startswith(("#", "//")):
                        continue
                    row = row.rstrip(",")
                    if ":" not in row:
                        continue
                    fname, ftype = row.split(":", 1)
                    fields.append((fname.strip(), ftype.strip()))
                structs[name] = fields
            else:
                variants = []
                for row in body:
                    if not row or row.startswith(("#", "//")):
                        continue
                    variants.append(row.rstrip(",").strip())
                enums[name] = variants
    missing = [name for name in struct_names if name not in structs]
    missing += [name for name in enum_names if name not in enums]
    if missing:
        raise LaneError(f"rust: generated source is missing {missing}")
    return structs, enums


def _rust_static_snapshot(
    structs: dict[str, list[tuple[str, str]]], enums: dict[str, list[str]]
) -> LaneSnapshot:
    return LaneSnapshot(
        backend="rust",
        mode="static",
        structs={
            name: compute_struct_layout(name, fields)
            for name, fields in sorted(structs.items())
        },
        enums={
            name: compute_enum_layout(
                name, "int", ((variant, i) for i, variant in enumerate(variants))
            )
            for name, variants in sorted(enums.items())
        },
    )


def _rust_probe_source(
    structs: dict[str, list[tuple[str, str]]], enums: dict[str, list[str]]
) -> str:
    lines = ["#![allow(dead_code)]"]
    for name, fields in sorted(structs.items()):
        lines.append("#[repr(C)]")
        lines.append(f"struct {name} {{")
        for fname, ftype in fields:
            lines.append(f"    {fname}: {ftype},")
        lines.append("}")
    for name, variants in sorted(enums.items()):
        lines.append("#[repr(C)]")
        lines.append(f"enum {name} {{")
        for variant in variants:
            lines.append(f"    {variant},")
        lines.append("}")
    lines.append("fn main() {")
    for name, fields in sorted(structs.items()):
        lines.append(
            f'    println!("STRUCT {name} size={{}} align={{}}", '
            f"std::mem::size_of::<{name}>(), std::mem::align_of::<{name}>());"
        )
        for fname, ftype in fields:
            if ftype not in TYPE_LAYOUT:
                raise LaneError(f"rust: unsupported probe field type {ftype!r}")
            lines.append(
                f'    println!("FIELD {name} {fname} type={ftype} offset={{}} size={{}} align={{}}", '
                f"std::mem::offset_of!({name}, {fname}), "
                f"std::mem::size_of::<{ftype}>(), std::mem::align_of::<{ftype}>());"
            )
    for name, variants in sorted(enums.items()):
        lines.append(
            f'    println!("ENUM {name} tag=int size={{}} align={{}}", '
            f"std::mem::size_of::<{name}>(), std::mem::align_of::<{name}>());"
        )
        for variant in variants:
            lines.append(
                f'    println!("VARIANT {name} {variant} value={{}}", {name}::{variant} as i64);'
            )
    lines.append("}")
    return "\n".join(lines) + "\n"


def rust_lane(
    *,
    workdir: Path,
    env: dict[str, str],
    skip_structs: tuple[str, ...],
    compile_probe: bool,
) -> LaneResult:
    source = probe_program(skip_structs=skip_structs)
    program = _parse_probe_source(source)
    generated = RustCodegen().generate(program)
    struct_names = [
        name for name in sorted(_DEFAULT_STRUCTS) if name not in skip_structs
    ]
    enum_names = sorted(PROBE_ENUMS)
    structs, enums = _extract_rust_definitions(generated, struct_names, enum_names)
    if not compile_probe or shutil.which("rustc") is None:
        detail = (
            "rust: static extraction"
            if compile_probe
            else "rust: static extraction (smoke)"
        )
        if compile_probe:
            detail = "rust: static extraction (rustc not on PATH)"
        return LaneResult(
            snapshot=_rust_static_snapshot(structs, enums), details=(detail,)
        )

    workdir.mkdir(parents=True, exist_ok=True)
    probe_file = workdir / "abi_probe.rs"
    binary = workdir / "abi_probe"
    probe_file.write_text(_rust_probe_source(structs, enums), encoding="utf-8")
    built = _run(
        ["rustc", "--edition", "2021", str(probe_file), "-o", str(binary)],
        cwd=workdir,
        env=env,
        timeout=180,
    )
    if built.returncode != 0:
        raise LaneError(f"rust probe compile failed:\n{built.stderr.strip()}")
    ran = _run([str(binary)], cwd=workdir, env=env, timeout=30)
    if ran.returncode != 0:
        raise LaneError(f"rust probe exited {ran.returncode}:\n{ran.stderr.strip()}")
    return LaneResult(
        snapshot=parse_probe_text(ran.stdout, backend="rust"),
        details=("rust: compiled probe",),
    )


# ---------------------------------------------------------------------------
# Zig lane.
# ---------------------------------------------------------------------------

_ZIG_STRUCT = re.compile(
    r"pub\s+const\s+(?P<name>\w+)\s*=\s*(?P<kind>extern|packed)\s+struct\s*\{(?P<body>.*?)\}\s*;",
    re.DOTALL,
)
_ZIG_ENUM = re.compile(
    r"pub\s+const\s+(?P<name>\w+)\s*=\s*enum(?:\s*\(\s*(?P<tag>\w+)\s*\))?\s*\{(?P<body>.*?)\}\s*;",
    re.DOTALL,
)
_ZIG_TO_TYPE = {
    "i8": "i8",
    "u8": "u8",
    "i16": "i16",
    "u16": "u16",
    "i32": "i32",
    "u32": "u32",
    "i64": "i64",
    "u64": "u64",
    "isize": "isize",
    "usize": "usize",
    "bool": "bool",
    "f32": "f32",
    "f64": "f64",
    "i128": "i128",
    "u128": "u128",
}


def _extract_zig(
    source: str, struct_names: list[str], enum_names: list[str]
) -> LaneSnapshot:
    structs: dict[str, StructLayout] = {}
    for match in _ZIG_STRUCT.finditer(source):
        name = match.group("name")
        if name not in struct_names:
            continue
        fields: list[tuple[str, str]] = []
        for row in match.group("body").splitlines():
            row = row.strip().rstrip(",")
            if not row or row.startswith("//"):
                continue
            fname, sep, ftype = row.partition(":")
            if not sep:
                raise LaneError(f"zig: unexpected struct row {row!r} in {name}")
            ftype = ftype.strip()
            if ftype not in _ZIG_TO_TYPE:
                raise LaneError(f"zig: unmapped struct field type {ftype!r} in {name}")
            fields.append((fname.strip(), _ZIG_TO_TYPE[ftype]))
        layout = compute_struct_layout(name, fields)
        if match.group("kind") == "packed":
            # Packed structs have no padding and align 1.
            if layout.size is None:
                raise LaneError(f"zig: packed struct {name} has unknown size")
            packed_fields = []
            offset = 0
            for field in layout.fields:
                assert field.size is not None
                packed_fields.append(
                    FieldLayout(field.name, field.type, offset, field.size, 1)
                )
                offset += field.size
            layout = StructLayout(
                name=name,
                fields=tuple(packed_fields),
                size=offset,
                align=1,
                padding=0,
                tail=0,
            )
        structs[name] = layout

    enums: dict[str, EnumLayout] = {}
    for match in _ZIG_ENUM.finditer(source):
        name = match.group("name")
        if name not in enum_names:
            continue
        tag = match.group("tag") or "u8"
        variants = []
        for row in match.group("body").splitlines():
            row = row.strip().rstrip(",")
            if not row or row.startswith("//"):
                continue
            variants.append(row)
        enums[name] = compute_enum_layout(
            name, tag, ((variant, i) for i, variant in enumerate(variants))
        )
    missing = [name for name in struct_names if name not in structs]
    missing += [name for name in enum_names if name not in enums]
    if missing:
        raise LaneError(f"zig: generated source is missing {missing}")
    return LaneSnapshot(backend="zig", mode="static", structs=structs, enums=enums)


def _zig_assertions(
    snapshot: LaneSnapshot, struct_names: list[str], enum_names: list[str]
) -> str:
    lines = ["pub fn main() void {}", "comptime {"]
    for name in struct_names:
        layout = snapshot.structs[name]
        lines.append(
            f'    if (@sizeOf({name}) != {layout.size}) @compileError("abi: {name} size");'
        )
        lines.append(
            f'    if (@alignOf({name}) != {layout.align}) @compileError("abi: {name} align");'
        )
        for field in layout.fields:
            lines.append(
                f'    if (@offsetOf({name}, "{field.name}") != {field.offset}) '
                f'@compileError("abi: {name}.{field.name} offset");'
            )
            lines.append(
                f"    if (@sizeOf(@TypeOf(@as({name}, undefined).{field.name})) != {field.size}) "
                f'@compileError("abi: {name}.{field.name} size");'
            )
    for name in enum_names:
        layout = snapshot.enums[name]
        lines.append(
            f'    if (@sizeOf({name}) != {layout.size}) @compileError("abi: {name} size");'
        )
        lines.append(
            f'    if (@alignOf({name}) != {layout.align}) @compileError("abi: {name} align");'
        )
        for variant, value in layout.variants:
            lines.append(
                f"    if (@intFromEnum({name}.{variant}) != {value}) "
                f'@compileError("abi: {name}.{variant} value");'
            )
    lines.append("}")
    return "\n".join(lines) + "\n"


def zig_lane(
    *,
    workdir: Path,
    env: dict[str, str],
    skip_structs: tuple[str, ...],
    compile_probe: bool,
) -> LaneResult:
    source = probe_program(skip_structs=skip_structs)
    program = _parse_probe_source(source)
    generated = ZigCodegen("abi_probe").generate(program)
    struct_names = [
        name for name in sorted(_DEFAULT_STRUCTS) if name not in skip_structs
    ]
    enum_names = sorted(PROBE_ENUMS)
    snapshot = _extract_zig(generated, struct_names, enum_names)
    if not compile_probe or shutil.which("zig") is None:
        detail = (
            "zig: static extraction"
            if compile_probe
            else "zig: static extraction (smoke)"
        )
        if compile_probe:
            detail = "zig: static extraction (zig not on PATH)"
        return LaneResult(snapshot=snapshot, details=(detail,))

    workdir.mkdir(parents=True, exist_ok=True)
    probe_file = workdir / "abi_probe.zig"
    binary = workdir / "abi_probe"
    probe_file.write_text(
        generated + "\n" + _zig_assertions(snapshot, struct_names, enum_names),
        encoding="utf-8",
    )
    built = _run(
        ["zig", "build-exe", str(probe_file), f"-femit-bin={binary}", "-lc"],
        cwd=workdir,
        env=env,
        timeout=180,
    )
    if built.returncode != 0:
        raise LaneError(f"zig probe compile failed:\n{built.stderr.strip()}")
    snapshot.mode = "probe-assert"
    return LaneResult(
        snapshot=snapshot,
        details=("zig: compiled @sizeOf/@alignOf/@offsetOf assertions",),
    )


# ---------------------------------------------------------------------------
# Python/reference lane.
# ---------------------------------------------------------------------------


def python_lane() -> LaneResult:
    from tools.abi_contract.verifier import verify_backends

    issues: list[str] = []
    result = verify_backends()
    if not result["clean"]:
        issues.append("tools.abi_contract.verifier.verify_backends reported drift")
    table = io_table_from_io_poly()
    if table != IO_ERROR_CODES:
        issues.append(f"stdlib/io.poly IoError table {table} != {IO_ERROR_CODES}")
    ffi_doc = (
        Path(__file__).resolve().parent.parent.parent / "docs" / "ffi.md"
    ).read_text(encoding="utf-8")
    for code in ("FFI001", "FFI002", "FFI003", "FFI004", "FFI005"):
        if code not in ffi_doc:
            issues.append(f"docs/ffi.md does not document {code}")
    if "| an enum | `FFI003`" not in ffi_doc:
        issues.append("docs/ffi.md enum refusal boundary changed")
    if issues:
        raise LaneError("; ".join(issues))
    return LaneResult(
        snapshot=reference_lane_snapshot(),
        details=("python: reference schema, io.poly table and docs/ffi.md boundaries",),
    )
