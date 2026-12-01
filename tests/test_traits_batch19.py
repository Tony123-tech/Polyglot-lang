"""Batch 19: the trait checker's builtin table and its documented limits."""

from __future__ import annotations

from compiler.types.traits import trait_check_bound
from tests.test_f1_cli import _run_cli


def test_scalars_satisfy_the_standard_traits() -> None:
    for trait in ("Clone", "PartialEq", "Eq", "Hash", "Debug", "Display"):
        result = trait_check_bound(trait, "i64", {})
        assert result["satisfied"], trait
        assert result["path"] == [f"i64: {trait} (builtin)"]


def test_containers_are_assumed_not_elementwise_checked() -> None:
    """The bound checker treats a container as satisfying the trait outright."""
    assert trait_check_bound("Clone", "Vec<i64>", {})["satisfied"]
    assert trait_check_bound("Clone", "Vec<P>", {})["satisfied"]


def test_a_struct_needs_an_impl() -> None:
    result = trait_check_bound("PartialEq", "P", {})
    assert not result["satisfied"]
    assert result["missing"] == ["PartialEq"]


def test_bool_is_not_ordered_but_ord_like_scalars_are_not_claimed() -> None:
    assert trait_check_bound("Ord", "i64", {})["missing"] == ["Ord"]


def test_from_str_is_a_method_not_a_trait_here() -> None:
    assert trait_check_bound("FromStr", "String", {})["missing"] == ["FromStr"]


def test_parse_converts_a_string_to_an_integer(tmp_path) -> None:
    path = tmp_path / "main.poly"
    path.write_text('fn main() -> i64 { let n = "42"; n.parse() }\n')
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert "42" in result.stdout


def test_docs_views_exist_on_one_command() -> None:
    text = _run_cli("docs", "--help").stdout
    for flag in ("--test", "--coverage", "--json", "--search", "--index"):
        assert flag in text
