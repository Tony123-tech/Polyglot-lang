"""Struct values crossing a c99 function boundary (SPEC 10.121).

A struct whose fields own no buffer (scalars, borrowed `String`, no `Vec`) may
be passed by value. The C callee receives the typedef by value, and because
nothing in it needs releasing, no exit drop is required. A struct with a `Vec`
field is refused by name: copying the struct would copy the buffer pointer.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from backends.c99 import C99UnsupportedError, emit
from backends.c99.compiler import find_cc
from compiler.core.lexer import lex
from compiler.core.parser import parse

pytestmark = [
    pytest.mark.skipif(
        shutil.which("cc") is None and shutil.which("gcc") is None,
        reason="no host C compiler",
    ),
]


def _program(source: str):
    return parse(lex(source))


def _run_standalone(source: str, tmp_path: Path) -> int:
    body = emit(_program(source))
    c_path = tmp_path / "struct.c"
    c_path.write_text(
        body + "\nint main(void){return (int)pg_main();}\n", encoding="utf-8"
    )
    exe = tmp_path / "struct"
    completed = subprocess.run(
        [find_cc(), "-std=c11", "-O1", "-g", "-o", str(exe), str(c_path)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    run = subprocess.run(
        [str(exe)], check=False, capture_output=True, text=True, timeout=60
    )
    return run.returncode


ADD = (
    "struct Point { x: i64, y: i64 }\n"
    "fn add(p: Point, q: Point) -> i64 { p.x + q.x + p.y + q.y }\n"
)


def test_struct_parameter_is_a_plain_typedef():
    text = emit(
        _program(
            "struct Point { x: i64, y: i64 }\nfn total(p: Point) -> i64 { p.x + p.y }"
        )
    )
    assert "long long pg_total(pg_Point a0);" in text
    assert "const pg_Point" not in text


def test_struct_parameter_reads_fields(tmp_path):
    source = (
        "struct Point { x: i64, y: i64 }\n"
        "fn total(p: Point) -> i64 { p.x + p.y }\n"
        "fn main() -> i64 { total(Point { x: 3, y: 4 }) }"
    )
    assert _run_standalone(source, tmp_path) == 7


def test_struct_parameter_accepts_a_local_and_two_values(tmp_path):
    source = (
        ADD + "fn main() -> i64 {\n"
        "    let p: Point = Point { x: 1, y: 2 };\n"
        "    add(p, Point { x: 10, y: 20 })\n"
        "}"
    )
    assert _run_standalone(source, tmp_path) == 33


def test_struct_with_a_borrowed_string_field_is_still_a_value(tmp_path):
    source = (
        "struct Label { name: String, n: i64 }\n"
        "fn size(l: Label) -> i64 { l.n }\n"
        'fn main() -> i64 { size(Label { name: "abc", n: 5 }) }'
    )
    assert _run_standalone(source, tmp_path) == 5


def test_struct_parameter_with_a_vec_field_is_refused_by_name():
    with pytest.raises(C99UnsupportedError, match="owning field"):
        emit(_program("struct Bag { xs: Vec<i64> }\nfn take(b: Bag) -> i64 { 0 }"))


def test_struct_return_crosses_by_value():
    text = emit(
        _program(
            "struct Point { x: i64, y: i64 }\n"
            "fn origin() -> Point { Point { x: 0, y: 0 } }"
        )
    )
    assert "pg_Point pg_origin(void);" in text
    assert "return (pg_Point){ .x = 0LL, .y = 0LL };" in text


def test_struct_return_runs_natively_with_parameters(tmp_path):
    source = (
        "struct Point { x: i64, y: i64 }\n"
        "fn origin() -> Point { Point { x: 3, y: 4 } }\n"
        "fn shift(p: Point) -> Point { Point { x: p.x + 1, y: p.y + 1 } }\n"
        "fn main() -> i64 { let p: Point = shift(origin()); p.x * 10 + p.y }"
    )
    assert _run_standalone(source, tmp_path) == 45


def test_struct_with_a_vec_field_returns_and_drops_at_the_caller(tmp_path):
    source = (
        "struct Bag { xs: Vec<i64> }\n"
        "fn build() -> Bag { Bag { xs: vec![1, 2, 3] } }\n"
        "fn main() -> i64 { let got: Bag = build(); got.xs.len() }"
    )
    assert _run_standalone(source, tmp_path) == 3


def test_struct_holding_a_vec_moves_out_of_its_frame(tmp_path):
    source = (
        "struct Bag { xs: Vec<i64> }\n"
        "fn build() -> Bag { let b: Bag = Bag { xs: vec![4, 5] }; b }\n"
        "fn main() -> i64 { let got: Bag = build(); got.xs.len() }"
    )
    assert _run_standalone(source, tmp_path) == 2


def test_struct_drop_primitive_is_emitted_only_when_it_owns_a_buffer():
    owning = emit(_program("struct Bag { xs: Vec<i64> }\nfn f() -> i64 { 0 }"))
    plain = emit(_program("struct P { a: i64 }\nfn f() -> i64 { 0 }"))
    assert "static inline void __poly_drop_Bag(pg_Bag *v)" in owning
    assert "__poly_drop_P" not in plain


def test_moving_an_owned_local_into_a_struct_field_is_refused():
    with pytest.raises(C99UnsupportedError, match="moving `xs` into the field"):
        emit(
            _program(
                "struct Bag { xs: Vec<i64> }\n"
                "fn f() -> i64 { let xs: Vec<i64> = vec![1]; "
                "let b: Bag = Bag { xs: xs }; 0 }"
            )
        )


def test_struct_destructuring_let_copies_the_fields(tmp_path):
    source = (
        "struct Pt { x: i64, y: i64 }\n"
        "fn main() -> i64 { let p: Pt = Pt { x: 3, y: 4 }; "
        "let Pt { x, y } = p; x + y }"
    )
    text = emit(_program(source))
    assert "pg_Pt v2_pt = v1_p;" in text
    assert "long long v3_x = v2_pt.x;" in text
    assert "long long v4_y = v2_pt.y;" in text
    assert _run_standalone(source, tmp_path) == 7


def test_struct_destructuring_allows_a_wildcard_field(tmp_path):
    source = (
        "struct Pt { x: i64, y: i64 }\n"
        "fn main() -> i64 { let p: Pt = Pt { x: 3, y: 4 }; "
        "let Pt { x, .. } = p; x }"
    )
    assert _run_standalone(source, tmp_path) == 3


def test_struct_destructuring_with_an_owned_field_is_refused():
    source = (
        "struct Bag { v: Vec<i64> }\n"
        "fn m() -> i64 { let b: Bag = Bag { v: vec![1] }; "
        "let Bag { v } = b; 0 }"
    )
    with pytest.raises(C99UnsupportedError, match="owns field `v`"):
        emit(_program(source))


def test_struct_destructuring_with_an_unknown_field_is_refused():
    source = (
        "struct Pt { x: i64, y: i64 }\n"
        "fn m() -> i64 { let p: Pt = Pt { x: 3, y: 4 }; "
        "let Pt { z } = p; 0 }"
    )
    with pytest.raises(C99UnsupportedError, match="field `Pt.z`"):
        emit(_program(source))
