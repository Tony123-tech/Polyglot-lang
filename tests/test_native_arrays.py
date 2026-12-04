"""`[T; N]` has to mean an array on the native backend too (SPEC 10.140, 10.258).

The annotation fixes the length, so the initialiser cannot be a `Vec`: `let a:
[i64; 4] = vec![1, 2, 3, 4]` does not unify with `[i64; 4]` and the program
never reached Rust's compiler without an error. Indexing has the same shape of
problem from the other side — Rust indexes with `usize` only — so `a[i]` with
`i: i64` has to convert instead of failing.

Both tests here run the same source on the Python backend, which lowers the
array to a list, and on the native backend, which keeps Rust's array, and check
that the printed values agree.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from backends.rust.codegen import RustCodegen
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_f1_cli import _run_cli

WRITTEN_AND_READ = """\
fn main() -> i64 {
    let mut a: [i64; 4] = [0; 4];
    let mut i = 0;
    while i < 4 {
        a[i] = i * i;
        i = i + 1;
    }
    let b: [i64; 2] = [10, 20];
    println!("{} {} {}", a[3], a[i - 1], b[1]);
    return 0;
}
"""

FLOAT_LANES = """\
fn main() -> i64 {
    let b: [f32; 2] = [1.5, 2.25];
    println!("{}", (b[0] + b[1]) as i64);
    return 0;
}
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "arr.poly"
    path.write_text(source, encoding="utf-8")
    return path


def _run(tmp_path: Path, source: str, backend: str):
    previous = os.environ.get("POLYGLOT_CLI_SUBPROCESS")
    if backend == "native":
        os.environ["POLYGLOT_CLI_SUBPROCESS"] = "1"
    try:
        return _run_cli("run", str(_write(tmp_path, source)), "--backend", backend)
    finally:
        if backend == "native":
            if previous is None:
                os.environ.pop("POLYGLOT_CLI_SUBPROCESS", None)
            else:
                os.environ["POLYGLOT_CLI_SUBPROCESS"] = previous


@pytest.mark.parametrize("backend", ["python", "native"])
def test_an_annotated_array_is_written_through_an_integer_index(
    tmp_path: Path, backend: str
) -> None:
    result = _run(tmp_path, WRITTEN_AND_READ, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "9 9 20"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_a_float_array_keeps_its_lanes(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, FLOAT_LANES, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "3"


def test_the_native_backend_writes_an_array_literal_not_a_vec() -> None:
    """The regression was in codegen, so assert on the emitted Rust as well."""
    program = parse(
        lex("fn main() -> i64 {\n    let a: [i64; 2] = [1, 2];\n    a[0]\n}\n")
    )
    rust = RustCodegen().generate(program)
    assert "let a: [i64; 2] = [1, 2];" in rust
    assert "vec![1, 2]" not in rust


def test_a_vec_binding_still_gets_a_vec() -> None:
    """The array path must not swallow `Vec`, which is a growable value."""
    program = parse(lex("fn main() -> i64 {\n    let v = vec![1, 2];\n    v[0]\n}\n"))
    rust = RustCodegen().generate(program)
    assert "vec![1, 2]" in rust
