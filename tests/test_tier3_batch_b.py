"""Batch B: the everyday surfaces, and the holes a probe found in them.

Each test here pins one thing a neighbouring language has and this one either
lacked or spelled wrongly:

* float predicates – `nan` and `inf` were printable values with no way to ask
  what they were, and no named constants.
* `Option`/`Result` – `and_then`, `or_else` and `flatten` already worked; what
  was missing was `transpose`, and the checks that it stays working.
* `LinkedList`, `FrozenSet`, `BitSet` – three containers that were absent, with
  no runtime class and no error to say so.
* `a..<b` – the half-open range did not parse; `..` and `..=` did.
* `f"..{x}.."` – interpolation did not parse at all, and `{{`/`}}` are escapes.
* `42.to_string()` – the lexer read `42.` as a float literal, so a method call
  on an integer literal was `E003 expected RPAREN`.
* `exception`/`raise`/`catch` – no user-defined failure type, no chain.
* `panic` – an uncaught panic reported `at: <unknown>`, because the call did
  not carry the position the diagnostic block reads.
"""

from __future__ import annotations

import ast

import pytest

from backends import get_backend
from backends.errors import UnsupportedNativePatternError
from backends.python.translator import RuntimeFailure, Translator
from backends.rust.codegen import RustCodegen
from compiler.core.ast_nodes import ExceptionDecl
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _run(source: str, capsys) -> list[str]:
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))
    namespace["main"]()
    return [line.strip() for line in capsys.readouterr().out.strip().splitlines()]


def _python_source(source: str) -> str:
    return ast.unparse(Translator().translate_program(parse(lex(source))))


def _rust_source(source: str) -> str:
    return RustCodegen().generate(parse(lex(source)))


# ---- float predicates -------------------------------------------------------

FLOAT_CONSTANTS = """
fn main() {
    print(f64::NAN.is_nan());
    print(f64::INFINITY.is_infinite());
    print(f64::NEG_INFINITY.is_infinite());
    print(f64::INFINITY.is_finite());
    print(1.5.is_finite());
    print(f64::NEG_INFINITY < f64::INFINITY);
}
"""

FLOAT_ORDINARY = """
fn main() {
    print(2.0.is_nan());
    print(2.0.is_infinite());
    print(f64::EPSILON > 0.0);
}
"""

DIVIDED_BY_ZERO = """
fn main() {
    let nan = 0.0 / 0.0;
    let inf = 1.0 / 0.0;
    print(nan.is_nan());
    print(inf.is_infinite());
    print(nan == nan);
}
"""


def test_float_predicates_name_the_special_values(capsys) -> None:
    assert _run(FLOAT_CONSTANTS, capsys) == [
        "true",
        "true",
        "true",
        "false",
        "true",
        "true",
    ]


def test_float_predicates_on_ordinary_values(capsys) -> None:
    assert _run(FLOAT_ORDINARY, capsys) == ["false", "false", "true"]


def test_float_predicates_read_values_math_produced(capsys) -> None:
    out = _run(DIVIDED_BY_ZERO, capsys)
    assert out == ["true", "true", "false"]


def test_float_predicates_are_helpers_not_comparisons() -> None:
    generated = _python_source(DIVIDED_BY_ZERO)
    assert "_f64_is_nan" in generated
    assert "_f64_is_infinite" in generated


# ---- Option / Result -------------------------------------------------------

MONAD_ALREADY_WORKED = """
fn main() {
    print(Some(3).and_then(|x| Some(x + 1)));
    print(Some(3).or_else(|| Some(9)));
    let nested: Vec<Vec<i64>> = vec![vec![1], vec![2]];
    print(nested.iter().flatten().len());
}
"""

TRANSPOSE = """
fn main() {
    let a: Option<Result<i64, String>> = Some(Ok(1));
    print(a.transpose());
    let b: Option<Result<i64, String>> = None;
    print(b.transpose());
    let c: Result<Option<i64>, String> = Ok(Some(2));
    print(c.transpose());
    let d: Result<Option<i64>, String> = Ok(None);
    print(d.transpose());
}
"""


def test_monad_combinators_still_work(capsys) -> None:
    assert _run(MONAD_ALREADY_WORKED, capsys) == ["Some(4)", "Some(3)", "2"]


def test_transpose_moves_the_nesting(capsys) -> None:
    assert _run(TRANSPOSE, capsys) == ["Ok(Some(1))", "Ok(None)", "Some(Ok(2))", "None"]


# ---- containers ------------------------------------------------------------

LINKED_LIST = """
fn main() {
    let list: LinkedList<i64> = LinkedList::new();
    list.push_back(2);
    list.push_front(1);
    list.push_back(3);
    print(list.len());
    print(list.front());
    print(list.back());
    print(list.contains(2));
    print(list.pop_front());
    print(list.pop_back());
    let removed = list.remove(2);
    print(removed);
    print(list.is_empty());
}
"""

FROZEN_SET = """
fn main() {
    let mut set: HashSet<i64> = HashSet::new();
    set.insert(1);
    set.insert(2);
    set.insert(1);
    let frozen = set.freeze();
    print(frozen.len());
    print(frozen.contains(2));
    let other = FrozenSet::from_vec(vec![2, 3]);
    print(frozen.union(other).len());
    print(frozen.intersection(other).len());
    print(frozen == other);
}
"""

BIT_SET = """
fn main() {
    let bits = BitSet::new();
    bits.set(3);
    bits.set(7);
    bits.set(3);
    print(bits.count());
    print(bits.test(3));
    print(bits.test(4));
    bits.remove(3);
    print(bits.count());
    let mut sum = 0;
    for index in bits.iter() {
        sum += index;
    }
    print(sum);
}
"""


def test_linked_list_keeps_both_ends(capsys) -> None:
    assert _run(LINKED_LIST, capsys) == [
        "3",
        "Some(1)",
        "Some(3)",
        "true",
        "Some(1)",
        "Some(3)",
        "Some(2)",
        "true",
    ]


def test_frozen_set_is_hashable_and_set_like(capsys) -> None:
    assert _run(FROZEN_SET, capsys) == ["2", "true", "3", "1", "false"]


def test_frozen_set_compares_by_contents(capsys) -> None:
    source = """
fn main() {
    let a = FrozenSet::from_vec(vec![1, 2]);
    let b = FrozenSet::from_vec(vec![2, 1]);
    print(a == b);
    print(a != b);
}
"""
    assert _run(source, capsys) == ["true", "false"]


def test_bitset_counts_bits_not_slots(capsys) -> None:
    assert _run(BIT_SET, capsys) == ["2", "true", "false", "1", "7"]


def test_containers_are_named_in_the_generated_python() -> None:
    generated = _python_source(BIT_SET)
    assert "_BitSet()" in generated
    assert "bits.set(3)" in generated


# ---- ranges and iterators --------------------------------------------------

HALF_OPEN_RANGE = """
fn main() {
    for index in 0..<3 {
        print(index);
    }
    print((1..<4).count());
    print((1..=4).count());
}
"""

ITERATORS = """
fn main() {
    let a: Vec<i64> = vec![1, 2];
    let b: Vec<i64> = vec![3, 4];
    print(a.iter().zip(b.iter()).count());
    let chained: Vec<i64> = a.iter().chain(b.iter()).collect();
    print(chained.len());
    let paired: Vec<(i64, i64)> = a.iter().enumerate().collect();
    print(paired.len());
}
"""


def test_half_open_range_parses_and_counts(capsys) -> None:
    assert _run(HALF_OPEN_RANGE, capsys) == ["0", "1", "2", "3", "4"]


def test_iterator_adapters_still_work(capsys) -> None:
    assert _run(ITERATORS, capsys) == ["2", "4", "2"]


# ---- strings ---------------------------------------------------------------

FORMAT_STRING = """
fn main() {
    let name = "world";
    let count = 7;
    print(f"hi {name}, n={count}");
    print(f"{count + 1} and {"lit"}");
    print(f"brace {{ok}}");
    print(f"flag {count > 0}");
}
"""

FORMAT_IN_BINDING = """
fn main() {
    let count = 2;
    let text = f"n={count * 3}";
    print(text.len());
    print(text);
}
"""

RAW_STRING = """
fn main() {
    let path = r"a\\b\\c";
    print(path);
}
"""

LITERAL_METHOD = """
fn main() {
    print(42.to_string());
    let whole = 1.;
    print(whole);
    print(42.to_string() == 42.to_string());
}
"""


def test_format_string_splices_values(capsys) -> None:
    assert _run(FORMAT_STRING, capsys) == [
        "hi world, n=7",
        "8 and lit",
        "brace {ok}",
        "flag true",
    ]


def test_format_string_works_outside_print(capsys) -> None:
    assert _run(FORMAT_IN_BINDING, capsys) == ["3", "n=6"]


def test_raw_string_keeps_its_backslashes(capsys) -> None:
    assert _run(RAW_STRING, capsys) == ["a\\b\\c"]


def test_method_call_on_a_literal_lexes_as_an_integer(capsys) -> None:
    assert _run(LITERAL_METHOD, capsys) == ["42", "1", "true"]


def test_format_string_lowers_to_plain_concatenation() -> None:
    generated = _python_source(FORMAT_IN_BINDING)
    assert "_fmt(" in generated
    assert 'f"' not in generated


# ---- exceptions ------------------------------------------------------------

EXCEPTION_BASIC = """
exception ParseError {
    message: String,
}

fn risky(n: i64) -> i64 {
    if n < 0 {
        raise ParseError { message: "negative" };
    }
    n
}

fn main() {
    catch {
        print(risky(-1));
    } handle caught: ParseError {
        print(f"caught: {caught.message}");
    }
    print(risky(5));
}
"""

EXCEPTION_CHAIN = """
exception Inner { message: String, }
exception Outer { message: String, }

fn main() {
    catch {
        catch {
            raise Inner { message: "first" };
        } handle a: Inner {
            raise Outer { message: "second" };
        }
    } handle b: Outer {
        print(b.message);
        print(b.cause().message);
    }
}
"""

EXCEPTION_UNCAUGHT = """
exception Boom { message: String, }

fn main() {
    raise Boom { message: "stop" };
}
"""

PANIC_POSITION = """
fn main() {
    let ready = true;
    if ready {
        panic("stop");
    }
}
"""


def test_catch_handles_a_declared_exception(capsys) -> None:
    assert _run(EXCEPTION_BASIC, capsys) == ["caught: negative", "5"]


def test_a_raise_inside_a_handler_chains(capsys) -> None:
    assert _run(EXCEPTION_CHAIN, capsys) == ["second", "first"]


EXCEPTION_FIELD_NAMED_CODE = """
exception Bad { code: i64 }

fn risky(n: i64) -> i64 {
    if n < 0 { raise Bad { code: 0 - n }; }
    n
}

fn main() {
    let mut total = 0;
    catch {
        total = risky(3);
        total = total + risky(-2);
    } handle e: Bad {
        total = total + e.code;
    }
    println(total);
}
"""

EXCEPTION_FIELD_NAMED_CODE_DEFERRED = EXCEPTION_FIELD_NAMED_CODE.replace(
    "    let mut total = 0;\n",
    '    let mut total = 0;\n    defer { println!("frame done"); }\n',
)


def test_a_handled_field_named_code_keeps_its_value(capsys) -> None:
    """`_raise` stamps the diagnostic code on the exception that escapes, but a
    declared field called `code` is the program's: `handle e: Bad` must read the
    value the raise carried, not the diagnostic code."""
    assert _run(EXCEPTION_FIELD_NAMED_CODE, capsys) == ["5"]


def test_a_deferred_exit_does_not_disturb_the_handle_binding(capsys) -> None:
    """The deferred frame wraps the body in `try`/`finally`, so the handler runs
    inside the outer frame: the binding must still be the raised payload."""
    assert _run(EXCEPTION_FIELD_NAMED_CODE_DEFERRED, capsys) == ["5", "frame done"]


def test_uncaught_exception_reports_its_line_and_code() -> None:
    with pytest.raises(Exception) as raised:
        _run(EXCEPTION_UNCAUGHT, _Sink())
    error = raised.value
    assert getattr(error, "code", None) == "E002"
    assert getattr(error, "rust_line", None) == 5
    assert getattr(error, "rust_col", None) == 5


def test_panic_keeps_its_position() -> None:
    with pytest.raises(RuntimeFailure) as raised:
        _run(PANIC_POSITION, _Sink())
    assert raised.value.line == 5
    assert raised.value.col is not None


class _Sink:
    """A capsys stand-in for tests that only assert an exception."""

    def readouterr(self):
        class _Out:
            out = ""

        return _Out()


REGISTRATION_ONLY = """
exception Boom { message: String, }
fn main() {
    from_raise();
}

fn from_raise() {
    raise Boom { message: "x" };
}
"""


def test_exception_class_is_a_python_exception_class() -> None:
    generated = _python_source(EXCEPTION_BASIC)
    assert "class ParseError(Exception):" in generated
    assert "def cause(self):" in generated


# ---- cross-lane ------------------------------------------------------------


def test_native_lane_refuses_exception_declarations() -> None:
    with pytest.raises(UnsupportedNativePatternError) as raised:
        _rust_source(EXCEPTION_BASIC)
    assert raised.value.code == "E007"
    assert "exception" in str(raised.value)


def test_native_lane_refuses_raise_by_name() -> None:
    program = parse(lex(REGISTRATION_ONLY))
    program.items = [
        item for item in program.items if not isinstance(item, ExceptionDecl)
    ]
    with pytest.raises(UnsupportedNativePatternError) as raised:
        RustCodegen().generate(program)
    assert "raise" in str(raised.value)


def test_native_lane_prints_a_format_hole_with_format_macro() -> None:
    generated = _rust_source(FORMAT_IN_BINDING)
    assert 'format!("{}", (count * 3))' in generated
    assert "_fmt(" not in generated


def test_zig_lane_refuses_format_holes_by_name() -> None:
    with pytest.raises(Exception) as raised:
        get_backend("zig", trusted=True).compile(parse(lex(FORMAT_IN_BINDING)))
    assert "format-string holes" in str(raised.value)


def test_zig_lane_refuses_exception_declarations_by_name() -> None:
    with pytest.raises(Exception) as raised:
        get_backend("zig", trusted=True).compile(parse(lex(EXCEPTION_BASIC)))
    assert "exception" in str(raised.value)


def test_wasm_lane_refuses_raise_by_name() -> None:
    with pytest.raises(Exception) as raised:
        get_backend("wasm", trusted=True).compile(parse(lex(EXCEPTION_UNCAUGHT)))
    assert "Raise" in str(raised.value)


def test_c99_lane_refuses_exception_items_by_name() -> None:
    with pytest.raises(Exception) as raised:
        get_backend("c99", trusted=True).compile(parse(lex(EXCEPTION_BASIC)))
    assert "ExceptionDecl" in str(raised.value)


def test_native_lane_refuses_frozen_set_and_its_freeze_method() -> None:
    with pytest.raises(UnsupportedNativePatternError) as raised:
        _rust_source(FROZEN_SET)
    assert raised.value.code == "E007"
    assert "freeze" in str(raised.value)


def test_native_lane_refuses_bit_set() -> None:
    with pytest.raises(UnsupportedNativePatternError) as raised:
        _rust_source(BIT_SET)
    assert "BitSet" in str(raised.value)


def test_native_lane_keeps_a_real_linked_list() -> None:
    generated = _rust_source(LINKED_LIST)
    assert "LinkedList::new()" in generated
    assert "push_front" in generated
