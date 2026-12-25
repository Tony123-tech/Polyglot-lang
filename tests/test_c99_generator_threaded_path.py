"""The c99 generator on the `__APPLE__` branch: one thread, not one stack.

Everywhere else the generator is a `swapcontext` pair, so the body stops exactly
where it yielded and `let got = yield x;` reads the value the caller sent with
the *next* resume. macOS has no portable `swapcontext`, so there the body runs on
its own thread and the two sides meet through a mutex.

That thread can run ahead. When it does, `yield` returns before the caller has
written the value it is about to send, and a `send(7)` arrives one step late —
silently, with a plausible number instead of an error. The fix is a counted
handshake (`produced` / `taken` / `resumed`); this test compiles the same program
twice, once plain and once with `-D__APPLE__`, and requires the two to agree with
the reference answer.
"""

from __future__ import annotations

import ctypes
import subprocess
from pathlib import Path

import pytest

from backends.c99.codegen import CCodeGen
from backends.c99.compiler import find_cc
from compiler.core.include_expander import load_program

RELAY = """\
fn echo() -> Iterator<i64> {
    let got: i64 = yield 1;
    yield got + 1;
}
fn relay() -> Iterator<i64> { yield from echo(); }
fn main() -> i64 {
    let it: Iterator<i64> = relay();
    let a: Option<i64> = it.resume();
    let b: Option<i64> = it.send(7);
    let c: Option<i64> = it.resume();
    let x: i64 = match a { Some(v) => v, None => -1 };
    let y: i64 = match b { Some(v) => v, None => -1 };
    let z: i64 = match c { Some(v) => v, None => -1 };
    x * 100 + y * 10 + z
}
"""

NESTED = """\
include!("std:iter");

fn numbers(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n { yield i; i = i + 1; }
}

fn main() -> i64 {
    let mut score = sum(numbers(4)) + count(numbers(3)) + product(numbers(4));
    if contains(numbers(3), 2) { score = score + 1; }
    if !contains(numbers(3), 9) { score = score + 1; }
    score
}
"""


def _run(tmp_path: Path, name: str, source: str, *, threaded: bool) -> int:
    cc = find_cc()
    if cc is None:
        pytest.skip("no C compiler on this machine")
    program = tmp_path / f"{name}.poly"
    program.write_text(source, encoding="utf-8")
    c_source = CCodeGen(program=load_program(program)).emit()
    tag = "threaded" if threaded else "stack"
    c_file = tmp_path / f"{name}_{tag}.c"
    c_file.write_text(c_source, encoding="utf-8")
    library = tmp_path / f"{name}_{tag}.so"
    command = [cc]
    if threaded:
        # The one thing a macOS host would define for free.
        command.append("-D__APPLE__")
    command += [
        "-shared",
        "-fPIC",
        "-O2",
        str(c_file),
        "-o",
        str(library),
        "-lpthread",
        "-lm",
    ]
    build = subprocess.run(command, check=False, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    loaded = ctypes.CDLL(str(library))
    loaded.pg_main.restype = ctypes.c_longlong
    return int(loaded.pg_main())


@pytest.mark.parametrize(
    ("name", "source", "expected"), [("relay", RELAY, 179), ("nested", NESTED, 11)]
)
def test_the_threaded_path_agrees_with_the_stack_path(
    tmp_path: Path, name: str, source: str, expected: int
) -> None:
    assert _run(tmp_path, name, source, threaded=False) == expected
    assert _run(tmp_path, name, source, threaded=True) == expected
