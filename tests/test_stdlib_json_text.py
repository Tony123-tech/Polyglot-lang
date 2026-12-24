"""Tests for ``std:json_text``, the strict RFC 8259 reader and writer."""

from __future__ import annotations

from pathlib import Path

import pytest

from backends.python.translator import compile_rust
from compiler.core.include_expander import load_program

ROOT = Path(__file__).resolve().parent.parent
STDLIB = ROOT / "stdlib"
JSON_TEXT_SOURCE = STDLIB / "json_text.poly"

PUBLIC_FUNCTIONS = (
    "parse",
    "stringify",
    "get",
    "at",
    "keys",
    "value_name",
    "is_null",
    "as_bool",
    "as_text",
    "as_i64",
    "as_f64",
)


@pytest.fixture(scope="module")
def ns(tmp_path_factory):
    work = tmp_path_factory.mktemp("json_text")
    program = work / "probe.poly"
    program.write_text(
        'include!("std:json_text");\nfn main() -> i64 { 0 }\n', encoding="utf-8"
    )
    return compile_rust(load_program(program))


def _parse_ok(ns, source: str):
    result = ns["parse"](source)
    assert result.is_ok(), result.unwrap_err()
    return result.unwrap()


def _parse_err(ns, source: str) -> str:
    result = ns["parse"](source)
    assert result.is_err(), f"expected a parse error for {source!r}"
    return result.unwrap_err()


def _some(option):
    assert option.is_some(), "expected Some"
    return option.unwrap()


def _none(option) -> None:
    assert option.is_none(), "expected None"


def test_source_and_public_functions_exist(ns) -> None:
    assert JSON_TEXT_SOURCE.read_text(encoding="utf-8").startswith("// std:json_text")
    for name in PUBLIC_FUNCTIONS:
        assert callable(ns[name]), name


def test_parse_and_stringify_round_trip(ns) -> None:
    source = '{"name":"polyglot","tags":["compiler","json"],"n":3,"ok":true,"x":null}'
    value = _parse_ok(ns, source)
    assert ns["stringify"](value) == source
    assert ns["value_name"](value) == "object"
    assert ns["keys"](value) == ["name", "tags", "n", "ok", "x"]


def test_stringify_keeps_number_source_text(ns) -> None:
    for raw in ("1e3", "1E-2", "1000", "-0.50", "12345678901234567890"):
        value = _parse_ok(ns, raw)
        assert ns["stringify"](value) == raw


def test_stringify_escapes_special_characters(ns) -> None:
    escaped = r'"a\nb\tc\"d\\e\/f\bg\fh\ri"'
    value = _parse_ok(ns, escaped)
    assert ns["as_text"](value).unwrap() == 'a\nb\tc"d\\e/f\bg\fh\ri'
    assert ns["stringify"](value) == r'"a\nb\tc\"d\\e/f\bg\fh\ri"'

    control = _parse_ok(ns, r'"\u0001\u0008\u000c\u000a\u000d\u0009"')
    assert ns["stringify"](control) == r'"\u0001\b\f\n\r\t"'


def test_as_i64_reads_integers_and_rejects_other_numbers(ns) -> None:
    for raw, expected in (
        ("0", 0),
        ("42", 42),
        ("-7", -7),
        ("9223372036854775807", 9223372036854775807),
        ("-9223372036854775808", -9223372036854775808),
    ):
        assert _some(ns["as_i64"](_parse_ok(ns, raw))) == expected

    for raw in (
        "3.0",
        "1e3",
        "9223372036854775808",
        "-9223372036854775809",
    ):
        _none(ns["as_i64"](_parse_ok(ns, raw)))

    for raw in ('"7"', "true", "null", "[7]", '{"a":7}'):
        _none(ns["as_i64"](_parse_ok(ns, raw)))


def test_as_f64_reads_numbers(ns) -> None:
    for raw, expected in (
        ("1.5", 1.5),
        ("-2.25", -2.25),
        ("42", 42.0),
        ("1e3", 1000.0),
    ):
        assert _some(ns["as_f64"](_parse_ok(ns, raw))) == expected
    assert _some(ns["as_f64"](_parse_ok(ns, "1E-2"))) == pytest.approx(0.01)
    for raw in ('"1.5"', "true", "null", "[1.5]"):
        _none(ns["as_f64"](_parse_ok(ns, raw)))


def test_at_reads_array_indices(ns) -> None:
    value = _parse_ok(ns, '[[10,20],{"a":30}]')
    first = _some(ns["at"](value, 0))
    assert ns["stringify"](_some(ns["at"](first, 1))) == "20"
    assert ns["stringify"](_some(ns["at"](value, 1))) == '{"a":30}'
    _none(ns["at"](value, -1))
    _none(ns["at"](value, 2))
    _none(ns["at"](_parse_ok(ns, '{"a":1}'), 0))
    for raw in ("null", "true", '"x"', "1"):
        _none(ns["at"](_parse_ok(ns, raw), 0))


def test_get_reads_object_keys(ns) -> None:
    value = _parse_ok(ns, '{"outer":{"inner":5},"text":"x"}')
    inner = _some(ns["get"](value, "outer"))
    assert _some(ns["as_i64"](_some(ns["get"](inner, "inner")))) == 5
    assert _some(ns["as_text"](_some(ns["get"](value, "text")))) == "x"
    _none(ns["get"](value, "missing"))
    _none(ns["get"](_parse_ok(ns, "[1,2]"), "0"))
    for raw in ("null", "true", '"x"', "1"):
        _none(ns["get"](_parse_ok(ns, raw), "a"))


def test_duplicate_keys_are_kept_and_get_returns_the_first(ns) -> None:
    value = _parse_ok(ns, '{"a":1,"b":2,"a":3}')
    assert ns["keys"](value) == ["a", "b", "a"]
    assert _some(ns["as_i64"](_some(ns["get"](value, "a")))) == 1
    assert ns["stringify"](value) == '{"a":1,"b":2,"a":3}'


def test_unicode_escapes_are_decoded(ns) -> None:
    assert _some(ns["as_text"](_parse_ok(ns, r'"\u00e9"'))) == "\u00e9"
    assert _some(ns["as_text"](_parse_ok(ns, r'"\u4e16\u754c"'))) == "\u4e16\u754c"
    mixed = _parse_ok(ns, r'"caf\u00e9 \u0041"')
    assert _some(ns["as_text"](mixed)) == "caf\u00e9 A"
    assert ns["stringify"](mixed) == '"caf\u00e9 A"'


def test_surrogate_pairs_are_decoded(ns) -> None:
    pair = _parse_ok(ns, r'"\uD83D\uDE00"')
    assert _some(ns["as_text"](pair)) == "\U0001f600"
    around = _parse_ok(ns, r'"a\uD83D\uDE00b"')
    assert _some(ns["as_text"](around)) == "a\U0001f600b"
    assert ns["stringify"](pair) == '"\U0001f600"'


@pytest.mark.parametrize(
    "source",
    [
        r'"\uD800"',
        r'"\uDC00"',
        r'"\uD800\u0041"',
        r'"\uD800x"',
        r'"\uD83D"',
        r'"\u12"',
        r'"\u12G4"',
    ],
)
def test_bad_unicode_escapes_and_lone_surrogates_are_refused(ns, source: str) -> None:
    _parse_err(ns, source)


@pytest.mark.parametrize(
    "source",
    [
        "[1,2,]",
        '{"a":1,}',
        "[1,,2]",
        '{"a":1,,"b":2}',
    ],
)
def test_trailing_and_empty_commas_are_refused(ns, source: str) -> None:
    message = _parse_err(ns, source)
    assert (
        "trailing comma" in message
        or "expected a value" in message
        or "object key must be a string" in message
    )


@pytest.mark.parametrize(
    ("source", "fragment"),
    [
        ("01", "leading zero"),
        ("+1", "expected a value"),
        (".5", "expected a value"),
        ("1.", "fraction needs at least one digit"),
        ("NaN", "expected a value"),
        ("Infinity", "expected a value"),
        ('{"a":1} extra', "trailing text"),
        ('"unterminated', "unterminated string"),
        ('"a\nb"', "control character"),
        (r'"\x"', "unknown escape"),
        ('{"a" 1}', "expected `:`"),
        ("[1,2", "not closed"),
        ('{"a":1', "not closed"),
        ("tru", "expected `true`"),
        ("", "expected a value"),
    ],
)
def test_malformed_json_is_refused(ns, source: str, fragment: str) -> None:
    message = _parse_err(ns, source)
    assert fragment in message, message


def test_whitespace_around_a_value_is_accepted(ns) -> None:
    value = _parse_ok(ns, ' \t\r\n{"a": [1, 2]}\n ')
    assert ns["stringify"](value) == '{"a":[1,2]}'


def test_nesting_limit_allows_64_levels_and_refuses_65(ns) -> None:
    ok_array = "[" * 64 + "]" * 64
    assert ns["parse"](ok_array).is_ok()

    bad_array = "[" * 65 + "]" * 65
    error = _parse_err(ns, bad_array)
    assert "nesting deeper than 64 levels" in error

    ok_object = '{"a":' * 64 + "1" + "}" * 64
    assert ns["parse"](ok_object).is_ok()

    bad_object = '{"a":' * 65 + "1" + "}" * 65
    error = _parse_err(ns, bad_object)
    assert "nesting deeper than 64 levels" in error
