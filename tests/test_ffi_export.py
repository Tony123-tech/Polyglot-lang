"""`polyglot export` writes what it claims, per backend.

The tests import the generated Python module and compile the generated C, so a
green run means the artifacts actually work rather than merely exist. Zig is
asserted at the source level: this VM has no `zig`, and a claim we cannot build
should not be printed as a build.
"""

import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest

from api.ffi_export import export_file
from tools.ffi_export import main as cli_main

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "ffi" / "math.poly"
VECTOR_EXAMPLE = ROOT / "examples" / "ffi" / "vectors.poly"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_python_module_is_importable_and_callable(tmp_path):
    result = export_file(EXAMPLE, tmp_path, ("python",))
    module = _load(result.written["python"], "math_export")
    assert module.add(2, 3) == 5
    assert module.clamp(9, 1, 5) == 5
    assert module.__all__ == ["add", "clamp"]


def test_c99_source_and_header_compile(tmp_path):
    cc = shutil.which("cc") or shutil.which("gcc")
    if cc is None:
        pytest.skip("no C compiler in this environment")
    result = export_file(EXAMPLE, tmp_path, ("c99",))
    header = result.written["c99_header"].read_text(encoding="utf-8")
    assert "int64_t math_add(int64_t a, int64_t b);" in header
    completed = subprocess.run(
        [cc, "-std=c99", "-c", str(result.written["c99"]), "-o", str(tmp_path / "m.o")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_zig_source_exports_a_c_abi_symbol(tmp_path):
    result = export_file(EXAMPLE, tmp_path, ("zig",))
    source = result.written["zig"].read_text(encoding="utf-8")
    assert "export fn __cabi_add" in source
    assert "export fn __cabi_clamp" in source


def test_option_and_result_cross_the_python_boundary(tmp_path):
    result = export_file(VECTOR_EXAMPLE, tmp_path, ("python",))
    module = _load(result.written["python"], "vectors_export")
    assert module.first_positive([0, -1, 7]) == 7
    assert module.first_positive([0, -1]) is None
    assert module.checked_positive(3) == 3
    with pytest.raises(module.Error) as raised:
        module.checked_positive(-3)
    assert raised.value.code == -3


def test_c99_carries_vec_option_and_result(tmp_path):
    result = export_file(VECTOR_EXAMPLE, tmp_path, ("python", "c99"))
    assert result.ok, result.refused
    header = result.written["c99_header"].read_text(encoding="utf-8")
    assert "poly_vec_i64 values" in header
    assert "poly_option_i64 vectors_first_positive" in header
    assert "poly_result_i64_i64 vectors_checked_positive" in header
    assert "python" in result.written


def test_export_refuses_a_non_ffi_signature(tmp_path):
    bad = tmp_path / "bad.poly"
    bad.write_text("pub fn peek(v: &Vec<i64>) -> i64 { 0 }\n", encoding="utf-8")
    with pytest.raises(ValueError, match="FFI001"):
        export_file(bad, tmp_path / "out", ("python",))


def test_export_refuses_a_language_function_pointer_as_an_ffi_callback(tmp_path):
    """A `fn` value is legal in the language but is not a v1 callback (FFI003)."""
    bad = tmp_path / "callback.poly"
    bad.write_text(
        "pub fn apply(f: fn(i64) -> i64, x: i64) -> i64 { f(x) }\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="FFI003"):
        export_file(bad, tmp_path / "out", ("python", "c99"))


def test_cli_writes_c99_for_vec_option_and_result(tmp_path, capsys):
    code = cli_main(
        [str(VECTOR_EXAMPLE), "--out-dir", str(tmp_path), "--backends", "c99"]
    )
    assert code == 0
    err = capsys.readouterr().err
    assert "refused c99" not in err


def test_cli_unknown_backend_is_a_usage_error(tmp_path):
    import argparse

    from api.cli import cmd_export

    args = argparse.Namespace(
        file=str(EXAMPLE), out_dir=str(tmp_path), backends="python,rust", json=False
    )
    assert cmd_export(args) == 2


def test_c99_carries_string_and_vec_i64_across_the_boundary(tmp_path):
    cc = shutil.which("cc") or shutil.which("gcc")
    if cc is None:
        pytest.skip("no C compiler in this environment")
    source = tmp_path / "shapes.poly"
    source.write_text(
        """
pub fn add(a: i64, b: i64) -> i64 { a + b }
pub fn greet(name: String) -> String { name }
pub fn nums() -> Vec<i64> { vec![1, 2, 3] }
""",
        encoding="utf-8",
    )
    result = export_file(source, tmp_path, ("c99",))
    header = result.written["c99_header"].read_text(encoding="utf-8")
    assert "poly_string shapes_greet(poly_string name);" in header
    assert "poly_vec_i64 shapes_nums(void);" in header
    assert "void shapes_string_free(poly_string *s);" in header
    assert "void shapes_vec_i64_free(poly_vec_i64 *v);" in header

    main = tmp_path / "main.c"
    main.write_text(
        """
#include <stdio.h>
#include <string.h>
#include "shapes.h"
int main(void) {
    poly_string name = {"hello", 5};
    poly_string out = shapes_greet(name);
    if (out.len != 5 || strcmp(out.data, "hello") != 0) return 2;
    poly_vec_i64 v = shapes_nums();
    if (v.len != 3 || v.data[0] != 1 || v.data[2] != 3) return 3;
    shapes_string_free(&out);
    shapes_vec_i64_free(&v);
    printf("%lld\\n", (long long)shapes_add(2, 3));
    return 0;
}
""",
        encoding="utf-8",
    )
    binary = tmp_path / "shapes"
    completed = subprocess.run(
        [
            cc,
            "-std=c99",
            # `-iquote`, not `-I`: the export directory holds the generated
            # `math.h`, and `-I` would make the emitted `#include <math.h>`
            # resolve to it, so `floor` becomes an implicit declaration and
            # clang refuses the file.
            f"-iquote{tmp_path}",
            str(result.written["c99"]),
            str(main),
            "-lm",
            "-o",
            str(binary),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    ran = subprocess.run([str(binary)], capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.strip() == "5"
