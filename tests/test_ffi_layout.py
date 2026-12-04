"""`#[repr(C)]` gives one declaration a C-compatible field order."""

from __future__ import annotations

import pytest

from backends.c99.codegen import CCodeGen
from backends.python.translator import compile_rust
from backends.rust.codegen import RustCodegen
from compiler.core.lexer import lex
from compiler.core.parser import parse
from zig.backend import ZigCodegen

SOURCES = {
    "repr_c": """\
#[repr(C)]
struct Pair { left: i64, right: i64 }

fn make_pair(left: i64, right: i64) -> Pair {
    Pair { left: left, right: right }
}

fn pair_sum(pair: Pair) -> i64 {
    pair.left + pair.right
}
"""
}

SOURCE = SOURCES["repr_c"]

SOURCES["repr_packed"] = """\
#[repr(packed)]
struct PackedPair { left: i64, right: i64 }

fn make_packed(left: i64, right: i64) -> PackedPair {
    PackedPair { left: left, right: right }
}

fn packed_sum(pair: PackedPair) -> i64 {
    pair.left + pair.right
}
"""


def test_repr_packed_keeps_the_attribute_on_the_struct() -> None:
    struct = parse(lex(SOURCES["repr_packed"])).items[0]
    assert [(attr.name, attr.args) for attr in struct.attributes] == [
        ("repr", "packed")
    ]


def test_rust_emits_repr_c_packed() -> None:
    source = RustCodegen().generate(parse(lex(SOURCES["repr_packed"])))
    assert "#[repr(C, packed)]" in source


def test_c99_emits_packed_attribute() -> None:
    backend = CCodeGen(program=parse(lex(SOURCES["repr_packed"])))
    source = backend.emit()
    assert "typedef struct __attribute__((packed))" in source


def test_zig_emits_a_packed_struct() -> None:
    source = ZigCodegen("t").generate(parse(lex(SOURCES["repr_packed"])))
    assert "const PackedPair = packed struct {" in source


def test_repr_c_keeps_the_attribute_on_the_struct() -> None:
    program = parse(lex(SOURCE))
    struct = program.items[0]
    assert [(attr.name, attr.args) for attr in struct.attributes] == [("repr", "C")]


def test_rust_emits_repr_c_before_pyclass() -> None:
    source = RustCodegen().generate(parse(lex(SOURCE)))
    assert "#[repr(C)]" in source
    assert "#[pyclass]" in source


def test_zig_emits_an_extern_struct() -> None:
    source = ZigCodegen("t").generate(parse(lex(SOURCE)))
    assert "const Pair = extern struct {" in source
    assert "left: i64," in source
    assert "right: i64," in source


def test_c99_keeps_declaration_order() -> None:
    backend = CCodeGen(program=parse(lex(SOURCE)))
    source = backend.emit()
    assert "typedef struct { long long left; long long right; } pg_Pair;" in source


@pytest.mark.native
def test_native_repr_c_round_trip(native_ns) -> None:
    pair = native_ns["make_pair"](2, 5)
    assert native_ns["pair_sum"](pair) == 7


@pytest.mark.native
def test_native_repr_packed_round_trip(native_ns) -> None:
    pair = native_ns["make_packed"](2, 5)
    assert native_ns["packed_sum"](pair) == 7


def test_python_keeps_field_semantics() -> None:
    namespace = compile_rust(parse(lex(SOURCE)))
    pair = namespace["Pair"](left=2, right=5)
    assert namespace["pair_sum"](pair) == 7
