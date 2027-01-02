"""Focused tests for the newly added stdlib helpers (math, str_utils, algo)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_stdlib import _extra_module_ns


def _ns(tmp_path: Path, module: str):
    return _extra_module_ns(tmp_path, module)


# --- math new helpers ---
def test_math_new_helpers_edge(tmp_path: Path):
    ns = _ns(tmp_path, "math")
    assert ns["min3_i64"](1, 2, 3) == 1
    assert ns["min3_i64"](-5, -1, -9) == -9
    assert ns["max3_i64"](1, 2, 3) == 3
    assert ns["clamp_min_i64"](5, 10) == 10
    assert ns["clamp_max_i64"](5, 3) == 3
    assert ns["saturating_add_i64"](9223372036854775807, 1) == 9223372036854775807
    assert ns["saturating_add_i64"](-9223372036854775808, -1) == -9223372036854775808
    assert ns["saturating_sub_i64"](-9223372036854775808, 1) == -9223372036854775808
    assert ns["gcd3"](12, 18, 24) == 6
    assert ns["lcm3"](2, 3, 4) == 12
    assert ns["pow_i64"](2, 10) == 1024
    assert ns["pow_i64"](2, 0) == 1
    assert ns["pow_i64"](2, -1) == 0
    assert ns["ceil_f64"](1.2) == 2.0
    assert ns["ceil_f64"](-1.2) == -1.0
    assert ns["floor_f64"](1.9) == 1.0
    assert ns["floor_f64"](-1.9) == -2.0
    assert ns["round_f64"](1.4) == 1.0
    assert ns["round_f64"](1.6) == 2.0
    assert ns["trunc_f64"](1.9) == 1.0
    assert ns["trunc_f64"](-1.9) == -1.0
    assert abs(ns["hypot_f64"](3.0, 4.0) - 5.0) < 1e-9
    assert ns["is_negative"](-1) is True
    assert ns["is_negative"](0) is False
    assert ns["is_positive"](2) is True
    assert ns["sign_f64"](-3.0) == -1.0
    assert ns["sign_f64"](0.0) == 0.0
    assert ns["bit_count_i64"](7) == 3
    assert ns["bit_count_i64"](0) == 0
    assert ns["trailing_zeros_i64"](8) == 3
    assert ns["trailing_zeros_i64"](0) == 64
    assert ns["leading_zeros_i64"](1) == 63
    assert ns["leading_zeros_i64"](0) == 64
    assert abs(ns["ln_f64"](1.0)) < 1e-9
    assert abs(ns["log10_f64"](100.0) - 2.0) < 1e-9
    assert abs(ns["log2_f64"](8.0) - 3.0) < 1e-9
    assert abs(ns["pow_f64"](2.0, 3.0) - 8.0) < 1e-9
    assert abs(ns["sin_f64"](0.0)) < 1e-9
    assert abs(ns["cos_f64"](0.0) - 1.0) < 1e-9
    assert abs(ns["tan_f64"](0.0)) < 1e-9
    assert ns["min_f643"](1.0, 2.0, 3.0) == 1.0
    assert ns["max_f643"](1.0, 2.0, 3.0) == 3.0
    assert abs(ns["cbrt_f64"](8.0) - 2.0) < 1e-6
    assert ns["is_finite_f64"](1.0) is True
    assert ns["i64_to_f64"](5) == 5.0
    assert ns["f64_to_i64"](5.9) == 5
    assert ns["bool_to_i64"](True) == 1
    assert ns["i64_to_bool"](0) is False
    assert ns["i64_to_bool"](3) is True
    assert ns["is_zero"](0) is True
    assert ns["is_one"](1) is True
    assert ns["saturating_mul_i64"](1000000, 1000000) != 0


def test_str_utils_new_helpers_edge(tmp_path: Path):
    ns = _ns(tmp_path, "str_utils")
    assert ns["remove_suffix"]("hello", "lo") == "hel"
    assert ns["remove_suffix"]("hello", "x") == "hello"
    assert ns["ensure_prefix"]("bar", "foo") == "foobar"
    assert ns["ensure_prefix"]("foobar", "foo") == "foobar"
    assert ns["ensure_suffix"]("foo", "bar") == "foobar"
    assert ns["ensure_suffix"]("foobar", "bar") == "foobar"
    assert ns["collapse_whitespace"]("a   b\tc") == "a b c"
    assert ns["trim_quotes"]('"hi"') == "hi"
    assert ns["trim_quotes"]("'hi'") == "hi"
    assert ns["trim_quotes"]("hi") == "hi"
    assert ns["title_case"]("hello world") == "Hello World"
    assert ns["swap_case"]("Ab") == "aB"
    assert ns["byte_count"]("hi") == 2
    assert ns["split_lines"]("a\nb") == ["a", "b"]
    assert ns["normalize_spaces"]("  a  b  ") == "a b"
    assert ns["is_blank"]("   ") is True
    assert ns["is_blank"]("x") is False
    assert ns["ensure_not_empty"]("", "x") == "x"
    assert ns["ensure_not_empty"]("y", "x") == "y"
    assert ns["reverse_words"]("a b c") == "c b a"
    assert ns["to_snake_case"]("HelloWorld") == "hello_world"
    assert ns["to_upper_snake"]("HelloWorld") == "HELLO_WORLD"
    assert ns["count_char"]("banana", "a") == 3
    assert ns["has_upper"]("aB") is True
    assert ns["has_upper"]("ab") is False
    assert ns["has_lower"]("aB") is True
    assert ns["has_lower"]("AB") is False
    assert ns["has_digit_str"]("a1") is True
    assert ns["has_digit_str"]("ab") is False
    assert ns["strip_prefix"]("foobar", "foo") == "bar"
    assert ns["strip_suffix"]("foobar", "bar") == "foo"
    assert ns["split_at"]("abcde", 2) == ("ab", "cde")
    assert ns["repeat_char"]("a", 3) == "aaa"
    assert ns["is_whitespace_text"]("   ") is True
    assert ns["is_whitespace_text"]("a ") is False
    assert ns["count_occurrences_str"]("banana", "an") == 2


def test_algo_new_helpers_edge(tmp_path: Path):
    ns = _ns(tmp_path, "algo")
    assert ns["all_positive"]([1, 2, 3]) is True
    assert ns["all_positive"]([1, -2]) is False
    assert ns["all_positive"]([]) is True
    assert ns["all_negative"]([-1, -2]) is True
    assert ns["all_negative"]([1]) is False
    assert ns["count_positive"]([1, -2, 3]) == 2
    assert ns["count_negative"]([1, -2, -3]) == 2
    assert ns["running_min"]([3, 1, 2]) == [3, 1, 1]
    assert ns["running_sum"]([1, 2, 3]) == [1, 3, 6]
    assert ns["sort_descending"]([1, 3, 2]) == [3, 2, 1]
    assert ns["flatten_vecs"]([[1, 2], [3]]) == [1, 2, 3]
    assert ns["frequencies"]([1, 2, 1]) == [(1, 2), (2, 1)]
    assert ns["max_pair"]([1, 2], [3, 1]) == [3, 2]
    assert ns["min_pair"]([1, 2], [3, 1]) == [1, 1]
    assert ns["count_if_positive_prefix"]([1, 2, -1, 3]) == 2
    assert ns["range_vec"](0, 5, 1) == [0, 1, 2, 3, 4]
    assert ns["range_vec"](5, 0, -1) == [5, 4, 3, 2, 1]
    assert ns["iota"](4) == [0, 1, 2, 3]
    assert ns["fill_vec"](3, 7) == [7, 7, 7]
    assert ns["concat_vecs"]([1, 2], [3, 4]) == [1, 2, 3, 4]
    assert ns["prefix_sum"]([1, 2, 3]) == [1, 3, 6]
    assert ns["suffix_sum"]([1, 2, 3]) == [6, 5, 3]
    assert ns["unique_count"]([1, 1, 2]) == 2
    assert ns["zip_product"]([2, 3], [4, 5]) == [8, 15]
    assert ns["windows_sum"]([1, 2, 3, 4], 2) == [3, 5, 7]
    assert ns["chunk"]([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]
    assert ns["all_equal"]([2, 2, 2]) is True
    assert ns["all_equal"]([]) is True
    assert ns["partition"]([5, 1, 4, 2], 3) == ([1, 2], [5, 4])


def test_math_bitwise_and_trig_edge(tmp_path: Path):
    ns = _ns(tmp_path, "math")
    assert ns["bit_count_i64"](0) == 0
    assert ns["bit_count_i64"](-1) >= 0
    assert ns["trailing_zeros_i64"](1) == 0
    assert ns["leading_zeros_i64"](-1) >= 0
    assert ns["saturating_mul_i64"](0, 5) == 0
    assert ns["min_f643"](1.0, 2.0, 0.5) == 0.5
    assert ns["max_f643"](1.0, 2.0, 0.5) == 2.0
    assert ns["is_finite_f64"](float("nan") if False else 1.0) is True


def test_str_utils_unicode_edge(tmp_path: Path):
    ns = _ns(tmp_path, "str_utils")
    assert ns["char_count"]("héllo") == 5
    assert ns["byte_count"]("héllo") >= 5
    assert ns["is_whitespace_text"]("") is True
    assert ns["split_at"]("abc", 10) == ("abc", "")
    assert ns["split_at"]("abc", -5) == ("", "abc")
    assert ns["trim_quotes"]('""') == ""
    assert ns["ensure_not_empty"]("", "") == ""


def test_algo_edge_empty(tmp_path: Path):
    ns = _ns(tmp_path, "algo")
    assert ns["concat_vecs"]([], []) == []
    assert ns["prefix_sum"]([]) == []
    assert ns["suffix_sum"]([]) == []
    assert ns["running_min"]([]) == []
    assert ns["flatten_vecs"]([]) == []
    assert ns["max_pair"]([], [1]) == []
    assert ns["min_pair"]([], [1]) == []
    assert ns["windows_sum"]([], 2) == []
    assert ns["chunk"]([], 2) == []
    assert ns["frequencies"]([]) == []
    assert ns["sort_descending"]([]) == []
    assert ns["running_sum"]([]) == []


def test_gap_batch_math_str_algo(tmp_path: Path):
    math = _ns(tmp_path, "math")
    assert math["is_square_i64"](0) is True
    assert math["is_square_i64"](16) is True
    assert math["is_square_i64"](15) is False
    assert math["is_square_i64"](-4) is False
    assert math["abs_diff_f64"](1.5, 4.0) == 2.5
    assert math["abs_diff_f64"](4.0, 1.5) == 2.5
    assert abs(math["log_base_f64"](8.0, 2.0) - 3.0) < 1e-9
    assert math["log_base_f64"](8.0, 1.0) == 0.0
    assert math["log_base_f64"](-1.0, 2.0) == 0.0
    assert math["f64_to_i64_ceil"](1.2) == 2
    assert math["f64_to_i64_ceil"](-1.2) == -1
    assert math["f64_to_i64_ceil"](2.0) == 2

    st = _ns(tmp_path, "str_utils")
    assert st["starts_with_ignore_case"]("Hello", "he") is True
    assert st["starts_with_ignore_case"]("Hello", "lo") is False
    assert st["ends_with_ignore_case"]("Hello", "LO") is True
    assert st["ends_with_ignore_case"]("Hello", "he") is False
    assert st["contains_ignore_case"]("Hello", "ELL") is True
    assert st["contains_ignore_case"]("Hello", "xyz") is False
    assert st["is_alnum_text"]("a1B") is True
    assert st["is_alnum_text"]("a-1") is False
    assert st["is_alnum_text"]("") is False

    algo = _ns(tmp_path, "algo")
    assert algo["second_max"]([1, 3, 2]).unwrap() == 2
    assert algo["second_max"]([5, 5, 1]).unwrap() == 1
    assert algo["second_max"]([5, 5]).is_none()
    assert algo["second_max"]([7]).is_none()
    assert algo["second_max"]([]).is_none()
    assert algo["all_in_range"]([1, 5, 3], 1, 5) is True
    assert algo["all_in_range"]([1, 6], 1, 5) is False
    assert algo["all_in_range"]([], 1, 5) is True


def test_gap_batch_safe_items(tmp_path: Path):
    st = _ns(tmp_path, "str_utils")
    assert st["char_at"]("héé", 1) == "é"
    assert st["char_at"]("abc", 0) == "a"
    assert st["char_at"]("abc", -1) == ""
    assert st["char_at"]("abc", 3) == ""
    assert st["char_at"]("", 0) == ""

    algo = _ns(tmp_path, "algo")
    less = lambda a, b: a < b
    greater = lambda a, b: a > b
    assert algo["sort_with"]([3, 1, 2], less) == [1, 2, 3]
    assert algo["sort_with"]([3, 1, 2], greater) == [3, 2, 1]
    assert algo["sort_with"]([], less) == []

    coll = _ns(tmp_path, "collections")
    left = coll["SetI64"]([])
    left.insert(1)
    left.insert(2)
    right = coll["SetI64"]([])
    right.insert(2)
    right.insert(3)
    assert left.union_with(right).to_vec() == [1, 2, 3]
    assert left.intersect(right).to_vec() == [2]
    assert left.difference(right).to_vec() == [1]
    assert left.difference(coll["SetI64"]([])).to_vec() == [1, 2]

    url = _ns(tmp_path, "url")
    assert url["url_build_query"]([["a b", "c&d"], ["x", "1"]]) == "a%20b=c%26d&x=1"
    assert url["url_build_query"]([]) == ""
    assert url["url_build"]("https://x.test/", "/p", [["a", "1"]]) == "https://x.test/p?a=1"
    assert url["url_build"]("https://x.test", "", []) == "https://x.test"

    rnd = _ns(tmp_path, "random")
    rng = rnd["seed_rng"](42)
    u = rng.uniform_f64()
    assert 0.0 <= u < 1.0
    g = rng.gauss_f64()
    assert isinstance(g, float)
    assert rng.gauss_f64() != g
    assert 5 <= rng.range_i64(5, 6) < 6
    rng2 = rnd["seed_rng"](42)
    assert rng2.uniform_f64() == u

    it = _ns(tmp_path, "iter")
    assert it["collect_vec"]([1, 2, 3]) == [1, 2, 3]
    assert it["chunks_of"]([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]
    assert it["chunks_of"]([1, 2], 0) == []
    assert it["group_consecutive"]([1, 1, 2, 2, 2, 1]) == [[1, 1], [2, 2, 2], [1]]
    assert it["group_consecutive"]([]) == []


def test_gap_batch_safe_parity_items(tmp_path: Path):
    st = _ns(tmp_path, "str_utils")
    assert st["grapheme_count"]("abc") == 3
    assert st["grapheme_count"]("e\u0301") == 1
    assert st["grapheme_count"]("\U0001f469\u200d\U0001f469") == 1
    assert st["grapheme_count"]("\U0001f1fa\U0001f1f8") == 1
    assert st["grapheme_count"]("") == 0
    assert st["first_grapheme"]("e\u0301x") == "e\u0301"
    assert st["first_grapheme"]("") == ""
    assert st["graphemes"]("e\u0301ab") == ["e\u0301", "a", "b"]
    assert st["graphemes"]("") == []

    js = _ns(tmp_path, "json_text")
    values = js["parse_many"]("{\"a\": 1}\n[2, 3]\ntrue").unwrap()
    assert len(values) == 3
    assert js["as_i64"](js["get"](values[0], "a").unwrap()).unwrap() == 1
    assert js["stringify"](values[1]) == "[2,3]"
    assert js["parse_many"]("   ").unwrap() == []
    assert js["parse_many"]("1 nope").is_err()
    pair = js["parse_at"]("  {\"a\":1} tail", 0).unwrap()
    assert pair[1] == 9
    assert js["stringify"](pair[0]) == "{\"a\":1}"
    assert js["parse_at"]("1", -1).is_err()
    assert js["parse_at"]("1", 2).is_err()
    assert js["parse_at"]("", 0).is_err()

    np = _ns(tmp_path, "numpy")
    row = np["from_slice"]([1.0, 2.0, 3.0])
    col = np["from_vec"]([10.0, 20.0], 2, 1).unwrap()
    summed = col.add_broadcast(row).unwrap()
    assert summed.to_vec() == [11.0, 12.0, 13.0, 21.0, 22.0, 23.0]
    assert col.sub_broadcast(row).unwrap().to_vec() == [9.0, 8.0, 7.0, 19.0, 18.0, 17.0]
    assert col.mul_broadcast(row).unwrap().to_vec() == [10.0, 20.0, 30.0, 20.0, 40.0, 60.0]
    assert col.div_broadcast(row).unwrap().to_vec() == [10.0, 5.0, 10.0 / 3.0, 20.0, 10.0, 20.0 / 3.0]
    assert np["ones"](2, 2).add_broadcast(row).is_err()
    zero = np["zeros"](2, 1)
    assert col.div_broadcast(zero).is_err()

