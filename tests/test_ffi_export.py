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


def test_c99_refuses_what_it_cannot_carry(tmp_path):
    result = export_file(VECTOR_EXAMPLE, tmp_path, ("python", "c99"))
    assert "c99" in result.refused
    assert "c99" in result.refused and "scalar" in result.refused["c99"]
    assert not result.ok
    assert "python" in result.written


def test_export_refuses_a_non_ffi_signature(tmp_path):
    bad = tmp_path / "bad.poly"
    bad.write_text("pub fn peek(v: &Vec<i64>) -> i64 { 0 }\n", encoding="utf-8")
    with pytest.raises(ValueError, match="FFI001"):
        export_file(bad, tmp_path / "out", ("python",))


def test_cli_reports_refusal_with_nonzero_exit(tmp_path, capsys):
    code = cli_main(
        [str(VECTOR_EXAMPLE), "--out-dir", str(tmp_path), "--backends", "c99"]
    )
    assert code == 1
    assert "refused c99" in capsys.readouterr().err


def test_cli_unknown_backend_is_a_usage_error(tmp_path):
    import argparse

    from api.cli import cmd_export

    args = argparse.Namespace(
        file=str(EXAMPLE), out_dir=str(tmp_path), backends="python,rust", json=False
    )
    assert cmd_export(args) == 2
