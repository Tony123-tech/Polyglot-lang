"""Phase 4 of the bytecode backend: host calls and the ``std:time`` seam.

Acceptance for this phase:

1. a reserved host name (``__time_now_ms`` and the other four) is callable from
   a program — through a plain call, from inside a closure, from inside a
   generator, and from a loop body that owns a ``defer``;
2. a bare host name used as a value (``let f = __time_now_ms; f()``) works,
   because the reference lane allows it;
3. a malformed host call is the *same* ``E003`` the python lane reports — the
   arity comes from ``backends/errors.HOST_CALL_ARITIES``, the table both lanes
   read, not from a second copy here;
4. a host name outside this phase's five (``__fs_*``, ``__http_*`` ...) is
   refused by name at lower time, not silently absent;
5. the clock is injectable: ``MockClock`` makes a program's time readable
   without the wall clock, and it only advances when the program sleeps.

Where a parity claim is made, the expectation came from the python lane first
(2026-12-30) and the test compares both lanes; the mock-clock tests are VM-only
and say so, because a real clock has no fixed answer to compare against.
"""

from __future__ import annotations

import contextlib
import io
import pathlib

import pytest

from backends import get_backend
from backends.errors import TranslateError
from bytecode import MockClock, compile_source
from bytecode.vm import PHASE, BytecodeUnsupportedError, HostFn, VMError
from compiler.core.lexer import lex
from compiler.core.parser import parse

ROOT = pathlib.Path(__file__).resolve().parents[1]


def reference_ns(source: str):
    return get_backend("python", trusted=True).compile(parse(lex(source)))


def run_reference(source: str, entry: str = "main", *args) -> str:
    chunks = io.StringIO()
    with contextlib.redirect_stdout(chunks):
        reference_ns(source)[entry](*args)
    return chunks.getvalue()


def run_bytecode(source: str, entry: str = "main", *args, host=None) -> str:
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append, host=host)
    ns[entry](*args)
    return "".join(chunks)


def compile_error(source: str, *, backend: str = "bytecode"):
    """The exception the lane raises for a program it will not run."""
    with pytest.raises(Exception) as caught:
        if backend == "bytecode":
            compile_source(source)
        else:
            reference_ns(source)
    return caught.value


# ---------------------------------------------------------------------------
# 1. The five hooks, called every way a program can call them
# ---------------------------------------------------------------------------

TIME_PARITY = {
    # The clock is not a fixed value, so the claims are about shape: a positive
    # epoch, a monotonic counter that does not go backwards, unit from sleep.
    "now_ms_is_positive": (
        "fn main() -> i64 { println(__time_now_ms() > 0); 0 }",
        "true\n",
    ),
    "now_ns_is_not_smaller_than_ms": (
        "fn main() -> i64 { println(__time_now_ns() >= __time_now_ms()); 0 }",
        "true\n",
    ),
    "monotonic_is_non_negative": (
        "fn main() -> i64 { println(__time_monotonic_ms() >= 0); 0 }",
        "true\n",
    ),
    "monotonic_ns_is_non_negative": (
        "fn main() -> i64 { println(__time_monotonic_ns() >= 0); 0 }",
        "true\n",
    ),
    "sleep_returns_unit": (
        "fn main() -> i64 { println(__time_sleep_ms(1)); 0 }",
        "None\n",
    ),
    "a_bare_host_name_is_a_value": (
        "fn main() -> i64 { let f = __time_now_ms; println(f() > 0); 0 }",
        "true\n",
    ),
    "a_host_name_in_a_generator_argument": (
        "fn echoes(v: bool) -> Iterator<bool> { yield v; }\n"
        "fn main() -> i64 {\n"
        "  let it = echoes(__time_monotonic_ms() >= 0);\n"
        "  println(it.resume());\n"
        "  0\n"
        "}",
        "Some(True)\n",
    ),
    "inside_a_loop_that_defers": (
        "fn main() -> i64 {\n"
        "  let mut i = 0;\n"
        "  while i < 3 { defer println(\"clean\"); __time_sleep_ms(1); i = i + 1; }\n"
        "  println(__time_now_ms() > 0);\n"
        "  0\n"
        "}",
        "clean\nclean\nclean\ntrue\n",
    ),
    "inside_a_closure": (
        "fn main() -> i64 {\n"
        "  let f = | | __time_now_ms() > 0;\n"
        "  println(f());\n"
        "  0\n"
        "}",
        "true\n",
    ),
    "inside_a_generator": (
        "fn ticks() -> Iterator<bool> {\n"
        "  yield __time_now_ms() > 0;\n"
        "  yield __time_sleep_ms(1) == None;\n"
        "}\n"
        "fn main() -> i64 {\n"
        "  let it = ticks();\n"
        "  println(it.resume());\n"
        "  println(it.resume());\n"
        "  println(it.resume());\n"
        "  0\n"
        "}",
        "Some(True)\nSome(False)\nNone\n",
    ),
    "result_flows_through_arithmetic": (
        "fn main() -> i64 {\n"
        "  let a = __time_now_ms();\n"
        "  let b = __time_now_ms();\n"
        "  println(b >= a);\n"
        "  0\n"
        "}",
        "true\n",
    ),
}


@pytest.mark.parametrize("case", sorted(TIME_PARITY))
def test_the_time_seam_matches_the_reference_lane(case: str) -> None:
    source, expected = TIME_PARITY[case]
    assert run_reference(source) == expected, "the reference lane moved"
    assert run_bytecode(source) == expected


def test_the_mock_clock_is_what_a_test_sees() -> None:
    """VM-only: with an injected clock both lanes' *shape* claims still hold."""
    clock = MockClock()
    out = run_bytecode(
        "fn main() -> i64 { println(__time_now_ms()); println(__time_now_ns()); 0 }",
        host=clock.table,
    )
    assert out == "1700000000000\n1700000000000000000\n"


# ---------------------------------------------------------------------------
# 2. The mock clock: deterministic, and it only moves when the program sleeps
# ---------------------------------------------------------------------------


def test_the_mock_clock_does_not_move_on_its_own() -> None:
    clock = MockClock()
    out = run_bytecode(
        "fn main() -> i64 {\n"
        "  let a = __time_now_ms();\n"
        "  let b = __time_monotonic_ms();\n"
        "  let c = __time_now_ms();\n"
        "  println(a == c);\n"
        "  println(b == 0);\n"
        "  0\n"
        "}",
        host=clock.table,
    )
    assert out == "true\ntrue\n"
    assert clock.slept_ms == 0


def test_the_mock_clock_advances_by_exactly_what_the_program_slept() -> None:
    clock = MockClock()
    out = run_bytecode(
        "fn main() -> i64 {\n"
        "  __time_sleep_ms(5);\n"
        "  __time_sleep_ms(7);\n"
        "  println(__time_now_ms());\n"
        "  println(__time_monotonic_ms());\n"
        "  println(__time_now_ns());\n"
        "  0\n"
        "}",
        host=clock.table,
    )
    assert out == f"{clock.wall_ms}\n{clock.monotonic_ms}\n{clock.wall_ms * 1_000_000}\n"
    assert clock.slept_ms == 12
    assert clock.monotonic_ms == 12


def test_a_non_positive_sleep_does_not_rewind_the_clock() -> None:
    """The seam only sleeps for a positive request; the mock keeps that rule."""
    clock = MockClock()
    out = run_bytecode(
        "fn main() -> i64 {\n"
        "  println(__time_sleep_ms(-5));\n"
        "  println(__time_sleep_ms(0));\n"
        "  println(__time_monotonic_ms());\n"
        "  0\n"
        "}",
        host=clock.table,
    )
    assert out == "None\nNone\n0\n"
    assert clock.slept_ms == 0


def test_the_sleep_is_inside_a_defer_so_it_runs_on_the_way_out() -> None:
    clock = MockClock()
    out = run_bytecode(
        "fn f() -> i64 { defer __time_sleep_ms(3); return 9; }\n"
        "fn main() -> i64 { println(f()); 0 }",
        host=clock.table,
    )
    assert out == "9\n"
    assert clock.slept_ms == 3


# ---------------------------------------------------------------------------
# 3. A malformed host call is the shared E003
# ---------------------------------------------------------------------------

ARITY_CASES = {
    "too_many": "fn main() -> i64 { println(__time_now_ms(1)); 0 }",
    "too_few": "fn main() -> i64 { println(__time_sleep_ms()); 0 }",
    "wrong_for_sleep": "fn main() -> i64 { println(__time_sleep_ms(1, 2)); 0 }",
}


@pytest.mark.parametrize("case", sorted(ARITY_CASES))
def test_a_malformed_host_call_is_the_shared_e003(case: str) -> None:
    source = ARITY_CASES[case]
    reference = compile_error(source, backend="python")
    bytecode = compile_error(source, backend="bytecode")
    assert isinstance(reference, TranslateError)
    assert isinstance(bytecode, TranslateError)
    first_reference = str(reference).splitlines()[0]
    first_bytecode = str(bytecode).splitlines()[0]
    assert first_bytecode == first_reference
    assert first_reference.startswith("error[E003]: __time_")


# ---------------------------------------------------------------------------
# 4. The rest of the seam is refused by name
# ---------------------------------------------------------------------------

REFUSED_HOSTS = {
    "fs": "fn main() -> i64 { println(__fs_exists(\"/tmp\")); 0 }",
    "fs_write": "fn main() -> i64 { __fs_write_text(\"/tmp/x\", \"y\"); 0 }",
    "http": "fn main() -> i64 { __http_send(1, 2, 3, 4, 5); 0 }",
    "tcp": "fn main() -> i64 { __tcp_exchange(1, 2, 3, 4); 0 }",
    "as_value": "fn main() -> i64 { let f = __fs_exists; 0 }",
    "in_a_closure": "fn main() -> i64 { let f = | | __fs_exists(\"/tmp\"); 0 }",
}


@pytest.mark.parametrize("case", sorted(REFUSED_HOSTS))
def test_a_host_name_outside_the_phase_is_refused_by_name(case: str) -> None:
    source = REFUSED_HOSTS[case]
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source(source)
    message = str(caught.value)
    assert message.startswith(
        f"unsupported by bytecode backend ({PHASE}): host call '__"
    ), message
    assert "__" in message


def test_an_unknown_plain_name_is_still_a_plain_refusal() -> None:
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source("fn main() -> i64 { nope(1) }")
    assert "call to 'nope'" in str(caught.value)


def test_a_host_name_is_not_captured_by_a_closure() -> None:
    """It is resolved by name, so a closure over it needs no upvalue."""
    program = compile_source(
        "fn main() -> i64 { let f = | | __time_monotonic_ms() >= 0; println(f()); 0 }"
    )
    body = program["__bytecode__"].functions["main$cl1"]
    assert list(body.upvalues) == []
    assert any("CALL_HOST" in line for line in program["__vm__"].disassemble("main$cl1"))


# ---------------------------------------------------------------------------
# 5. Host calls through the namespace / CLI, and the injectable table
# ---------------------------------------------------------------------------


def test_a_host_function_reaches_the_host_as_a_value() -> None:
    ns = compile_source("fn now() -> i64 { __time_now_ms() }")
    assert ns["now"]() > 0


def test_an_injected_table_without_the_name_is_a_clear_vm_error() -> None:
    ns = compile_source("fn now() -> i64 { __time_now_ms() }", host={})
    with pytest.raises(VMError) as caught:
        ns["now"]()
    assert "__time_now_ms' is not wired" in str(caught.value)


def test_a_host_function_object_calls_back_into_its_vm() -> None:
    ns = compile_source(
        "fn pick() -> i64 { __time_monotonic_ms }", host=MockClock().table
    )
    value = ns["pick"]()
    assert isinstance(value, HostFn)
    assert value() == 0
    assert repr(value) == "<host __time_monotonic_ms>"


def test_the_disassembly_names_the_host_call() -> None:
    program = compile_source("fn main() -> i64 { __time_sleep_ms(1); 0 }")
    lines = program["__vm__"].disassemble("main")
    assert any(line.startswith("[") and "CALL_HOST" in line for line in lines)
    assert any("__time_sleep_ms" in line for line in lines)


def test_cli_runs_a_program_that_uses_the_seam() -> None:
    import subprocess
    import sys

    source = (
        'fn main() -> i64 { println(__time_now_ms() > 0); println(__time_sleep_ms(1)); 0 }'
    )
    path = ROOT / "build" / "pytest-bytecode-phase4-cli.poly"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)
    try:
        done = subprocess.run(
            [sys.executable, "-m", "api.cli", "run", str(path), "--backend", "bytecode"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
    finally:
        path.unlink(missing_ok=True)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[:2] == ["true", "None"]
