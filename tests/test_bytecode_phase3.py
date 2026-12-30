"""Phase 3 of the bytecode backend: deferred statements, loops, generators.

Acceptance for this phase:

1. ``defer`` / ``errdefer`` run on every exit path the promise names —
   fall-through, ``return``, ``break``, ``continue``, ``?``, and a tail ``Err``
   — in the order the reference lane was measured to use (plain exits
   last-in-first-out; an error exit runs the ``errdefer`` group before the
   ``defer`` group, each LIFO);
2. the return value is computed *before* the defers run, so a deferred
   assignment cannot change what the caller receives;
3. loops work: ``while``, ``loop``, ``for i in a..b`` / ``a..=b``, ``break``,
   ``continue``, with the loop-body defers running on every way out;
4. a function declared ``Iterator<T>`` is a generator: calling it suspends
   instead of running, ``resume``/``send`` step it, ``yield from`` forwards,
   and the frame's locals survive the suspension;
5. everything here agrees with the python reference lane, except where that
   lane refuses the program (a block *expression* containing a defer, a
   statement-bodied closure); those cases are marked VM-only and are not
   parity claims;
6. constructs still outside the subset keep the clean refusal.

Every expectation below was read off the python lane first (2026-12-30), then
asserted against the VM — the literal is the lane's answer, not this VM's.
"""

from __future__ import annotations

import contextlib
import io
import pathlib
import subprocess
import sys

import pytest

from backends import get_backend
from bytecode import compile_source
from bytecode.vm import (
    BytecodeUnsupportedError,
    EnumVal,
    GeneratorVal,
    VMError,
)
from compiler.core.lexer import lex
from compiler.core.parser import parse

ROOT = pathlib.Path(__file__).resolve().parents[1]


def reference_ns(source: str):
    return get_backend("python", trusted=True).compile(parse(lex(source)))


def bytecode_ns(source: str):
    return compile_source(source)


def run_reference(source: str, entry: str = "main", *args) -> str:
    chunks = io.StringIO()
    with contextlib.redirect_stdout(chunks):
        reference_ns(source)[entry](*args)
    return chunks.getvalue()


def run_bytecode(source: str, entry: str = "main", *args) -> str:
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    ns[entry](*args)
    return "".join(chunks)


# ---------------------------------------------------------------------------
# 1-2. `defer` and `errdefer`
# ---------------------------------------------------------------------------

DEFER_PARITY = {
    "a_block_exit_runs_it": (
        "fn main() -> i64 { let mut n = 0; { defer n = n + 1; } println(n); n }",
        "1\n",
    ),
    "a_return_runs_it": (
        'fn f() -> i64 { defer println("cleanup"); return 7; }\n'
        "fn main() -> i64 { f() }",
        "cleanup\n",
    ),
    "a_break_runs_it": (
        "fn main() -> i64 {\n"
        "  let mut total = 0;\n"
        "  for i in 0..3 {\n"
        "    defer total = total + 10;\n"
        "    if i == 1 { break; }\n"
        "  }\n"
        "  println(total);\n"
        "  total\n"
        "}",
        "20\n",
    ),
    "a_continue_runs_it": (
        "fn main() -> i64 {\n"
        "  let mut seen = 0;\n"
        "  for i in 0..4 {\n"
        "    defer seen = seen + 1;\n"
        "    if i == 1 { continue; }\n"
        "    if i == 2 { break; }\n"
        "  }\n"
        "  println(seen);\n"
        "  seen\n"
        "}",
        "3\n",
    ),
    "a_while_iteration_runs_it": (
        "fn main() -> i64 {\n"
        "  let mut i = 0;\n"
        "  let mut seen = 0;\n"
        "  while i < 3 { defer seen = seen + 1; i = i + 1; }\n"
        "  println(seen);\n"
        "  seen\n"
        "}",
        "3\n",
    ),
    "last_in_first_out": (
        "fn main() -> i64 {\n"
        '  let mut n = 0;\n'
        '  defer println("first");\n'
        '  defer println("second");\n'
        '  defer println("third");\n'
        "  n = 5;\n"
        "  n\n"
        "}",
        "third\nsecond\nfirst\n",
    ),
    "it_reads_the_variable_at_exit": (
        "fn main() -> i64 { let mut n = 0; defer println(n); n = 5; n }",
        "5\n",
    ),
    "the_return_value_is_computed_first": (
        "fn f() -> i64 { let mut total = 0; defer { total = total + 255; } return total; }\n"
        "fn main() -> i64 { println(f()); f() }",
        "0\n",
    ),
    "a_return_inside_nested_blocks_runs_both": (
        "fn f() -> i64 {\n"
        "  let mut n = 0;\n"
        "  { defer n = n + 1; { defer n = n + 10; if n == 0 { return n + 100; } } }\n"
        "  n\n"
        "}\n"
        "fn main() -> i64 { println(f()); 0 }",
        "100\n",
    ),
    "an_if_block_runs_it_on_return": (
        'fn f(x: i64) -> i64 { if x > 0 { defer println("in-if"); return 1; } println("skip"); 0 }\n'
        "fn main() -> i64 { f(1); f(-1); 0 }",
        "in-if\nskip\n",
    ),
    "errdefers_run_before_defers": (
        'fn h() -> Result<i64, String> {\n'
        '  errdefer println("e1");\n'
        '  errdefer println("e2");\n'
        '  defer println("d1");\n'
        '  defer println("d2");\n'
        '  Err("bad")\n'
        "}\n"
        "fn main() -> i64 { h(); 0 }",
        "e2\ne1\nd2\nd1\n",
    ),
    "a_success_runs_only_defers": (
        'fn h() -> Result<i64, String> {\n'
        '  errdefer println("e1");\n'
        '  defer println("d1");\n'
        "  Ok(1)\n"
        "}\n"
        "fn main() -> i64 { h(); 0 }",
        "d1\n",
    ),
    "try_runs_the_error_group": (
        "fn g(x: i64) -> Result<i64, String> { if x > 0 { Ok(x) } else { Err(\"neg\") } }\n"
        'fn h(x: i64) -> Result<i64, String> {\n'
        '  defer println("defer");\n'
        '  errdefer println("errdefer");\n'
        "  let v = g(x)?;\n"
        "  Ok(v + 1)\n"
        "}\n"
        "fn main() -> i64 { h(-1); h(3); 0 }",
        "errdefer\ndefer\ndefer\n",
    ),
    "try_from_a_nested_block_runs_the_outer_scopes": (
        "fn h(x: i64) -> Result<i64, String> {\n"
        '  defer println("outer");\n'
        "  {\n"
        '    defer println("inner");\n'
        '    if x < 0 { Err("neg")?; }\n'
        '    println("body");\n'
        "  }\n"
        "  Ok(1)\n"
        "}\n"
        "fn main() -> i64 { h(1); h(-1); 0 }",
        "body\ninner\nouter\ninner\nouter\n",
    ),
}


@pytest.mark.parametrize("name", sorted(DEFER_PARITY))
def test_defer_matches_the_reference_lane(name):
    source, expected = DEFER_PARITY[name]
    assert run_reference(source) == expected
    assert run_bytecode(source) == expected


def test_defer_bodies_are_emitted_once_and_shared():
    # One body, several exit paths: falling through, `return` and `break` all
    # name the same block id, so the code is not copied onto each path.
    ns = compile_source(
        "fn f(x: i64) -> i64 { defer println(x); if x > 0 { return x; } x }"
    )
    vm = ns["__vm__"]
    program = ns["__bytecode__"]
    assert program.functions["f"].defer_entries.keys() == {0}
    lines = vm.disassemble("f")
    assert sum("PUSH_DEFER" in line for line in lines) == 1
    # Two exits name it: the `return` path and the fall-through of the body.
    assert sum("RUN_DEFERS" in line for line in lines) == 2
    assert any("SUB_RET" in line for line in lines)


def test_a_return_inside_defer_is_refused():
    # The reference lane answers `SyntaxWarning: 'return' in a 'finally' block`
    # and returns the deferred value; refusing is the honest half, because the
    # trampoline would have to unwind the queue it is running.
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source("fn f() -> i64 { defer return 5; 7 }")
    assert "`return` inside `defer`" in str(caught.value)


# ---------------------------------------------------------------------------
# 3. Loops
# ---------------------------------------------------------------------------

LOOP_PARITY = {
    "while_and_continue": (
        "fn main() -> i64 {\n"
        "  let mut k = 0;\n"
        "  let mut n = 0;\n"
        "  while k < 5 { k = k + 1; if k == 2 { continue; } n = n + 10; }\n"
        "  println(n);\n"
        "  n\n"
        "}",
        "40\n",
    ),
    "range_and_inclusive_range": (
        "fn main() -> i64 {\n"
        "  let mut a = 0;\n"
        "  for i in 0..3 { a = a + 1; }\n"
        "  let mut b = 0;\n"
        "  for i in 0..=3 { b = b + 1; }\n"
        "  println(a);\n"
        "  println(b);\n"
        "  0\n"
        "}",
        "3\n4\n",
    ),
    "loop_with_break": (
        "fn main() -> i64 { let mut m = 0; loop { m = m + 1; if m > 2 { break; } } println(m); m }",
        "3\n",
    ),
    "nested_loops_run_each_body_s_defers": (
        "fn main() -> i64 {\n"
        "  let mut log = 0;\n"
        "  for i in 0..3 {\n"
        "    defer log = log + 1;\n"
        "    for j in 0..3 { defer log = log + 10; if j == 1 { break; } }\n"
        "  }\n"
        "  println(log);\n"
        "  log\n"
        "}",
        "63\n",
    ),
    "a_return_inside_a_loop_runs_that_iteration_s_defer": (
        'fn f(n: i64) -> i64 {\n'
        '  for i in 0..10 { defer println("iter"); if i == n { return i * 2; } }\n'
        "  -1\n"
        "}\n"
        "fn main() -> i64 { println(f(2)); 0 }",
        "iter\niter\niter\n4\n",  # the three defers, then `println(f(2))`
    ),
    "a_try_inside_a_loop_leaves_on_the_first_error": (
        'fn g(x: i64) -> Result<i64, String> { if x > 0 { Ok(x) } else { Err("neg") } }\n'
        "fn h(x: i64) -> Result<i64, String> {\n"
        "  for i in 0..3 {\n"
        '    defer println("loop");\n'
        '    errdefer println("errcase");\n'
        "    let v = g(x)?;\n"
        "    if v > 100 { return Ok(v); }\n"
        "  }\n"
        "  Ok(0)\n"
        "}\n"
        "fn main() -> i64 { h(1); h(-1); 0 }",
        "loop\nloop\nloop\nerrcase\nloop\n",
    ),
    "for_loop_accumulates": (
        "fn main() -> i64 { let mut s = 0; for k in 1..5 { s = s + k; } println(s); s }",
        "10\n",
    ),
}


@pytest.mark.parametrize("name", sorted(LOOP_PARITY))
def test_loops_match_the_reference_lane(name):
    source, expected = LOOP_PARITY[name]
    assert run_reference(source) == expected
    assert run_bytecode(source) == expected


def test_an_empty_range_runs_the_body_zero_times():
    assert run_bytecode("fn main() -> i64 { let mut n = 0; for i in 3..3 { n = n + 1; } println(n); n }") == "0\n"


def test_break_with_a_value_is_refused():
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source("fn f() -> i64 { loop { break 3; } }")
    assert "`break` with a value" in str(caught.value)


def test_a_labelled_break_is_refused():
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source("fn f() -> i64 { 'outer: loop { break 'outer; } }")
    assert "labelled" in str(caught.value)


# ---------------------------------------------------------------------------
# 4. Generators
# ---------------------------------------------------------------------------

GENERATOR_PARITY = {
    "resume_then_send": (
        "fn echo() -> Iterator<i64> {\n"
        "  let got: i64 = yield 1;\n"
        "  yield got + 1;\n"
        "}\n"
        "fn main() -> i64 {\n"
        "  let it = echo();\n"
        "  println(it.resume());\n"
        "  println(it.send(7));\n"
        "  println(it.resume());\n"
        "  0\n"
        "}",
        "Some(1)\nSome(8)\nNone\n",
    ),
    "yield_from_forwards_send": (
        "fn echo() -> Iterator<i64> {\n"
        "  let got: i64 = yield 1;\n"
        "  yield got + 1;\n"
        "}\n"
        "fn relay() -> Iterator<i64> { yield from echo(); }\n"
        "fn main() -> i64 {\n"
        "  let it = relay();\n"
        "  println(it.resume());\n"
        "  println(it.send(7));\n"
        "  println(it.resume());\n"
        "  0\n"
        "}",
        "Some(1)\nSome(8)\nNone\n",
    ),
    "for_over_a_generator": (
        "fn count(n: i64) -> Iterator<i64> {\n"
        "  let mut i = 0;\n"
        "  while i < n { yield i; i = i + 1; }\n"
        "}\n"
        "fn main() -> i64 { let mut sum = 0; for v in count(4) { sum = sum + v; } println(sum); sum }",
        "6\n",
    ),
    "an_iterator_function_without_yield_completes_at_once": (
        "fn empty() -> Iterator<i64> { }\n"
        "fn main() -> i64 {\n"
        "  let it = empty();\n"
        "  println(it.resume());\n"
        "  println(it.resume());\n"
        "  0\n"
        "}",
        "None\nNone\n",
    ),
    "break_out_of_a_generator_loop": (
        "fn ones() -> Iterator<i64> { yield 1; yield 1; yield 1; }\n"
        "fn main() -> i64 {\n"
        "  let mut n = 0;\n"
        "  for v in ones() { n = n + v; if n >= 2 { break; } }\n"
        "  println(n);\n"
        "  n\n"
        "}",
        "2\n",
    ),
    "locals_survive_the_suspension": (
        "fn inner(x: i64) -> i64 { x * 3 }\n"
        "fn gen() -> Iterator<i64> {\n"
        "  let a = inner(2);\n"
        "  yield a;\n"
        "  let b = inner(a);\n"
        "  yield b;\n"
        "}\n"
        "fn main() -> i64 {\n"
        "  let it = gen();\n"
        "  println(it.resume());\n"
        "  println(it.resume());\n"
        "  println(it.resume());\n"
        "  0\n"
        "}",
        "Some(6)\nSome(18)\nNone\n",
    ),
    "defer_runs_when_the_generator_completes": (
        "fn gen() -> Iterator<i64> {\n"
        '  defer println("cleanup");\n'
        "  yield 1;\n"
        "  yield 2;\n"
        "}\n"
        "fn main() -> i64 {\n"
        "  let it = gen();\n"
        "  println(it.resume());\n"
        "  println(it.resume());\n"
        "  println(it.resume());\n"
        "  0\n"
        "}",
        "Some(1)\nSome(2)\ncleanup\nNone\n",
    ),
    "work_continues_after_the_delegation": (
        "fn inner() -> Iterator<i64> { yield 1; yield 2; }\n"
        "fn outer() -> Iterator<i64> { yield 0; yield from inner(); yield 9; }\n"
        "fn main() -> i64 {\n"
        "  let it = outer();\n"
        "  println(it.resume());\n"
        "  println(it.resume());\n"
        "  println(it.resume());\n"
        "  println(it.resume());\n"
        "  println(it.resume());\n"
        "  0\n"
        "}",
        "Some(0)\nSome(1)\nSome(2)\nSome(9)\nNone\n",
    ),
    "two_generators_interleave": (
        "fn counter() -> Iterator<i64> { let mut i = 0; while i < 3 { yield i; i = i + 1; } }\n"
        "fn main() -> i64 {\n"
        "  let a = counter();\n"
        "  let b = counter();\n"
        "  println(a.resume());\n"
        "  println(b.resume());\n"
        "  println(a.resume());\n"
        "  println(b.resume());\n"
        "  0\n"
        "}",
        "Some(0)\nSome(0)\nSome(1)\nSome(1)\n",
    ),
    "send_steers_the_loop": (
        "fn counter(n: i64) -> Iterator<i64> {\n"
        "  let mut i = 0;\n"
        "  while i < n {\n"
        "    let got: i64 = yield i;\n"
        "    if got > 100 { break; }\n"
        "    i = i + 1;\n"
        "  }\n"
        "}\n"
        "fn main() -> i64 {\n"
        "  let it = counter(5);\n"
        "  println(it.resume());\n"
        "  println(it.send(3));\n"
        "  println(it.send(200));\n"
        "  println(it.resume());\n"
        "  0\n"
        "}",
        "Some(0)\nSome(1)\nNone\nNone\n",
    ),
}


@pytest.mark.parametrize("name", sorted(GENERATOR_PARITY))
def test_generators_match_the_reference_lane(name):
    source, expected = GENERATOR_PARITY[name]
    assert run_reference(source) == expected
    assert run_bytecode(source) == expected


def test_calling_a_generator_does_not_run_the_body():
    ns = compile_source("fn gen() -> Iterator<i64> { yield 1; yield 2; }")
    vm = ns["__vm__"]
    it = ns["gen"]()
    assert isinstance(it, GeneratorVal)
    assert vm.steps == 0  # nothing executed yet
    assert it.frame.pc == 0
    assert it.resume() == EnumVal("Option", "Some", (1,))
    assert not it.done
    assert it.resume() == EnumVal("Option", "Some", (2,))
    assert it.resume() == EnumVal("Option", "None", ())
    assert it.done


def test_resuming_after_completion_keeps_answering_none():
    ns = compile_source("fn gen() -> Iterator<i64> { yield 1; }")
    it = ns["gen"]()
    it.resume()
    it.resume()
    for _ in range(3):
        assert it.resume() == EnumVal("Option", "None", ())


def test_a_suspended_frame_keeps_its_operand_stack():
    # `1 + (yield 2)` leaves the 1 on the stack across the suspension; the sent
    # value has to land on top of it (1 + 41), not replace it.
    ns = compile_source("fn gen() -> Iterator<i64> { let x = 1 + (yield 2); yield x; }")
    it = ns["gen"]()
    assert it.resume() == EnumVal("Option", "Some", (2,))
    assert it.frame.stack == [1]  # the partial `1 +` survived the suspension
    assert it.send(41) == EnumVal("Option", "Some", (42,))
    assert it.resume() == EnumVal("Option", "None", ())


def test_delegation_is_dropped_when_the_child_finishes():
    ns = compile_source(
        "fn inner() -> Iterator<i64> { yield 1; }\n"
        "fn outer() -> Iterator<i64> { yield from inner(); }\n"
        "fn main() -> i64 { outer(); 0 }"
    )
    it = ns["outer"]()
    assert it.resume() == EnumVal("Option", "Some", (1,))
    assert it.frame.delegate is not None
    assert it.resume() == EnumVal("Option", "None", ())
    assert it.frame.delegate is None


def test_yield_outside_a_generator_is_refused():
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source("fn f() -> i64 { yield 1; 2 }")
    assert "not declared `Iterator<T>`" in str(caught.value)


def test_try_outside_a_result_function_is_refused():
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source("fn f() -> i64 { let v = g()?; v }")
    assert "does not return a `Result`" in str(caught.value)


# ---------------------------------------------------------------------------
# 5. VM-only: shapes the python lane refuses
# ---------------------------------------------------------------------------

VM_ONLY = {
    "a_block_expression_holding_a_defer": (
        "fn h(x: i64) -> Result<i64, String> {\n"
        '  defer println("outer");\n'
        "  let r = {\n"
        '    defer println("inner");\n'
        '    if x < 0 { Err("neg")?; }\n'
        "    Ok(1)\n"
        "  };\n"
        "  r\n"
        "}\n"
        "fn main() -> i64 { h(1); h(-1); 0 }",
        "inner\nouter\ninner\nouter\n",
    ),
    "a_statement_bodied_closure_with_a_defer": (
        "fn main() -> i64 {\n"
        "  let mut n = 0;\n"
        '  let g = || { defer println("bye"); n = n + 1; n };\n'
        "  println(g());\n"
        "  println(n);\n"
        "  0\n"
        "}",
        "bye\n1\n1\n",
    ),
}


@pytest.mark.parametrize("name", sorted(VM_ONLY))
def test_vm_only_shapes_are_answered_by_the_vm(name):
    source, expected = VM_ONLY[name]
    assert run_bytecode(source) == expected


def test_the_reference_lane_really_refuses_those_shapes():
    # Pinning the difference, so "VM-only" keeps meaning "the other lane says no"
    # rather than "we did not check".
    for source, _expected in VM_ONLY.values():
        with pytest.raises(Exception) as caught:
            reference_ns(source)["main"]()
        assert "E003" in str(caught.value) or "unsupported" in str(caught.value).lower()


# ---------------------------------------------------------------------------
# 6. Code shape and CLI
# ---------------------------------------------------------------------------


def test_a_loop_lowers_to_jumps_with_a_unit_value():
    ns = compile_source("fn f(n: i64) -> i64 { let mut i = 0; while i < n { i = i + 1; } 7 }")
    lines = ns["__vm__"].disassemble("f")
    assert any("JUMP_IF_FALSE" in line for line in lines)
    # A loop is an expression of type `()`: it leaves one unit value behind.
    code = ns["__bytecode__"].functions["f"].code
    assert any(instr.op == "LOAD_CONST" and instr.arg is None for instr in code)


def test_cli_runs_a_generator_program(tmp_path):
    program = tmp_path / "gen.poly"
    program.write_text(
        "fn gen(n: i64) -> Iterator<i64> { let mut i = 0; while i < n { yield i; i = i + 1; } }\n"
        "fn main() -> i64 {\n"
        "  let mut sum = 0;\n"
        "  for v in gen(4) { sum = sum + v; }\n"
        "  println(sum);\n"
        "  sum\n"
        "}\n"
    )
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(program), "--backend", "bytecode"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[0] == "6"


def test_a_step_limit_still_stops_a_spinning_loop():
    from bytecode import Program, VM

    ns = compile_source("fn f() -> i64 { loop { } 0 }")
    vm = VM(ns["__bytecode__"], step_limit=200)
    with pytest.raises(VMError) as caught:
        vm.call("f")
    assert "step limit" in str(caught.value)
