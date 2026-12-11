"""R1-5: did-you-mean hints on unknown names."""

from __future__ import annotations

import pytest

from backends.errors import TranslateError
from backends.registry import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse
from compiler.core.suggest import (
    MAX_SUGGESTIONS,
    banded_distance,
    did_you_mean,
    suggestion_limit,
    suggestion_text,
)


def _compile(source: str) -> None:
    get_backend("python", trusted=True).compile(parse(lex(source)))


def test_distance_is_plain_levenshtein_for_near_names() -> None:
    assert banded_distance("len", "len", 3) == 0
    assert banded_distance("lenght", "length", 3) == 2
    assert banded_distance("abc", "xyz", 3) == 3
    assert banded_distance("abc", "xyz", 5) == 3
    assert banded_distance("abc", "xyz", 2) == 3


def test_the_shortest_names_get_fewer_suggestions() -> None:
    assert suggestion_limit("ab") == 1
    assert suggestion_limit("abc") == 1
    assert suggestion_limit("abcdef") == 2
    assert suggestion_limit("abcdefgh") == MAX_SUGGESTIONS


def test_candidates_are_ranked_and_deterministic() -> None:
    assert did_you_mean("lenght", ["length", "len", "item"]) == ["length"]
    assert did_you_mean("lenght", ["length", "lenghts"]) == ["lenghts", "length"]
    assert did_you_mean("zzzz", ["length"]) == []


def test_the_hint_text_reads_naturally() -> None:
    assert suggestion_text("lenght", ["length"]) == "did you mean `length`?"
    assert (
        suggestion_text("lenght", ["length", "lenghts"])
        == "did you mean `lenghts` or `length`?"
    )
    assert suggestion_text("zzzz", ["length"]) == ""


def test_an_unknown_struct_field_carries_a_suggestion() -> None:
    with pytest.raises(TranslateError) as raised:
        _compile(
            """
struct Row { length: i64, width: i64 }

fn main() {
    let p = Row { length: 1, width: 2 };
    let Row { lenght, .. } = p;
    println!("{}", lenght);
}
"""
        )
    message = str(raised.value)
    assert "did you mean `length`?" in message
    assert raised.value.suggestions == ["length"]
    assert raised.value.code == "E003"


def test_the_diagnostic_carries_the_hint_line() -> None:
    error = TranslateError(
        "unknown field `lenght`",
        4,
        5,
        suggestions=["length"],
        name="lenght",
    )
    assert "help: did you mean `length`?" in error.format()
    assert error.name == "lenght"


def test_a_request_without_candidates_keeps_the_generic_help() -> None:
    error = TranslateError("unsupported node", 1, 1)
    assert "help: change the construct so the backend can lower it" in error.format()
    assert error.suggestions == []
