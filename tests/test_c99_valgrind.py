"""Valgrind leak gate for the c99 backend's RAII drop paths.

A ``.so`` loaded over ctypes into an uninstrumented Python process does not fire
LSan's exit-time scan, so leak detection for the shared-library scenario falls
back to memcheck (see NOTES.md, local toolchain section). Running the whole
Python harness under valgrind is slow and drowns the report in interpreter
allocations; instead this gate compiles the generated translation unit as a
standalone executable whose ``main`` calls every emitted function, then runs
that binary under memcheck. A standalone target has no Python heap noise, so any
definite loss or invalid free attributes straight to the generated ``pg_*`` code.

The gate is marked ``slow``: memcheck is orders of magnitude slower than a
cached ctypes load, and the fast lane stays Python-only. It skips itself where
no C compiler or valgrind is on PATH.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from backends.c99.codegen import CCodeGen
from backends.c99.compiler import find_cc
from backends.move_check import check_moves
from compiler.analysis.monomorph import monomorphize
from compiler.core.lexer import lex
from compiler.core.parser import parse

pytestmark = [
    pytest.mark.skipif(
        shutil.which("cc") is None and shutil.which("gcc") is None,
        reason="no C compiler on PATH",
    ),
    pytest.mark.skipif(shutil.which("valgrind") is None, reason="valgrind not on PATH"),
    pytest.mark.slow,
]


def _program(source: str):
    return parse(lex(source))


def _compile_standalone(source: str, tmp_path: Path) -> Path:
    """Emit the program and compile it to a standalone memcheck executable."""
    program = _program(source)
    check_moves(program)
    gen = CCodeGen(program=monomorphize(program))
    body = gen.emit()

    calls: list[str] = []
    for _, c_name, param_types, _ in gen.signatures():
        # The gate covers the current owned-slice: every test function takes
        # scalars by value and none crosses the FFI boundary, so arguments are
        # not needed here. Refuse silently rather than fabricating defaults if
        # a future parameter slips in.
        assert not param_types, f"valgrind gate has no args for {c_name}"
        calls.append(f"    (void){c_name}();")

    main = "int main(void) {\n" + "\n".join(calls) + "\n    return 0;\n}\n"
    c_path = tmp_path / "gate.c"
    c_path.write_text(body + main, encoding="utf-8")

    exe = tmp_path / "gate"
    completed = subprocess.run(
        # The math prelude is part of every translation unit, so `-lm` is
        # needed even when the program under test never calls a root.
        [find_cc(), "-std=c99", "-O0", "-g", "-o", str(exe), str(c_path), "-lm"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return exe


def _memcheck(exe: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            shutil.which("valgrind") or "valgrind",
            "--leak-check=full",
            "--show-leak-kinds=definite",
            "--errors-for-leak-kinds=definite",
            "--error-exitcode=1",
            str(exe),
        ],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def _memcheck_report(proc: subprocess.CompletedProcess[str]) -> tuple[int, int]:
    """Return ``(live_bytes_at_exit, error_count)`` from memcheck output.

    When nothing is leaked memcheck omits the per-kind ``definitely lost``
    detail line and only prints the heap summary, so the live-byte count is
    read from ``in use at exit`` instead. The standalone binary has no global
    or reachable heap holding allocations on purpose, so any in-use block is a
    definite leak from the generated code.
    """
    output = proc.stderr
    live = re.search(r"in use at exit:\s*(\d+) bytes", output)
    errors = re.search(r"ERROR SUMMARY:\s*(\d+) errors", output)
    return (
        int(live.group(1)) if live else -1,
        int(errors.group(1)) if errors else -1,
    )


# Every function here owns at least one ``Vec<i64>`` (directly or wrapped in an
# ``Option``) and exercises a different exit path: function tail, block exit,
# moved binding, early ``return``, ``break``, ``continue``, a ``return`` inside a
# loop, a nested break, and a tagged-union match over a vector payload.
MATRIX_SOURCE = """
fn tail() -> i64 { let a = vec![1, 2]; let b = vec![3, 4]; b[1] + a[0] }
fn moved() -> i64 { let x = vec![4, 5, 6]; let y = x; y[2] }
fn early_return() -> i64 { let v = vec![1, 2]; return v[0]; }
fn on_break() -> i64 { let v = vec![1, 2]; loop { let inner = vec![9]; break; } v[0] }
fn on_continue() -> i64 {
    let v = vec![1, 2];
    let mut acc = 0;
    for i in 0..3 {
        let inner = vec![7, i];
        if i == 1 { continue; }
        acc = acc + inner[0];
    }
    acc + v[0]
}
fn return_in_loop() -> i64 {
    let outer = vec![3, 4];
    loop { let inner = vec![5]; return inner[0] + outer[1]; }
    0
}
fn nested_break() -> i64 {
    let outer = vec![1, 2];
    loop {
        let b1 = vec![8];
        loop { let b2 = vec![9]; break; }
        break;
    }
    outer[0]
}
fn option_vec() -> i64 {
    let o: Option<Vec<i64>> = Some(vec![1, 2]);
    match o { Some(v) => v[1], None => 0 }
}
"""

# A high-iteration loop stresses the per-iteration drop: each round creates a
# vector, and the even rounds leave through ``continue`` while the odd rounds
# fall through the normal loop exit. A missing edge drop leaks one vector per
# skipped round, which memcheck reports as a large definite loss.
STRESS_SOURCE = """
fn stress() -> i64 {
    let mut acc = 0;
    for i in 0..500 {
        let w = vec![i, i + 1];
        if i % 2 == 0 { continue; }
        acc = acc + w[0];
    }
    acc
}
"""


# The hash containers own both a slot array and one heap copy per live key.
# `map_remove_path` is the interesting one: a removed key must be freed at
# remove time, or it becomes an unreachable tombstone the drop never visits.
MAP_SOURCE = """
fn map_tail() -> i64 {
    let mut m: HashMap<String, i64> = HashMap::new();
    m.insert("alpha", 1);
    m.insert("beta", 2);
    m.insert("gamma", 3);
    m.len() as i64
}
fn map_grow_and_read() -> i64 {
    let mut m: HashMap<String, i64> = HashMap::new();
    for i in 0..40 { m.insert("k", i); }
    m.get("k").unwrap_or(-1)
}
fn map_remove_path() -> i64 {
    let mut m: HashMap<String, i64> = HashMap::new();
    m.insert("alpha", 1);
    m.insert("beta", 2);
    m.remove("beta");
    m.len() as i64
}
fn set_tail() -> i64 {
    let mut s: HashSet<i64> = HashSet::new();
    s.insert(1);
    s.insert(2);
    s.remove(2);
    s.len() as i64
}
"""


@pytest.mark.parametrize(
    "source",
    [MATRIX_SOURCE, STRESS_SOURCE, MAP_SOURCE],
    ids=["matrix", "stress", "map"],
)
def test_generated_functions_have_no_definite_leak(source: str, tmp_path: Path):
    exe = _compile_standalone(source, tmp_path)
    proc = _memcheck(exe)
    live, errors = _memcheck_report(proc)
    assert proc.returncode == 0, proc.stderr
    assert live == 0, f"leaked {live} bytes still in use at exit:\n{proc.stderr}"
    assert errors == 0, f"memcheck reported errors:\n{proc.stderr}"
