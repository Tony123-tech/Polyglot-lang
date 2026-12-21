"""A pattern binding shadows only inside the body it guards.

Rust lets a `match` arm, an `if let`, a `while let` and a `for` reuse a name
that already exists outside the construct; the binding lives until the body
ends. The two Python emitters keep one namespace per function, so the bound
value used to overwrite the outer one and the rest of the function read the
bound value: `let v = 5; if let Some(v) = Some(2) { total = total + v; } total + v`
answered 4 instead of 7, and the same shape through `for` and `while let` was
short by the same amount. The C99 lane had the mirror bug -- it renamed the
inner binding to `v__1` and never gave the outer name back, so the trailing
read of `v` compiled to an undeclared `v__1`.

Each construct now saves the outer slots around its body and restores them on
exit, so `break`, `continue` and `return` are covered by the same `finally`.
The record `pattern-scope-shadow-bindings-leak` tracked it as open.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from compiler.lowering import driver
from compiler.lowering.codegen.python_lane import PythonLane

MATCH_ARM_LET = """
fn main() -> i64 {
    let v = 5;
    let mut total = 0;
    match v {
        5 => {
            let v = 1;
            total = total + v;
        },
        _ => {
            total = total + 100;
        },
    };
    total + v
}
"""

IF_LET_BINDING = """
fn main() -> i64 {
    let v = 5;
    let mut total = 0;
    if let Some(v) = Some(2) {
        total = total + v;
    };
    total + v
}
"""

FOR_BINDING = """
fn main() -> i64 {
    let v = 5;
    let mut total = 0;
    for v in [1, 2] {
        total = total + v;
    };
    total + v
}
"""

WHILE_LET_BINDING = """
fn main() -> i64 {
    let v = 5;
    let mut items: Vec<i64> = Vec::new();
    items.push(1);
    items.push(2);
    let mut total = 0;
    while let Some(v) = items.pop() {
        total = total + v;
    };
    total + v
}
"""

FOR_BINDING_FRESH_NAME = """
fn main() -> i64 {
    let mut total = 0;
    for item in [1, 2] {
        total = total + item;
    };
    total
}
"""

#: The slot the Python emitters save an outer binding into.
SHADOW_SLOT = re.compile(r"_pl_sh\d+")


def _reference(tmp_path: Path, source: str) -> str:
    """Run the program the way a user does, so the oracle is `polyglot run`."""
    path = tmp_path / "main.poly"
    path.write_text(source, encoding="utf-8")
    finished = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert finished.returncode == 0, finished.stderr
    return finished.stdout.strip()


def _lane(source: str) -> tuple[str, str, str]:
    code = PythonLane().emit(driver.lower_text(source))
    result = subprocess.run(
        [sys.executable, "-c", code], check=False, capture_output=True, text=True
    )
    return result.stdout.strip(), result.stderr.strip(), code


def _c99(tmp_path: Path, source: str) -> str:
    compiler = shutil.which("cc") or shutil.which("gcc")
    if compiler is None:
        pytest.skip("no C compiler on this machine")
    text = driver.emit(driver.lower_text(source), "c99", source_name="main.poly")
    c_path = tmp_path / "main.c"
    binary = tmp_path / "main"
    c_path.write_text(text, encoding="utf-8")
    build = subprocess.run(
        [
            compiler,
            "-std=gnu11",
            "-Wall",
            "-Werror",
            "-Wno-unused-function",
            "-Wno-unused-variable",
            "-o",
            str(binary),
            str(c_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert build.returncode == 0, build.stderr
    finished = subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=120
    )
    assert finished.returncode == 0, finished.stderr
    return finished.stdout.strip()


def test_let_in_a_match_arm_does_not_leak(tmp_path: Path) -> None:
    assert _reference(tmp_path, MATCH_ARM_LET) == "6"
    stdout, stderr, _ = _lane(MATCH_ARM_LET)
    assert stderr == ""
    assert stdout == "6"


def test_if_let_binding_does_not_leak(tmp_path: Path) -> None:
    assert _reference(tmp_path, IF_LET_BINDING) == "7"
    stdout, stderr, _ = _lane(IF_LET_BINDING)
    assert stderr == ""
    assert stdout == "7"


def test_for_binding_does_not_leak(tmp_path: Path) -> None:
    assert _reference(tmp_path, FOR_BINDING) == "8"
    stdout, stderr, _ = _lane(FOR_BINDING)
    assert stderr == ""
    assert stdout == "8"


def test_while_let_binding_does_not_leak(tmp_path: Path) -> None:
    assert _reference(tmp_path, WHILE_LET_BINDING) == "8"
    stdout, stderr, _ = _lane(WHILE_LET_BINDING)
    assert stderr == ""
    assert stdout == "8"


def test_a_shadowing_body_saves_and_restores_the_outer_slot() -> None:
    """The guard is only emitted when there is an outer name to guard."""
    assert SHADOW_SLOT.search(_lane(FOR_BINDING)[2])
    assert SHADOW_SLOT.search(_lane(FOR_BINDING_FRESH_NAME)[2]) is None


@pytest.mark.parametrize(
    ("source", "expected"), [(MATCH_ARM_LET, "6"), (IF_LET_BINDING, "7")]
)
def test_the_c99_lane_gives_the_outer_name_back(
    tmp_path: Path, source: str, expected: str
) -> None:
    """The C99 lane renames a shadowed binding; the outer name must survive."""
    assert _c99(tmp_path, source) == expected


@pytest.mark.parametrize("source", [FOR_BINDING, WHILE_LET_BINDING])
def test_the_two_python_paths_agree(tmp_path: Path, source: str) -> None:
    """The lane exists to agree with the reference; that is the whole bug."""
    stdout, stderr, _ = _lane(source)
    assert stderr == ""
    assert stdout == _reference(tmp_path, source)
