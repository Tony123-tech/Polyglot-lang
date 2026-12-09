"""R1-4: units of measure — declarations, `f64<u>` types, and frame checks."""

from __future__ import annotations

import contextlib
import io

import pytest

from backends.errors import UnitMismatchError
from backends.registry import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse
from compiler.units import build_unit_table, check_units, unit_signature


def compile_source(source: str):
    return get_backend("python", trusted=True).compile(parse(lex(source)))


def run(source: str) -> list[str]:
    ns = compile_source(source)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        ns["main"]()
    return [line for line in out.getvalue().splitlines() if line.strip()]


def test_a_unit_declaration_and_a_suffixed_literal_erase_at_runtime() -> None:
    assert run(
        """
unit m;
unit s;

fn speed(d: f64<m>, t: f64<s>) -> f64<m/s> {
    d / t
}

fn main() {
    let d: f64<m> = 100.0_m;
    println!("{}", speed(d, 4.0_s));
}
"""
    ) == ["25.0"]


def test_compatible_units_add() -> None:
    assert run(
        """
unit m;

fn total(a: f64<m>, b: f64<m>) -> f64<m> { a + b }

fn main() { println!("{}", total(1.0_m, 2.0_m)); }
"""
    ) == ["3.0"]


def test_adding_two_dimensions_is_refused() -> None:
    with pytest.raises(UnitMismatchError) as raised:
        compile_source(
            """
unit m;
unit s;

fn main() { let d: f64<m> = 2.0_m; let t: f64<s> = 3.0_s; println!("{}", d + t); }
"""
        )
    assert raised.value.code == "E017"


def test_a_cast_across_dimensions_is_refused() -> None:
    with pytest.raises(UnitMismatchError) as raised:
        compile_source(
            """
unit m;
unit s;

fn main() { let d: f64<m> = 2.0_m; let t = d as f64<s>; println!("{}", t); }
"""
        )
    assert raised.value.code == "E017"


def test_a_return_with_the_wrong_unit_is_refused() -> None:
    with pytest.raises(UnitMismatchError) as raised:
        compile_source(
            """
unit m;
unit s;

fn f(t: f64<s>) -> f64<m> { t }
"""
        )
    assert raised.value.code == "E017"


def test_an_unknown_base_unit_is_refused() -> None:
    with pytest.raises(UnitMismatchError) as raised:
        compile_source('unit ms = 0.001_nothing;\nfn main() { println!("x"); }')
    assert raised.value.code == "E017"


def test_a_duplicate_declaration_is_refused() -> None:
    with pytest.raises(UnitMismatchError) as raised:
        compile_source('unit m;\nunit m;\nfn main() { println!("x"); }')
    assert raised.value.code == "E017"


def test_the_scale_folds_into_the_signature() -> None:
    program = parse(
        lex(
            """
unit s;
unit ms = 0.001_s;
fn f(x: f64<ms>) -> f64<s> { x as f64<s> }
"""
        )
    )
    table = build_unit_table(program)
    assert table["ms"].scale == pytest.approx(0.001)
    dimension, scale = unit_signature("ms", table, 1, 1)
    assert dimension == [("s", 1)] or dimension == (("s", 1),)
    assert scale == pytest.approx(0.001)
    check_units(program)
