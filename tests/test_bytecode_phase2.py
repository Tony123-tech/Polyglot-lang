"""Phase 2 of the bytecode backend: function values and captures.

Acceptance for this phase:

1. A closure is a value of type ``fn(A) -> R``: it can be returned, passed as an
   argument, stored in a struct field, and called;
2. captures follow the reference lane exactly — a plain closure shares the
   variable (write it after the closure is built and the closure sees it), a
   ``move`` closure takes a copy;
3. everything here agrees with the python reference lane, except where that lane
   refuses the program (a statement-bodied closure body, which the python
   translator answers with E003) — those cases are marked as VM-only and are
   not parity claims;
4. constructs still outside the subset keep the clean refusal.

The parity baseline was measured on the python backend before implementing, so
the expectations below are the lane's answers, not this VM's.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

import pytest

from backends import get_backend
from bytecode import compile_source
from bytecode.vm import (
    BytecodeCompileError,
    BytecodeUnsupportedError,
    Cell,
    ClosureVal,
    VMError,
)
from compiler.core.lexer import lex
from compiler.core.parser import parse

ROOT = pathlib.Path(__file__).resolve().parents[1]


def reference_ns(source: str):
    return get_backend("python", trusted=True).compile(parse(lex(source)))


def bytecode_ns(source: str):
    return compile_source(source)


#: Programs the python reference lane also runs. Every expectation below was
#: read off that lane first (2026-12-30), then asserted against the VM.
CLOSURE_PARITY = {
    "return_closure": (
        "fn mk(n: i64) -> fn(i64) -> i64 { |x: i64| x + n }\n"
        "fn f(n: i64) -> i64 { mk(n)(5) }",
        "f",
        [(10,), (1,)],
    ),
    "capture_is_shared": (
        "fn f() -> i64 { let mut n = 1; let g = || n; n = 5; g() }",
        "f",
        [()],
    ),
    "move_capture_is_a_copy": (
        "fn f() -> i64 { let mut n = 1; let g = move || n; n = 5; g() }",
        "f",
        [()],
    ),
    "closure_as_argument": (
        "fn apply(g: fn(i64) -> i64, x: i64) -> i64 { g(x) }\n"
        "fn f() -> i64 { apply(|x: i64| x * 2, 21) }",
        "f",
        [()],
    ),
    "named_function_as_value": (
        "fn inc(x: i64) -> i64 { x + 1 }\n"
        "fn apply(g: fn(i64) -> i64, x: i64) -> i64 { g(x) }\n"
        "fn f() -> i64 { apply(inc, 4) }",
        "f",
        [()],
    ),
    "closure_returning_closure": (
        "fn mk(n: i64) -> fn(i64) -> fn(i64) -> i64 { |x: i64| |y: i64| x + y + n }\n"
        "fn f() -> i64 { mk(1)(2)(3) }",
        "f",
        [()],
    ),
    "closure_in_a_struct_field": (
        "struct Box { f: fn(i64) -> i64 }\n"
        "fn f() -> i64 { let b = Box { f: |x: i64| x + 1 }; b.f(4) }",
        "f",
        [()],
    ),
    "two_closures_hold_different_cells": (
        "fn mk(n: i64) -> fn() -> i64 { || n }\n"
        "fn f() -> i64 { let a = mk(1); let b = mk(2); a() + b() }",
        "f",
        [()],
    ),
    "captured_string": (
        'fn mk(s: String) -> fn() -> String { || s }\n'
        'fn f() -> String { mk("hi")() }',
        "f",
        [()],
    ),
    "capture_a_struct_and_read_a_field": (
        "struct P { x: i64 }\n"
        "fn mk(p: P) -> fn() -> i64 { || p.x }\n"
        "fn f() -> i64 { mk(P { x: 9 })() }",
        "f",
        [()],
    ),
    "capture_a_local_that_shadows_a_function": (
        "fn helper(n: i64) -> i64 { n * 2 }\n"
        "fn f() -> i64 { let helper = 3; let g = || helper + 1; g() }",
        "f",
        [()],
    ),
    "capture_a_parameter_twice": (
        "fn mk(a: i64) -> fn(i64) -> i64 { |x: i64| x * a + a }\n"
        "fn f() -> i64 { mk(3)(4) }",
        "f",
        [()],
    ),
}


@pytest.mark.parametrize("name", sorted(CLOSURE_PARITY))
def test_parity_with_the_python_lane(name):
    source, entry, cases = CLOSURE_PARITY[name]
    vm_ns = bytecode_ns(source)
    py_ns = reference_ns(source)
    for args in cases:
        expected = py_ns[entry](*args)
        actual = vm_ns[entry](*args)
        assert actual == expected, f"{name} {args}: {actual!r} != {expected!r}"


# ---------------------------------------------------------------------------
# Semantics that are easy to get wrong, pinned individually
# ---------------------------------------------------------------------------


def test_a_plain_closure_shares_the_variable():
    ns = bytecode_ns(
        "fn f() -> i64 { let mut n = 1; let g = || n; n = 5; g() }"
    )
    # A capture-by-value implementation answers 1 here; the reference answers 5.
    assert ns["f"]() == 5


def test_a_move_closure_takes_a_copy():
    ns = bytecode_ns(
        "fn f() -> i64 { let mut n = 1; let g = move || n; n = 5; g() }"
    )
    assert ns["f"]() == 1


def test_two_closures_from_two_calls_do_not_share_a_cell():
    ns = bytecode_ns(
        "fn mk(n: i64) -> fn() -> i64 { || n }\n"
        "fn f() -> i64 { let a = mk(1); let b = mk(2); a() + b() }"
    )
    assert ns["f"]() == 3


def test_the_cell_outlives_the_defining_call():
    # `mk` has returned by the time the closure runs: the value has to live in
    # the heap arena, not on the dead frame's slot.
    ns = bytecode_ns(
        "fn mk(n: i64) -> fn() -> i64 { || n }\nfn f() -> i64 { mk(41)() }"
    )
    assert ns["f"]() == 41


def test_a_closure_value_is_a_closure_not_a_plain_function():
    ns = bytecode_ns("fn mk(n: i64) -> fn(i64) -> i64 { |x: i64| x + n }\n"
                     "fn f() -> i64 { mk(1)(1) }")
    ns["f"]()
    closures = [
        obj for obj in ns["__vm__"].heap.objects if isinstance(obj, ClosureVal)
    ]
    assert closures and closures[0].fn.endswith("$cl1")


def test_closure_bodies_are_not_exported_as_entries():
    program = bytecode_ns("fn mk(n: i64) -> fn(i64) -> i64 { |x: i64| x + n }")
    assert "mk" in program["__bytecode__"].entries
    assert all("$cl" not in name for name in program["__bytecode__"].entries)
    # ... but the body is registered so a failure can disassemble it.
    assert any("$cl" in name for name in program["__bytecode__"].functions)


def test_closure_arity_is_checked_by_the_vm():
    ns = bytecode_ns("fn mk(n: i64) -> fn(i64) -> i64 { |x: i64| x + n }")
    closure = ns["mk"](2)
    assert isinstance(closure, ClosureVal)
    assert closure(1) == 3          # a closure handed to Python stays callable
    with pytest.raises(VMError):
        closure(1, 2)


def test_upvalues_are_cells_for_by_reference_captures():
    ns = bytecode_ns("fn mk(n: i64) -> fn(i64) -> i64 { |x: i64| x + n }")
    closure = ns["mk"](2)
    assert len(closure.upvalues) == 1
    assert isinstance(closure.upvalues[0], Cell)
    assert closure.upvalues[0].value == 2


# ---------------------------------------------------------------------------
# VM-only behaviour: outside the python lane, still well defined
# ---------------------------------------------------------------------------


def test_statement_bodied_closure_mutates_the_outer_cell():
    # The python lane answers E003 for a statement-bodied closure body ("name
    # the body as a function"), so this is not a parity case. The VM has full
    # frames, so it runs: three calls, three increments.
    source = (
        "fn make() -> fn() -> i64 { let mut n = 0; || { n = n + 1; n } }\n"
        "fn f() -> i64 { let c = make(); c(); c(); c() }"
    )
    assert bytecode_ns(source)["f"]() == 3


def test_nested_statement_bodied_closure_captures_two_levels():
    source = (
        "fn f() -> i64 {\n"
        "    let a = 2;\n"
        "    let h = |x: i64| { let k = |y: i64| x + y + a; k(1) };\n"
        "    h(10)\n"
        "}"
    )
    assert bytecode_ns(source)["f"]() == 13


def test_assignment_through_a_by_value_capture_is_refused():
    source = (
        "fn f() -> i64 {\n"
        "    let mut n = 0;\n"
        "    let g = move || { n = n + 1; n };\n"
        "    g()\n"
        "}"
    )
    with pytest.raises(BytecodeCompileError) as caught:
        compile_source(source)
    assert "copy" in str(caught.value)


def test_unbound_name_inside_a_closure_is_refused():
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source("fn f() -> i64 { let g = || missing; g() }")
    assert "unbound name 'missing'" in str(caught.value)


def test_a_closure_over_an_unsupported_body_still_refuses():
    # The refusal has to stay specific: the message names the construct, not the
    # closure that contains it.  (The `while` loop this test used in phase 2 now
    # runs, so it names `match` instead.)
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source(
            "fn f() -> i64 { let g = || { match 1 { 1 => 1 } }; g() }"
        )
    assert "match" in str(caught.value)


# ---------------------------------------------------------------------------
# Code shape
# ---------------------------------------------------------------------------


def test_disassembly_shows_the_capture_and_the_make():
    ns = bytecode_ns("fn mk(n: i64) -> fn(i64) -> i64 { |x: i64| x + n }")
    lines = ns["__vm__"].disassemble("mk")
    joined = "\n".join(lines)
    assert "LOAD_SLOT 0" in joined
    assert "MAKE_CLOSURE" in joined
    child = [name for name in ns["__vm__"].program.functions if "$cl" in name][0]
    child_lines = "\n".join(ns["__vm__"].disassemble(child))
    assert "LOAD_UPVALUE 0" in child_lines
    assert "DEREF" in child_lines


def test_a_captured_parameter_is_boxed_on_entry():
    ns = bytecode_ns("fn mk(n: i64) -> fn(i64) -> i64 { |x: i64| x + n }")
    vm = ns["__vm__"]
    fn = vm.program.functions["mk"]
    assert fn.boxed_params == (0,)
    closure = ns["mk"](7)
    assert isinstance(closure.upvalues[0], Cell)
    assert closure.upvalues[0].value == 7


# ---------------------------------------------------------------------------
# CLI: a closure program runs end to end
# ---------------------------------------------------------------------------


def test_cli_runs_a_closure_program(tmp_path):
    program = tmp_path / "closure.poly"
    program.write_text(
        "fn mk(n: i64) -> fn(i64) -> i64 { |x: i64| x + n }\n"
        "fn main() { let add5 = mk(5); print(add5(37)); }\n"
    )
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(program), "--backend", "bytecode"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "42"
