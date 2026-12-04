"""A C-style `union`: one storage, several views (SPEC 8.23.14).

Every backend has to agree on *bytes*, not on fields: writing `a` and reading
`b` must reinterpret the same memory. The tests therefore assert the bit
pattern of a known value rather than a plausible-looking float.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from backends.c99 import compile_c99, emit
from backends.c99.compiler import find_cc
from backends.python.translator import TranslateError, compile_rust
from backends.rust.codegen import RustCodegen
from compiler.core.ast_nodes import UnionDecl
from compiler.core.lexer import lex
from compiler.core.parser import ParseError, parse
from zig.backend import ZigCodegen

BITS = """\
union UnionBits { a: i64, b: f64 }

fn written_as_int() -> i64 {
    let u = UnionBits { a: 3 };
    u.a
}

fn read_as_float_bits() -> i64 {
    let u = UnionBits { a: 3 };
    let f: f64 = u.b;
    if f > 0.0 { 1 } else { 0 }
}

fn f64_bits(x: f64) -> i64 {
    let u = UnionBits { b: x };
    u.a
}
"""

BITS_AND_BACK = """\
union UnionView { a: i64, b: f64 }

fn after_write(x: i64) -> f64 {
    let mut u = UnionView { a: x };
    u.b = 1.5;
    u.b
}
"""

SOURCES = {"union_bits": BITS, "union_write": BITS_AND_BACK}


# ---- parsing ---------------------------------------------------------------


def test_union_parses_into_a_union_decl() -> None:
    decl = parse(lex("union U { a: i64, b: f64 }")).items[0]
    assert isinstance(decl, UnionDecl)
    assert decl.name == "U"
    assert [(name, ty.name) for name, ty, _pub in decl.fields] == [
        ("a", "i64"),
        ("b", "f64"),
    ]


def test_union_rejects_generics() -> None:
    with pytest.raises(ParseError, match="cannot be generic"):
        parse(lex("union U<T> { a: T }"))


def test_union_requires_a_field() -> None:
    with pytest.raises(ParseError):
        parse(lex("union U { }"))


# ---- python ----------------------------------------------------------------


def test_python_reinterprets_the_same_bytes() -> None:
    namespace = compile_rust(parse(lex(BITS)))
    assert namespace["written_as_int"]() == 3
    # 3 as an i64 is a denormal f64, i.e. a positive but tiny value.
    assert namespace["read_as_float_bits"]() == 1


def test_python_f64_bits_match_ctypes() -> None:
    import struct

    namespace = compile_rust(parse(lex(BITS)))
    expected = struct.unpack("<q", struct.pack("<d", 2.5))[0]
    assert namespace["f64_bits"](2.5) == expected


def test_python_write_then_read_keeps_the_overlap() -> None:
    import struct

    namespace = compile_rust(parse(lex(BITS_AND_BACK)))
    assert namespace["after_write"](7) == 1.5
    assert namespace["UnionView"]
    union = namespace["UnionView"](b=1.5)
    assert struct.unpack("<q", struct.pack("<d", union.b))[0] == union.a


def test_python_refuses_a_non_scalar_field() -> None:
    with pytest.raises(TranslateError, match="must be an integer, float or bool"):
        compile_rust(parse(lex("union U { a: Vec<i64> }")))


def test_python_refuses_two_fields_in_a_literal() -> None:
    with pytest.raises(TranslateError, match="exactly one field"):
        compile_rust(
            parse(
                lex(
                    "union U { a: i64, b: f64 }\nfn f() -> i64 { U { a: 1, b: 2.0 }.a }"
                )
            )
        )


# ---- c99 -------------------------------------------------------------------


def test_c99_emits_a_typedef_union() -> None:
    source = emit(parse(lex(BITS)))
    assert "typedef union { long long a; double b; } pg_UnionBits;" in source


def test_c99_reinterprets_the_same_bytes() -> None:
    namespace = compile_c99(parse(lex(BITS)))
    assert namespace["written_as_int"]() == 3
    assert namespace["read_as_float_bits"]() == 1
    assert namespace["f64_bits"](2.5) == 0x4004000000000000


def test_c99_write_then_read_keeps_the_overlap() -> None:
    namespace = compile_c99(parse(lex(BITS_AND_BACK)))
    assert namespace["after_write"](7) == 1.5


@pytest.mark.skipif(
    shutil.which("cc") is None and shutil.which("gcc") is None,
    reason="no host C compiler",
)
def test_c99_union_crosses_a_c_function_boundary(tmp_path: Path) -> None:
    """A union travels between Polyglot functions as one C value."""
    source = emit(
        parse(
            lex(
                "union U { a: i64, b: f64 }\n"
                "fn take(u: U) -> i64 { u.a }\n"
                "fn main() -> i64 { take(U { a: 41 }) + 1 }\n"
            )
        )
    )
    c_path = tmp_path / "union.c"
    c_path.write_text(
        source + "\nint main(void) { return (int)pg_main(); }\n", encoding="utf-8"
    )
    exe = tmp_path / "union"
    built = subprocess.run(
        [find_cc(), "-std=c11", "-O1", "-o", str(exe), str(c_path)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert built.returncode == 0, built.stderr
    run = subprocess.run([str(exe)], check=False, timeout=60)
    assert run.returncode == 42


def test_c99_keeps_an_unbindable_union_function_out_of_ctypes() -> None:
    """`take` is valid C but has no ctypes signature, so Python cannot call it."""
    namespace = compile_c99(
        parse(
            lex(
                "union U { a: i64 }\nfn take(u: U) -> i64 { u.a }\nfn main() -> i64 { 1 }"
            )
        )
    )
    assert "take" not in namespace
    assert namespace["main"]() == 1


# ---- zig -------------------------------------------------------------------


def test_zig_emits_an_extern_union() -> None:
    source = ZigCodegen("t").generate(parse(lex(BITS)))
    assert "const UnionBits = extern union {" in source
    assert "a: i64," in source
    assert "b: f64," in source


def test_zig_reinterprets_the_same_bytes() -> None:
    zig = pytest.importorskip("zig")
    if shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    namespace = zig.compile_zig(parse(lex(BITS)))
    assert namespace["written_as_int"]() == 3
    assert namespace["f64_bits"](2.5) == 0x4004000000000000


# ---- rust ------------------------------------------------------------------


def test_rust_emits_a_repr_c_union() -> None:
    source = RustCodegen("t").generate(parse(lex(BITS)))
    assert "#[repr(C)]" in source
    assert "pub union UnionBits {" in source
    assert "pub a: i64," in source
    assert "pub b: f64," in source


def test_rust_wraps_union_field_access_in_unsafe() -> None:
    source = RustCodegen("t").generate(parse(lex(BITS)))
    assert "unsafe { u.b }" in source


def test_rust_wraps_union_field_assignment_in_unsafe() -> None:
    source = RustCodegen("t").generate(parse(lex(BITS_AND_BACK)))
    assert "unsafe { u.b = 1.5; }" in source


def test_rust_refuses_a_union_in_a_signature() -> None:
    with pytest.raises(TranslateError, match="passes union 'U' across"):
        RustCodegen("t").generate(
            parse(lex("union U { a: i64 }\nfn take(u: U) -> i64 { u.a }"))
        )


@pytest.mark.native
def test_native_union_reinterprets_the_same_bytes(native_ns) -> None:
    assert native_ns["written_as_int"]() == 3
    assert native_ns["f64_bits"](2.5) == 0x4004000000000000
    assert native_ns["after_write"](7) == 1.5


def test_wasm_refuses_a_union_instead_of_misreading_the_field() -> None:
    """Aggregate lowering would treat the union as a plain struct.

    Reading the *second* field of `U{a: ...}` then answers from the wrong
    offset instead of failing, so the wasm backend must refuse the declaration
    before it lowers anything (SPEC 8.23.14 keeps wasm out of the union
    contract).
    """
    from backends.wasm.codegen import WasmCodegen, WasmUnsupportedError

    source = "union U { a: i64, b: i32 }\nfn main() -> i64 { let u = U{a: 1}; u.b }"
    with pytest.raises(WasmUnsupportedError, match="union 'U' is not supported"):
        WasmCodegen().generate(parse(lex(source)))
