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


def test_posix_classes_inside_character_class(pattern, re_module):
    assert not match(pattern, "[[:digit:]]+", "abc").is_some()
    found = hit(pattern, "[[:digit:]]+", "123")
    assert found.length() == 3
    assert hit(pattern, "[[:alpha:]]+", "Abc").length() == 3
    assert hit(pattern, "[[:alpha:]]+", "a1").length() == 1
    assert hit(pattern, "[[:alnum:]_]+", "a_1").length() == 3
    assert hit(pattern, "[[:upper:]]+", "ABC").length() == 3
    assert hit(pattern, "[[:lower:]]+", "abc").length() == 3
    assert hit(pattern, "[[:xdigit:]]+", "0aF").length() == 3
    assert hit(pattern, "[[:space:]]+", " \t\n").length() == 3
    assert hit(pattern, "[[:punct:]]+", "!@#").length() == 3
    assert hit(pattern, "[[:word:]]+", "a_1").length() == 3
    assert match(pattern, "[^[:digit:]]+", "abc").is_some()
    assert match(pattern, "[[:digit:]a]+", "1a").is_some()
    error = compile_error(re_module, "[[:bogus:]]")
    assert "unknown POSIX class" in error
    assert "unterminated POSIX" in compile_error(re_module, "[[:alpha]")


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
    # Numbering is by opening paren, as it is everywhere else: the outer
    # `(b(c))` is group 2 and the inner `(c)` is group 3. Until v0.4 the number
    # was handed out when a group closed, which had these two the wrong way
    # round and a nested group stealing the outer one's slot.
    sized = pattern("(a)(b(c))")
    found = hit(pattern, "(a)(b(c))", "abc")
    assert sized.group_count() == 3
    assert found.group(0, "abc").unwrap() == "abc"
    assert found.group(1, "abc").unwrap() == "a"
    assert found.group(2, "abc").unwrap() == "bc"
    assert found.group(3, "abc").unwrap() == "c"
    assert (found.group_start(3), found.group_end(3)) == (2, 3)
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


def test_find_all_on_the_empty_pattern_covers_every_position(pattern):
    # The empty pattern matches a zero-width slice at every position, including
    # the position past the last character, so a scan never skips a spot.
    found = pattern("").find_all("abc").unwrap()
    assert [(item.start(), item.end()) for item in found] == [
        (0, 0),
        (1, 1),
        (2, 2),
        (3, 3),
    ]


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


# -- character classes ----------------------------------------------------


def test_a_class_matches_any_of_its_characters(pattern):
    assert hit(pattern, "[abc]+", "cab").length() == 3
    assert match(pattern, "[abc]+", "xyz").is_none()


def test_a_class_range_is_inclusive(pattern):
    assert hit(pattern, "[a-z]+", "abc123").text("abc123") == "abc"
    sized = pattern("[0-9]+")
    assert sized.find_all("a12b345").unwrap().__len__() == 2


def test_a_class_can_hold_several_ranges(pattern):
    assert hit(pattern, "[a-c0-9_]+", "ab9_").length() == 4
    assert match(pattern, "[a-c0-9_]+", "-").is_none()


def test_a_negated_class_matches_everything_else(pattern):
    assert search(pattern, "[^0-9]+", "12ab34").unwrap().text("12ab34") == "ab"
    # A negated class rejects the newline the way any other character is
    # rejected only when it is listed; here it is not a digit, so it matches.
    assert hit(pattern, "[^0-9]", "\n").length() == 1


def test_a_class_sees_one_character_not_a_string(pattern):
    assert hit(pattern, "[abc]", "b").length() == 1


def test_a_dash_at_the_edge_of_a_class_is_a_literal(pattern):
    assert hit(pattern, "[a-]", "-").length() == 1
    assert hit(pattern, "[a-]", "a").length() == 1
    assert match(pattern, "[a-]", "b").is_none()


def test_a_class_may_escape_its_own_brackets(pattern):
    assert hit(pattern, r"[\]]", "]").length() == 1
    assert hit(pattern, r"[\[]", "[").length() == 1


def test_a_class_with_a_quantifier_repeats_as_a_whole(pattern):
    assert hit(pattern, "[0-9][0-9]*", "42").length() == 2
    assert hit(pattern, "([ab])+c", "abc").length() == 3


def test_an_unterminated_class_is_refused(re_module):
    assert "unterminated" in compile_error(re_module, "[abc")


def test_an_empty_class_is_refused(re_module):
    assert "empty character class" in compile_error(re_module, "[]")


def test_a_backwards_class_range_is_refused(re_module):
    assert "backwards" in compile_error(re_module, "[z-a]")


def test_a_stray_closing_bracket_is_refused(re_module):
    assert "without a matching" in compile_error(re_module, "a]b")


# -- anchors --------------------------------------------------------------


def test_a_caret_ties_the_match_to_the_start(pattern):
    assert hit(pattern, "^abc", "abc").length() == 3
    assert search(pattern, "^abc", "xabc").is_none()


def test_a_dollar_ties_the_match_to_the_end(pattern):
    assert hit(pattern, "abc$", "abc").length() == 3
    assert search(pattern, "abc$", "abcx").is_none()
    assert search(pattern, "^abc$", "abc").is_some()
    assert search(pattern, "^abc$", "abcd").is_none()


def test_end_of_subject_means_after_a_trailing_newline_too(pattern):
    # `$` without the multiline flag is the end of the subject, so a subject
    # ending in a newline does not match `abc$` — the newline is the last
    # character. Python lets `$` match before a final newline; this engine does
    # not, and the difference is on purpose: `$` means one thing everywhere.
    assert search(pattern, "abc$", "abc\n").is_none()


def test_an_anchor_in_the_middle_can_never_match(pattern):
    assert search(pattern, "a^b", "ab").is_none()


def test_an_anchor_cannot_be_repeated(re_module):
    assert "anchor cannot be repeated" in compile_error(re_module, "^*")


# -- lazy repetition ------------------------------------------------------


def test_a_lazy_star_takes_as_little_as_it_can(pattern):
    assert hit(pattern, "a.*?b", "a1b2b").text("a1b2b") == "a1b"
    assert hit(pattern, "a.*b", "a1b2b").text("a1b2b") == "a1b2b"


def test_a_lazy_plus_takes_one_repetition_first(pattern):
    assert hit(pattern, "a+?", "aaa").length() == 1


def test_a_lazy_question_prefers_the_empty_branch(pattern):
    assert hit(pattern, "ab??", "ab").text("ab") == "a"
    assert hit(pattern, "ab?c", "abc").text("abc") == "abc"


def test_a_lazy_repetition_still_backtracks(pattern):
    # `a.*?b` has to keep consuming until a `b` appears; laziness is a
    # preference, not a refusal to match.
    assert hit(pattern, "a.*?b", "axxxb").text("axxxb") == "axxxb"


# -- flags ----------------------------------------------------------------


def test_case_insensitive_matches_either_case(pattern, re_module):
    engine = re_module["compile_with_flags"](
        "abc", re_module["flag_case_insensitive"]()
    )
    assert engine.unwrap().is_match("ABC").unwrap() is True
    assert engine.unwrap().is_match("AbC").unwrap() is True
    assert pattern("abc").is_match("ABC").unwrap() is False


def test_case_insensitive_folds_a_class(pattern, re_module):
    engine = re_module["compile_with_flags"](
        "[a-z]+", re_module["flag_case_insensitive"]()
    )
    assert engine.unwrap().find_all("ABC").unwrap()[0].text("ABC") == "ABC"


def test_multiline_lets_anchors_sit_on_a_line_boundary(re_module):
    flags = re_module["flag_multiline"]()
    engine = re_module["compile_with_flags"]("^b$", flags).unwrap()
    assert engine.is_match("a\nb\nc").unwrap() is True
    strict = re_module["compile"]("^b$").unwrap()
    assert strict.is_match("a\nb\nc").unwrap() is False


def test_an_unknown_flag_bit_is_refused(re_module):
    result = re_module["compile_with_flags"]("a", 8)
    assert result.is_err()
    assert str(result.unwrap_err()).startswith("invalid:")


def test_a_negative_flag_word_is_refused(re_module):
    result = re_module["compile_with_flags"]("a", -1)
    assert result.is_err()
    assert str(result.unwrap_err()).startswith("invalid:")


def test_the_flag_word_survives_compilation(re_module):
    flags = re_module["flag_case_insensitive"]()
    engine = re_module["compile_with_flags"]("a", flags).unwrap()
    assert engine.flags() == flags


# -- escape and is_valid --------------------------------------------------


def test_escape_turns_text_into_a_literal_pattern(re_module, pattern):
    escaped = re_module["escape"]("a.b(c)[d]^$\\")
    assert escaped == "a\\.b\\(c\\)\\[d\\]\\^\\$\\\\"
    engine = pattern(escaped)
    assert engine.is_match("a.b(c)[d]^$\\").unwrap() is True
    assert engine.is_match("axb").unwrap() is False


def test_escape_leaves_ordinary_text_alone(re_module):
    # Letters, digits, spaces and a comma are not syntax, so they pass through.
    assert re_module["escape"]("abc123 ,") == "abc123 ,"
    # `-` only means "range" inside a class, but it is escaped anyway: the
    # round trip has to hold wherever the text is pasted, including a class.
    assert re_module["escape"]("a-b") == "a\\-b"


def test_is_valid_answers_without_an_engine(re_module):
    assert re_module["is_valid"]("(a|b)+") is True
    assert re_module["is_valid"]("(a") is False
    assert re_module["is_valid"]("[z-a]") is False


# -- find, groups, describe ----------------------------------------------


def test_find_is_re_search_under_its_usual_name(pattern):
    found = pattern("b+").find("abbc").unwrap()
    assert found.unwrap().text("abbc") == "bb"
    assert pattern("z").find("abc").unwrap().is_none()


def test_groups_returns_every_capture_at_once(pattern):
    found = hit(pattern, "(a)(b)?", "a")
    groups = found.groups("a")
    assert len(groups) == 2
    assert groups[0].unwrap() == "a"
    assert groups[1].is_none()


def test_describe_names_what_matched_and_where(pattern):
    found = hit(pattern, "(a)(b)", "ab")
    assert found.describe("ab") == "match 'ab' at 0..2, 2 groups"
    assert hit(pattern, "ab", "ab").describe("ab") == "match 'ab' at 0..2"


# -- split_n, find_iter, sub with a count --------------------------------


def test_split_n_is_split_with_a_number(pattern):
    assert pattern(",").split_n("a,b,c", 1).unwrap() == ["a", "b,c"]
    assert pattern(",").split_n("a,b,c", 0).unwrap() == ["a,b,c"]
    assert pattern(",").split_n("a,b,c", -1).is_err()


def test_find_iter_reports_positions_without_groups(pattern):
    assert pattern("a|b").find_iter("abc").unwrap() == [(0, 1), (1, 2)]
    assert pattern("z").find_iter("abc").unwrap() == []


def test_sub_with_a_count_stops_after_that_many(pattern):
    assert pattern("a").sub("aaaa", "x", _Option.some(2)).unwrap() == "xxaa"
    assert pattern("a").sub("aaaa", "x", _Option.some(0)).unwrap() == "aaaa"
    assert pattern("a").sub("aaaa", "x", _Option.none()).unwrap() == "xxxx"
    assert pattern("a").sub("aaaa", "x", _Option.some(-1)).is_err()


def test_sub_first_and_sub_all_still_agree_with_sub(pattern):
    assert (
        pattern("a").sub_first("aa", "x").unwrap()
        == pattern("a").sub("aa", "x", _Option.some(1)).unwrap()
    )
    assert (
        pattern("a").sub_all("aa", "x").unwrap()
        == pattern("a").sub("aa", "x", _Option.none()).unwrap()
    )


# -- pattern and debug_dump ----------------------------------------------


def test_pattern_answers_what_was_compiled(pattern):
    assert pattern("(a|b)+c").pattern() == "(a|b)+c"


def test_an_empty_node_emits_no_instruction(pattern):
    # `()` matches nothing and consumes nothing, so it must not cost a jump:
    # the program is save, save, match and nothing else.
    dump = pattern("()").debug_dump()
    assert "jump" not in dump
    assert dump == (
        "0: save 0 -> 1\n1: save 2 -> 2\n2: save 3 -> 3\n3: save 1 -> 4\n4: match"
    )


def test_debug_dump_shows_the_program(pattern):
    dump = pattern("a|b").debug_dump()
    assert "0: save 0 -> 1" in dump
    assert "split" in dump
    assert "char 'a'" in dump
    assert "match" in dump


def test_debug_dump_shows_a_class(pattern):
    dump = pattern("[a-c0-9]").debug_dump()
    assert "class [a-c0-9]" in dump


# -- the budget covers the whole operation -------------------------------


def test_the_budget_is_spent_per_operation_not_per_position(re_module):
    # `(a*)*` on "b" burns the whole budget at position 0; scanning a longer
    # subject must not multiply that by its length, it must stop at the first
    # position that runs out.
    engine = re_module["compile_with_budget"]("(a*)*", 20000).unwrap()
    result = engine.find_all("b" * 40)
    assert result.is_err()
    assert str(result.unwrap_err()).startswith("runtime:")


def test_a_long_subject_scans_without_hitting_the_budget(pattern):
    subject = "z" * 400
    assert pattern("q").find_all(subject).unwrap() == []
    assert pattern("z+").find_all(subject).unwrap()[0].length() == 400


def test_find_still_means_string_find_and_a_struct_find(tmp_path):
    """`Regex::find` must not steal `String::find` or a struct's own `find`.

    The reference lane lowers every `x.find(y)` to one helper, because an
    untyped receiver (`let r = re::compile(..).unwrap()`) carries no type at
    translation time. The helper therefore answers `str` itself and hands any
    other receiver back to the method the program wrote; both directions are
    pinned here, in a module that also includes `std:re`.
    """
    program = tmp_path / "find.poly"
    program.write_text(
        'include!("std:re");\n'
        "\n"
        "struct Shelf {\n"
        "    at: i64,\n"
        "}\n"
        "\n"
        "impl Shelf {\n"
        "    fn find(&self, delta: i64) -> i64 {\n"
        "        return self.at + delta;\n"
        "    }\n"
        "}\n"
        "\n"
        "fn main() -> i64 {\n"
        '    let text = "hello world".to_string();\n'
        '    let at = text.find("world").unwrap();\n'
        "    let shelf = Shelf { at: 40 };\n"
        "    let shifted = shelf.find(2);\n"
        '    let engine = re::compile("o".to_string()).unwrap();\n'
        "    let found = engine.find(text).unwrap();\n"
        "    return at + shifted + found.unwrap().start();\n"
        "}\n",
        encoding="utf-8",
    )
    module = compile_rust(load_program(program))
    assert module["main"]() == 6 + 42 + 4


def test_a_long_substitution_keeps_every_group(pattern):
    """A 2,000-match replacement on a 4,000-character subject.

    Slicing and replacement used to grow one character at a time, which copies
    the whole prefix per step; this size would have crawled. The assertion is
    the text, not the clock, so the test pins correctness at a scale where the
    old shape was quadratic.
    """
    text = "ab" * 1000
    out = pattern("a(b)").sub(text, "<$1>", _Option.none()).unwrap()
    assert out == "<b>" * 1000
    assert len(out) == 3000


# -- named groups, non-capturing groups -----------------------------------


def found(pattern, source: str, text: str):
    """The first search result, fully unwrapped: a match must exist."""
    answer = search(pattern, source, text)
    assert answer.is_some(), f"{source!r} should search {text!r}"
    return answer.unwrap()


def absent(pattern, source: str, text: str) -> bool:
    """Whether the pattern finds nothing in the text."""
    return not search(pattern, source, text).is_some()


def test_a_named_group_is_reachable_by_its_name(pattern):
    compiled = pattern(r"(?P<year>\d\d\d\d)-(?P<month>\d\d)")
    assert compiled.group_count() == 2
    assert compiled.group_names() == ["year", "month"]
    assert compiled.group_index("year") == 1
    assert compiled.group_index("month") == 2
    taken = found(pattern, r"(?P<year>\d\d\d\d)-(\d\d)", "2026-12")
    assert taken.group(1, "2026-12") == _Option.some("2026")
    assert taken.group(2, "2026-12") == _Option.some("12")


def test_a_name_that_is_not_there_is_an_argument_error(pattern):
    compiled = pattern("(?P<year>2026)")
    assert compiled.group_index("month") == -1
    result = compiled.group_by_name("month", "2026")
    assert result.is_err()
    assert str(result.unwrap_err()).startswith("invalid: no group is named month")


def test_a_named_group_answers_its_text_by_name(pattern):
    compiled = pattern(r"(?P<year>\d\d\d\d)-(?P<month>\d\d)")
    assert compiled.group_by_name("month", "on 2026-12 ok").unwrap().unwrap() == "12"
    assert not compiled.group_by_name("year", "nothing here").unwrap().is_some()


def test_two_groups_cannot_share_a_name(re_module):
    message = compile_error(re_module, r"(?P<x>a)(?P<x>b)")
    assert message == "compile: the group name x is used twice"


def test_a_non_capturing_group_takes_no_slot(pattern):
    compiled = pattern("(?:ab)+")
    assert compiled.group_count() == 0
    assert found(pattern, "(?:ab)+", "abab").end() == 4
    taken = found(pattern, "(a)(?:b)(c)", "abc")
    assert taken.group_count() == 2
    assert taken.group(2, "abc") == _Option.some("c")


def test_a_non_capturing_group_still_scopes_a_repetition(pattern):
    assert found(pattern, "(?:ab)*", "abab").end() == 4
    assert not absent(pattern, "^(?:ab)*$", "ababab")
    assert absent(pattern, "^(?:ab)*$", "aba")


def test_lookaround_is_supported_since_v05(pattern):
    # v0.3 refused every `(?` extension but `(?:` and `(?P<`; v0.5 implements
    # the four assertions, so the old refusal no longer describes the engine.
    assert hit(pattern, r"(?=a)a", "a").end() == 1


# -- shorthand classes ----------------------------------------------------


def test_a_shorthand_matches_the_class_it_names(pattern):
    assert found(pattern, r"\d+", "abc123").start() == 3
    assert found(pattern, r"\w+", "-- a_1 --").start() == 3
    assert found(pattern, r"\s", "a b").start() == 1
    assert absent(pattern, r"\d", "abc")
    assert absent(pattern, r"\w", "  !  ")


def test_a_negated_shorthand_is_the_complement(pattern):
    assert found(pattern, r"\D", "12a").start() == 2
    assert found(pattern, r"\W", "ab cd").start() == 2
    assert found(pattern, r"\S", "  a").start() == 2
    assert absent(pattern, r"\D", "123")


def test_a_shorthand_joins_a_class(pattern):
    both = found(pattern, r"[\d_]+", "x 12_3")
    assert both.start() == 2
    assert both.end() == 6
    assert found(pattern, r"[a\s]+", "zz  ").end() == 4


def test_a_negated_shorthand_inside_a_class_flips_it(pattern):
    assert found(pattern, r"[\D]", "1a").start() == 1
    assert found(pattern, r"[^\d]", "12a").start() == 2
    assert absent(pattern, r"[\D]", "123")


def test_a_negated_shorthand_mixes_with_nothing(re_module):
    message = compile_error(re_module, r"[\D_]")
    assert message == "compile: a negated shorthand cannot be combined inside a class"


def test_a_shorthand_inside_a_class_keeps_its_width(pattern):
    assert found(pattern, r"[\w]+,", "hi,").end() == 3


# -- the x flag -----------------------------------------------------------


def test_the_x_flag_ignores_layout(re_module, pattern):
    flags = re_module["flag_ignore_whitespace"]()
    compiled = re_module["compile_with_flags"]("  a b \n c  ", flags).unwrap()
    assert compiled.flags() == flags
    taken = compiled.re_search("abc").unwrap().unwrap()
    assert taken.start() == 0
    assert taken.end() == 3
    assert not absent(pattern, "a b", "a b")


def test_the_x_flag_keeps_a_space_inside_a_class(re_module):
    flags = re_module["flag_ignore_whitespace"]()
    compiled = re_module["compile_with_flags"]("[a ]+", flags).unwrap()
    assert compiled.re_search("  ").unwrap().unwrap().end() == 2


def test_a_comment_runs_to_the_end_of_the_line(re_module):
    flags = re_module["flag_ignore_whitespace"]()
    compiled = re_module["compile_with_flags"](
        "a  # the a\n b # the b\n", flags
    ).unwrap()
    assert compiled.re_search("ab").unwrap().unwrap().end() == 2
    assert not compiled.re_search("a b").unwrap().is_some()


def test_the_x_flag_does_not_touch_the_other_flags(re_module):
    flags = re_module["flag_ignore_whitespace"]() + re_module["flag_case_insensitive"]()
    compiled = re_module["compile_with_flags"]("A B", flags).unwrap()
    assert compiled.re_search("ab").unwrap().is_some()


# -- errors, counts and the pieces of a split -----------------------------


def test_error_kind_names_the_class_of_failure(re_module):
    kinds = re_module["error_kind"]
    assert kinds(compile_error(re_module, "(")) == "compile"
    assert kinds(re_module["compile_with"]("a", 99, 2000000).unwrap_err()) == "invalid"
    assert kinds(re_module["compile_with"]("a", 0, 5).unwrap_err()) == "invalid"
    assert kinds("something else") == ""


def test_running_out_of_budget_is_a_runtime_error(pattern):
    result = pattern("(a*)*").find("b" * 4)
    assert result.is_err()
    assert str(result.unwrap_err()).startswith("runtime: ")


def test_sub_n_stops_after_that_many(pattern):
    assert pattern("a").sub_n("aaaa", "X", 2).unwrap() == "XXaa"
    assert pattern("a").sub_n("aaaa", "X", 0).unwrap() == "aaaa"
    assert pattern("a").sub_n("aaaa", "X", 9).unwrap() == "XXXX"


def test_sub_n_refuses_a_negative_count(pattern):
    result = pattern("a").sub_n("aaaa", "X", -1)
    assert result.is_err()
    assert str(result.unwrap_err()).startswith("invalid: the replacement count")


def test_split_keep_keeps_each_separator(pattern):
    parts = pattern("-").split_keep_n("a-b-c", 5).unwrap()
    assert parts == ["a", "-", "b", "-", "c"]
    assert "".join(parts) == "a-b-c"


def test_split_keep_with_a_limit_leaves_the_tail_whole(pattern):
    assert pattern("-").split_keep_n("a-b-c", 1).unwrap() == ["a", "-", "b-c"]


def test_split_keep_without_a_match_is_the_whole_text(pattern):
    assert pattern("-").split_keep_n("abc", 5).unwrap() == ["abc"]


def test_split_keep_refuses_a_negative_limit(pattern):
    result = pattern("-").split_keep_n("a", -1)
    assert result.is_err()
    assert str(result.unwrap_err()).startswith("invalid: the split limit")


# -- the cache ------------------------------------------------------------


def test_the_cache_compiles_a_pattern_once(re_module):
    cache = re_module["ReCache"].new()
    first = cache.compile("a+").unwrap()
    second = cache.compile("a+").unwrap()
    assert cache.count() == 1
    assert cache.misses() == 1
    assert cache.hits() == 1
    assert first.re_search("xa").unwrap().is_some()
    assert second.re_search("aa").unwrap().is_some()


def test_the_cache_keeps_flags_apart(re_module):
    cache = re_module["ReCache"].new()
    plain = cache.compile("a").unwrap()
    upper = cache.compile_with("a", re_module["flag_case_insensitive"]()).unwrap()
    assert cache.count() == 2
    assert upper.re_search("A").unwrap().is_some()
    assert not plain.re_search("A").unwrap().is_some()


def test_the_cache_does_not_remember_a_failure(re_module):
    cache = re_module["ReCache"].new()
    assert cache.compile("(").is_err()
    assert cache.count() == 0
    assert cache.misses() == 0
    assert cache.compile("a").is_ok()
    assert cache.count() == 1


def test_a_cached_engine_can_be_handed_back_again(re_module):
    cache = re_module["ReCache"].new()
    cache.compile("b+").unwrap()
    assert cache.get("b+").unwrap().re_search("ab").unwrap().is_some()
    assert not cache.get("c+").is_some()
    cache.forget()
    assert cache.count() == 0
    assert not cache.get("b+").is_some()


# -- trace and the literal prefix -----------------------------------------


def test_trace_shows_the_steps_that_matched(pattern):
    lines = pattern("ab").trace("xab").unwrap()
    assert lines[0] == "start 0"
    assert lines[1].startswith("pc 0 op 4")
    assert lines[-1] == "matched 1..3"
    assert "pc 2 op 1 sp 2" in lines


def test_trace_says_so_when_nothing_matches(pattern):
    lines = pattern("zz").trace("ab").unwrap()
    assert lines[-1] == "no match"
    assert lines.count("start 0") == 1
    assert lines.count("start 2") == 1


def test_the_prefix_is_the_literal_every_match_starts_with(pattern):
    assert pattern("needle").prefix() == "needle"
    assert pattern("(?:ab)c").prefix() == "abc"
    assert pattern("[a-z]+z").prefix() == ""
    assert pattern("a*").prefix() == ""
    assert pattern("^abc").prefix() == ""
    assert pattern("a.c").prefix() == "a"


def test_the_prefix_folds_with_the_case_insensitive_flag(re_module):
    flags = re_module["flag_case_insensitive"]()
    compiled = re_module["compile_with_flags"]("AB", flags).unwrap()
    assert compiled.prefix() == "ab"
    assert compiled.re_search("xab").unwrap().unwrap().start() == 1


def test_a_literal_prefix_skips_positions_that_cannot_match(pattern):
    text = "x" * 2000 + "needle"
    assert pattern("needle").re_search(text).unwrap().unwrap().start() == 2000
    assert absent(pattern, "needle", "y" * 2000)
    assert pattern("needle").re_search("needleneedle").unwrap().unwrap().start() == 0


def test_a_prefix_that_cannot_fit_is_not_tried(pattern):
    assert absent(pattern, "needle", "needl")


# -- counted repetition ---------------------------------------------------


def test_a_counted_repetition_repeats_exactly(pattern):
    assert hit(pattern, "a{3}", "aaaa").length() == 3
    assert hit(pattern, "a{2}", "aa").length() == 2
    assert absent(pattern, "a{3}", "aa")


def test_a_counted_repetition_takes_the_longest_within_the_bound(pattern):
    assert hit(pattern, "a{2,4}", "aaaaa").length() == 4
    assert hit(pattern, "a{2,4}", "aaa").length() == 3
    assert hit(pattern, "a{2,4}", "aa").length() == 2
    assert absent(pattern, "a{2,4}", "a")


def test_a_counted_repetition_may_be_unbounded(pattern):
    assert hit(pattern, "a{2,}", "aaaaa").length() == 5
    assert hit(pattern, "a{3,}", "aaaaa").length() == 5
    # `{2,}` is two copies and then `*`, so it accepts exactly two.
    assert hit(pattern, r"x\s{2,}y", "x  y").length() == 4
    assert absent(pattern, r"x\s{2,}y", "x y")


def test_a_zero_bound_matches_the_empty_string(pattern):
    assert hit(pattern, "a{0}", "b").length() == 0
    assert hit(pattern, "a{0,0}", "b").length() == 0
    assert hit(pattern, "a{0,2}b", "aab").end() == 3
    assert hit(pattern, "a{0,2}b", "b").end() == 1


def test_a_counted_repetition_can_be_lazy(pattern):
    # Fewest copies that let the rest match: `a{2,4}?b` stops at two `a`s
    # whenever a `b` follows them.
    assert hit(pattern, "a{2,4}?b", "aab").end() == 3
    assert hit(pattern, "a{2,4}?b", "aaab").end() == 4
    assert hit(pattern, "a{2,4}b", "aaab").end() == 4


def test_a_counted_repetition_applies_to_a_group(pattern):
    twice = hit(pattern, "(ab){2}", "ababab")
    assert twice.length() == 4
    taken = found(pattern, r"(\d{2}:){2}\d{2}", "at 12:34:56")
    assert taken.group_count() == 1
    assert taken.group(1, "at 12:34:56").unwrap() == "34:"


def test_a_counted_repetition_of_an_anchor_is_refused(re_module):
    message = compile_error(re_module, "^{2}")
    assert message == "compile: an anchor cannot be repeated"


def test_a_counted_repetition_with_nothing_to_repeat_is_refused(re_module):
    message = compile_error(re_module, "{3}")
    assert message == "compile: a repetition has nothing to repeat"


def test_a_backwards_counted_repetition_is_refused(re_module):
    assert (
        compile_error(re_module, "a{3,2}")
        == "compile: the repetition {3,2} is backwards"
    )


def test_an_enormous_count_is_refused_rather_than_unrolled(re_module):
    message = compile_error(re_module, "a{1001}")
    assert "above 1000" in message


def test_an_unmatched_brace_stays_a_literal(pattern):
    assert hit(pattern, "a{b}", "a{b}").end() == 4
    assert found(pattern, "a{", "xa{").length() == 2


def test_a_counted_repetition_keeps_the_capture_of_its_last_turn(pattern):
    last = hit(pattern, "(ab){2}", "abab")
    assert last.group(1, "abab").unwrap() == "ab"


# -- backreferences -------------------------------------------------------


def test_a_backreference_must_repeat_the_same_text(pattern):
    # `hit` is anchored at position 0, so a leading filler char needs `found`.
    assert found(pattern, r"(a)\1", "xaay").end() == 3
    assert absent(pattern, r"(a)\1", "xaby")
    assert found(pattern, r"(a|b)\1", "xbb").end() == 3
    assert absent(pattern, r"(a|b)\1", "xab")


def test_a_backreference_counts_from_the_opening_paren(pattern):
    assert hit(pattern, r"(a)(b)\2\1", "abba").end() == 4
    assert absent(pattern, r"(a)(b)\2\1", "abab")


def test_a_backreference_may_be_repeated(pattern):
    assert hit(pattern, r"(a)\1{2}", "aaa").end() == 3
    assert absent(pattern, r"(a)\1{2}", "aa")


def test_a_group_that_did_not_take_part_cannot_be_compared(pattern):
    # Not "matches an empty string": `(a)?\1` must not match "a", because the
    # group never captured anything to compare against.
    assert absent(pattern, r"(a)?\1", "a")
    assert hit(pattern, r"(a)?\1", "aa").end() == 2


def test_a_named_backreference_reads_the_name_table(pattern):
    assert hit(pattern, r"(?P<w>ab)(?P=w)", "abab").end() == 4
    assert absent(pattern, r"(?P<w>ab)(?P=w)", "abba")


def test_a_backreference_folds_with_the_case_insensitive_flag(re_module):
    flags = re_module["flag_case_insensitive"]()
    compiled = re_module["compile_with_flags"](r"(?P<w>ab)(?P=w)", flags).unwrap()
    assert compiled.re_search("abAB").unwrap().is_some()
    assert not compiled.re_search("abAC").unwrap().is_some()


def test_a_backreference_to_a_group_that_is_not_closed_is_refused(re_module):
    assert compile_error(re_module, r"(a)\2") == (
        "compile: " + chr(92) + "2 refers to a group that is not closed yet"
    )


def test_a_named_backreference_to_an_unknown_name_is_refused(re_module):
    message = compile_error(re_module, "(?P=year)")
    assert message == "compile: (?P=year) names a group that is not closed yet"


def test_a_backreference_shows_in_the_debug_dump(pattern):
    dump = pattern(r"(a)\1").debug_dump()
    assert "backref 1 ->" in dump


def test_a_backreference_works_through_find_all_and_sub(pattern):
    spans = [
        (m.start(), m.end()) for m in pattern(r"(a)\1").find_all("aa b aa").unwrap()
    ]
    assert spans == [(0, 2), (5, 7)]
    assert pattern(r"(a)\1").sub_all("aa b aa", "X").unwrap() == "X b X"


def test_nested_groups_are_numbered_by_opening_paren(pattern):
    # The defect this pins: the number used to be handed out when a group
    # closed, so `(a(b))` numbered the inner group first.
    found = hit(pattern, "(a(b))", "ab")
    assert found.group(1, "ab").unwrap() == "ab"
    assert found.group(2, "ab").unwrap() == "b"
    assert found.group_start(1) == 0
    assert found.group_start(2) == 1


# -- lookaround -----------------------------------------------------------


def test_a_lookahead_checks_without_consuming(pattern):
    # "Isaac " is all the pattern consumes; the assertion only says the next
    # word must be "Asimov".
    taken = found(pattern, r"Isaac (?=Asimov)", "Isaac Asimov")
    assert (taken.start(), taken.end()) == (0, 6)
    assert absent(pattern, r"Isaac (?=Asimov)", "Isaac Newton")


def test_a_negative_lookahead_excludes_what_it_names(pattern):
    assert found(pattern, r"Isaac (?!Asimov)", "Isaac Newton").end() == 6
    assert absent(pattern, r"Isaac (?!Asimov)", "Isaac Asimov")


def test_a_lookahead_at_the_end_of_a_pattern_is_a_trailing_test(pattern):
    assert hit(pattern, "a(?=b)", "ab").end() == 1
    assert absent(pattern, "a(?=b)", "ac")


def test_a_capture_inside_a_lookahead_is_kept(pattern):
    taken = found(pattern, r"(?=(a))\w", "abc")
    assert (taken.start(), taken.end()) == (0, 1)
    assert taken.group(1, "abc").unwrap() == "a"


def test_a_lookahead_can_be_nested(pattern):
    assert hit(pattern, r"(?=(?=a))a", "a").end() == 1
    assert absent(pattern, r"(?=(?=b))a", "a")


def test_a_lookahead_folds_with_the_case_insensitive_flag(re_module):
    flags = re_module["flag_case_insensitive"]()
    compiled = re_module["compile_with_flags"](r"(?=(AB))ab", flags).unwrap()
    hit_here = compiled.re_search("ab").unwrap().unwrap()
    assert hit_here.group(1, "ab").unwrap() == "ab"


def test_a_lookbehind_reads_what_came_before(pattern):
    taken = found(pattern, r"(?<=-)\w+", "spam-egg")
    assert (taken.start(), taken.end(), taken.text("spam-egg")) == (5, 8, "egg")


def test_a_lookbehind_cannot_match_at_the_start(pattern):
    assert absent(pattern, r"(?<=a)b", "b")
    # The negative form is the useful one there: nothing before the start means
    # nothing to contradict.
    assert hit(pattern, r"(?<!a)b", "b").end() == 1


def test_a_lookbehind_may_alternate_at_one_width(pattern):
    assert found(pattern, r"(?<=ab|cd)e", "xxcde").end() == 5
    assert absent(pattern, r"(?<=ab|cd)e", "xxce")


def test_a_lookbehind_requires_a_fixed_width(re_module):
    assert (
        compile_error(re_module, r"(?<=a+)b")
        == "compile: lookbehind requires a fixed width"
    )
    assert (
        compile_error(re_module, r"(?<=a{2,3})b")
        == "compile: lookbehind requires a fixed width"
    )
    # One exact count is fixed, so it is allowed.
    assert (
        found(
            lambda source: re_module["compile"](source).unwrap(), r"(?<=a{2})b", "aab"
        ).end()
        == 3
    )


def test_a_lookbehind_may_capture(pattern):
    taken = found(pattern, r"(?<=(a)(b))c", "abc")
    assert (taken.start(), taken.end()) == (2, 3)
    assert taken.group(1, "abc").unwrap() == "a"
    assert taken.group(2, "abc").unwrap() == "b"


def test_a_lookbehind_and_a_lookahead_meet_in_the_middle(pattern):
    taken = found(pattern, r"(?<=ab)c(?=d)", "abcd")
    assert (taken.start(), taken.end()) == (2, 3)
    assert absent(pattern, r"(?<=ab)c(?=d)", "abce")


def test_a_zero_width_lookbehind_checks_the_current_position(pattern):
    assert hit(pattern, r"x(?<=x)", "x").end() == 1
    assert absent(pattern, r"x(?<=y)", "x")


# -- word boundaries ------------------------------------------------------


def test_a_word_boundary_is_a_position_not_a_character(pattern):
    taken = found(pattern, r"\bfoo\b", "a foo b")
    assert (taken.start(), taken.end()) == (2, 5)
    assert absent(pattern, r"\bfoo\b", "xfoo")
    assert absent(pattern, r"\bfoo\b", "foox")


def test_a_non_boundary_is_the_inverse(pattern):
    assert found(pattern, r"\Bfoo\B", "xfooy").end() == 4
    assert absent(pattern, r"\Bfoo\B", "a foo b")


def test_a_boundary_counts_digits_and_underscore_as_word(pattern):
    assert found(pattern, r"\b1a\b", "x 1a").start() == 2
    assert found(pattern, r"\b_a\b", "_a").start() == 0
    # A space is not a word character on either side, so there is no boundary
    # between two spaces.
    assert absent(pattern, r"\B \B", "a b")


def test_a_boundary_works_at_both_ends_of_the_subject(pattern):
    taken = found(pattern, r"\bw\b", " w ")
    assert (taken.start(), taken.end()) == (1, 2)


# -- comments -------------------------------------------------------------


def test_a_comment_produces_no_instruction(pattern):
    assert hit(pattern, r"a(?#ignored)b", "ab").end() == 2
    assert "sub " not in pattern(r"a(?#ignored)b").debug_dump()


def test_a_comment_may_hold_spaces_and_brackets(pattern):
    assert hit(pattern, r"a(?# ( [ )b", "ab").end() == 2


def test_an_unterminated_comment_is_refused(re_module):
    assert (
        compile_error(re_module, r"a(?#never closed")
        == "compile: (?# needs a closing )"
    )


# -- refusals -------------------------------------------------------------


def test_an_unknown_paren_extension_names_what_is_supported(re_module):
    message = compile_error(re_module, r"(?i)a")
    assert "(?=" in message
    assert "(?<=" in message
    assert "(?#" in message


def test_a_paren_group_marker_opens_only_the_listed_forms(re_module):
    assert (
        compile_error(re_module, r"(?<x)a") == "compile: (?< opens only (?<= and (?<!"
    )


def test_a_lone_paren_question_needs_a_sigil(re_module):
    assert compile_error(re_module, "(?") == "compile: (? needs a sigil after it"


def test_an_unbalanced_lookahead_is_refused(re_module):
    assert compile_error(re_module, r"(?=a") == "compile: unbalanced parenthesis"


# -- the new instructions through the surface -----------------------------


def test_find_all_reports_every_zero_width_position(pattern):
    spans = [(m.start(), m.end()) for m in pattern(r"(?=a)").find_all("aa").unwrap()]
    assert spans == [(0, 0), (1, 1)]


def test_sub_replaces_only_what_the_pattern_consumed(pattern):
    assert pattern(r"a(?=b)").sub_all("ab ab", "X").unwrap() == "Xb Xb"


def test_split_keeps_a_lookbehind_out_of_the_pieces(pattern):
    assert pattern(r"(?<=,)").split("a,b", None).unwrap() == ["a,", "b"]


def test_debug_dump_prints_an_assertion_body(pattern):
    dump = pattern(r"(?=ab)c").debug_dump()
    assert "lookahead sub 0" in dump
    assert "-- sub 0 --" in dump
    assert "sub0.0: char 'a'" in dump


def test_the_prefix_scan_stops_at_an_assertion(pattern):
    # A lookahead constrains the position but consumes nothing, so the engine
    # cannot promise the match starts with the literal text after it.
    assert pattern(r"(?=a)ab").prefix() == ""
    assert pattern(r"a(?=b)").prefix() == "a"
