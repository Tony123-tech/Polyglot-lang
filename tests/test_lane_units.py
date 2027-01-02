"""Un mesure survives the erasure just far enough for a cast to scale.

`f64<km>` lowers exactly like `f64`, so the lanes only need the factor when a
cast crosses units: `255.0 f64<km> as f64<m>` is `255 * scale(km)`.  The scale
table comes from the units the module declares, which the IR already carries as
`IUnit`.  These tests pin the factor on all three lanes and the parity of the
float printer, which was the other half of the `value_mismatch` bucket.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from compiler.lowering import driver
from compiler.lowering.codegen.base import cast_factor, unit_scales
from compiler.lowering.codegen.c99_lane import C99Lane
from compiler.lowering.codegen.python_lane import PythonLane
from compiler.lowering.codegen.zig_lane import ZigLane

ROOT = Path(__file__).resolve().parent.parent

SCALED = """unit s;
unit h = 100 s;
unit m;
unit km = 255 m;

fn speed(d: f64<m>, t: f64<s>) -> f64<m/s> {
    d / t
}

fn main() {
    let d: f64<km> = 255.0;
    let t: f64<h> = -3.0;
    println!("{}", speed(d as f64<m>, t as f64<s>));
}
"""

FLOATS = """fn main() {
    println!("{}", 5.0);
    println!("{}", 0.1 + 0.2);
    println!("{} {} {}", 1.0e20, 0.000015, -0.0000001);
    println!("{}", -0.0);
}
"""


def _run_python(source: str) -> str:
    text = PythonLane().emit(driver.lower_text(source))
    result = subprocess.run(
        [sys.executable, "-c", text],
        cwd=str(ROOT),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _run_c99(source: str) -> str:
    text = C99Lane().emit(driver.lower_text(source))
    work = Path(tempfile.mkdtemp(prefix="pl-c99-"))
    binary = work / "probe"
    source_path = work / "probe.c"
    source_path.write_text(text)
    build = subprocess.run(
        ["cc", str(source_path), "-o", str(binary)],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=120
    ).stdout


def _run_zig(source: str) -> str:
    zig = shutil.which("zig") or str(Path.home() / ".local/bin/zig")
    if not Path(zig).exists():
        pytest.skip("zig is not installed")
    text = ZigLane().emit(driver.lower_text(source))
    work = Path(tempfile.mkdtemp(prefix="pl-zig-"))
    binary = work / "probe"
    source_path = work / "probe.zig"
    source_path.write_text(text)
    build = subprocess.run(
        [zig, "build-exe", str(source_path), "-lc", f"-femit-bin={binary}"],
        check=False,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert build.returncode == 0, build.stderr
    return subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=120
    ).stdout


def test_a_declared_unit_chain_gives_every_unit_its_scale() -> None:
    module = driver.lower_text(SCALED)
    assert unit_scales(module.items) == {"s": 1.0, "h": 100.0, "m": 1.0, "km": 255.0}


def test_the_cast_factor_is_the_source_scale_over_the_target_scale() -> None:
    table = {"s": 1.0, "h": 100.0, "m": 1.0, "km": 255.0}
    assert cast_factor(table, "km", "m") == 255.0
    assert cast_factor(table, "m", "km") == pytest.approx(1 / 255)
    assert cast_factor(table, "km", "km") == 1.0
    assert cast_factor(table, None, "m") == 1.0
    assert cast_factor(table, "unknown", "m") == 1.0


def test_the_python_lane_scales_a_unit_cast() -> None:
    assert _run_python(SCALED) == "-216.75\n"


def test_the_c99_lane_scales_a_unit_cast() -> None:
    assert _run_c99(SCALED) == "-216.75\n"


def test_the_zig_lane_scales_a_unit_cast() -> None:
    assert _run_zig(SCALED) == "-216.75\n"


def test_the_python_lane_prints_floats_shortest_first() -> None:
    assert (
        _run_python(FLOATS) == "5.0\n0.30000000000000004\n1e+20 1.5e-05 -1e-07\n-0.0\n"
    )


def test_the_c99_lane_prints_floats_like_the_reference() -> None:
    assert _run_c99(FLOATS) == _run_python(FLOATS)


def test_the_zig_lane_prints_floats_like_the_reference() -> None:
    assert _run_zig(FLOATS) == _run_python(FLOATS)


def test_zig_remainder_follows_the_dividend_sign() -> None:
    source = """fn main() {
    println!("{} {}", -7 % 3, 7 % -3);
}
"""
    assert _run_zig(source) == "-1 1\n"
    assert _run_python(source) == "-1 1\n"


def test_an_unknown_unit_is_refused_before_any_lane_runs() -> None:
    # The reference rejects this program, so no lane may run it: the check is
    # part of lowering, not of one emitter.
    from compiler.units import UnitMismatchError

    source = "fn main() {\n    let d: f64<mss> = 1.0;\n}\n"
    with pytest.raises(UnitMismatchError):
        driver.lower_text(source)


def test_a_placeholder_with_no_argument_keeps_its_braces() -> None:
    source = 'fn main() {\n    println!("{}");\n}\n'
    assert _run_python(source) == "{}\n"
    assert _run_c99(source) == "{}\n"
    assert _run_zig(source) == "{}\n"


def test_float_division_by_zero_is_ieee_not_a_raise() -> None:
    source = """fn main() {
    let zero = 0.0;
    let neg = -1.0;
    println!("{} {}", 90.0 / zero, neg / zero);
}
"""
    assert _run_python(source) == "inf -inf\n"
    assert _run_c99(source) == "inf -inf\n"
    assert _run_zig(source) == "inf -inf\n"


def test_two_extend_blocks_may_not_share_a_method() -> None:
    from backends.errors import UpdateExtensionError

    source = """struct S { x: i64 }
#[extend]
impl S {
    fn twice(self) -> i64 { self.x * 2 }
}
#[extend]
impl S {
    fn twice(self) -> i64 { self.x * 3 }
}
fn main() {
    println!("{}", S { x: 1 }.twice());
}
"""
    with pytest.raises(UpdateExtensionError):
        driver.lower_text(source)


def test_two_inherent_impls_may_share_a_method() -> None:
    # Only `#[extend]` owns the E016 rule; a plain impl block is the type's own.
    source = """struct S { x: i64 }
impl S {
    fn a(self) -> i64 { self.x }
}
impl S {
    fn a(self) -> i64 { self.x }
}
fn main() {
    println!("{}", S { x: 1 }.a());
}
"""
    assert driver.lower_text(source) is not None


def test_a_bool_prints_as_a_word_on_the_c_lane() -> None:
    """`{}` on a bool is `true`/`false` in every lane, not `1`/`0` in C.

    The C lane passed `%d` to `printf` for a bool, so `println!("{}", true)`
    printed `1` while the reference printed `true`. A fuzz run in deep mode
    found it as a `c99_mismatch`; the type is known at the print site, so the
    conversion can say the word instead of the number.
    """
    source = """fn main() {
    println!("{} {}", true, false);
}
"""
    assert _run_c99(source) == "true false\n"

def test_the_c99_lane_concatenates_strings() -> None:
    source = """fn main() {
    let s = "hello" + " " + "world";
    println!("{}", s);
    println!("{}", s.len());
}
"""
    assert _run_c99(source) == "hello world\n11\n"

def test_the_c99_lane_format_spec_subset() -> None:
    source = """fn main() {
    println!("{} {:>5} {:05} {:x} {:#x}", 42, 42, 42, 255, 255);
    println!("{}", "hi".len());
}
"""
    assert _run_c99(source) == "42    42 00042 ff 0xff\n2\n"
