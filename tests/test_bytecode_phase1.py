"""Phase 1 of the bytecode backend: the value/frame subset.

The phase-1 contract, in the order the acceptance criteria state it:

1. ``polyglot run --backend bytecode`` executes ``examples/ffi/math.poly``'s
   ``add``: the CLI test below checks the printed result of a ``main`` that
   calls it, and :func:`test_math_poly_add_returns_five` checks the namespace
   entry the CLI calls.
2. Everything inside the subset agrees with the python reference lane.
3. A construct outside the subset raises ``BytecodeUnsupportedError`` with
   ``unsupported by bytecode backend ({PHASE})`` and names the construct;
   the tests read ``PHASE`` from the package so a bump does not rewrite them.
4. The other backends are untouched (no test in this file imports them for
   anything but the parity comparison).
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

import pytest

from backends import get_backend
from bytecode import compile_source
from bytecode.vm import PHASE
from bytecode.vm import (
    BytecodeCompileError,
    BytecodeUnsupportedError,
    EnumVal,
    Instr,
    Program,
    StructVal,
    VM,
    VMError,
)
from compiler.core.lexer import lex
from compiler.core.parser import parse

ROOT = pathlib.Path(__file__).resolve().parents[1]
MATH_POLY = ROOT / "examples" / "ffi" / "math.poly"


def reference_ns(source: str):
    """The python backend's namespace — the lane parity is measured against."""
    program = parse(lex(source))
    return get_backend("python", trusted=True).compile(program)


def bytecode_ns(source: str):
    return compile_source(source)


# ---------------------------------------------------------------------------
# 1. The minimal verified VM: math.poly's add
# ---------------------------------------------------------------------------


def test_registry_hands_out_the_seventh_backend():
    backend = get_backend("bytecode", trusted=True)
    assert backend.name == "bytecode"
    assert get_backend("bytecode", trusted=False).name == "bytecode"


def test_math_poly_add_returns_five():
    program = parse(lex(MATH_POLY.read_text()))
    ns = get_backend("bytecode", trusted=True).compile(program)
    assert ns["add"](2, 3) == 5


def test_math_poly_other_exports_match_the_reference():
    source = MATH_POLY.read_text()
    vm_ns = bytecode_ns(source)
    py_ns = reference_ns(source)
    for args in [(9, 1, 7), (-5, 1, 7), (3, 1, 7), (0, 0, 0)]:
        assert vm_ns["clamp"](*args) == py_ns["clamp"](*args)
    for value in (0, 21, -4):
        assert vm_ns["helper_scale"](value) == py_ns["helper_scale"](value)


def test_cli_run_prints_five_on_the_bytecode_backend(tmp_path):
    program = tmp_path / "five.poly"
    program.write_text(
        "fn add(a: i64, b: i64) -> i64 { a + b }\n"
        "fn main() { print(add(2, 3)); }\n"
    )
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(program), "--backend", "bytecode"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "5"


def test_cli_run_reports_the_phase_message_for_a_match(tmp_path):
    # Closures (phase 2), generators (phase 3), host calls (phase 4),
    # Closures, generators, host calls, tracing, `match`, `Vec` and `format!`
    # landed; `if let` is still outside.
    program = tmp_path / "if_let.poly"
    program.write_text(
        "fn f(o: Option<i64>) -> i64 { if let Some(v) = o { v } else { 0 } }\n"
        "fn main() { print(f(Some(1))); }\n"
    )
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(program), "--backend", "bytecode"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode != 0
    combined = result.stdout + result.stderr
    assert f"unsupported by bytecode backend ({PHASE})" in combined
    assert "if let" in combined


# ---------------------------------------------------------------------------
# 2. Parity with the python reference lane, inside the subset
# ---------------------------------------------------------------------------

PARITY_PROGRAMS = {
    "arithmetic": ("fn f(a: i64, b: i64) -> i64 { a * b + a - b }", [(3, 4), (-2, 5)]),
    "integer division truncates": (
        "fn f(a: i64, b: i64) -> i64 { a / b }",
        [(7, 2), (-7, 2), (7, -2)],
    ),
    "modulo keeps the dividend sign": (
        "fn f(a: i64, b: i64) -> i64 { a % b }",
        [(7, 3), (-7, 3), (7, -3)],
    ),
    "if/else chain": (
        "fn f(x: i64) -> i64 { if x < 0 { -1 } else if x == 0 { 0 } else { 1 } }",
        [(-9,), (0,), (9,)],
    ),
    "short-circuit and": (
        "fn f(a: i64, b: i64) -> bool { a > 0 && b > 0 }",
        [(1, 1), (1, -1), (-1, 1)],
    ),
    "short-circuit or": (
        "fn f(a: i64, b: i64) -> bool { a > 0 || b > 0 }",
        [(1, -1), (-1, -1), (-1, 3)],
    ),
    "not and negation": (
        "fn f(a: i64) -> i64 { if !(a == 1) { -a } else { a } }",
        [(1,), (4,)],
    ),
    "let then return": (
        "fn f(a: i64) -> i64 { let b = a + 1; let c = b * 2; c }",
        [(0,), (5,)],
    ),
    "reassignment": (
        "fn f(a: i64) -> i64 { let mut b = a; b = b * 3; b }",
        [(2,)],
    ),
    "recursion": (
        "fn f(n: i64) -> i64 { if n <= 1 { 1 } else { n * f(n - 1) } }",
        [(1,), (5,)],
    ),
    "string equality": (
        'fn f(a: String) -> bool { a == "hi" }',
        [("hi",), ("no",)],
    ),
    "string length": ('fn f(a: String) -> i64 { len(a) }', [("hello",), ("",)]),
}


@pytest.mark.parametrize("name", sorted(PARITY_PROGRAMS))
def test_parity_with_the_python_lane(name):
    source, cases = PARITY_PROGRAMS[name]
    vm_ns = bytecode_ns(source)
    py_ns = reference_ns(source)
    for args in cases:
        expected = py_ns["f"](*args)
        actual = vm_ns["f"](*args)
        assert actual == expected, f"{name} {args}: {actual!r} != {expected!r}"


# ---------------------------------------------------------------------------
# Aggregates: struct, enum, Option, Result
# ---------------------------------------------------------------------------


def test_struct_construction_and_field_read():
    source = (
        "struct Point { x: i64, y: i64 }\n"
        "fn sum(p: Point) -> i64 { p.x + p.y }\n"
        "fn build(a: i64, b: i64) -> Point { Point { x: a, y: b } }\n"
    )
    vm_ns = bytecode_ns(source)
    py_ns = reference_ns(source)
    assert vm_ns["sum"](vm_ns["build"](4, 6)) == py_ns["sum"](py_ns["build"](4, 6)) == 10
    assert vm_ns["build"](1, 2) == StructVal("Point", {"x": 1, "y": 2})


def test_enum_unit_and_payload_variants():
    source = (
        "enum Shape { Dot, Line(i64) }\n"
        "fn dot() -> Shape { Shape::Dot }\n"
        "fn line(n: i64) -> Shape { Shape::Line(n) }\n"
    )
    ns = bytecode_ns(source)
    assert ns["dot"]() == EnumVal("Shape", "Dot", ())
    assert ns["line"](7) == EnumVal("Shape", "Line", (7,))


def test_option_and_result_values():
    source = (
        "fn som(n: i64) -> Option<i64> { Some(n) }\n"
        "fn non() -> Option<i64> { None }\n"
        'fn ok(n: i64) -> Result<i64, String> { Ok(n) }\n'
        'fn bad() -> Result<i64, String> { Err("no") }\n'
    )
    ns = bytecode_ns(source)
    assert ns["som"](4) == EnumVal("Option", "Some", (4,))
    assert ns["non"]() == EnumVal("Option", "None", ())
    assert ns["ok"](1) == EnumVal("Result", "Ok", (1,))
    assert ns["bad"]() == EnumVal("Result", "Err", ("no",))


def test_values_are_allocated_on_the_heap():
    source = "fn mk(n: i64) -> Option<i64> { Some(n) }"
    ns = compile_source(source)
    ns["mk"](1)
    ns["mk"](2)
    assert ns["__vm__"].heap.live == 2


# ---------------------------------------------------------------------------
# 3. Outside the subset: a clean refusal, never a wrong answer
# ---------------------------------------------------------------------------

UNSUPPORTED = {
    # `defer`, `while`, `for` and `yield` left this table in phase 3; what is
    # still out is the pattern-matching and collection surface.
    "yield outside a generator": (
        "fn f() -> i64 { yield 1; 2 }",
        "not declared `Iterator<T>`",
    ),
    "while let": (
        "fn f(o: Option<i64>) -> i64 { while let Some(v) = o { } 1 }",
        "while let",
    ),
    "if let": (
        "fn f(o: Option<i64>) -> i64 { if let Some(v) = o { 1 } else { 2 } }",
        "if let",
    ),
    "tuple": ("fn f() -> i64 { let t = (1, 2); 0 }", "tuple"),
    "char arithmetic": ("fn f() -> i64 { 'a' + 1 }", "arithmetic on a char"),
    "char ordering": ("fn f(c: char) -> bool { c < 5 }", "comparison of a char"),
    "cast to a String": ("fn f() -> i64 { 1 as String }", "cast to `String`"),
    "formatting print": ('fn f() { print("x = {}", 1); }', "formatting"),
    "method call": ("fn f(a: String) -> i64 { a.len() }", "method call"),
}


@pytest.mark.parametrize("name", sorted(UNSUPPORTED))
def test_unsupported_constructs_raise_the_phase_message(name):
    source, hint = UNSUPPORTED[name]
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source(source)
    message = str(caught.value)
    assert message.startswith(f"unsupported by bytecode backend ({PHASE}):")
    assert hint in message, message


def test_assignment_to_an_immutable_binding_is_refused_like_e003():
    # The reference lane answers E003 here; a backend that ran it anyway would
    # make "the VM accepted it" mean something different from "the language
    # accepts it".
    with pytest.raises(BytecodeCompileError) as caught:
        compile_source("fn f(a: i64) -> i64 { let b = a; b = b * 3; b }")
    assert "immutable binding `b`" in str(caught.value)
    # ... and `let mut` is what makes the same body compile.
    assert bytecode_ns("fn f(a: i64) -> i64 { let mut b = a; b = b * 3; b }")["f"](2) == 6


def test_unsupported_error_is_a_not_implemented_error():
    # An `except NotImplementedError` in the CLI therefore reports it as a
    # backend gap rather than a crash in this project's own code.
    with pytest.raises(NotImplementedError):
        compile_source("fn f(n: i64) -> i64 { yield n }")


def test_closures_are_no_longer_refused():
    # The phase-1 refusal for `|x| ...` was lifted in phase 2; this test pins
    # the hand-over so a regression to "unsupported" is visible.
    ns = compile_source("fn f() -> i64 { let g = |x: i64| x + 1; g(4) }")
    assert ns["f"]() == 5


# ---------------------------------------------------------------------------
# The VM itself: opcodes, frames, and the guards that catch a bad lowering
# ---------------------------------------------------------------------------


def test_vm_executes_a_hand_written_function():
    program = Program()
    from bytecode.vm import Function

    program.functions["f"] = Function(
        name="f",
        params=["a"],
        code=[Instr("LOAD_SLOT", 0), Instr("LOAD_CONST", 3), Instr("BIN", "+"),
              Instr("RETURN")],
        slot_count=1,
    )
    vm = VM(program)
    assert vm.call("f", 2) == 5
    assert vm.steps == 4


def test_frames_do_not_leak_between_calls():
    source = (
        "fn inner(a: i64) -> i64 { let b = a + 1; b }\n"
        "fn outer(a: i64) -> i64 { let b = a * 10; b + inner(a) }\n"
    )
    ns = bytecode_ns(source)
    # `inner`'s `b` and `outer`'s `b` are different slots; a shared stack would
    # confuse them and this would answer 41 for both inputs.
    assert ns["outer"](1) == 12   # 1 * 10 + inner(1) = 10 + 2
    assert ns["outer"](2) == 23   # 2 * 10 + inner(2) = 20 + 3


def test_call_arity_is_checked():
    ns = bytecode_ns("fn f(a: i64) -> i64 { a }")
    with pytest.raises(VMError):
        ns["f"](1, 2)


def test_unknown_function_is_reported_by_the_vm():
    program = Program()
    with pytest.raises(VMError):
        VM(program).call("missing")


def test_running_off_the_end_is_reported():
    program = Program()
    from bytecode.vm import Function

    program.functions["f"] = Function(
        name="f", params=[], code=[Instr("LOAD_CONST", 1)], slot_count=0
    )
    with pytest.raises(VMError):
        VM(program).call("f")


def test_print_writes_one_line_per_call():
    source = "fn f() -> i64 { print(7); 1 }"
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    assert ns["f"]() == 1
    assert chunks == ["7\n"]


def test_disassembly_is_readable():
    ns = compile_source("fn f(a: i64, b: i64) -> i64 { a + b }")
    lines = ns["__vm__"].disassemble("f")
    assert lines[0] == "[0] LOAD_SLOT 0"
    # Phase 3 puts `MARK_EXIT` between the value and the return: the exit kind
    # (error or not) is decided from the value itself.
    assert lines[-2] == "[3] MARK_EXIT"
    assert lines[-1] == "[4] RETURN"
