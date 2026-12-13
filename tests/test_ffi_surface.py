"""The FFI contract: which `pub fn` signatures may cross the boundary.

The rules here are the written contract in docs/ffi.md. They are narrower than
the language on purpose, and each refusal is tested with the reason a user
would actually read, because the point is to stop an exporter from generating a
binding that is wrong in a way the caller cannot see.
"""

from __future__ import annotations

from pathlib import Path

from compiler.analysis import ffi_surface
from compiler.core.lexer import LexError
from compiler.core.parser import ParseError
from compiler.frontend.errors import PolyglotError
from tools import ffi_check, fuzz_corpus

REPO = Path(__file__).resolve().parent.parent
EXAMPLE = REPO / "examples" / "ffi" / "math.poly"

SCALARS = """
pub fn scalars(a: i8, b: u32, c: i64, d: f64, e: bool) -> u64 { 1 }
"""

CONTAINERS = """
pub fn maybe(v: Option<i64>) -> Option<i64> { v }
pub fn total(xs: Vec<i64>) -> i64 { 0 }
pub fn result(flag: bool) -> Result<i64, i64> { Ok(1) }
pub fn text(name: String) -> String { name }
"""

REPR_C = """
#[repr(C)]
pub struct Point { x: i64, y: i64 }

pub fn move_point(p: Point, dx: i64) -> Point { p }
"""

REFERENCE = """
#[repr(C)]
pub struct Point { x: i64, y: i64 }

pub fn look(p: &Point) -> i64 { p.x }
"""

GENERIC_FN = """
pub fn pick<T>(x: T) -> T { x }
"""

GENERIC_STRUCT = """
#[repr(C)]
pub struct Boxed<T> { value: T }

pub fn unwrap(b: Boxed<i64>) -> i64 { 1 }
"""

PLAIN_STRUCT = """
pub struct Point { x: i64, y: i64 }

pub fn origin() -> Point { Point { x: 0, y: 0 } }
"""

ENUM_SURFACE = """
pub enum Mode { Fast, Slow }

pub fn mode() -> Mode { Mode::Fast }
"""

NESTED = """
pub fn rows(xs: Vec<Vec<i64>>) -> i64 { 0 }
"""

DUPLICATE = """
pub fn same(a: i64) -> i64 { a }
pub fn same(b: i64) -> i64 { b }
"""


def codes(source: str) -> list[str]:
    return [finding.code for finding in ffi_surface.check_source(source)]


def test_scalars_containers_and_repr_c_structs_are_exportable():
    assert codes(SCALARS) == []
    assert codes(CONTAINERS) == []
    assert codes(REPR_C) == []


def test_the_shipped_example_is_exportable():
    assert ffi_surface.check_source(EXAMPLE.read_text(encoding="utf-8")) == []


def test_a_reference_is_refused_because_no_lifetime_crosses():
    findings = ffi_surface.check_source(REFERENCE)
    assert [f.code for f in findings] == ["FFI001"]
    assert "borrowed" in findings[0].message


def test_an_uninstantiated_generic_is_refused():
    assert codes(GENERIC_FN) == ["FFI002"]
    assert codes(GENERIC_STRUCT) == ["FFI002"]


def test_a_struct_without_repr_c_is_refused():
    findings = ffi_surface.check_source(PLAIN_STRUCT)
    assert [f.code for f in findings] == ["FFI004"]
    assert "repr(C)" in findings[0].message


def test_an_enum_is_refused_until_the_tag_layout_is_vetted():
    findings = ffi_surface.check_source(ENUM_SURFACE)
    assert [f.code for f in findings] == ["FFI003"]
    assert "tagged" in findings[0].message


def test_a_nested_container_is_refused():
    assert codes(NESTED) == ["FFI003"]


def test_two_exports_cannot_share_a_name():
    assert codes(DUPLICATE) == ["FFI005"]


def test_private_functions_are_not_part_of_the_surface():
    assert codes("fn hidden(p: &i64) -> i64 { 0 }") == []


def test_the_checker_survives_the_mutator(tmp_path):
    """Fuzzing the FFI boundary starts with not trusting its own checker."""
    seed = fuzz_corpus.Case(
        index=0,
        source=EXAMPLE.read_text(encoding="utf-8"),
        name="math",
        feature="ffi",
        expects=("impl",),
        mutations=("conditions", "method", "strings"),
    )
    for index in range(120):
        generated = fuzz_corpus.generate_for(seed, index)
        try:
            findings = ffi_surface.check_source(generated.source)
        except (LexError, ParseError, PolyglotError):
            continue
        assert isinstance(findings, list)


def test_the_gate_reports_clean_and_failing_files(tmp_path, capsys):
    good = tmp_path / "good.poly"
    good.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    bad = tmp_path / "bad.poly"
    bad.write_text(REFERENCE, encoding="utf-8")

    assert ffi_check.main([str(good)]) == 0
    assert "clean" in capsys.readouterr().out

    assert ffi_check.main([str(bad)]) == 1
    captured = capsys.readouterr().out
    assert "FFI001" in captured


def test_the_gate_refuses_unparsable_input(tmp_path, capsys):
    broken = tmp_path / "broken.poly"
    broken.write_text("pub fn", encoding="utf-8")
    assert ffi_check.main([str(broken)]) == 2
    assert "parse error" in capsys.readouterr().err


def test_the_installed_subcommand_matches_the_gate(tmp_path):
    from api import cli

    good = tmp_path / "good.poly"
    good.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    bad = tmp_path / "bad.poly"
    bad.write_text(REFERENCE, encoding="utf-8")

    assert cli.main(["ffi-check", str(good)]) == 0
    assert cli.main(["ffi-check", str(bad)]) == 1


def test_no_input_files_is_an_error(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ffi_check, "ROOT", tmp_path)
    assert ffi_check.main([]) == 2
