"""C linkage: `#[no_mangle]` exports, `extern "C"` imports (SPEC 8.23.15).

A `#[no_mangle]` function keeps its name in the object file, so another
translation unit can call it. An `extern "C" fn` without a body declares a
symbol this program does not define: the host resolves it at load time. Both
halves are checked against a real symbol (`llabs` from libc) wherever the
toolchain allows it, because a name-only test cannot tell a working link from a
comment.
"""

from __future__ import annotations

import ctypes
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from backends.c99 import compile_c99, emit
from backends.c99.compiler import find_cc
from backends.python.translator import compile_rust
from backends.rust.codegen import RustCodegen
from compiler.core.ast_nodes import FnDecl
from compiler.core.lexer import lex
from compiler.core.parser import parse
from zig.backend import ZigCodegen

# The native test build concatenates every module's SOURCES into one program,
# so these names are unique and none of them is `main`.
EXPORT = """\
#[no_mangle]
fn ffi_add(a: i64, b: i64) -> i64 { a + b }
"""

IMPORT = """\
extern "C" fn llabs(x: i64) -> i64;

fn ffi_llabs(x: i64) -> i64 { llabs(x) }
"""

ROUND_TRIP = """\
extern "C" fn llabs(x: i64) -> i64;

#[no_mangle]
fn ffi_magnify(x: i64) -> i64 { llabs(x) * 10 }
"""

SOURCES = {
    "c_export": EXPORT,
    "c_import": IMPORT,
    "c_round_trip": ROUND_TRIP,
}


# ---- parsing ---------------------------------------------------------------


def test_extern_c_declaration_records_its_abi() -> None:
    decl = parse(lex(IMPORT)).items[0]
    assert isinstance(decl, FnDecl)
    assert decl.abi == "C"
    assert decl.body is None
    assert [param.pattern.name for param in decl.params] == ["x"]


def test_extern_c_with_a_body_is_an_export() -> None:
    decl = parse(lex('extern "C" fn f(a: i64) -> i64 { a }')).items[0]
    assert decl.abi == "C"
    assert decl.body is not None


def test_no_mangle_stays_on_the_declaration() -> None:
    decl = parse(lex(EXPORT)).items[0]
    assert [(attr.name, attr.args) for attr in decl.attributes] == [("no_mangle", None)]


def test_extern_without_fn_is_a_parse_error() -> None:
    from compiler.core.parser import ParseError

    with pytest.raises(ParseError, match="must be followed by a `fn`"):
        parse(lex('extern "C" struct S { a: i64 }'))


# ---- python ----------------------------------------------------------------


def test_python_treats_no_mangle_as_metadata() -> None:
    namespace = compile_rust(parse(lex(EXPORT)))
    assert namespace["ffi_add"](2, 3) == 5


def test_python_has_no_linker_and_says_so() -> None:
    namespace = compile_rust(parse(lex(IMPORT)))
    with pytest.raises(RuntimeError, match="has no linker"):
        namespace["ffi_llabs"](0 - 7)


def test_check_rejects_a_wrong_arity_foreign_call(tmp_path: Path) -> None:
    source = tmp_path / "bad.poly"
    source.write_text(
        'extern "C" fn llabs(x: i64) -> i64;\nfn main() -> i64 { llabs(1, 2) }\n',
        encoding="utf-8",
    )
    completed = subprocess.run(
        [shutil.which("python") or "python", "-m", "api.cli", "check", str(source)],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert completed.returncode == 1
    assert "takes 1 argument(s), but 2 were given" in completed.stderr


def test_check_accepts_a_well_formed_foreign_declaration(tmp_path: Path) -> None:
    source = tmp_path / "ok.poly"
    source.write_text(IMPORT, encoding="utf-8")
    completed = subprocess.run(
        [shutil.which("python") or "python", "-m", "api.cli", "check", str(source)],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


# ---- c99 -------------------------------------------------------------------


def test_c99_drops_the_pg_prefix_for_no_mangle() -> None:
    source = emit(parse(lex(EXPORT)))
    assert "long long ffi_add(long long a0, long long a1);" in source
    assert "pg_ffi_add" not in source


def test_c99_declares_a_foreign_symbol() -> None:
    source = emit(parse(lex(IMPORT)))
    assert "long long llabs(long long a0);" in source
    # A declaration, not a definition: no brace on that line.
    assert "long long llabs(long long a0) {" not in source


def test_c99_exports_the_symbol_and_still_runs() -> None:
    namespace = compile_c99(parse(lex(EXPORT)))
    assert namespace["ffi_add"](2, 3) == 5
    assert namespace["ffi_add"].c99_symbol == "ffi_add"


def test_c99_calls_a_libc_symbol() -> None:
    namespace = compile_c99(parse(lex(IMPORT)))
    assert namespace["ffi_llabs"](0 - 7) == 7
    # The import itself has no definition here, so it is not bound.
    assert "llabs" not in namespace


def test_c99_round_trip_through_the_c_abi() -> None:
    namespace = compile_c99(parse(lex(ROUND_TRIP)))
    assert namespace["ffi_magnify"](0 - 4) == 40


def test_c99_refuses_two_functions_with_one_symbol() -> None:
    from backends.c99 import C99UnsupportedError

    with pytest.raises(C99UnsupportedError, match="claimed twice"):
        compile_c99(
            parse(
                lex(
                    "#[no_mangle]\nfn pg_ffi_dup() -> i64 { 1 }\n"
                    "fn ffi_dup() -> i64 { 2 }\n"
                )
            )
        )


@pytest.mark.skipif(
    shutil.which("cc") is None and shutil.which("gcc") is None,
    reason="no host C compiler",
)
def test_c99_no_mangle_is_visible_to_another_translation_unit(tmp_path: Path) -> None:
    """The real test of `#[no_mangle]`: a second .c file finds the symbol."""
    # The copy keeps the library's own name: on Darwin the install_name is
    # `@rpath/<name>`, so a rename would send dyld looking for a file that is
    # not there. `-rpath` below points at this directory either way.
    artifact = Path(compile_c99(parse(lex(EXPORT)))["ffi_add"].c99_artifact)
    library = tmp_path / artifact.name
    library.write_bytes(artifact.read_bytes())
    caller = tmp_path / "caller.c"
    caller.write_text(
        "#include <stdio.h>\n"
        "long long ffi_add(long long a, long long b);\n"
        'int main(void) { printf("%lld\\n", ffi_add(20, 22)); return 0; }\n',
        encoding="utf-8",
    )
    exe = tmp_path / "caller"
    built = subprocess.run(
        [
            find_cc(),
            "-std=c11",
            "-O1",
            "-o",
            str(exe),
            str(caller),
            str(library),
            f"-Wl,-rpath,{tmp_path}",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert built.returncode == 0, built.stderr
    run = subprocess.run(
        [str(exe)], capture_output=True, text=True, timeout=60, check=False
    )
    assert run.returncode == 0
    assert run.stdout.strip() == "42"


# ---- zig -------------------------------------------------------------------


def test_zig_exports_an_unmangled_symbol() -> None:
    source = ZigCodegen("t").generate(parse(lex(EXPORT)))
    assert "export fn ffi_add(a: i64, b: i64) callconv(.c) i64 {" in source


def test_zig_declares_a_foreign_symbol() -> None:
    source = ZigCodegen("t").generate(parse(lex(IMPORT)))
    assert "extern fn llabs(x: i64) callconv(.c) i64;" in source


def test_zig_calls_a_libc_symbol() -> None:
    zig = pytest.importorskip("zig")
    if shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    namespace = zig.compile_zig(parse(lex(IMPORT)))
    assert namespace["ffi_llabs"](0 - 7) == 7


# ---- rust ------------------------------------------------------------------


def test_rust_exports_an_unmangled_c_symbol() -> None:
    source = RustCodegen("t").generate(parse(lex(EXPORT)))
    assert '#[no_mangle]\npub extern "C" fn ffi_add(' in source


def test_rust_declares_a_foreign_symbol_in_an_unsafe_extern_block() -> None:
    source = RustCodegen("t").generate(parse(lex(IMPORT)))
    assert 'unsafe extern "C" {' in source
    assert "pub fn llabs(x: i64) -> i64;" in source
    assert "unsafe { llabs(x) }" in source


def test_a_generic_function_cannot_be_a_c_export() -> None:
    from runtime.diagnostics import PillarError

    program = parse(lex("#[no_mangle]\nfn id<T>(x: T) -> T { x }"))
    from runtime.feature_gates import validate_program_features

    with pytest.raises(PillarError, match="cannot be generic"):
        validate_program_features(program)


@pytest.mark.native
def test_native_no_mangle_exports_the_symbol(native_backend) -> None:
    program = parse(lex(EXPORT))
    namespace = native_backend.compile(program)
    assert namespace["ffi_add"](2, 3) == 5
    artifact = native_backend.build(program)
    symbols = _read_symbols(artifact)
    assert _defines(symbols, "ffi_add")


@pytest.mark.native
def test_native_calls_a_libc_symbol(native_backend) -> None:
    namespace = native_backend.compile(parse(lex(IMPORT)))
    assert namespace["ffi_llabs"](0 - 7) == 7


def _nm_defined_only(artifact: Path) -> list[str]:
    """`nm` arguments that list the defined external symbols of a library.

    GNU binutils spells that `-D --defined-only`; Apple's `nm` has no `-D` at
    all and spells the same query `-gU` (external symbols, undefined ones
    omitted). Asking for `-D` on a macOS runner yields an empty table, so the
    test would fail there without ever seeing the symbol it is looking for.
    The leading underscore is the Mach-O spelling of a C symbol.
    """
    if sys.platform == "darwin":
        return ["nm", "-gU", str(artifact)]
    return ["nm", "-D", "--defined-only", str(artifact)]


def _defines(symbols: str, name: str) -> bool:
    """Whether `name` is a defined code symbol in an `nm` table.

    Mach-O prefixes every C symbol with an underscore, so one name has two
    spellings in the table and the assertion should not care which host wrote it.
    """
    return f" T {name}" in symbols or f" T _{name}" in symbols


def _read_symbols(artifact: Path) -> str:
    return subprocess.run(
        _nm_defined_only(artifact),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    ).stdout


def test_c99_artifact_exports_the_plain_name() -> None:
    """`nm` is the ground truth: the prefix is gone from the object file."""
    namespace = compile_c99(parse(lex(EXPORT)))
    symbols = _read_symbols(Path(namespace["ffi_add"].c99_artifact))
    assert _defines(symbols, "ffi_add")
    assert not _defines(symbols, "pg_add")


def test_c99_can_load_its_own_export(tmp_path: Path) -> None:
    namespace = compile_c99(parse(lex(EXPORT)))
    library = ctypes.CDLL(namespace["ffi_add"].c99_artifact)
    function = library.ffi_add
    function.argtypes = [ctypes.c_longlong, ctypes.c_longlong]
    function.restype = ctypes.c_longlong
    assert function(20, 22) == 42


def test_wasm_refuses_c_abi_exports() -> None:
    from backends.wasm.codegen import WasmCodegen, WasmUnsupportedError

    source = "#[no_mangle]\nfn ffi_add(a: i64, b: i64) -> i64 { a + b }\nfn main() -> i64 { 0 }"
    with pytest.raises(WasmUnsupportedError, match="C-ABI exports"):
        WasmCodegen().generate(parse(lex(source)))


def test_wasm_refuses_a_foreign_declaration() -> None:
    from backends.wasm.codegen import WasmCodegen, WasmUnsupportedError

    source = 'extern "C" fn llabs(x: i64) -> i64;\nfn main() -> i64 { 0 }'
    with pytest.raises(WasmUnsupportedError, match="needs a linker"):
        WasmCodegen().generate(parse(lex(source)))
