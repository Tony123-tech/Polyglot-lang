"""`yield` generators across the four lanes.

The suspend-frame planner (item 244) landed first. This file pins the emission
that sits on top of it: C99 uses a `ucontext` stackful coroutine (a pthread on
macOS), Zig lowers each generator to a frame plus a `pc` switch, the python lane
uses native generators, and the wasm lane lowers each generator to a suspended
frame with a pc dispatch loop, so a `for` loop advances one `yield` at a time and
an infinite generator is observable through `break`.
"""

from __future__ import annotations

import shutil
import sys

import pytest

from backends import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse

#: LeakSanitizer exists on Linux and on nothing else, and ASan refuses to start
#: when `detect_leaks=1` names a feature it does not have: on macOS the whole run
#: aborts with `detect_leaks is not supported on this platform` instead of
#: reporting anything about the program. Memory errors are still caught there;
#: only the leak half of the check is off, so the answer is still honest.


def _asan_env() -> dict[str, str]:
    """ASan options, with leak detection only where LSan exists."""
    options = "abort_on_error=1"
    if sys.platform != "darwin":
        options = "detect_leaks=1:" + options
    return {"ASAN_OPTIONS": options, "PATH": "/usr/bin:/bin"}


GENERATOR = """
fn numbers(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n {
        yield i;
        i = i + 1;
    }
}

fn main() -> i64 {
    let mut total: i64 = 0;
    for value in numbers(3) {
        total = total + value;
    }
    total
}
"""

YIELD_FROM = """
fn inner(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n {
        yield i * 10;
        i = i + 1;
    }
}

fn outer(n: i64) -> Iterator<i64> {
    yield 100;
    yield from inner(n);
    yield 200;
}

fn main() -> i64 {
    let mut total: i64 = 0;
    for x in outer(3) {
        total = total + x;
    }
    total
}
"""

SEND_AND_RESUME = """
fn ask() -> Iterator<i64> {
    let a: i64 = yield 10;
    yield a + 15;
}

fn main() -> i64 {
    let g: Iterator<i64> = ask();
    let first: Option<i64> = g.resume();
    let a: i64 = match first { Some(v) => v, None => 0 };
    let second: Option<i64> = g.send(5);
    let b: i64 = match second { Some(v) => v, None => 0 };
    a + b
}
"""


FORWARD_SEND = """
fn inner(a: i64) -> Iterator<i64> {
    yield 1;
    let x = yield a + 10;
    yield x;
}

fn outer() -> Iterator<i64> {
    yield from inner(5);
}

fn main() -> i64 {
    let g: Iterator<i64> = outer();
    let first: Option<i64> = g.resume();
    let a: i64 = match first { Some(v) => v, None => 0 };
    let second: Option<i64> = g.send(5);
    let b: i64 = match second { Some(v) => v, None => 0 };
    a + b
}
"""

INFINITE = """
fn naturals() -> Iterator<i64> {
    let mut i = 0;
    while true {
        yield i;
        i = i + 1;
    }
}

fn main() -> i64 {
    let mut s = 0;
    for x in naturals() {
        if x > 3 { break; }
        s = s + x;
    }
    s
}
"""


def _run(lane: str, source: str) -> int:
    namespace = get_backend(lane, trusted=True).compile(parse(lex(source)))
    return namespace["main"]()


def test_python_generator_runs() -> None:
    assert _run("python", GENERATOR) == 3


def test_python_yield_from_runs() -> None:
    assert _run("python", YIELD_FROM) == 330


def test_python_resume_and_send_run() -> None:
    assert _run("python", SEND_AND_RESUME) == 30


def test_c99_generator_runs() -> None:
    assert _run("c99", GENERATOR) == 3


def test_c99_yield_from_runs() -> None:
    assert _run("c99", YIELD_FROM) == 330


def test_c99_resume_and_send_run() -> None:
    assert _run("c99", SEND_AND_RESUME) == 30


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_generator_runs() -> None:
    assert _run("zig", GENERATOR) == 3


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_yield_from_runs() -> None:
    assert _run("zig", YIELD_FROM) == 330


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_resume_and_send_run() -> None:
    assert _run("zig", SEND_AND_RESUME) == 30


def test_wasm_generator_and_for_runs() -> None:
    pytest.importorskip("wasmtime")
    assert _run("wasm", GENERATOR) == 3


def test_wasm_yield_from_runs() -> None:
    pytest.importorskip("wasmtime")
    assert _run("wasm", YIELD_FROM) == 330


def test_c99_yield_from_forwards_send() -> None:
    assert _run("c99", FORWARD_SEND) == 16


def test_python_yield_from_forwards_send() -> None:
    assert _run("python", FORWARD_SEND) == 16


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_yield_from_forwards_send() -> None:
    assert _run("zig", FORWARD_SEND) == 16


def test_wasm_resume_and_send_run() -> None:
    pytest.importorskip("wasmtime")
    assert _run("wasm", SEND_AND_RESUME) == 30


def test_wasm_yield_from_forwards_send() -> None:
    pytest.importorskip("wasmtime")
    assert _run("wasm", FORWARD_SEND) == 16


def test_wasm_generator_can_consume_another_generator() -> None:
    pytest.importorskip("wasmtime")
    source = """
fn naturals() -> Iterator<i64> {
    let mut i = 0;
    while true { yield i; i = i + 1; }
}

fn pick() -> Iterator<i64> {
    for x in naturals() {
        if x > 2 { break; }
        if x == 1 { continue; }
        yield x;
    }
}

fn main() -> i64 {
    let mut s = 0;
    for y in pick() { s = s + y; }
    s
}
"""
    assert _run("wasm", source) == 2


def test_wasm_generator_is_lazy() -> None:
    pytest.importorskip("wasmtime")
    assert _run("wasm", INFINITE) == 6


STRING_GENERATOR = """
fn echo() -> Iterator<String> {
    let a: String = yield "start";
    yield a;
}

fn main() -> i64 {
    let g: Iterator<String> = echo();
    let first: Option<String> = g.resume();
    let x: String = match first { Some(v) => v, None => "z" };
    let second: Option<String> = g.send("hello");
    let y: String = match second { Some(v) => v, None => "n" };
    let mut n: i64 = 0;
    if x == "start" { n = n + 1; }
    if y == "hello" { n = n + 2; }
    n
}
"""

SCALAR_GENERATOR = """
fn flag() -> Iterator<bool> {
    let a: bool = yield true;
    yield a;
}

fn half() -> Iterator<f64> {
    yield 1.5;
}

fn main() -> i64 {
    let g: Iterator<bool> = flag();
    let first: Option<bool> = g.resume();
    let x: bool = match first { Some(v) => v, None => false };
    let second: Option<bool> = g.send(true);
    let y: bool = match second { Some(v) => v, None => false };
    let h: Iterator<f64> = half();
    let value: Option<f64> = h.resume();
    let z: f64 = match value { Some(v) => v, None => 0.0 };
    let mut n: i64 = 0;
    if x { n = n + 1; }
    if y { n = n + 2; }
    if z > 1.0 { n = n + 4; }
    n
}
"""


def test_c99_string_generator_roundtrip() -> None:
    assert _run("c99", STRING_GENERATOR) == 3


def test_c99_bool_and_f64_generators() -> None:
    assert _run("c99", SCALAR_GENERATOR) == 7


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_string_generator_roundtrip() -> None:
    assert _run("zig", STRING_GENERATOR) == 3


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_bool_and_f64_generators() -> None:
    assert _run("zig", SCALAR_GENERATOR) == 7


def test_wasm_string_generator_roundtrip() -> None:
    pytest.importorskip("wasmtime")
    assert _run("wasm", STRING_GENERATOR) == 3


def test_wasm_bool_generator_roundtrip() -> None:
    pytest.importorskip("wasmtime")
    source = """
fn flag() -> Iterator<bool> {
    let a: bool = yield true;
    yield a;
}

fn main() -> i64 {
    let g: Iterator<bool> = flag();
    let first: Option<bool> = g.resume();
    let x: bool = match first { Some(v) => v, None => false };
    let second: Option<bool> = g.send(true);
    let y: bool = match second { Some(v) => v, None => false };
    let mut n: i64 = 0;
    if x { n = n + 1; }
    if y { n = n + 2; }
    n
}
"""
    assert _run("wasm", source) == 3


def test_wasm_runtime_option_match_lowers_an_expression() -> None:
    pytest.importorskip("wasmtime")
    source = """
fn ask() -> Iterator<i64> {
    let a: i64 = yield 10;
    yield a;
}

fn main() -> i64 {
    let g: Iterator<i64> = ask();
    let first: Option<i64> = g.resume();
    let a: i64 = match first { Some(v) => { let w = v + 1; w * 2 }, None => 7 };
    a
}
"""
    assert _run("wasm", source) == 22


def test_wasm_option_cell_is_static() -> None:
    from backends.wasm.codegen import WasmCodegen

    wat = WasmCodegen().generate(parse(lex(SEND_AND_RESUME)))
    assert "__gen_option (param $cell i32)" in wat
    assert "__gen_resume (param $p i32) (param $cell i32)" in wat
    assert "__poly_alloc (i32.const 16)" not in wat


def test_wasm_break_frees_the_inner_frame() -> None:
    from backends.wasm.codegen import WasmCodegen

    wat = WasmCodegen().generate(parse(lex(INFINITE)))
    assert wat.count("(call $__poly_free") >= 2


def test_python_async_generator_runs() -> None:
    import asyncio

    source = """
async fn count(limit: i64) -> AsyncIterator<i64> {
    let mut i: i64 = 0;
    while i < limit {
        yield i;
        i = i + 1;
    }
}
"""
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))

    async def collect() -> list[int]:
        return [value async for value in namespace["count"](3)]

    assert asyncio.run(collect()) == [0, 1, 2]


def test_python_async_generator_accepts_asend() -> None:
    import asyncio

    source = """
async fn echo() -> AsyncIterator<i64> {
    let x: i64 = yield 1;
    yield x + 1;
}
"""
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))

    async def drive() -> tuple[int, int]:
        agen = namespace["echo"]()
        first = await agen.__anext__()
        second = await agen.asend(5)
        return first, second

    assert asyncio.run(drive()) == (1, 6)


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_graph_build_links_libc_for_generators(tmp_path) -> None:
    from zig.backend import ZigBackend

    backend = ZigBackend(
        cache_dir=tmp_path / "cache", use_build_graph=True, trusted=True
    )
    namespace = backend.compile(parse(lex(STRING_GENERATOR)))
    assert namespace["main"]() == 3


NESTED_CONTROL_FLOW = """
fn small() -> Iterator<i64> {
    yield 1;
    yield 2;
    yield 3;
}

fn filtered() -> Iterator<i64> {
    for v in small() {
        if v == 2 {
            continue;
        }
        if v > 2 {
            break;
        }
        yield v * 10;
    }
    yield 99;
}

fn main() -> i64 {
    let mut total: i64 = 0;
    for x in filtered() {
        total = total + x;
    }
    total
}
"""


DEEP_LOOP_AND_YIELD_FROM = """
fn digits() -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < 3 {
        let mut j: i64 = 0;
        while j < 2 {
            yield i * 10 + j;
            j = j + 1;
        }
        i = i + 1;
    }
}

fn all() -> Iterator<i64> {
    yield from digits();
    yield 999;
}

fn main() -> i64 {
    let mut total: i64 = 0;
    for x in all() {
        total = total + x;
    }
    total
}
"""


def test_python_nested_generator_control_flow() -> None:
    assert _run("python", NESTED_CONTROL_FLOW) == 109
    assert _run("python", DEEP_LOOP_AND_YIELD_FROM) == 1062


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_nested_generator_control_flow() -> None:
    """`for` over a generator, `break`, `continue` and `yield from` inside one.

    A state machine has no host stack to unwind, so these are the cases where a
    lowering mistake shows up as a wrong number rather than a crash.
    """
    assert _run("zig", NESTED_CONTROL_FLOW) == 109
    assert _run("zig", DEEP_LOOP_AND_YIELD_FROM) == 1062


GENERATOR_OVER_LOCAL_CONTAINERS = """
fn walk() -> Iterator<i64> {
    let items = vec![10, 20, 30];
    let mut total: i64 = 0;
    for v in items {
        if v == 20 {
            continue;
        }
        total = total + v;
        yield v;
    }
    yield total;
}

fn doubled(source: Iterator<i64>) -> Iterator<i64> {
    for value in source {
        yield value * 2;
    }
}

fn main() -> i64 {
    let mut sum: i64 = 0;
    for x in walk() {
        sum = sum + x;
    }
    for y in doubled(walk()) {
        sum = sum + y;
    }
    sum
}
"""


def test_python_generator_over_local_containers() -> None:
    assert _run("python", GENERATOR_OVER_LOCAL_CONTAINERS) == 240


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_zig_generator_over_local_containers() -> None:
    """A `for` over a `Vec` and over an `Iterator<T>` parameter, both in states.

    The state machine has no host stack to keep a `for` in, so both loops have
    to be compiled into the `pc` graph: the vector is borrowed by pointer, the
    iterator is advanced one element per state.
    """
    assert _run("zig", GENERATOR_OVER_LOCAL_CONTAINERS) == 240


def test_c99_generator_prelude_has_both_platform_paths() -> None:
    from backends.c99.codegen import CCodeGen

    c_source = CCodeGen(parse(lex(STRING_GENERATOR))).emit()
    assert "#if defined(_WIN32)" in c_source
    assert "CreateFiber" in c_source
    assert "#elif defined(__APPLE__)" in c_source
    assert "pthread_create" in c_source
    assert "_XOPEN_SOURCE 700" in c_source


def test_wasm_two_outstanding_options_do_not_alias() -> None:
    pytest.importorskip("wasmtime")
    source = """
fn pair() -> Iterator<String> {
    yield "a";
    yield "b";
}

fn main() -> i64 {
    let g: Iterator<String> = pair();
    let first: Option<String> = g.resume();
    let second: Option<String> = g.resume();
    let a: String = match first { Some(v) => v, None => "x" };
    let b: String = match second { Some(v) => v, None => "y" };
    let mut n: i64 = 0;
    if a == "a" { n = n + 1; }
    if b == "b" { n = n + 2; }
    n
}
"""
    assert _run("wasm", source) == 3


def test_wasm_f64_generator_roundtrip() -> None:
    pytest.importorskip("wasmtime")
    source = """
fn half() -> Iterator<f64> {
    yield 1.5;
    let a: f64 = yield 2.5;
    yield a + 1.0;
}

fn main() -> i64 {
    let g: Iterator<f64> = half();
    let first: Option<f64> = g.resume();
    let a: f64 = match first { Some(v) => v, None => 0.0 };
    let second: Option<f64> = g.send(3.5);
    let b: f64 = match second { Some(v) => v, None => 0.0 };
    let mut n: i64 = 0;
    if a == 1.5 { n = n + 1; }
    if b == 2.5 { n = n + 2; }
    n
}
"""
    assert _run("wasm", source) == 3


def test_wasm_f64_iterator_for_and_arithmetic() -> None:
    pytest.importorskip("wasmtime")
    source = """
fn halves() -> Iterator<f64> {
    yield 1.5;
    yield 2.5;
}

fn main() -> i64 {
    let mut n: i64 = 0;
    for value in halves() {
        if value > 2.0 { n = n + 3; } else { n = n + 1; }
    }
    let x: f64 = 3.0 * 2.0 - 0.5;
    if x == 5.5 { n = n + 10; }
    n
}
"""
    assert _run("wasm", source) == 14


ASAN_SOURCE = """
fn numbers(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n {
        yield i;
        i = i + 1;
    }
}

fn main() -> i64 {
    let mut total: i64 = 0;
    for value in numbers(5) { total = total + value; }
    let g: Iterator<i64> = numbers(2);
    let first: Option<i64> = g.resume();
    let a: i64 = match first { Some(v) => v, None => 0 };
    let mut extra: i64 = 0;
    for value in g { extra = extra + value; }
    total + a + extra
}
"""


@pytest.mark.skipif(shutil.which("cc") is None, reason="no C compiler")
def test_c99_generator_is_asan_clean(tmp_path) -> None:
    import subprocess

    from backends.c99.codegen import CCodeGen

    source = CCodeGen(parse(lex(ASAN_SOURCE))).emit()
    source += "\nint main(void) { return (int)pg_main(); }\n"
    c_path = tmp_path / "gen.c"
    exe = tmp_path / "gen"
    c_path.write_text(source)
    flags = [
        "-std=c99",
        "-O1",
        "-g",
        "-fsanitize=address",
        "-fno-omit-frame-pointer",
    ]
    build = subprocess.run(
        ["cc", *flags, str(c_path), "-o", str(exe), "-lm"],
        check=False,
        capture_output=True,
        text=True,
    )
    if build.returncode != 0 and "unrecognized" in build.stderr:
        pytest.skip("compiler has no AddressSanitizer runtime")
    assert build.returncode == 0, build.stderr
    run = subprocess.run(
        [str(exe)],
        check=False,
        capture_output=True,
        text=True,
        env=_asan_env(),
    )
    assert run.returncode == 11, run.stderr
    assert "ERROR: AddressSanitizer" not in run.stderr
    assert "ERROR: LeakSanitizer" not in run.stderr


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
@pytest.mark.parametrize("target", ["x86_64-windows-gnu", "aarch64-macos"])
def test_c99_generator_cross_compiles(tmp_path, target: str) -> None:
    import subprocess

    from backends.c99.codegen import CCodeGen

    c_path = tmp_path / "gen.c"
    c_path.write_text(CCodeGen(parse(lex(STRING_GENERATOR))).emit())
    result = subprocess.run(
        [
            shutil.which("zig"),
            "cc",
            "-target",
            target,
            "-std=c99",
            "-c",
            str(c_path),
            "-o",
            str(tmp_path / "gen.o"),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


ASAN_FORWARD_SOURCE = """
fn inner() -> Iterator<i64> {
    yield 10;
    yield 20;
}

fn forward() -> Iterator<i64> {
    yield from inner();
}

fn spin() -> Iterator<i64> {
    let mut i: i64 = 0;
    while true {
        yield i;
        i = i + 1;
    }
}

fn main() -> i64 {
    let mut total: i64 = 0;
    for value in forward() { total = total + value; }
    for value in spin() {
        if value > 4 { break; }
        total = total + value;
    }
    total
}
"""


@pytest.mark.skipif(shutil.which("cc") is None, reason="no C compiler")
def test_c99_yield_from_and_break_are_asan_clean(tmp_path) -> None:
    import subprocess

    from backends.c99.codegen import CCodeGen

    source = CCodeGen(parse(lex(ASAN_FORWARD_SOURCE))).emit()
    source += "\nint main(void) { return (int)pg_main(); }\n"
    c_path = tmp_path / "gen_forward.c"
    exe = tmp_path / "gen_forward"
    c_path.write_text(source)
    flags = [
        "-std=c99",
        "-O1",
        "-g",
        "-fsanitize=address",
        "-fno-omit-frame-pointer",
    ]
    build = subprocess.run(
        ["cc", *flags, str(c_path), "-o", str(exe), "-lm"],
        check=False,
        capture_output=True,
        text=True,
    )
    if build.returncode != 0 and "unrecognized" in build.stderr:
        pytest.skip("compiler has no AddressSanitizer runtime")
    assert build.returncode == 0, build.stderr
    run = subprocess.run(
        [str(exe)],
        check=False,
        capture_output=True,
        text=True,
        env=_asan_env(),
    )
    assert run.returncode == 40, run.stderr
    assert "ERROR: AddressSanitizer" not in run.stderr
    assert "ERROR: LeakSanitizer" not in run.stderr


def test_zig_generator_source_is_a_portable_state_machine() -> None:
    """The lane lowers generators to a `pc` switch, not to a stack switch.

    The old lowering saved registers in naked assembly and asked x86-64 Linux
    for a guard page, which made every generator-bearing program fail to
    compile anywhere else. A generator is now a frame plus a program counter,
    so the source must hold no architecture-specific code at all.
    """
    from zig.backend import ZigCodegen

    generated = ZigCodegen(module_name="guard").generate(parse(lex(INFINITE)))
    assert "callconv(.naked)" not in generated
    assert "asm volatile" not in generated
    assert "mprotect" not in generated
    assert "@compileError" not in generated
    assert "PgStackGuard" not in generated
    assert "step: *const fn (*PgGen) bool" in generated
    assert "switch (frame.pc)" in generated
    assert "frame.pc = " in generated


def test_native_codegen_lowers_generator_to_polyglot_carrier() -> None:
    from backends.rust.codegen import RustCodegen

    rust = RustCodegen(module_name="polyglot_native").generate(parse(lex(GENERATOR)))
    assert "fn numbers(mut n: i64) -> PolyglotGenerator<i64>" in rust
    assert "__poly_generator::<i64, _>" in rust
    assert "#[pyfunction]\nfn numbers" not in rust
    assert "wrap_pyfunction!(numbers" not in rust
    assert "wrap_pyfunction!(main" in rust
    assert "struct PolyglotGenerator<T>" in rust


def test_native_codegen_lowers_yield_from_and_send() -> None:
    from backends.rust.codegen import RustCodegen

    rust = RustCodegen(module_name="polyglot_native").generate(parse(lex(FORWARD_SEND)))
    assert "fn outer() -> PolyglotGenerator<i64>" in rust
    assert "__gen_delegate.resume()" in rust
    assert "__gen_delegate.send(__gen_sent)" in rust
    assert "wrap_pyfunction!(outer" not in rust


def test_native_codegen_generator_inside_method_is_refused() -> None:
    from backends.errors import UnsupportedNativePatternError
    from backends.rust.codegen import RustCodegen

    source = """
struct Counter { n: i64 }
impl Counter {
    fn numbers() -> Iterator<i64> {
        yield 1;
    }
}
fn main() -> i64 { 0 }
"""
    with pytest.raises(UnsupportedNativePatternError, match="generator method"):
        RustCodegen(module_name="polyglot_native").generate(parse(lex(source)))


@pytest.mark.native
def test_native_generator_runs() -> None:
    assert _run("native", GENERATOR) == 3


@pytest.mark.native
def test_native_yield_from_runs() -> None:
    assert _run("native", YIELD_FROM) == 330


@pytest.mark.native
def test_native_resume_and_send_run() -> None:
    assert _run("native", SEND_AND_RESUME) == 30


@pytest.mark.native
def test_native_yield_from_forwards_send() -> None:
    assert _run("native", FORWARD_SEND) == 16


@pytest.mark.native
def test_native_generator_is_lazy_and_string_generator_roundtrips() -> None:
    assert _run("native", INFINITE) == 6
    assert _run("native", STRING_GENERATOR) == 3
    assert _run("native", SCALAR_GENERATOR) == 7
