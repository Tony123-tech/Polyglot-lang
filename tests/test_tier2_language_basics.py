"""Tier 2 language basics: statics, labels, IntoIterator, repr(C), modules,
arrays and split borrows, across the lanes that claim them."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from backends.borrow_checker import BorrowError
from backends.move_check import check_moves
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_interpolation import ROOT

CC = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")


def _run(
    source: str, tmp_path: Path, backend: str = "python"
) -> subprocess.CompletedProcess[str]:
    program = tmp_path / "main.poly"
    program.write_text(source, encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(program), "--backend", backend],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        env=env,
        check=False,
    )


SPLIT_FIELDS = """
struct Pair { left: i64, right: i64 }

fn main() -> i64 {
    let mut p = Pair { left: 1, right: 2 };
    let left: &mut i64 = &mut p.left;
    let right: &mut i64 = &mut p.right;
    *left = 10;
    *right = 20;
    p.left + p.right
}
"""


def test_two_disjoint_mutable_field_borrows_are_allowed() -> None:
    check_moves(parse(lex(SPLIT_FIELDS)))


def test_a_second_borrow_of_the_whole_struct_is_still_refused() -> None:
    source = """
struct Pair { left: i64, right: i64 }
fn main() {
    let mut p = Pair { left: 1, right: 2 };
    let whole = &mut p;
    let field = &mut p.left;
    print(whole.left);
    print(field);
}
"""
    with pytest.raises(BorrowError) as caught:
        check_moves(parse(lex(source)))
    assert caught.value.code == "E009"


def test_split_borrows_write_the_real_fields(tmp_path: Path) -> None:
    result = _run(SPLIT_FIELDS, tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "30"


INTO_ITERATOR = """
trait Iterator {
    fn next(&mut self) -> Option<i64>;
}
trait IntoIterator {
    type Item;
    type IntoIter;
    fn into_iter(self) -> Self::IntoIter;
}
struct Range3 { n: i64 }
struct Range3Iter { n: i64 }
impl Range3 { fn new() -> Range3 { Range3 { n: 3 } } }
impl Iterator for Range3Iter {
    fn next(&mut self) -> Option<i64> {
        if self.n > 0 {
            let value = self.n;
            self.n = self.n - 1;
            Option::Some(value)
        } else {
            Option::None
        }
    }
}
impl IntoIterator for Range3 {
    type Item = i64;
    type IntoIter = Range3Iter;
    fn into_iter(self) -> Range3Iter { Range3Iter { n: self.n } }
}
fn main() -> i64 {
    let mut total = 0;
    for value in Range3::new() { total = total + value; }
    total
}
"""


def test_into_iterator_drives_for_on_the_python_lane(tmp_path: Path) -> None:
    result = _run(INTO_ITERATOR, tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "6"


def test_into_iterator_is_lowered_to_one_conversion_on_native() -> None:
    from backends.rust.codegen import RustCodegen

    generated = RustCodegen().generate(parse(lex(INTO_ITERATOR)))
    assert "let mut __polyglot_iter_" in generated
    assert ".into_iter();" in generated


STATIC_MUT = """
static mut COUNTER: i64 = 0;
const LIMIT: i64 = 3;

fn bump() {
    COUNTER = COUNTER + 1;
}

fn main() -> i64 {
    bump();
    bump();
    COUNTER + LIMIT
}
"""


def test_static_mut_is_written_in_place_on_python(tmp_path: Path) -> None:
    result = _run(STATIC_MUT, tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "5"


def test_static_mut_is_a_mutex_on_native() -> None:
    from backends.rust.codegen import RustCodegen

    generated = RustCodegen().generate(parse(lex(STATIC_MUT)))
    assert "static COUNTER: std::sync::Mutex<i64>" in generated
    assert "fn __poly_static_read<T: Copy>" in generated
    assert "*COUNTER.lock().unwrap() =" in generated


@pytest.mark.skipif(CC is None, reason="no C compiler in this environment")
def test_static_and_static_mut_are_file_scope_objects_in_c99(tmp_path: Path) -> None:
    result = _run(STATIC_MUT, tmp_path, backend="c99")
    assert result.returncode == 0, result.stderr + result.stdout
    assert result.stdout.strip() == "5"


LABELLED = """
fn main() -> i64 {
    let mut count = 0;
    'outer: for i in 0..3 {
        for j in 0..3 {
            if j == 1 { continue 'outer; }
            count = count + 1;
        }
    }
    count
}
"""


def test_labelled_continue_skips_the_outer_iteration_on_python(tmp_path: Path) -> None:
    result = _run(LABELLED, tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "3"


@pytest.mark.skipif(CC is None, reason="no C compiler in this environment")
def test_labelled_continue_is_a_goto_in_c99(tmp_path: Path) -> None:
    result = _run(LABELLED, tmp_path, backend="c99")
    assert result.returncode == 0, result.stderr + result.stdout
    assert result.stdout.strip() == "3"


REPR_C_ENUM = """
#[repr(C)]
enum Color { Red, Green, Blue }

fn rank(color: Color) -> i64 {
    match color { Color::Red => 0, Color::Green => 1, Color::Blue => 2 }
}

fn main() -> i64 { rank(Color::Blue) }
"""


def test_repr_c_enum_runs_on_python(tmp_path: Path) -> None:
    result = _run(REPR_C_ENUM, tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "2"


def test_repr_c_enum_emits_the_rust_attribute() -> None:
    from backends.rust.codegen import RustCodegen

    generated = RustCodegen().generate(parse(lex(REPR_C_ENUM)))
    assert "#[repr(C)]" in generated


@pytest.mark.skipif(CC is None, reason="no C compiler in this environment")
def test_repr_c_enum_crosses_a_c_function_boundary(tmp_path: Path) -> None:
    result = _run(REPR_C_ENUM, tmp_path, backend="c99")
    assert result.returncode == 0, result.stderr + result.stdout
    assert result.stdout.strip() == "2"


def test_repr_c_enum_with_payload_is_refused_by_c99(tmp_path: Path) -> None:
    source = """
#[repr(C)]
enum Bad { One(i64), Two(i64) }
fn main() -> i64 { 0 }
"""
    result = _run(source, tmp_path, backend="c99")
    assert result.returncode != 0
    assert "unit variants" in result.stdout + result.stderr


ARRAY_SOURCE = """
fn sum(values: [i64; 3]) -> i64 {
    values[0] + values[1] + values[2]
}

fn main() -> i64 {
    let values: [i64; 3] = [1, 2, 3];
    values[1] = 20;
    sum(values)
}
"""


def test_fixed_array_indexing_and_assignment_on_python(tmp_path: Path) -> None:
    result = _run(ARRAY_SOURCE, tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "24"


@pytest.mark.skipif(CC is None, reason="no C compiler in this environment")
def test_fixed_array_crosses_a_c_function_boundary(tmp_path: Path) -> None:
    result = _run(ARRAY_SOURCE, tmp_path, backend="c99")
    assert result.returncode == 0, result.stderr + result.stdout
    assert result.stdout.strip() == "24"


def test_pub_use_reexports_one_name(tmp_path: Path) -> None:
    (tmp_path / "inner.poly").write_text(
        "pub fn answer() -> i64 { 42 }\n", encoding="utf-8"
    )
    (tmp_path / "facade.poly").write_text("pub use inner::answer;\n", encoding="utf-8")
    source = """
import inner;
import facade;
fn main() -> i64 { facade::answer() }
"""
    result = _run(source, tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "42"


def test_pub_use_reexport_is_visible_without_its_source_import(tmp_path: Path) -> None:
    (tmp_path / "inner.poly").write_text(
        "pub fn answer() -> i64 { 42 }\n", encoding="utf-8"
    )
    (tmp_path / "facade.poly").write_text("pub use inner::answer;\n", encoding="utf-8")
    source = "import facade;\nfn main() -> i64 { answer() }\n"
    result = _run(source, tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "42"
