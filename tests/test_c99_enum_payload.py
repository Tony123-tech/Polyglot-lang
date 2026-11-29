"""Enum variants carrying several scalar payload fields (SPEC 10.123).

A variant used to hold one payload field, which made `Shape::Pair(3, 4)`
unrepresentable. The union member for a multi-field variant is now an
anonymous struct with positional `f0`, `f1` members, so construction and
destructuring keep working without a second naming scheme.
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
    c_path = tmp_path / "enum.c"
    c_path.write_text(
        body + "\nint main(void){return (int)pg_main();}\n", encoding="utf-8"
    )
    exe = tmp_path / "enum"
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


PAIR = (
    "enum Shape { Pair(i64, i64), Dot }\n"
    "fn main() -> i64 {\n"
    "    let s: Shape = Shape::Pair(3, 4);\n"
    "    match s { Shape::Pair(a, b) => a * b, Shape::Dot => 0 }\n"
    "}"
)


def test_multi_field_variant_is_an_anonymous_struct_member():
    text = emit(_program(PAIR))
    assert "struct { long long f0; long long f1; } Pair;" in text
    assert ".Pair = { .f0 = 3LL, .f1 = 4LL }" in text


def test_wildcard_fields_bind_nothing_but_still_match(tmp_path):
    source = PAIR.replace("Pair(a, b) => a * b", "Pair(_, b) => b")
    text = emit(_program(source))
    assert "payload.Pair.f1" in text
    assert _run_standalone(source, tmp_path) == 4


def test_multi_field_variant_runs_natively(tmp_path):
    assert _run_standalone(PAIR, tmp_path) == 12


def test_single_field_variant_keeps_its_flat_member():
    text = emit(_program("enum E { Num(i64), Nil }\nfn main() -> i64 { 0 }"))
    assert "long long Num;" in text
    assert "f0" not in text


def test_two_multi_field_variants_do_not_collide(tmp_path):
    source = (
        "enum Pt { Planar(i64, i64), Space(i64, i64, i64) }\n"
        "fn main() -> i64 {\n"
        "    let a: Pt = Pt::Planar(2, 3);\n"
        "    let b: Pt = Pt::Space(1, 2, 3);\n"
        "    let sa: i64 = match a { Pt::Planar(x, y) => x + y, Pt::Space(x, y, z) => x + y + z };\n"
        "    let sb: i64 = match b { Pt::Planar(x, y) => x + y, Pt::Space(x, y, z) => x + y + z };\n"
        "    sa * sb\n"
        "}"
    )
    assert _run_standalone(source, tmp_path) == 5 * 6


def test_arity_mismatch_in_construction_is_refused():
    with pytest.raises(C99UnsupportedError, match="expects 2 argument"):
        emit(
            _program(
                "enum E { Pair(i64, i64) }\nfn f() -> i64 { let e: E = E::Pair(1); 0 }"
            )
        )


def test_arity_mismatch_in_destructuring_is_refused():
    with pytest.raises(C99UnsupportedError, match="enum destructuring pattern"):
        emit(
            _program(
                "enum E { Pair(i64, i64) }\n"
                "fn f() -> i64 { let e: E = E::Pair(1, 2); "
                "match e { E::Pair(a) => a } }"
            )
        )


def test_vec_field_in_a_multi_field_variant_is_refused():
    with pytest.raises(C99UnsupportedError, match="multi-field enum variant"):
        emit(_program("enum E { V(Vec<i64>, i64) }\nfn f() -> i64 { 0 }"))
