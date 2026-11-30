"""`Box<dyn Trait>` in the c99 backend.

A C translation unit has no method table, so a trait impl is lowered twice from
one `FnDecl`: an ordinary receiver-first function per method, and a vtable
entry that calls it. `b.area()` reads the vtable slot, `b.self` carries the
boxed copy, and the scope exit frees that copy through the same drop registry
every other owning local uses.

The slice is deliberately narrow and says so: `&self` receivers, no parameters,
scalar results, structs without owning fields.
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


TWO_SHAPES = """
trait Shape { fn area(&self) -> i64; }
struct Sq { s: i64 }
struct Rect { w: i64, h: i64 }
impl Shape for Sq { fn area(&self) -> i64 { self.s * self.s } }
impl Shape for Rect { fn area(&self) -> i64 { self.w * self.h } }
fn main(n: i64) -> i64 {
    let b: Box<dyn Shape> = Box::new(Sq { s: 5 });
    let c: Box<dyn Shape> = Box::new(Rect { w: 3, h: 7 });
    b.area() + c.area()
}
"""


def _program(source: str):
    return parse(lex(source))


def _run_standalone(source: str, tmp_path: Path) -> int:
    body = emit(_program(source))
    c_path = tmp_path / "dyn.c"
    c_path.write_text(
        body + "\nint main(void){return (int)pg_main(0);}\n", encoding="utf-8"
    )
    exe = tmp_path / "dyn"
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


def test_two_concrete_vtables_dispatch_to_their_own_bodies(tmp_path: Path):
    # 5*5 + 3*7 = 46.
    assert _run_standalone(TWO_SHAPES, tmp_path) == 46


def test_boxed_values_are_released_inside_a_loop(tmp_path: Path):
    # 0+1+4+...+81 = 285, and the emitted drops run each iteration. 285 mod
    # 256 = 29 is what an exit code can carry.
    assert (
        _run_standalone(
            "trait Shape { fn area(&self) -> i64; }\n"
            "struct Sq { s: i64 }\n"
            "impl Shape for Sq { fn area(&self) -> i64 { self.s * self.s } }\n"
            "fn main(n: i64) -> i64 {\n"
            "    let mut total: i64 = 0;\n"
            "    let mut i: i64 = 0;\n"
            "    while i < 10 {\n"
            "        let b: Box<dyn Shape> = Box::new(Sq { s: i });\n"
            "        total = total + b.area();\n"
            "        i = i + 1;\n"
            "    }\n"
            "    total\n"
            "}\n",
            tmp_path,
        )
        == 285 % 256
    )


def test_the_scope_exit_calls_the_dyn_drop():
    text = emit(_program(TWO_SHAPES))
    assert "static void __poly_drop_pg_dyn_Shape(pg_dyn_Shape *value)" in text
    assert text.count("__poly_drop_pg_dyn_Shape(&") == 2


def test_both_impls_share_one_vtable_layout():
    text = emit(_program(TWO_SHAPES))
    assert text.count("typedef struct { void *self; const pg_vt_Shape *vt; }") == 1
    assert "static const pg_vt_Shape pg_vt_Shape_Sq = { pg_vt_Shape_Sq_area };" in text
    assert (
        "static const pg_vt_Shape pg_vt_Shape_Rect = { pg_vt_Shape_Rect_area };" in text
    )


def test_mutable_receiver_is_refused():
    with pytest.raises(C99UnsupportedError, match=r"&mut self"):
        emit(
            _program(
                "trait Ctr { fn bump(&mut self) -> i64; }\n"
                "struct C { n: i64 }\n"
                "impl Ctr for C { fn bump(&mut self) -> i64 { self.n = self.n + 1; self.n } }\n"
                "fn main(n: i64) -> i64 { n }\n"
            )
        )


def test_impl_missing_a_method_is_refused_by_name():
    with pytest.raises(C99UnsupportedError, match=r"missing `name`"):
        emit(
            _program(
                "trait Shape { fn area(&self) -> i64; fn name(&self) -> i64; }\n"
                "struct Sq { s: i64 }\n"
                "impl Shape for Sq { fn area(&self) -> i64 { self.s } }\n"
                "fn main(n: i64) -> i64 { n }\n"
            )
        )


def test_trait_method_with_parameters_is_refused():
    with pytest.raises(C99UnsupportedError, match=r"with parameters"):
        emit(
            _program(
                "trait Scale { fn times(&self, k: i64) -> i64; }\n"
                "struct Sq { s: i64 }\n"
                "impl Scale for Sq { fn times(&self, k: i64) -> i64 { self.s * k } }\n"
                "fn main(n: i64) -> i64 { n }\n"
            )
        )


def test_struct_with_an_owning_field_is_refused():
    with pytest.raises(C99UnsupportedError, match=r"owns a heap field"):
        emit(
            _program(
                "trait Shape { fn area(&self) -> i64; }\n"
                "struct Holder { s: i64, nums: Vec<i64> }\n"
                "impl Shape for Holder { fn area(&self) -> i64 { self.s } }\n"
                "fn main(n: i64) -> i64 { n }\n"
            )
        )


def test_dyn_over_a_trait_nobody_implements_is_refused():
    with pytest.raises(C99UnsupportedError, match=r"no struct implements"):
        emit(
            _program(
                "trait Shape { fn area(&self) -> i64; }\n"
                "fn main(n: i64) -> i64 {\n"
                "    let b: Box<dyn Shape> = Box::new(3);\n"
                "    n\n"
                "}\n"
            )
        )
