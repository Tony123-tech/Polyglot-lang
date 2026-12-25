"""Tests for ``std:re``, a regular-expression engine written in Polyglot.

Nothing here compares against Python's ``re``: the point of the module is that
it does not use it, so the assertions are the engine's own contract — where a
match starts, what each group holds, what ``split`` leaves behind, which
patterns are refused at compile time, and that a pattern which can match the
empty string forever stops at the step budget instead of hanging.

Every call goes through the compiled module, so these tests also pin the
public surface: ``compile``, ``compile_with_budget``, ``Regex`` and ``Match``
with the spellings the docs promise.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backends.python.translator import _Option, compile_rust
from compiler.core.include_expander import load_program

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def re_module(tmp_path_factory) -> dict:
    work = tmp_path_factory.mktemp("re")
    program = work / "probe.poly"
    program.write_text(
        'include!("std:re");\nfn main() -> i64 { 0 }\n', encoding="utf-8"
    )
    return compile_rust(load_program(program))


@pytest.fixture(scope="module")
def pattern(re_module):
    def build(source: str):
        result = re_module["compile"](source)
        assert result.is_ok(), f"{source!r} should compile, got {result}"
        return result.unwrap()

    return build


def match(pattern, source: str, text: str):
    """The anchored match, as an ``Option``."""
    return pattern(source).re_match(text).unwrap()


def hit(pattern, source: str, text: str):
    """The anchored match, unwrapped: a match must exist."""
    found = match(pattern, source, text)
    assert found.is_some(), f"{source!r} should match {text!r}"
    return found.unwrap()


def search(pattern, source: str, text: str):
    return pattern(source).re_search(text).unwrap()


def compile_error(re_module, source: str) -> str:
    result = re_module["compile"](source)
    assert result.is_err(), f"{source!r} should be refused, got {result}"
    return str(result.unwrap_err())


# -- literals, concatenation, alternation ---------------------------------


def test_literal_is_anchored_for_re_match(pattern):
    assert hit(pattern, "abc", "abc").length() == 3
    assert match(pattern, "abc", "xabc").is_none()


def test_re_search_finds_the_leftmost_match(pattern):
    found = search(pattern, "abc", "xxabc").unwrap()
    assert (found.start(), found.end()) == (2, 5)
    assert found.text("xxabc") == "abc"


def test_alternation_binds_looser_than_concatenation(pattern):
    assert hit(pattern, "ab|cd", "ab").text("ab") == "ab"
    assert hit(pattern, "ab|cd", "cd").text("cd") == "cd"
    assert match(pattern, "ab|cd", "ad").is_none()


def test_alternation_is_ordered_and_leftmost_wins(pattern):
    # `a|ab` on "ab" takes the first branch at position 0, so the match is "a";
    # a longer branch does not win by being longer.
    assert hit(pattern, "a|ab", "ab").length() == 1


# -- repetition -----------------------------------------------------------


def test_star_is_greedy_and_matches_empty(pattern):
    assert hit(pattern, "a*", "aaa").length() == 3
    assert hit(pattern, "a*", "b").length() == 0
    assert hit(pattern, "a*", "").length() == 0


def test_star_backtracks_to_let_the_rest_match(pattern):
    assert hit(pattern, "a+a", "aaa").length() == 3


def test_plus_needs_at_least_one(pattern):
    assert match(pattern, "a+", "b").is_none()
    assert hit(pattern, "a+", "aa").length() == 2


def test_question_makes_one_optional(pattern):
    assert hit(pattern, "ab?c", "ac").length() == 2
    assert hit(pattern, "ab?c", "abc").length() == 3


def test_repetition_applies_to_a_group(pattern):
    assert hit(pattern, "(ab)*", "ababx").length() == 4
    assert hit(pattern, "(ab)+", "abab").length() == 4


# -- groups ---------------------------------------------------------------


def test_groups_report_bounds_and_text(pattern):
    sized = pattern("(a)(b(c))")
    found = hit(pattern, "(a)(b(c))", "abc")
    assert sized.group_count() == 3
    assert found.group(0, "abc").unwrap() == "abc"
    assert found.group(1, "abc").unwrap() == "a"
    assert found.group(2, "abc").unwrap() == "c"
    assert found.group(3, "abc").unwrap() == "bc"
    assert (found.group_start(3), found.group_end(3)) == (1, 3)
    assert found.text("abc") == "abc"


def test_a_group_that_did_not_participate_is_none(pattern):
    found = hit(pattern, "(a)|(b)", "b")
    assert found.group(1, "b").is_none()
    assert found.group_start(1) == -1
    assert found.group_end(1) == -1
    assert found.group(2, "b").unwrap() == "b"


def test_a_group_index_past_the_last_group_is_none(pattern):
    found = hit(pattern, "(a)", "a")
    assert found.group(4, "a").is_none()
    assert found.group_start(4) == -1


def test_group_count_of_a_flat_pattern_is_zero(pattern):
    assert pattern("abc").group_count() == 0


# -- every character ------------------------------------------------------


def test_dot_matches_one_scalar_including_a_newline(pattern):
    assert hit(pattern, "a.c", "abc").length() == 3
    assert hit(pattern, "a.c", "a\nc").length() == 3
    assert match(pattern, "a.c", "ac").is_none()


def test_dot_counts_characters_not_bytes(pattern):
    found = search(pattern, ".", "日本").unwrap()
    assert (found.start(), found.end()) == (0, 1)
    assert found.text("日本") == "日"
    assert hit(pattern, "..", "日本").text("日本") == "日本"


# -- escapes --------------------------------------------------------------


def test_escapes_reach_the_metacharacters(pattern):
    assert hit(pattern, r"\(a\)", "(a)").text("(a)") == "(a)"
    assert hit(pattern, r"a\.c", "a.c").text("a.c") == "a.c"
    assert match(pattern, r"a\.c", "abc").is_none()
    # A backslash escapes a backslash, so `a\\b` is the three characters a, \ and b.
    assert hit(pattern, r"a\\b", "a\\b").length() == 3
    assert hit(pattern, r"\*\?\+", "*?+").length() == 3


def test_escaping_a_plain_character_is_refused(re_module):
    message = compile_error(re_module, r"\z")
    assert message.startswith("compile:")
    assert "\\z" in message


def test_a_trailing_backslash_is_refused(re_module):
    assert compile_error(re_module, "\\").startswith("compile:")


# -- refusal --------------------------------------------------------------


def test_an_unclosed_group_is_refused(re_module):
    assert "parenthesis" in compile_error(re_module, "(ab")


def test_an_unopened_group_is_refused(re_module):
    assert compile_error(re_module, "ab)").startswith("compile:")


def test_a_repetition_with_nothing_to_repeat_is_refused(re_module):
    for source in ("*a", "+a", "?a"):
        assert "nothing to repeat" in compile_error(re_module, source)


def test_a_group_closed_by_the_end_of_the_pattern_is_refused(re_module):
    assert compile_error(re_module, "(a|b").startswith("compile:")


# -- the empty pattern ----------------------------------------------------


def test_the_empty_pattern_matches_empty_at_zero(pattern):
    found = hit(pattern, "", "abc")
    assert (found.start(), found.end(), found.length()) == (0, 0, 0)
    assert hit(pattern, "", "").length() == 0


# -- scanning -------------------------------------------------------------


def test_find_all_returns_every_non_overlapping_match(pattern):
    found = pattern("a|b").find_all("abc").unwrap()
    assert [item.text("abc") for item in found] == ["a", "b"]


def test_find_all_steps_over_zero_width_matches(pattern):
    # `a*` can match empty everywhere, so the scan advances one character at a
    # time instead of matching at the same place forever.
    found = pattern("a*").find_all("ba").unwrap()
    assert [(item.start(), item.end()) for item in found] == [(0, 0), (1, 2), (2, 2)]


def test_find_all_on_a_subject_without_a_match_is_empty(pattern):
    assert pattern("z+").find_all("abc").unwrap() == []


# -- split ----------------------------------------------------------------


def test_split_cuts_on_every_match(pattern):
    assert pattern(",").split("a,b,,c", _Option.none()).unwrap() == ["a", "b", "", "c"]


def test_split_limit_counts_cuts(pattern):
    assert pattern(",").split("a,b,c,d", _Option.some(2)).unwrap() == ["a", "b", "c,d"]
    assert pattern(",").split("a,b,c", _Option.some(0)).unwrap() == ["a,b,c"]


def test_split_accepts_a_pattern_with_trailing_space(pattern):
    assert pattern(", *").split("a, b,c", _Option.none()).unwrap() == ["a", "b", "c"]


def test_split_without_a_match_keeps_the_text_whole(pattern):
    assert pattern(",").split("abc", _Option.none()).unwrap() == ["abc"]


def test_a_negative_split_limit_is_refused(pattern):
    result = pattern(",").split("a,b", _Option.some(-1))
    assert result.is_err()
    assert str(result.unwrap_err()).startswith("invalid:")


# -- substitution ---------------------------------------------------------


def test_sub_first_replaces_only_the_first_match(pattern):
    assert pattern("(b)(c)").sub_first("bc bc", "_").unwrap() == "_ bc"


def test_sub_first_expands_group_references(pattern):
    assert pattern("(b)(c)").sub_first("abcd", "[$2$1]").unwrap() == "a[cb]d"
    assert pattern("(b)(c)").sub_first("abcd", "<$0>").unwrap() == "a<bc>d"


def test_a_reference_past_the_last_group_stays_literal(pattern):
    assert pattern("(b)(c)").sub_first("abcd", "<$9>").unwrap() == "a<$9>d"


def test_a_dollar_with_no_digit_stays_literal(pattern):
    assert pattern("(b)(c)").sub_first("abcd", "x$").unwrap() == "ax$d"


def test_sub_first_without_a_match_returns_the_text(pattern):
    assert pattern("(b)(c)").sub_first("xyz", "_").unwrap() == "xyz"


def test_sub_all_replaces_every_match_including_a_gap(pattern):
    assert pattern("(b)(c)").sub_all("bca bc", "<$0>").unwrap() == "<bc>a <bc>"
    # The scan must not stop at the first position that fails: after "bc" comes
    # "X", and the second "bc" still has to be replaced.
    assert pattern("(b)(c)").sub_all("bcXbc", "_").unwrap() == "_X_"


# -- the step budget ------------------------------------------------------


def test_a_pattern_that_can_loop_on_empty_hits_the_budget(re_module):
    # `(a*)*` can repeat a zero-width body forever; the budget turns that into
    # a reported failure rather than a hang.
    engine = re_module["compile_with_budget"]("(a*)*", 20000).unwrap()
    result = engine.re_search("b")
    assert result.is_err()
    assert str(result.unwrap_err()).startswith("runtime:")


def test_the_budget_has_a_floor(re_module):
    result = re_module["compile_with_budget"]("a", 999)
    assert result.is_err()
    assert str(result.unwrap_err()).startswith("invalid:")


def test_a_small_budget_still_runs_a_short_pattern(re_module):
    engine = re_module["compile_with_budget"]("(ab)+", 20000).unwrap()
    assert engine.re_match("abab").unwrap().unwrap().length() == 4


# -- is_match -------------------------------------------------------------


def test_is_match_answers_without_a_match_object(pattern):
    assert pattern("a+").is_match("baa").unwrap() is True
    assert pattern("a+").is_match("bbb").unwrap() is False
    assert pattern("abc").is_match("xxabc").unwrap() is True
