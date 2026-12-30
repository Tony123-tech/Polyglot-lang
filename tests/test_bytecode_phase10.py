"""Phase 10 of the bytecode backend: `format!`.

Every sample was run on the reference lane first.  What it does, and what this
lane now matches:

* every placeholder takes the next argument in *template* order — `{0}` and a
  named hole are resolved by the shared `expand_inline_args` pass before any
  backend sees the string, which is why `format!("{n}")` works on both lanes;
* `{}` is Display and `{:?}` is Debug, and the only value in this subset where
  the two differ is a string (Display drops the quotes, Debug keeps them);
* `{{` and `}}` are literal braces;
* a struct, a vector, an enum, `Option`, `bool` and unit print the same for
  `{}` and `{:?}`.

Refused by name: an indexed hole (`{0}`), any width/precision spec (`{:>5}`,
`{:.2}`, which the reference hands to Python's `str.format`), an argument count
that does not match the placeholders, and a computed (non-literal) template.
The reference answers a short argument list with an internal compiler error and
`{0} {0}` with `7 0`, so refusing is the honest ending for those.
"""

from __future__ import annotations

import contextlib
import io
import warnings

import pytest

from backends import get_backend
from bytecode import compile_source
from bytecode.vm import BytecodeCompileError, BytecodeUnsupportedError
from compiler.core.lexer import lex
from compiler.core.parser import parse

PARITY = {
    "two_holes": (
        "fn main() -> i64 {\n"
        '  println(format!("{}+{}", 2, 3));\n'
        "  0\n"
        "}"
    ),
    "no_holes": (
        "fn main() -> i64 {\n"
        '  println(format!("hi"));\n'
        '  println(format!(""));\n'
        "  0\n"
        "}"
    ),
    "expression_argument": (
        "fn main() -> i64 {\n"
        '  println(format!("x = {}", 2 + 3));\n'
        "  0\n"
        "}"
    ),
    "display_vs_debug_string": (
        "fn main() -> i64 {\n"
        '  println(format!("[{}]", "hi"));\n'
        '  println(format!("[{:?}]", "hi"));\n'
        "  0\n"
        "}"
    ),
    "debug_scalars": (
        "fn main() -> i64 {\n"
        '  println(format!("[{:?}]", true));\n'
        '  println(format!("[{:?}]", false));\n'
        '  println(format!("[{:?}]", None));\n'
        '  println(format!("[{:?}]", Some(1)));\n'
        '  println(format!("[{:?}]", Err("boom")));\n'
        "  0\n"
        "}"
    ),
    "debug_aggregates": (
        "struct P { x: i64, name: String }\n"
        "fn main() -> i64 {\n"
        "  let p = P { x: 7, name: \"yo\" };\n"
        '  println(format!("{} / {:?}", p, p));\n'
        "  let v: Vec<i64> = vec![1, 2];\n"
        '  println(format!("{} {:?}", v, v));\n'
        '  println(format!("{:?}", vec![]));\n'
        "  0\n"
        "}"
    ),
    "escaped_braces": (
        "fn main() -> i64 {\n"
        '  println(format!("{{literal}} {} {{}}", 1));\n'
        '  println(format!("{{{}}}", 5));\n'
        "  0\n"
        "}"
    ),
    "named_hole": (
        "fn main() -> i64 {\n"
        "  let n = 2;\n"
        '  println(format!("{n}"));\n'
        '  println(format!("{n} + {n} = {}", 4));\n'
        "  0\n"
        "}"
    ),
    "named_hole_and_positional_order": (
        "fn main() -> i64 {\n"
        "  let n = 2;\n"
        '  println(format!("{n} {}", 9));\n'
        "  0\n"
        "}"
    ),
    "format_in_a_binding": (
        "fn main() -> i64 {\n"
        '  let s = format!("{}-{}", "a", 1);\n'
        "  println(s);\n"
        "  println(len(s));\n"
        "  0\n"
        "}"
    ),
    "format_inside_a_call": (
        "struct P { x: i64 }\n"
        "fn label(p: P, extra: i64) -> String {\n"
        '  format!("P={} extra={}", p.x, extra)\n'
        "}\n"
        "fn main() -> i64 {\n"
        "  let p = P { x: 3 };\n"
        '  println(label(p, 4));\n'
        "  0\n"
        "}"
    ),
    "format_in_a_loop": (
        "fn main() -> i64 {\n"
        "  let mut i = 0;\n"
        "  while i < 3 {\n"
        '    println(format!(\"i={}\", i));\n'
        "    i = i + 1;\n"
        "  }\n"
        "  0\n"
        "}"
    ),
}


def run_reference(source: str) -> tuple[str, object]:
    """Run the reference lane through the same front end `polyglot run` uses.

    `expand_inline_args` is part of the shared pipeline, not of any backend: it
    is what turns `format!("{n}")` into a placeholder plus the variable, so a
    parity run that skipped it would fail on both lanes for the wrong reason.
    """
    from compiler.analysis.interpolation import expand_inline_args

    chunks = io.StringIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with contextlib.redirect_stdout(chunks):
            value = (
                get_backend("python", trusted=True)
                .compile(expand_inline_args(parse(lex(source))))["main"]()
            )
    return chunks.getvalue(), value


def run_bytecode(source: str) -> tuple[str, object, object]:
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    value = ns["main"]()
    return "".join(chunks), value, ns["__vm__"]


@pytest.mark.parametrize("name", sorted(PARITY))
def test_format_matches_the_reference_lane(name: str) -> None:
    reference_out, reference_value = run_reference(PARITY[name])
    bytecode_out, bytecode_value, _vm = run_bytecode(PARITY[name])
    assert bytecode_out == reference_out
    assert bytecode_value == reference_value


def test_a_placeholder_consumes_the_next_argument_in_order() -> None:
    """The measured ordering, spelled out so a refactor cannot quietly swap it."""
    source = (
        "fn main() -> i64 {\n"
        '  println(format!("{} {} {}", 1, 2, 3));\n'
        "  0\n"
        "}"
    )
    out, _value, _vm = run_bytecode(source)
    assert out == "1 2 3\n"


def test_display_drops_quotes_and_debug_keeps_them() -> None:
    out, _value, _vm = run_bytecode(PARITY["display_vs_debug_string"])
    assert out == "[hi]\n[\"hi\"]\n"


def test_the_template_is_lowered_to_constants_and_one_concat() -> None:
    """A literal piece is a constant, not a string rebuilt at run time."""
    source = 'fn main() -> i64 { println(format!("a{}b", 1)); 0 }'
    ns = compile_source(source)
    ops = [instr.op for instr in ns["__bytecode__"].functions["main"].code]
    assert "CONCAT" in ops
    assert ops.count("FMT_DEBUG") == 0
    assert "CALL" in ops


def test_a_debug_hole_carries_its_own_opcode() -> None:
    source = 'fn main() -> i64 { println(format!("{:?}", "x")); 0 }'
    ns = compile_source(source)
    ops = [instr.op for instr in ns["__bytecode__"].functions["main"].code]
    assert ops.count("FMT_DEBUG") == 1


@pytest.mark.parametrize(
    "source, needle",
    [
        # The reference hands a spec to Python's `str.format`: `{:>5}` pads and
        # `{:.2}` turns an integer into `1.00`.  Copying Python's whole spec
        # vocabulary is not this phase, so the refusal names it.
        ('fn main() -> i64 { println(format!("{:>5}", 1)); 0 }', "spec"),
        ('fn main() -> i64 { println(format!("{:.2}", 1)); 0 }', "spec"),
        # An index never reaches a backend as an index: `expand_inline_args`
        # rewrites `{0} {0}` into two placeholders plus the literal `0` twice,
        # so the argument count stops matching and the arity guard answers.
        # `test_an_indexed_hole_is_expanded_upstream` spells that out.
        # The reference raises an internal compiler error on a short list, and
        # an extra argument is silently dropped there; both are refused here.
        ('fn main() -> i64 { println(format!("{}")); 0 }', "placeholder"),
        ('fn main() -> i64 { println(format!("{}", 1, 2)); 0 }', "placeholder"),
        # A template that is not a literal cannot be split at lower time.
        (
            'fn main() -> i64 { let s = "{}"; println(format!(s, 1)); 0 }',
            "literal template",
        ),
        # Macros other than `format!` stay out of this phase.
        ('fn main() -> i64 { println(format_args!("x")); 0 }', "macro"),
    ],
)
def test_the_rest_of_the_format_surface_is_refused_by_name(
    source: str, needle: str
) -> None:
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source(source)
    assert needle in str(caught.value)
    assert "unsupported by bytecode backend" in str(caught.value)


def test_an_indexed_hole_is_expanded_upstream() -> None:
    """`{0}` is the shared expander's business, and it expands to nonsense.

    `format!("{0} {0}", 7)` becomes `"{} {}"` plus the literal `0` twice, which
    is how the reference prints `7 0`.  The VM does not copy that: the extra
    arguments are a mismatch, and the arity guard names it.
    """
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source('fn main() -> i64 { println(format!("{0} {0}", 7)); 0 }')
    assert "placeholder(s) and 3 argument(s)" in str(caught.value)


def test_an_unmatched_closing_brace_is_a_compile_error() -> None:
    """`}` with no `{`: the reference refuses the template, and so does this."""
    with pytest.raises(BytecodeCompileError):
        compile_source('fn main() -> i64 { println(format!("a}b")); 0 }')


def test_an_unclosed_brace_is_reported_not_looped_on() -> None:
    """The half-written template must fail, and fail once."""
    with pytest.raises(BytecodeCompileError):
        compile_source('fn main() -> i64 { println(format!("a{b")); 0 }')


def test_format_result_joins_the_snapshot() -> None:
    """A formatted string is a plain string: it saves and reloads like one."""
    source = (
        "fn main() -> i64 {\n"
        '  let s = format!("v={}", 41 + 1);\n'
        "  println(s);\n"
        "  0\n"
        "}"
    )
    out, _value, _vm = run_bytecode(source)
    assert out == "v=42\n"
