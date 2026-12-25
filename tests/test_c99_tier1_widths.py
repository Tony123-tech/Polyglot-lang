"""C99 lane: scalar widths, `panic`, and or-patterns match the Python lane.

Each test compiles the generated C and executes a foreign caller, so a
successful export that emits a wrong type or an unreachable panic still fails.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from api.ffi_export import export_file


def _cc() -> str:
    compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if compiler is None:
        pytest.skip("no C compiler in this environment")
    return compiler


def _build(result, tmp_path: Path, main_source: str) -> Path:
    main = tmp_path / "main.c"
    main.write_text(main_source, encoding="utf-8")
    binary = tmp_path / "a.out"
    completed = subprocess.run(
        [
            _cc(),
            "-std=c99",
            # `-iquote`, not `-I`: the export directory holds the generated
            # `math.h`, and `-I` would make the emitted `#include <math.h>`
            # resolve to it, so `floor` becomes an implicit declaration and
            # clang refuses the file.
            f"-iquote{tmp_path}",
            str(main),
            str(result.written["c99"]),
            "-lm",
            "-o",
            str(binary),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return binary


def _run(result, tmp_path: Path, main_source: str) -> subprocess.CompletedProcess:
    binary = _build(result, tmp_path, main_source)
    return subprocess.run([str(binary)], capture_output=True, text=True, check=False)


def _export(tmp_path: Path, source: str):
    path = tmp_path / "math.poly"
    path.write_text(source, encoding="utf-8")
    result = export_file(path, tmp_path, ("c99",))
    assert result.ok, result.refused
    return result


def test_scalar_widths_cross_the_c_boundary(tmp_path):
    result = _export(
        tmp_path,
        "pub fn add_i32(a: i32, b: i32) -> i32 { a + b }\n"
        "pub fn wrap(x: u8) -> u8 { x + 1u8 }\n"
        "pub fn area(w: f32, h: f32) -> f32 { w * h }\n"
        "pub fn narrow(x: i64) -> i16 { x as i16 }\n",
    )
    header = result.written["c99_header"].read_text(encoding="utf-8")
    assert "int32_t math_add_i32(int32_t a, int32_t b);" in header
    assert "uint8_t math_wrap(uint8_t x);" in header
    assert "float math_area(float w, float h);" in header
    assert "int16_t math_narrow(int64_t x);" in header
    ran = _run(
        result,
        tmp_path,
        '#include "math.h"\n'
        "#include <stdio.h>\n"
        "int main(void) {\n"
        '    printf("%d %u %.1f %d\\n", math_add_i32(1, 1), '
        "(unsigned)math_wrap(255), (double)math_area(2.0f, 5.0f), "
        "(int)math_narrow(70000));\n"
        "    return 0;\n"
        "}\n",
    )
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.strip() == "2 0 10.0 4464"


def test_panic_aborts_with_the_message(tmp_path):
    result = _export(
        tmp_path,
        'pub fn positive(n: i64) -> i64 { if n < 0 { panic("negative"); } n }\n',
    )
    ran = _run(
        result,
        tmp_path,
        '#include "math.h"\n'
        "#include <stdio.h>\n"
        "int main(void) {\n"
        '    printf("%lld\\n", (long long)math_positive(-1));\n'
        "    return 0;\n"
        "}\n",
    )
    assert ran.returncode != 0
    assert "panic: negative" in ran.stderr


def test_or_pattern_and_binding_pattern(tmp_path):
    result = _export(
        tmp_path,
        "pub fn classify(n: i64) -> i64 {\n"
        "    match n {\n"
        "        1 | 2 => 10,\n"
        "        x if x > 5 => 20,\n"
        "        _ => 0,\n"
        "    }\n"
        "}\n",
    )
    ran = _run(
        result,
        tmp_path,
        '#include "math.h"\n'
        "#include <stdio.h>\n"
        "int main(void) {\n"
        '    printf("%lld %lld %lld\\n", (long long)math_classify(1), '
        "(long long)math_classify(7), (long long)math_classify(3));\n"
        "    return 0;\n"
        "}\n",
    )
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.strip() == "10 20 0"
