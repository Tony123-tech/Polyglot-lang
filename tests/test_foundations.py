"""Tests for HRTB, GAT, and field borrow foundations."""

from __future__ import annotations

import pytest

from backends.borrow_checker import check_program_borrows
from backends.move_check import MoveError
from compiler.analysis.foundations_check import check_foundations
from compiler.core.lexer import lex
from compiler.core.parser import parse
from compiler.frontend.errors import PolyglotError
from compiler.types import foundations as found


def _hrtb(source: str = "fn f<F>(x: i64) where F: for<'a> Fn(&'a i64) -> i64 { x }"):
    program = parse(lex(source))
    return program.items[0].generics[0].hrtb_bounds[0]


def test_hrtb_validate_reports_binder_and_canonical_form() -> None:
    result = found.found_hrtb_validate(_hrtb())
    assert result["lifetimes"] == ("'a",)
    assert result["params"] == ("&'a i64",)
    assert result["canonical"] == "for<'a> Fn(&'a i64) -> i64"


def test_hrtb_validate_rejects_unused_binder() -> None:
    node = _hrtb("fn f<F>(x: i64) where F: for<'a> Fn(i64) -> i64 { x }")
    with pytest.raises(PolyglotError) as error:
        found.found_hrtb_validate(node)
    assert error.value.code == "E001"


def test_hrtb_validate_rejects_non_call_trait() -> None:
    node = _hrtb("fn f<F>(x: i64) where F: for<'a> &'a i64 { x }")
    with pytest.raises(PolyglotError) as error:
        found.found_hrtb_validate(node)
    assert error.value.code == "E001"


def test_hrtb_substitute_instantiates_the_binder() -> None:
    result = found.found_hrtb_substitute(_hrtb(), {"'a": "'static"})
    assert result["type"] == "Fn(&'static i64) -> i64"


def test_hrtb_substitute_requires_every_binder() -> None:
    with pytest.raises(PolyglotError) as error:
        found.found_hrtb_substitute(_hrtb(), {})
    assert error.value.code == "E001"


def test_hrtb_substitute_rejects_bad_lifetime() -> None:
    with pytest.raises(PolyglotError) as error:
        found.found_hrtb_substitute(_hrtb(), {"'a": "static"})
    assert error.value.code == "E003"


def test_hrtb_alpha_match_ignores_binder_names() -> None:
    left = _hrtb("fn f<F>(x: i64) where F: for<'a> Fn(&'a i64) -> i64 { x }")
    right = _hrtb("fn g<F>(x: i64) where F: for<'b> Fn(&'b i64) -> i64 { x }")
    result = found.found_hrtb_alpha_match(left, right)
    assert result["match"] is True
    assert result["left"] == result["right"]


def test_hrtb_alpha_match_rejects_different_shape() -> None:
    left = _hrtb()
    right = _hrtb("fn g<F>(x: i64) where F: for<'a> Fn(&'a str) -> i64 { x }")
    assert found.found_hrtb_alpha_match(left, right)["match"] is False


def test_hrtb_check_rejects_shadowing() -> None:
    with pytest.raises(PolyglotError) as error:
        found.found_hrtb_check(_hrtb(), available=["'a"])
    assert error.value.code == "E001"


def test_hrtb_fingerprint_is_stable_across_renaming() -> None:
    left = _hrtb()
    right = _hrtb("fn g<F>(x: i64) where F: for<'b> Fn(&'b i64) -> i64 { x }")
    assert (
        found.found_hrtb_fingerprint(left)["sha256"]
        == found.found_hrtb_fingerprint(right)["sha256"]
    )


def _signature():
    return found.found_gat_signature("Item", ["'a", "T"], "&'a T")


def test_gat_signature_keeps_lifetimes_and_types() -> None:
    result = _signature()
    assert result["params"] == ("'a", "T")
    assert result["kinds"] == ("lifetime", "type")
    assert result["canonical"] == "type Item<'a, T> = &'a T"


def test_gat_signature_rejects_duplicate_parameters() -> None:
    with pytest.raises(PolyglotError) as error:
        found.found_gat_signature("Item", ["T", "T"])
    assert error.value.code == "E003"


def test_gat_substitute_replaces_both_parameter_kinds() -> None:
    result = found.found_gat_substitute(_signature(), {"'a": "'static", "T": "i64"})
    assert result["body"] == "&'static i64"
    assert result["canonical"] == "type Item = &'static i64"


def test_gat_substitute_requires_a_total_mapping() -> None:
    with pytest.raises(PolyglotError) as error:
        found.found_gat_substitute(_signature(), {"'a": "'static"})
    assert error.value.code == "E006"


def test_gat_impl_check_accepts_matching_parameters() -> None:
    result = found.found_gat_impl_check(_signature(), ["'a", "T"], "&'a T")
    assert result["ok"] is True
    assert result["params"] == ("'a", "T")


def test_gat_impl_check_rejects_arity_mismatch() -> None:
    with pytest.raises(PolyglotError) as error:
        found.found_gat_impl_check(_signature(), ["T"], "i64")
    assert error.value.code == "E006"


def test_gat_impl_check_rejects_empty_body() -> None:
    with pytest.raises(PolyglotError):
        found.found_gat_impl_check(_signature(), ["'a", "T"], "")


def test_gat_resolve_finds_parameterized_impl() -> None:
    impls = [
        {
            "trait": "Container",
            "associated": {
                "Item": {
                    "generics": ["'a", "T"],
                    "body": "&'a T",
                }
            },
        }
    ]
    result = found.found_gat_resolve(
        "Container", "Item", {"'a": "'static", "T": "i64"}, impls
    )
    assert result["found"] is True
    assert result["type"] == "&'static i64"


def test_gat_resolve_reports_missing_associated_type() -> None:
    result = found.found_gat_resolve("Container", "Item", {}, [])
    assert result["found"] is False
    assert result["code"] == "E006"


def test_gat_fingerprint_tracks_signature_shape() -> None:
    first = found.found_gat_fingerprint(_signature())
    second = found.found_gat_fingerprint(_signature())
    assert first["sha256"] == second["sha256"]
    assert first["arity"] == 2


def test_field_path_parses_nested_fields() -> None:
    result = found.found_field_path("p.0.name")
    assert result["root"] == "p"
    assert result["fields"] == ("0", "name")
    assert result["depth"] == 2


def test_field_path_rejects_index_expression() -> None:
    with pytest.raises(PolyglotError) as error:
        found.found_field_path("s[0]")
    assert error.value.code == "E003"


def test_borrow_split_allows_mutable_siblings() -> None:
    result = found.found_borrow_split(["borrow s.a mut", "borrow s.b mut"])
    assert result["ok"] is True
    assert result["split_paths"] == ("s.a", "s.b")


def test_borrow_split_rejects_parent_and_field() -> None:
    result = found.found_borrow_split(["borrow s mut", "borrow s.a mut"])
    assert result["ok"] is False
    assert result["violations"][0]["code"] == "E001"


def test_borrow_split_rejects_same_field_twice() -> None:
    result = found.found_borrow_split(["borrow s.a mut", "borrow s.a mut"])
    assert result["ok"] is False


def test_borrow_split_allows_two_shared_reads() -> None:
    result = found.found_borrow_split(["borrow s.a", "borrow s.a"])
    assert result["ok"] is True


def test_borrow_regions_group_sibling_fields() -> None:
    result = found.found_borrow_regions(["s.a", "s.b", "t.c"])
    assert result["roots"] == ("s", "t")
    assert result["regions"][0]["disjoint"] is True


def test_borrow_plan_is_deterministic() -> None:
    result = found.found_borrow_plan(["borrow s.a mut", "release s.a"])
    assert result["code"].splitlines() == ["borrow s.a mut", "release s.a"]
    assert result["ok"] is True


def test_borrow_plan_reports_conflicts() -> None:
    result = found.found_borrow_plan(["borrow s mut", "borrow s.a mut"])
    assert result["ok"] is False
    assert result["violations"]


PAIR = """struct Pair { a: String, b: String }
fn f(p: Pair) -> i64 {
    let x = &mut p.a;
    let y = &mut p.b;
    0
}
"""

SAME = """struct Pair { a: String, b: String }
fn f(p: Pair) -> i64 {
    let x = &mut p.a;
    let y = &mut p.a;
    let z = x.len();
    0
}
"""

WHOLE = """struct Pair { a: String, b: String }
fn f(p: Pair) -> i64 {
    let x = &mut p;
    let y = &mut p.a;
    let z = x.a.len();
    0
}
"""


def test_borrow_checker_splits_disjoint_fields() -> None:
    check_program_borrows(parse(lex(PAIR)))


def test_borrow_checker_rejects_same_field() -> None:
    with pytest.raises(MoveError):
        check_program_borrows(parse(lex(SAME)))


def test_borrow_checker_rejects_whole_struct_then_field() -> None:
    with pytest.raises(MoveError):
        check_program_borrows(parse(lex(WHOLE)))


def test_check_foundations_accepts_hrtb_and_gat() -> None:
    source = """trait Container {
    type Item<'a>;
}
fn apply<F>(x: i64) where F: for<'a> Fn(&'a i64) -> i64 { x }
"""
    check_foundations(parse(lex(source)))


def test_check_foundations_rejects_unused_hrtb_binder() -> None:
    source = "fn apply<F>(x: i64) where F: for<'a> Fn(i64) -> i64 { x }"
    with pytest.raises(PolyglotError) as error:
        check_foundations(parse(lex(source)))
    assert error.value.code == "E001"


def test_check_foundations_rejects_duplicate_gat_parameter() -> None:
    source = "trait Container { type Item<'a, 'a>; }"
    with pytest.raises(PolyglotError) as error:
        check_foundations(parse(lex(source)))
    assert error.value.code == "E003"
