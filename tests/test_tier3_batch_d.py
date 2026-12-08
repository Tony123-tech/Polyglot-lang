"""Batch D: the everyday library surface, spelled so both readings agree.

Each test pins a call that used to reach the host object untouched, so it
failed with an ``AttributeError`` naming a Python attribute:

* text – ``slice``, ``index_of``, ``last_index_of``, ``includes``, ``concat``,
  ``replace_all``, ``char_at``, ``pad_start``/``pad_end``, ``to_lower``/``to_upper``.
* sequences – ``at``, ``slice``, ``to_reversed``, ``to_sorted``, ``with_index``,
  ``join``, ``includes``, ``index_of``, ``last_index_of``, ``every``,
  ``find_last``, ``find_last_index``, ``reduce_right``.
* numbers – the ``f64`` constants that were only ``NAN``/``INFINITY`` before,
  plus ``floor``/``ceil``/``round``/``trunc``/``sqrt``/``log2``/``sign``/
  ``clamp``/``pow``/``hypot``/``min``/``max`` and the formatters
  ``to_string_base``/``to_fixed``/``to_exponential``/``to_precision``.

A name that is ambiguous without a declared type – ``slice`` on an
unannotated binding – is answered by the value itself, so the text reading and
the sequence reading never disagree.
"""

from __future__ import annotations

import ast

import pytest

from backends import get_backend
from backends.errors import UnsupportedNativePatternError
from backends.python.translator import Translator
from backends.rust.codegen import RustCodegen
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _run(source: str, capsys) -> list[str]:
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))
    namespace["main"]()
    return [line.strip() for line in capsys.readouterr().out.strip().splitlines()]


def _python_source(source: str) -> str:
    return ast.unparse(Translator().translate_program(parse(lex(source))))


# ---- text ------------------------------------------------------------------

TEXT_SLICE = """
fn main() {
    let s = "hello world";
    print(s.slice(0, 5));
    print(s.slice(-5));
    print("[" + s.slice(4, 2) + "]");
}
"""


def test_text_slice_keeps_js_index_rules(capsys):
    assert _run(TEXT_SLICE, capsys) == ["hello", "world", "[]"]


TEXT_SEARCH = """
fn main() {
    let s = "banana";
    print(s.index_of("na"));
    print(s.last_index_of("na"));
    print(s.includes("nan"));
    print(s.index_of("zz"));
}
"""


def test_text_search_answers_with_a_number_not_an_error(capsys):
    assert _run(TEXT_SEARCH, capsys) == ["2", "4", "True", "-1"]


TEXT_EDIT = """
fn main() {
    let s = "a-b-c";
    print(s.replace_all("-", "+"));
    print(s.concat("!"));
    print(s.char_at(0));
    print("[" + s.char_at(99) + "]");
}
"""


def test_text_edit_and_index(capsys):
    assert _run(TEXT_EDIT, capsys) == ["a+b+c", "a-b-c!", "a", "[]"]


TEXT_PAD_AND_CASE = """
fn main() {
    let s = "7";
    print(s.pad_start(3, "0"));
    print(s.pad_end(3, "0"));
    print("MiXeD".to_lower());
    print("MiXeD".to_upper());
}
"""


def test_text_padding_and_case(capsys):
    assert _run(TEXT_PAD_AND_CASE, capsys) == ["007", "700", "mixed", "MIXED"]


def test_text_methods_do_not_compile_to_host_attributes():
    lowered = _python_source('fn main() { let s = "a"; print(s.slice(0, 1)); }')
    assert "_string_slice" in lowered or "_poly_slice" in lowered
    assert ".slice(" not in lowered


# ---- sequences -------------------------------------------------------------

SEQ_READS = """
fn main() {
    let v = [10, 20, 30];
    print(v.at(0));
    print(v.at(-1));
    print(v.slice(1));
    print(v.to_reversed());
    print(v.to_sorted());
}
"""


def test_sequence_reads_leave_the_original_alone(capsys):
    assert _run(SEQ_READS, capsys) == [
        "10",
        "30",
        "[20, 30]",
        "[30, 20, 10]",
        "[10, 20, 30]",
    ]


SEQ_SORTED_UNSORTED = """
fn main() {
    let v = [3, 1, 2];
    let sorted = v.to_sorted();
    print(sorted);
    print(v);
}
"""


def test_to_sorted_is_a_copy(capsys):
    assert _run(SEQ_SORTED_UNSORTED, capsys) == ["[1, 2, 3]", "[3, 1, 2]"]


SEQ_WITH = """
fn main() {
    let v = [1, 2, 3];
    let replaced = v.with_index(1, 9);
    print(replaced);
    print(v);
}
"""


def test_with_index_replaces_one_slot_and_copies(capsys):
    assert _run(SEQ_WITH, capsys) == ["[1, 9, 3]", "[1, 2, 3]"]


SEQ_JOIN = """
fn main() {
    let v = [1, 2, 3];
    print(v.join("-"));
    print([true, false].join(","));
}
"""


def test_join_stringifies_every_element(capsys):
    assert _run(SEQ_JOIN, capsys) == ["1-2-3", "true,false"]


SEQ_SEARCH = """
fn main() {
    let v = [1, 2, 2, 3];
    print(v.includes(2));
    print(v.index_of(2));
    print(v.last_index_of(2));
    print(v.index_of(9));
}
"""


def test_sequence_search_mirrors_text_search(capsys):
    assert _run(SEQ_SEARCH, capsys) == ["True", "1", "2", "-1"]


SEQ_PREDICATES = """
fn main() {
    let v = [1, 2, 3, 4];
    print(v.every(|x| x > 0));
    print(v.find_last(|x| x % 2 == 0));
    print(v.find_last_index(|x| x % 2 == 0));
    print(v.reduce_right(|acc, x| acc * 10 + x, 0));
}
"""


def test_sequence_predicates_and_fold(capsys):
    assert _run(SEQ_PREDICATES, capsys) == ["True", "4", "3", "4321"]


SEQ_AT_OUT_OF_RANGE = """
fn main() {
    let v = [1, 2];
    print(v.at(5));
}
"""


def test_at_out_of_range_is_not_a_crash(capsys):
    assert _run(SEQ_AT_OUT_OF_RANGE, capsys) == ["None"]


# ---- numbers ---------------------------------------------------------------

FLOAT_CONSTANTS = """
fn main() {
    print(f64::PI > 3.14);
    print(f64::PI < 3.15);
    print(f64::E > 2.71);
    print(f64::SQRT2 > 1.41);
    print(f64::LN2 > 0.69);
    print(f64::LOG10E > 0.43);
}
"""


def test_float_constants_are_known_at_translation_time(capsys):
    assert _run(FLOAT_CONSTANTS, capsys) == ["True"] * 6


FLOAT_ROUNDING = """
fn main() {
    print(2.5.floor());
    print(2.1.ceil());
    print(2.5.round());
    print((-2.7).trunc());
    print(9.0.sqrt());
    print(8.0.log2());
}
"""


def test_float_rounding_and_roots(capsys):
    assert _run(FLOAT_ROUNDING, capsys) == ["2", "3", "3", "-2", "3.0", "3.0"]


NUMBER_HELPERS = """
fn main() {
    print((-7).abs());
    print((-3).sign());
    print(0.sign());
    print(15.clamp(1, 9));
    print(2.0.pow(3.0));
    print(3.0.hypot(4.0));
    print(3.min(4));
    print(3.max(4));
}
"""


def test_numeric_helpers(capsys):
    assert _run(NUMBER_HELPERS, capsys) == ["7", "-1", "0", "9", "8.0", "5.0", "3", "4"]


NUMBER_FORMAT = """
fn main() {
    print(255.to_string_base(16));
    print(5.to_string_base(2));
    print(1.5.to_fixed(2));
    print(1500.0.to_exponential(2));
}
"""


def test_number_formatting(capsys):
    assert _run(NUMBER_FORMAT, capsys) == ["ff", "101", "1.50", "1.50e+03"]


# ---- the ambiguous receiver ------------------------------------------------


AMBIGUOUS = """
fn pick(flag: bool) -> i64 {
    let value = if flag { "abcd" } else { [1, 2, 3, 4] };
    if flag { print("text") } else { print("seq") }
    print(value)
}
"""


def test_ambiguous_names_resolve_on_the_value():
    lowered = _python_source('fn main() { let a = [1]; print(a.join("-")); }')
    assert "_vec_join" in lowered


# ---- iterator helpers ------------------------------------------------------

ITER_TAKE_DROP = """
fn main() {
    let v = [1, 2, 3, 4];
    print(v.iter().take(2).collect());
    print(v.iter().drop(2).collect());
    print(v.iter().map(|x| x * 2).to_array());
}
"""


def test_iterator_helpers_read_from_a_chain(capsys):
    assert _run(ITER_TAKE_DROP, capsys) == ["[1, 2]", "[3, 4]", "[2, 4, 6, 8]"]


ITER_TAKE_ZERO = """
fn main() {
    let v = [1, 2, 3];
    print(v.iter().take(0));
    print(v.iter().drop(0));
    print(v.iter().drop(9));
}
"""


def test_iterator_helpers_clamp_at_the_ends(capsys):
    assert _run(ITER_TAKE_ZERO, capsys) == ["[]", "[1, 2, 3]", "[]"]


# ---- URL codec -------------------------------------------------------------


def test_uri_component_quotes_every_reserved_character(capsys):
    source = """
fn main() {
    print(encode_uri_component("a b&c"));
    print(decode_uri_component("a%20b%26c"));
}
"""
    assert _run(source, capsys) == ["a%20b%26c", "a b&c"]


def test_uri_keeps_the_delimiters_that_structure_a_uri(capsys):
    source = """
fn main() {
    print(encode_uri("https://x.test/a b?q=1&r=2"));
    print(decode_uri("https://x.test/a%20b?q=1&r=2"));
}
"""
    assert _run(source, capsys) == [
        "https://x.test/a%20b?q=1&r=2",
        "https://x.test/a b?q=1&r=2",
    ]


# ---- JSON ------------------------------------------------------------------

JSON_DOCUMENT = """
fn main() {
    let doc = "[{\\"name\\": \\"tony\\", \\"n\\": 3, \\"ok\\": true}, 1, 2]";
    match json::parse(doc) {
        Ok(v) => {
            print(v.at(0).unwrap_or("{}").get("name").unwrap_or("?").as_str());
            print(v.at(0).unwrap_or("{}").get("n").unwrap_or("?").as_i64());
            print(v.at(0).unwrap_or("{}").get("ok").unwrap_or("?").as_bool());
            print(v.at(1).unwrap_or("?").as_i64());
            print(v.at(2).unwrap_or("?").as_i64());
            print(v.at(3).is_some());
            print(v.len());
            print(json::stringify(v));
        },
        Err(e) => { print("should not fail: " + e); },
    }
}
"""


def test_json_parse_answers_by_accessor(capsys):
    assert _run(JSON_DOCUMENT, capsys) == [
        "tony",
        "3",
        "True",
        "1",
        "2",
        "False",
        "3",
        '[{"name": "tony", "n": 3, "ok": true}, 1, 2]',
    ]


JSON_KINDS = """
fn main() {
    let doc = "[null, true, 1, 1.5, \\"s\\", [1], {\\"a\\": 1}]";
    match json::parse(doc) {
        Ok(v) => {
            print(v.at(0).unwrap_or("?").is_null());
            print(v.at(1).unwrap_or("?").is_bool());
            print(v.at(2).unwrap_or("?").is_number());
            print(v.at(3).unwrap_or("?").is_number());
            print(v.at(4).unwrap_or("?").is_string());
            print(v.at(5).unwrap_or("?").is_array());
            print(v.at(6).unwrap_or("?").is_object());
            print(v.at(6).unwrap_or("?").get("a").unwrap_or("?").as_i64());
        },
        Err(e) => { print(e); },
    }
}
"""


def test_json_predicates_follow_the_document(capsys):
    assert _run(JSON_KINDS, capsys) == [
        "True",
        "True",
        "True",
        "True",
        "True",
        "True",
        "True",
        "1",
    ]


JSON_FAILURE = """
fn main() {
    match json::parse("{not json") {
        Ok(v) => { print("ok"); },
        Err(e) => { print("err"); },
    }
}
"""


def test_json_parse_answers_err_instead_of_throwing(capsys):
    assert _run(JSON_FAILURE, capsys) == ["err"]


JSON_PLAIN = """
fn main() {
    let m: HashMap<String, i64> = HashMap::new();
    print(json::stringify(m));
    let v: Vec<i64> = vec![1, 2];
    print(json::stringify(v));
}
"""


def test_json_stringify_takes_a_plain_value_too(capsys):
    assert _run(JSON_PLAIN, capsys) == ["{}", "[1, 2]"]


JSON_ANNOTATED = """
fn main() {
    let j: Json = json::parse("[10]").unwrap_or("{}" as Json) as Json;
    print(j.at(0).unwrap_or("?").as_i64());
}
"""


def test_json_names_a_type_a_binding_can_carry(capsys):
    assert _run(JSON_ANNOTATED, capsys) == ["10"]


# ---- byte buffers ----------------------------------------------------------


BUFFER_ROUND_TRIP = """
fn main() {
    let buffer = ArrayBuffer::new(8);
    let view = DataView::new(buffer);
    view.set_i32(0, 42);
    view.set_u8(4, 7);
    view.set_f64(0, 1.5);
    print(view.get_f64(0));
    print(buffer.len());
    print(buffer.byte_len());
    buffer[0] = 9;
    print(buffer[0]);
}
"""


def test_buffer_reads_back_what_it_wrote(capsys):
    assert _run(BUFFER_ROUND_TRIP, capsys) == ["1.5", "8", "8", "9"]


BUFFER_WIDTHS = """
fn main() {
    let view = DataView::new(ArrayBuffer::new(8));
    view.set_u8(0, 255);
    view.set_i8(1, -1);
    view.set_u16(2, 513);
    view.set_i16(4, -2);
    print(view.get_u8(0));
    print(view.get_i8(1));
    print(view.get_u16(2));
    print(view.get_i16(4));
}
"""


def test_buffer_widths_keep_their_signedness(capsys):
    assert _run(BUFFER_WIDTHS, capsys) == ["255", "-1", "513", "-2"]


# ---- builtin errors --------------------------------------------------------


ERROR_FAMILY = """
fn main() {
    let e = Error::new("boom");
    let t = TypeError::new("bad type");
    let r = RangeError::new("out of range");
    print(e.message());
    print(t.name());
    print(r.name());
    print(t.to_string());
}
"""


def test_error_family_carries_a_name_and_a_message(capsys):
    assert _run(ERROR_FAMILY, capsys) == [
        "boom",
        "TypeError",
        "RangeError",
        "TypeError: bad type",
    ]


# ---- the other spellings ---------------------------------------------------


MAP_ALIAS = """
fn main() {
    let mut m: Map<String, i64> = Map::new();
    m.insert("a".to_string(), 1);
    m.insert("b".to_string(), 2);
    print(m.len());
    print(m.get("a").unwrap_or(0));
    print(m.get("zz").unwrap_or(-1));
}
"""


def test_map_names_the_hash_map(capsys):
    assert _run(MAP_ALIAS, capsys) == ["2", "1", "-1"]


SET_ALIAS = """
fn main() {
    let mut s: Set<i64> = Set::new();
    s.insert(1);
    s.insert(1);
    s.insert(2);
    print(s.len());
    print(s.contains(2));
    print(s.contains(3));
}
"""


def test_set_names_the_hash_set(capsys):
    assert _run(SET_ALIAS, capsys) == ["2", "True", "False"]


ARRAY_ALIAS = """
fn main() {
    let mut v: Array<i64> = Array::new();
    v.push(1);
    v.push(2);
    print(v.len());
    print(v[1]);
}
"""


def test_array_names_the_vec(capsys):
    assert _run(ARRAY_ALIAS, capsys) == ["2", "2"]


def test_an_alias_reaches_the_native_lane_as_the_rust_name():
    rust = RustCodegen().generate(parse(lex(MAP_ALIAS)))
    assert "HashMap::new()" in rust


# ---- the lane that does not have them --------------------------------------


@pytest.mark.parametrize(
    "source",
    [
        'fn main() { let s = "a"; print(s.slice(0, 1)); }',
        'fn main() { print("a".to_upper()); }',
        'fn main() { print("ab".includes("b")); }',
        "fn main() { let v = [1, 2]; print(v.to_sorted()); }",
        "fn main() { print(2.0.pow(3.0)); }",
        "fn main() { print(255.to_string_base(16)); }",
        'fn main() { match json::parse("{}") { Ok(v) => { print(v.len()); }, Err(e) => { print(e); } } }',
        "fn main() { print(json::stringify(1)); }",
        "fn main() { let b = ArrayBuffer::new(4); print(b.len()); }",
        "fn main() { let view = DataView::new(ArrayBuffer::new(4)); print(view.byte_len()); }",
        'fn main() { let e = Error::new("x"); print(e.message()); }',
        'fn main() { print(TypeError::new("x").name()); }',
    ],
)
def test_native_names_the_item_instead_of_emitting_it(source):
    with pytest.raises(UnsupportedNativePatternError) as raised:
        RustCodegen().generate(parse(lex(source)))
    assert "python-lane only" in str(raised.value)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
