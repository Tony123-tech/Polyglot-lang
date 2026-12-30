"""`fuzz-1`: the IR carries an integer's declared width, and every lane wraps.

Before this, `i8` and `i64` were the same `Ty`, so a lane could not tell them
apart: the Python lanes answered 128 where C wraps to -128, and the Zig lane
trapped on `i64` overflow instead of wrapping. The IR now records `bits` and
`signed` on the integer type, the type pass propagates a narrow operand's width
to the arithmetic result, and the lanes reduce the result at that width.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from compiler.lowering.codegen.c99_lane import C99Lane
from compiler.lowering.codegen.python_lane import PythonLane
from compiler.lowering.codegen.zig_lane import ZigLane
from compiler.lowering.driver import lower_text
from compiler.lowering.types import I64, Ty, parse_type

# -- programs ---------------------------------------------------------------

NARROW = """\
fn main() -> i64 {
    let a: i8 = 127;
    println(a + 1);
    let b: u8 = 255;
    println(b + 1);
    println(1 + b);
    let c: i16 = 32767;
    println(c + 1);
    let d: i32 = 2147483647;
    println(d + 1);
    let e: u32 = 4294967295;
    println(e + 1);
    let f: u16 = 65535;
    println(f - 1);
    println(f * 2);
    0
}
"""

#: What the reference lane answers, which is the semantics the other lanes copy.
NARROW_OUTPUT = "-128\n0\n0\n-32768\n-2147483648\n0\n65534\n65534\n0"

#: The subset the AST-based C backend also accepts (it refuses `u16`/`u32`),
#: which lets the two C paths be compared on the same values.
AST_NARROW = """\
fn main() -> i64 {
    let a: i8 = 127;
    println(a + 1);
    let b: u8 = 255;
    println(b + 1);
    let c: i16 = 32767;
    println(c + 1);
    let d: i32 = 2147483647;
    println(d + 1);
    0
}
"""

AST_NARROW_OUTPUT = "-128\n0\n-32768\n-2147483648\n0"

#: The same rule through a parameter and a loop accumulator: the width travels
#: with the declared type, not with the spelling at the call site.
PARAM = """\
fn bump(x: i8) -> i64 {
    (x + 1) as i64
}
fn main() -> i64 {
    println(bump(127));
    let mut t: i8 = 120;
    let mut i = 0;
    while i < 3 {
        t = (t + 10) as i8;
        i = i + 1;
    }
    println(t as i64);
    0
}
"""

PARAM_OUTPUT = "-128\n-106\n0"

#: The width owns the value on every path in, not only inside an expression:
#: the binding, an assignment, a compound assignment and a `return`.
INTO = """\
fn give() -> i8 {
    200
}
fn main() -> i64 {
    let a: i8 = 200;
    println(a as i64);
    let mut b: i8 = 0;
    b = 200;
    println(b as i64);
    let mut c: i8 = 120;
    c += 10;
    println(c as i64);
    c += 10;
    println(c as i64);
    println(give() as i64);
    0
}
"""

INTO_OUTPUT = "-56\n-56\n-126\n-116\n-56\n0"

#: A field or an element is not a name: the reference lane binds and assigns
#: names at the declared width and leaves these two alone.
PLACES = """\
struct Cfg {
    level: u8,
}
fn main() -> i64 {
    let mut c = Cfg { level: 1 };
    c.level = 300;
    println(c.level as i64);
    0
}
"""

PLACES_OUTPUT = "300\n0"

#: A compound assignment is not only an integer: the wrapping operator is for
#: integers, and a float keeps the plain one.
COMPOUND = """\
fn main() -> i64 {
    let mut f = 1.5;
    f += 2.0;
    println(f);
    let mut n = 3;
    n *= 2;
    println(n);
    0
}
"""

COMPOUND_OUTPUT = "3.5\n6\n0"

#: `i64` and `usize` keep 64-bit semantics: no width to wrap at.
WIDE_BITS = {"i64": (64, True), "usize": (64, True), "isize": (64, True)}


def _reference(tmp_path: Path, source: str, name: str) -> str:
    path = tmp_path / f"{name}.poly"
    path.write_text(source, encoding="utf-8")
    finished = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert finished.returncode == 0, finished.stderr
    return finished.stdout.strip()


def _binary_ty(source: str) -> Ty:
    """The type the pass gave the first arithmetic node it reaches."""
    from compiler.lowering import ir as irl

    found: list[irl.EBinary] = []

    def walk(node: object) -> None:
        if isinstance(node, irl.EBinary) and node.op in {"+", "-", "*", "/", "%"}:
            found.append(node)
        if isinstance(node, list | tuple):
            for item in node:
                walk(item)
            return
        fields = getattr(node, "__dict__", None)
        if fields is None:
            return
        for value in fields.values():
            if not isinstance(value, str):
                walk(value)

    for item in lower_text(source).items:
        walk(item)
    assert found, "no arithmetic node"
    return found[0].ty


# -- the type model ----------------------------------------------------------


@pytest.mark.parametrize(
    ("spelling", "bits", "signed"),
    [
        ("i8", 8, True),
        ("i16", 16, True),
        ("i32", 32, True),
        ("i64", 64, True),
        ("u8", 8, False),
        ("u16", 16, False),
        ("u32", 32, False),
        ("u64", 64, False),
    ],
)
def test_the_type_model_keeps_the_declared_width(
    spelling: str, bits: int, signed: bool
) -> None:
    ty = parse_type(spelling)
    assert (ty.bits, ty.signed) == (bits, signed)
    assert ty.text == spelling


@pytest.mark.parametrize(("spelling", "spec"), sorted(WIDE_BITS.items()))
def test_pointer_width_integers_stay_64_bit(spelling: str, spec: tuple) -> None:
    ty = parse_type(spelling)
    assert (ty.bits, ty.signed) == spec
    assert not ty.wraps


def test_a_narrow_type_still_reads_as_an_integer_to_a_lane() -> None:
    """A lane asking `ty == I64` means "is this an integer", so width stays out
    of equality; the string spelling carries the width for a reader."""
    ty = parse_type("u8")
    assert ty == I64
    assert ty.text == "u8"


def test_a_generic_keeps_the_element_width() -> None:
    ty = parse_type("Vec<i8>")
    assert ty.args[0].bits == 8


# -- the type pass -----------------------------------------------------------


def test_a_narrow_binary_result_carries_the_operand_width() -> None:
    ty = _binary_ty("fn main() -> i64 { let b: u8 = 255; println(b + 1); 0 }")
    assert (ty.bits, ty.signed) == (8, False)


def test_a_literal_on_the_left_takes_the_named_operand_width() -> None:
    """`1 + b` with `b: u8` wraps at 8 bits in the reference lane, so the IR
    result has to say 8 bits whichever side the literal sits on."""
    ty = _binary_ty("fn main() -> i64 { let b: u8 = 255; println(1 + b); 0 }")
    assert (ty.bits, ty.signed) == (8, False)


def test_an_i64_result_keeps_64_bits_and_does_not_wrap() -> None:
    ty = _binary_ty("fn main() -> i64 { let a: i64 = 5; println(a + 1); 0 }")
    assert ty.bits == 64
    assert not ty.wraps


# -- the lanes ---------------------------------------------------------------


def test_the_reference_lane_wraps_narrow_integers(tmp_path: Path) -> None:
    assert _reference(tmp_path, NARROW, "narrow") == NARROW_OUTPUT


def test_a_declared_width_survives_a_parameter(tmp_path: Path) -> None:
    assert _reference(tmp_path, PARAM, "param") == PARAM_OUTPUT


def test_the_reference_lane_wraps_on_every_path_in(tmp_path: Path) -> None:
    assert _reference(tmp_path, INTO, "into") == INTO_OUTPUT


def test_the_python_lane_wraps_on_every_path_in(tmp_path: Path) -> None:
    emitted = PythonLane().emit(lower_text(INTO))
    path = tmp_path / "into.py"
    path.write_text(emitted, encoding="utf-8")
    finished = subprocess.run(
        [sys.executable, str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.strip() == INTO_OUTPUT


def test_a_field_assignment_keeps_what_it_was_given(tmp_path: Path) -> None:
    assert _reference(tmp_path, PLACES, "places") == PLACES_OUTPUT
    emitted = PythonLane().emit(lower_text(PLACES))
    path = tmp_path / "places.py"
    path.write_text(emitted, encoding="utf-8")
    finished = subprocess.run(
        [sys.executable, str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.strip() == PLACES_OUTPUT


def test_the_python_lane_emits_the_wrap_and_agrees(tmp_path: Path) -> None:
    emitted = PythonLane().emit(lower_text(NARROW))
    assert "_pl_wrap((b + 1), 8, False)" in emitted
    path = tmp_path / "narrow.py"
    path.write_text(emitted, encoding="utf-8")
    finished = subprocess.run(
        [sys.executable, str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.strip() == NARROW_OUTPUT


def test_the_ast_c99_backend_wraps_the_same_program(tmp_path: Path) -> None:
    """`backends/c99/codegen.py` promotes `int8_t` to `int` in an expression, so
    it casts the result back too; the two C paths answer the same value."""
    if shutil.which("cc") is None:
        pytest.skip("no C compiler")
    path = tmp_path / "narrow_ast.poly"
    path.write_text(AST_NARROW, encoding="utf-8")
    finished = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", "--backend", "c99", str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.strip() == AST_NARROW_OUTPUT


def test_the_c99_lane_emits_the_narrowing_cast(tmp_path: Path) -> None:
    emitted = C99Lane().emit(lower_text(NARROW))
    assert "(uint8_t)" in emitted


@pytest.mark.skipif(shutil.which("cc") is None, reason="no C compiler")
@pytest.mark.parametrize(
    ("name", "source", "expected"),
    [
        ("narrow", NARROW, NARROW_OUTPUT),
        ("into", INTO, INTO_OUTPUT),
    ],
)
def test_the_c99_lane_agrees_with_the_reference(
    tmp_path: Path, name: str, source: str, expected: str
) -> None:
    emitted = C99Lane().emit(lower_text(source))
    source = tmp_path / f"{name}.c"
    source.write_text(emitted, encoding="utf-8")
    binary = tmp_path / name
    subprocess.run(
        ["cc", "-std=c11", "-o", str(binary), str(source)],
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
    )
    finished = subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=60
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.strip() == expected


def test_the_zig_lane_truncates_a_narrow_result() -> None:
    emitted = ZigLane().emit(lower_text(NARROW))
    assert "_pl_wrap_u8(" in emitted
    assert "_pl_wrap_i16(" in emitted


def test_the_zig_lane_does_not_trap_on_a_64_bit_sum() -> None:
    """Zig's plain `+` traps on overflow in a safe build; the C99 lane wraps,
    so a 64-bit result has to use the wrapping operator here."""
    source = "fn main() -> i64 { let a: i64 = 9223372036854775807; println(a + 1); 0 }"
    emitted = ZigLane().emit(lower_text(source))
    assert "(a +% 1)" in emitted


def test_a_float_compound_assignment_keeps_its_operator() -> None:
    emitted = ZigLane().emit(lower_text(COMPOUND))
    assert "f += " in emitted
    assert "f +%=" not in emitted
    assert "n *%= 2" in emitted


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig is not installed")
def test_the_zig_lane_runs_both_compound_forms(tmp_path: Path) -> None:
    emitted = ZigLane().emit(lower_text(COMPOUND))
    path = tmp_path / "compound.zig"
    path.write_text(emitted, encoding="utf-8")
    finished = subprocess.run(
        ["zig", "run", "-lc", str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.strip() == COMPOUND_OUTPUT


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig is not installed")
@pytest.mark.parametrize(
    ("name", "source", "expected"),
    [
        ("narrow", NARROW, NARROW_OUTPUT),
        ("param", PARAM, PARAM_OUTPUT),
        ("into", INTO, INTO_OUTPUT),
    ],
)
def test_the_zig_lane_agrees_with_the_reference(
    tmp_path: Path, name: str, source: str, expected: str
) -> None:
    emitted = ZigLane().emit(lower_text(source))
    path = tmp_path / f"{name}.zig"
    path.write_text(emitted, encoding="utf-8")
    finished = subprocess.run(
        ["zig", "run", "-lc", str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.strip() == expected
