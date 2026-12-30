"""Phase 14 of the bytecode backend: narrow integers, `f32`/`f64`, `char`.

Every sample was run on the reference lane first; the comments say what it
answered, because each one is a place where the obvious implementation is wrong.

The rules this pins, all measured:

**Narrow integers wrap, but only at four places.** A narrow *declaration*
(`let a: i8 = 200` is `-56`, `let b: u8 = -1` is `255`), a narrow *arithmetic
result* (`i8 127 + 1` is `-128`, `u8 0 - 1` is `255`, `i8 100 * 3` is `44`), a
narrow *return* (`fn k() -> u8 { 300 }` is `44`, and a tail expression counts:
`fn h(x: i8) -> i8 { x }` answers `-56` for `200`), and a *cast*.  It does not
wrap a parameter (`fn f(x: i8) -> i64 { x as i64 }` answers `200`) and not a
struct field (`P { z: 200 }`), so neither does this lane.

**Integer division truncates toward zero**, which the VM already did: `-7 / 2`
is `-3` and `-7 % 2` is `-1`.

**`f64` prints Python's spelling with `.0` stripped**, except inside an
aggregate, where the `.0` stays.  `-0.0` prints `0`, `1e16` prints `1e+16`,
`1e15` prints `1000000000000000` (Python writes the first in exponent form and
the second plainly), and `NaN`/`inf` are the two lower-case names Python uses,
spelled the way the reference prints them.

**`%` on floats is `fmod`, not floor-mod**: `-5.0 % 2.0` is `-1`.  Division by
zero follows IEEE rather than raising: `1.0 / 0.0` is `inf`, `0.0 / 0.0` `NaN`.

**`f32` rounds at the declaration, not per operation.** `let c: f32 = 1.0 / 3.0`
is `0.3333333432674408`, but `let d: f32 = 0.1; println(d + 0.2)` is
`0.30000000149011613` — the f64 sum of the rounded `d` and `0.2`.

**`char` is a code point with its own type**: `println('a')` prints `a`, a vector
of chars prints `["a"]`, `'a' == 97` is `false`, `'A' as i64` is `65`,
`66 as char` is `B`, and `{:?}` quotes it (`"x"`) while `{}` does not.
"""

from __future__ import annotations

import contextlib
import io
import warnings

import pytest

from backends import get_backend
from bytecode import compile_source
from bytecode.trace import Trace
from bytecode.vm import BytecodeUnsupportedError, CharVal, VMError
from compiler.analysis.interpolation import expand_inline_args
from compiler.core.lexer import lex
from compiler.core.parser import parse

PARITY = {
    "narrow_arithmetic_wraps": (
        "fn main() -> i64 {\n"
        "  let mut a: i8 = 127; a = a + 1; println(a);\n"
        "  let mut b: i8 = -128; b = b - 1; println(b);\n"
        "  let mut c: i8 = 127; c = c * 2; println(c);\n"
        "  let mut d: u8 = 0; d = d - 1; println(d);\n"
        "  let mut e: u8 = 255; e = e + 1; println(e);\n"
        "  let mut f: i32 = 2147483647; f = f + 1; println(f);\n"
        "  let mut g: u16 = 65535; g = g + 1; println(g);\n"
        "  let mut h: i8 = 100; h = h * 3; println(h);\n"
        "  0\n"
        "}"
    ),
    "narrow_declaration_wraps": (
        "fn main() -> i64 {\n"
        "  let a: i8 = 200;\n"
        "  let b: u8 = -1;\n"
        "  println(a); println(b);\n"
        "  0\n"
        "}"
    ),
    "a_parameter_is_not_truncated_but_a_return_is": (
        "fn f(x: i8) -> i64 { x as i64 }\n"
        "fn g(x: i8) -> i8 { x + 1 }\n"
        "fn h(x: i8) -> i8 { x }\n"
        "fn k(x: u8) -> u8 { 300 }\n"
        "fn main() -> i64 {\n"
        "  println(f(200)); println(g(127)); println(h(200)); println(k(1));\n"
        "  0\n"
        "}"
    ),
    "narrow_division_truncates": (
        "fn main() -> i64 {\n"
        "  let a: i8 = -7;\n"
        "  println(a / 2); println(a % 2);\n"
        "  println(-7 / 2); println(7 / -2); println(-7 % 2); println(7 % -2);\n"
        "  let b: u8 = 7; println(b / 2);\n"
        "  0\n"
        "}"
    ),
    "an_arithmetic_result_keeps_the_width": (
        "fn main() -> i64 {\n"
        "  let a: i8 = 127;\n"
        "  let b = a + 1;\n"
        "  let c: i8 = a + 1;\n"
        "  println(b); println(c);\n"
        "  0\n"
        "}"
    ),
    "f64_display": (
        "fn main() -> i64 {\n"
        "  println(-0.0); println(0.0); println(0.0 - 0.0);\n"
        "  println(1e16); println(100000.0); println(1.5e3);\n"
        "  println(1.0e-5); println(0.000001);\n"
        "  println(1e15); println(12345678.0); println(9999999999999998.0);\n"
        "  println(1.5); println(-1.5);\n"
        "  0\n"
        "}"
    ),
    "float_arithmetic": (
        "fn main() -> i64 {\n"
        "  let a: f64 = 1.5 + 2.0; println(a);\n"
        "  println(1.5 * 2.0); println(1.5 / 2.0);\n"
        "  println(1.0 / 0.0); println(0.0 / 0.0); println(-1.0 / 0.0);\n"
        "  println(1.0 / -0.0); println(1.5 / 0.0);\n"
        "  println(-5.0 % 2.0); println(5.0 % -2.0);\n"
        "  println(2.0 == 2.0); println(2.0 < 3.0);\n"
        "  0\n"
        "}"
    ),
    "a_mixed_expression_is_a_float": (
        "fn main() -> i64 {\n"
        "  let a: f64 = 1.0;\n"
        "  println(a + 1); println(1 + a); println(a * 2);\n"
        "  println(7.0 / 2.0); println(7 / 2.0); println(1.5 + 1);\n"
        "  let b: f64 = 7; println(b / 2);\n"
        "  println(1 == 1.0);\n"
        "  0\n"
        "}"
    ),
    "f32_rounds_at_the_declaration": (
        "fn main() -> i64 {\n"
        "  let a: f32 = 0.1; println(a);\n"
        "  let b: f32 = 1.0; let c: f32 = b / 3.0; println(c);\n"
        "  let d: f32 = 0.1; println(d + 0.2);\n"
        "  let e: f64 = b; println(e);\n"
        "  let g: f32 = 1.9 as f32; println(g);\n"
        "  0\n"
        "}"
    ),
    "char_values": (
        "fn main() -> i64 {\n"
        "  let c: char = 'a'; println(c);\n"
        "  println('a' < 'b'); println('a' == 'a'); println('b' > 'a');\n"
        "  println(97 == 'a'); println('a' != 97);\n"
        "  println('A' as i64); println(66 as char); println('中' as i64);\n"
        "  println('a' as u8); println('\\n' as i64);\n"
        "  0\n"
        "}"
    ),
    "casts": (
        "fn main() -> i64 {\n"
        "  println(3 as f64); println(3.9 as i64); println(-3.9 as i64);\n"
        "  println(3.9 as i32); println(200 as u8); println(-1 as u8);\n"
        "  println(1.9 as f32); println(true as i64);\n"
        "  println(1 as bool); println(0 as bool);\n"
        "  let x = 300; println(x as i8);\n"
        "  0\n"
        "}"
    ),
    "a_struct_field_is_not_truncated": (
        "struct P { x: f64, y: char, z: i8 }\n"
        "fn main() -> i64 {\n"
        "  let p = P { x: 1.0, y: 'a', z: 200 };\n"
        "  println(p); println(p.x); println(p.y); println(p.z);\n"
        "  0\n"
        "}"
    ),
    "aggregates_keep_python_spelling": (
        "fn main() -> i64 {\n"
        "  let mut v: Vec<f64> = Vec::new(); v.push(1.5); v.push(2.0); println(v);\n"
        "  let mut w: Vec<char> = Vec::new(); w.push('a'); w.push('b'); println(w);\n"
        "  0\n"
        "}"
    ),
    "format_placeholders": (
        "fn main() -> i64 {\n"
        "  let a: f64 = 1.5;\n"
        "  let c: char = 'x';\n"
        '  println(format!("{:?} {:?}", a, c));\n'
        '  println(format!("{} {}", a, c));\n'
        "  0\n"
        "}"
    ),
    "a_narrow_accumulator_in_a_loop": (
        "fn main() -> i64 {\n"
        "  let mut total: u8 = 0;\n"
        "  let mut i = 0;\n"
        "  while i < 300 { total = total + 1; i = i + 1; }\n"
        "  println(total);\n"
        "  0\n"
        "}"
    ),
}

REFUSED = {
    "char arithmetic": ("fn main() -> i64 { 'a' + 1 }", "arithmetic on a char"),
    "char ordering against a number": (
        "fn f(c: char) -> bool { c < 5 }\nfn main() -> bool { f('a') }",
        "comparison of a char",
    ),
    "cast to a String": (
        "fn main() -> i64 { 1 as String }",
        "cast to `String`",
    ),
}


def run_reference(source: str) -> tuple[str, object, str]:
    chunks = io.StringIO()
    raised = ""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        try:
            with contextlib.redirect_stdout(chunks):
                value = (
                    get_backend("python", trusted=True)
                    .compile(expand_inline_args(parse(lex(source))))["main"]()
                )
        except Exception as exc:  # noqa: BLE001 - the message is the assertion
            value = None
            raised = f"{type(exc).__name__}: {exc}"
    return chunks.getvalue(), value, raised


def run_bytecode(source: str) -> tuple[str, object, str]:
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    try:
        value = ns["main"]()
        raised = ""
    except VMError as exc:
        value = None
        raised = f"VMError: {exc}"
    return "".join(chunks), value, raised


@pytest.mark.parametrize("name", sorted(PARITY))
def test_numeric_values_match_the_reference_lane(name: str) -> None:
    reference_out, reference_value, reference_raised = run_reference(PARITY[name])
    bytecode_out, bytecode_value, bytecode_raised = run_bytecode(PARITY[name])
    assert bytecode_out == reference_out
    assert bytecode_value == reference_value
    assert reference_raised == bytecode_raised == ""


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_an_unmodelled_char_case_is_refused_by_name(name: str) -> None:
    source, fragment = REFUSED[name]
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source(source)
    message = str(caught.value)
    assert fragment in message
    assert "phase" in message


def test_a_literal_cast_that_does_not_fit_is_refused_like_the_reference() -> None:
    """Measured: `println(300 as i8)` raises
    `OverflowError: value 300 does not fit in i8 (range -128..=127)` there, while
    `let x = 300; x as i8` truncates to `44`.  Same text here, `VMError` class."""
    source = "fn main() -> i64 { println(300 as i8); 0 }"
    _out, _value, reference_raised = run_reference(source)
    assert reference_raised.startswith("OverflowError: ")
    text = reference_raised.split(": ", 1)[1]
    _out, _value, bytecode_raised = run_bytecode(source)
    assert bytecode_raised == f"VMError: {text}"


def test_integer_division_by_zero_is_the_reference_message() -> None:
    source = "fn main() -> i64 { println(1 / 0); 0 }"
    _out, _value, reference_raised = run_reference(source)
    text = reference_raised.split(": ", 1)[1]
    assert text == "division by zero"
    _out, _value, bytecode_raised = run_bytecode(source)
    assert bytecode_raised == f"VMError: {text}"


def test_a_char_is_its_own_type() -> None:
    """`'a' == 97` is false, so a char cannot be a plain int in this machine."""
    ns = compile_source("fn main() -> i64 { let c: char = 'a'; c as i64 }")
    value = ns["main"]()
    assert value == 97
    _out, _value, _raised = run_bytecode(
        "fn main() -> i64 { println('a' == 97); 0 }"
    )
    chunks: list[str] = []
    compile_source("fn main() -> i64 { println('a' == 97); 0 }", stdout=chunks.append)["main"]()
    assert "".join(chunks) == "false\n"


def test_a_char_prints_bare_but_a_payload_quotes_it() -> None:
    source = (
        "fn main() -> i64 {\n"
        "  let some: Option<char> = Some('a');\n"
        "  println('b');\n"
        "  println(some);\n"
        "  0\n"
        "}"
    )
    chunks: list[str] = []
    compile_source(source, stdout=chunks.append)["main"]()
    # Measured: a bare char prints `b`; an enum payload goes through the
    # reference lane's Python repr, so a char there prints `'a'`.
    assert "".join(chunks) == "b\nSome('a')\n"


def test_narrow_widths_have_their_own_trace_labels() -> None:
    hits: set[str] = set()
    for name in ("casts", "narrow_declaration_wraps", "char_values"):
        trace = Trace()
        compile_source(PARITY[name], stdout=lambda _text: None, trace=trace)["main"]()
        hits |= trace.hits
    for label in ("bc:value:wrap", "bc:value:float", "bc:value:cast", "bc:value:char"):
        assert label in hits, (label, sorted(hits))


def test_the_machine_still_refuses_a_width_above_64_bits() -> None:
    """Nothing here truncates past 64 bits, so a wider spelling stays refused."""
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source("fn main() -> i64 { let a: u128 = 1; 0 }")
    assert "wide integer" in str(caught.value)


def test_a_narrow_return_wraps_a_value_the_frame_still_holds() -> None:
    """The return truncates a *copy*: the caller's `i64` view of the argument is
    untouched, which is why `f(200)` can answer 200 while `h(200)` answers -56."""
    source = (
        "fn widen(x: i8) -> i64 { x as i64 }\n"
        "fn narrow(x: i8) -> i8 { x }\n"
        "fn main() -> i64 {\n"
        "  println(widen(200)); println(narrow(200));\n"
        "  0\n"
        "}"
    )
    chunks: list[str] = []
    compile_source(source, stdout=chunks.append)["main"]()
    assert "".join(chunks) == "200\n-56\n"
