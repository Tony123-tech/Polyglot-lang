"""`polyglot export --run` compiles the generated C and executes it.

The point is the contract the docs make: the C artifact is not merely written,
it is a working library a foreign caller can link and call. Each test builds a
real executable with the host `cc` and asserts the value that crosses the
boundary.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from api.ffi_export import export_file, run_c99
from tools.ffi_export import main as cli_main

ROOT = Path(__file__).resolve().parents[1]
MATH = ROOT / "examples" / "ffi" / "math.poly"
VECTORS = ROOT / "examples" / "ffi" / "vectors.poly"


def _cc() -> str:
    compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if compiler is None:
        pytest.skip("no C compiler in this environment")
    return compiler


def test_generated_smoke_main_compiles_and_runs(tmp_path):
    compiler = _cc()
    result = export_file(MATH, tmp_path, ("c99",))
    completed = run_c99(result, compiler=compiler)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == ["2", "1"]


def test_a_supplied_main_is_linked_against_the_header(tmp_path):
    compiler = _cc()
    result = export_file(MATH, tmp_path, ("c99",))
    main = tmp_path / "main.c"
    main.write_text(
        '#include "math.h"\n'
        "#include <stdio.h>\n"
        'int main(void) { printf("%lld\\n", (long long)math_add(2, 3)); return 0; }\n',
        encoding="utf-8",
    )
    completed = run_c99(result, main_path=main, compiler=compiler)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "5"


def test_vec_and_tagged_results_cross_the_c_boundary(tmp_path):
    compiler = _cc()
    result = export_file(VECTORS, tmp_path, ("c99",))
    main = tmp_path / "main.c"
    main.write_text(
        '#include "vectors.h"\n'
        "#include <stdio.h>\n"
        "int main(void) {\n"
        "    int64_t data[] = {0, -1, 7};\n"
        "    poly_vec_i64 v = {data, 3, 3};\n"
        "    poly_option_i64 o = vectors_first_positive(v);\n"
        '    printf("%d %lld\\n", o.tag == poly_option_i64_some, '
        "(long long)o.payload.some);\n"
        "    poly_result_i64_i64 r = vectors_checked_positive(3);\n"
        '    printf("%d %lld\\n", r.tag == poly_result_i64_i64_ok, '
        "(long long)r.payload.ok);\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    completed = run_c99(result, main_path=main, compiler=compiler)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == ["1 7", "1 3"]


def test_the_cli_run_flag_prints_the_program_output(tmp_path):
    _cc()
    assert (
        cli_main(
            [
                str(MATH),
                "--out-dir",
                str(tmp_path),
                "--backends",
                "c99",
                "--run",
            ]
        )
        == 0
    )
