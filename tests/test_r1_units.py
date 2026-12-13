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


def test_an_unknown_unit_in_a_parameter_annotation_is_refused() -> None:
    program = parse(
        lex(
            """
unit ms;
fn wait(d: f64<mss>) -> f64<ms> { d }
fn main() { println!("x"); }
"""
        )
    )
    with pytest.raises(UnitMismatchError) as raised:
        check_units(program)
    message = str(raised.value)
    assert "unknown unit `mss`" in message
    assert "did you mean `ms`" in message
    assert raised.value.code == "E017"


def test_an_unknown_unit_in_a_return_annotation_is_refused() -> None:
    program = parse(
        lex(
            """
unit s;
fn tick() -> f64<sc> { 1.0 }
fn main() { println!("x"); }
"""
        )
    )
    with pytest.raises(UnitMismatchError) as raised:
        check_units(program)
    assert "did you mean `s`" in str(raised.value)


def test_a_far_name_gets_no_suggestion() -> None:
    program = parse(
        lex(
            """
unit ms;
fn main() { let t: f64<frobnicate> = 5.0; println!("{}", t); }
"""
        )
    )
    with pytest.raises(UnitMismatchError) as raised:
        check_units(program)
    message = str(raised.value)
    assert "unknown unit `frobnicate`" in message
    assert "did you mean" not in message


def test_a_known_unit_annotation_without_a_unit_carrying_value_passes() -> None:
    """A lone annotation is still checked, but a declared unit is fine."""
    program = parse(
        lex(
            """
unit ms;
fn main() { let t: f64<ms> = 5.0; println!("{}", t); }
"""
        )
    )
    check_units(program)


def test_a_hex_literal_cannot_carry_a_suffix() -> None:
    with pytest.raises(UnitMismatchError) as raised:
        compile_source("unit m;\nfn main() { let x = 0x10_m; }")
    assert raised.value.code == "E017"
    assert "decimal" in str(raised.value)


def test_a_scale_difference_is_refused_even_with_the_same_dimension() -> None:
    with pytest.raises(UnitMismatchError) as raised:
        compile_source(
            "unit m;\nunit km = 1000.0_m;\n"
            "fn main() { let a: f64<km> = 1.0_km; let b: f64<m> = 1.0_m; "
            "let c = a + b; }"
        )
    message = str(raised.value)
    assert "`km` and `m` are different units" in message
    assert raised.value.code == "E017"


def test_a_modulo_across_dimensions_is_refused() -> None:
    with pytest.raises(UnitMismatchError) as raised:
        compile_source(
            "unit m;\nunit s;\n"
            "fn main() { let a: i64<m> = 5_m; let b: i64<s> = 2_s; let c = a % b; }"
        )
    assert raised.value.code == "E017"


def test_a_comparison_across_dimensions_is_refused() -> None:
    with pytest.raises(UnitMismatchError) as raised:
        compile_source(
            "unit m;\nunit s;\n"
            "fn main() { let a: i64<m> = 5_m; let b: i64<s> = 2_s; "
            "if a < b { } }"
        )
    assert raised.value.code == "E017"


def test_multiplication_returns_the_annotated_product_dimension() -> None:
    assert run(
        """
unit m;
unit s;

fn area(a: f64<m>, b: f64<s>) -> f64<m*s> { a * b }

fn main() { println!("{}", area(2.0_m, 3.0_s)); }
"""
    ) == ["6.0"]


def test_a_derived_unit_converts_by_its_scale() -> None:
    assert run(
        """
        unit m;
        unit cm = 0.01 m;
        fn main() {
            let x: f64<m> = 250.0_cm as f64<m>;
            println!("{}", x);
        }
        """
    ) == ["2.5"]


def test_a_suffixed_literal_keeps_the_unit_it_is_written_in() -> None:
    assert run(
        """
        unit m;
        unit cm = 0.01 m;
        fn main() {
            let x: f64<cm> = 250.0_cm;
            println!("{}", x);
        }
        """
    ) == ["250.0"]


def test_a_cast_between_scales_folds_the_factor() -> None:
    assert run(
        """
        unit m;
        unit km = 1000.0 m;
        fn to_m(d: f64<km>) -> f64<m> { d as f64<m> }
        fn main() { println!("{}", to_m(2.0_km)); }
        """
    ) == ["2000.0"]


def test_multiplication_keeps_both_dimensions() -> None:
    assert run(
        """
        unit m;
        unit s;
        fn area(w: f64<m>, h: f64<m>) -> f64<m*m> { w * h }
        fn main() {
            let a: f64<m*m> = area(2.0_m, 3.0_m);
            println!("{}", a);
        }
        """
    ) == ["6.0"]
