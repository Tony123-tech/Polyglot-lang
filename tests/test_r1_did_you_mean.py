"""R1-5: did-you-mean hints on unknown names."""

from __future__ import annotations

import pytest

from backends.errors import TranslateError
from compiler.core.lexer import lex
from compiler.core.parser import ParseError, parse
from compiler.core.suggest import (
    MAX_SUGGESTIONS,
    banded_distance,
    did_you_mean,
    suggestion_limit,
    suggestion_text,
)


def _compile(source: str) -> None:
    # The bare-name check is a `check` diagnostic: compilation stays lenient so
    # an inline-language closure can read the enclosing Python module's names.
    from backends.python.translator import Translator

    Translator(strict_names=True).translate_program(parse(lex(source)))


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


def test_a_method_typo_on_a_vec_is_refused() -> None:
    with pytest.raises(TranslateError) as raised:
        _compile("fn main() { let xs = [1, 2].to_vec(); xs.lengh(); }")
    message = str(raised.value)
    assert "`Vec` has no method `lengh`" in message
    assert raised.value.suggestions == ["len"]
    assert raised.value.code == "E003"


def test_a_method_typo_on_an_inferred_string_is_refused() -> None:
    with pytest.raises(TranslateError) as raised:
        _compile('fn main() { let s = "hi"; s.lenth(); }')
    assert "`String` has no method `lenth`" in str(raised.value)
    assert raised.value.suggestions == ["len"]


def test_a_method_typo_on_an_aliased_string_is_refused() -> None:
    with pytest.raises(TranslateError) as raised:
        _compile('fn main() { let s = "hi"; let u = s; u.lenth(); }')
    assert "`String` has no method `lenth`" in str(raised.value)


def test_the_real_methods_still_lower() -> None:
    assert (
        _compile("fn main() -> i64 { let xs = [1, 2].to_vec(); xs.len() as i64 }")
        is None
    )
    assert _compile('fn main() -> i64 { let s = "hi"; s.len() as i64 }') is None
    assert (
        _compile(
            "fn main() -> i64 { let xs = [1, 2].to_vec(); xs.push(3); xs.len() as i64 }"
        )
        is None
    )


def test_a_far_off_method_name_is_not_guessed() -> None:
    # Not in the language's vocabulary and not close to any name in it, so no
    # refusal: the host attribute error stays, because a refusal here would be
    # a guess about a surface the backend does not own.
    from backends.python.translator import Translator

    translated = Translator().translate_program(
        parse(lex("fn main() { let xs = [1, 2].to_vec(); xs.frobnicate(); }"))
    )
    assert translated.body


def test_a_bare_unknown_identifier_is_refused_with_a_hint() -> None:
    with pytest.raises(TranslateError) as raised:
        _compile("fn main() -> i64 { let total = 3; totl + 1 }")
    error = raised.value
    assert "unknown name `totl`" in str(error)
    assert error.name == "totl"
    assert error.suggestions == ["total"]


def test_a_bare_identifier_far_from_anything_is_refused_without_a_hint() -> None:
    with pytest.raises(TranslateError) as raised:
        _compile("fn main() -> i64 { frobnicate }")
    assert raised.value.suggestions == []


def test_a_declared_identifier_still_lowers() -> None:
    _compile("fn main() -> i64 { let total = 3; total + 1 }")


def test_a_misspelled_item_keyword_names_the_keyword() -> None:
    with pytest.raises(ParseError) as raised:
        parse(lex("stuct Point { x: i64 }"))
    error = raised.value
    assert error.suggestions == ["struct"]
    assert "did you mean `struct`" in error.format()


def test_a_far_item_keyword_keeps_the_generic_help() -> None:
    with pytest.raises(ParseError) as raised:
        parse(lex("wibble Point { x: i64 }"))
    assert raised.value.suggestions == []


def test_a_misspelled_builtin_type_gets_a_hint() -> None:
    with pytest.raises(TranslateError) as raised:
        _compile("fn main() { let x: Strng = 0; }")
    assert "unknown type `Strng`" in str(raised.value)
    assert raised.value.suggestions == ["String"]


def test_a_misspelled_declared_type_gets_a_hint() -> None:
    with pytest.raises(TranslateError) as raised:
        _compile("struct Point { x: i64 }\nfn main() { let p: Piont = 0; }")
    assert raised.value.suggestions == ["Point"]


def test_an_unknown_type_far_from_anything_is_left_to_the_lane() -> None:
    # The lane erases unknown annotations, so refusing an arbitrary external
    # type would be a semantic change. Only a near miss is diagnosed.
    _compile("fn main() { let x: Weird = 0; }")


def test_a_method_typo_on_a_user_struct_is_refused() -> None:
    """A declared method is vocabulary too, not only container methods.

    `p.norn()` passed `check` and died in CPython with a bare AttributeError.
    The impl block already lists `norm`, so the same bounded hint rule applies.
    """
    source = (
        "struct Point { x: i64 }\n"
        "impl Point { fn norm(self) -> i64 { self.x } }\n"
        "fn main() -> i64 {\n"
        "    let p = Point { x: 3 };\n"
        "    p.norn()\n"
        "}"
    )
    with pytest.raises(TranslateError) as raised:
        _compile(source)
    assert "`Point` has no method `norn`" in str(raised.value)
    assert raised.value.suggestions == ["norm"]


def test_a_real_user_struct_method_still_lowers() -> None:
    source = (
        "struct Point { x: i64 }\n"
        "impl Point { fn norm(self) -> i64 { self.x } }\n"
        "fn main() -> i64 {\n"
        "    let p = Point { x: 3 };\n"
        "    p.norm()\n"
        "}"
    )
    assert _compile(source) is None
