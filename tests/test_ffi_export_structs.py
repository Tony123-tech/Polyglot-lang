"""C99 export carries `#[repr(C)]` structs, `Option<usize>` and `Result<String>`.

Every test compiles a real foreign caller against the generated header and
executes it; a header-only assertion would not prove the ABI agrees.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from api.cli import build_parser, cmd_build
from api.ffi_export import export_file

ROOT = Path(__file__).resolve().parents[1]
MATH = ROOT / "examples" / "ffi" / "math.poly"


def _cc() -> str:
    compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if compiler is None:
        pytest.skip("no C compiler in this environment")
    return compiler


def _compile_and_run(result, tmp_path: Path, main_source: str) -> str:
    compiler = _cc()
    main = tmp_path / "main.c"
    main.write_text(main_source, encoding="utf-8")
    binary = tmp_path / "a.out"
    completed = subprocess.run(
        [
            compiler,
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
    ran = subprocess.run([str(binary)], capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stderr
    return ran.stdout.strip()


def test_repr_c_struct_crosses_the_c_boundary(tmp_path):
    source = tmp_path / "point.poly"
    source.write_text(
        """
#[repr(C)]
pub struct Point { pub x: i64, pub y: i64 }

pub fn origin() -> Point { Point { x: 0, y: 0 } }
pub fn shift(p: Point, dx: i64) -> Point { Point { x: p.x + dx, y: p.y } }
""",
        encoding="utf-8",
    )
    result = export_file(source, tmp_path, ("c99",))
    assert result.ok, result.refused
    header = result.written["c99_header"].read_text(encoding="utf-8")
    assert "typedef struct { int64_t x; int64_t y; } Point;" in header
    assert "Point point_shift(Point p, int64_t dx);" in header
    output = _compile_and_run(
        result,
        tmp_path,
        '#include "point.h"\n'
        "#include <stdio.h>\n"
        "int main(void) {\n"
        "    Point out = point_shift(point_origin(), 5);\n"
        '    printf("%lld %lld\\n", (long long)out.x, (long long)out.y);\n'
        "    return 0;\n"
        "}\n",
    )
    assert output == "5 0"


def test_option_usize_crosses_the_c_boundary(tmp_path):
    source = tmp_path / "find.poly"
    source.write_text(
        """
pub fn find(xs: Vec<i64>, target: i64) -> Option<usize> {
    let mut i = 0usize;
    while i < xs.len() {
        if xs[i] == target { return Some(i); }
        i = i + 1usize;
    }
    None
}
""",
        encoding="utf-8",
    )
    result = export_file(source, tmp_path, ("c99",))
    assert result.ok, result.refused
    header = result.written["c99_header"].read_text(encoding="utf-8")
    assert "poly_option_usize find_find(poly_vec_i64 xs, int64_t target);" in header
    output = _compile_and_run(
        result,
        tmp_path,
        '#include "find.h"\n'
        "#include <stdio.h>\n"
        "int main(void) {\n"
        "    int64_t data[] = {4, 8, 15};\n"
        "    poly_vec_i64 xs = {data, 3, 3};\n"
        "    poly_option_usize found = find_find(xs, 15);\n"
        '    printf("%d %zu\\n", found.tag == poly_option_usize_some, '
        "found.payload.some);\n"
        "    return 0;\n"
        "}\n",
    )
    assert output == "1 2"


def test_result_with_a_string_error_crosses_the_c_boundary(tmp_path):
    source = tmp_path / "checked.poly"
    source.write_text(
        """
pub fn checked(n: i64) -> Result<i64, String> {
    if n >= 0 { Ok(n) } else { Err("negative") }
}
""",
        encoding="utf-8",
    )
    result = export_file(source, tmp_path, ("c99",))
    assert result.ok, result.refused
    header = result.written["c99_header"].read_text(encoding="utf-8")
    assert "poly_result_i64_string checked_checked(int64_t n);" in header
    # The error string is borrowed; no free helper is declared for it.
    assert "checked_string_free" not in header
    output = _compile_and_run(
        result,
        tmp_path,
        '#include "checked.h"\n'
        "#include <stdio.h>\n"
        "int main(void) {\n"
        "    poly_result_i64_string ok = checked_checked(3);\n"
        "    poly_result_i64_string bad = checked_checked(-3);\n"
        '    printf("%d %lld\\n", '
        "ok.tag == poly_result_i64_string_ok, (long long)ok.payload.ok);\n"
        '    printf("%d %.*s\\n", '
        "bad.tag == poly_result_i64_string_err, (int)bad.payload.err.len,\n"
        "           bad.payload.err.data);\n"
        "    return 0;\n"
        "}\n",
    )
    assert output.splitlines() == ["1 3", "1 negative"]


def test_a_struct_without_repr_c_is_still_refused(tmp_path):
    source = tmp_path / "loose.poly"
    source.write_text(
        """
pub struct Loose { pub x: i64 }
pub fn keep(v: Loose) -> Loose { v }
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="FFI004"):
        export_file(source, tmp_path / "out", ("python",))


def test_build_all_writes_python_c99_and_zig(tmp_path):
    args = build_parser().parse_args(
        ["build", str(MATH), "--all", "--out-dir", str(tmp_path)]
    )
    assert cmd_build(args) == 0
    assert (tmp_path / "math.py").exists()
    assert (tmp_path / "math.c").exists()
    assert (tmp_path / "math.h").exists()
    assert (tmp_path / "math.zig").exists()
