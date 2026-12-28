"""A `let` in a nested block shadows only inside that block.

Rust scopes a block binding away at the closing brace, and the C lane always
did. The two Python emitters share one namespace per function, so the inner
assignment used to overwrite the outer binding and the rest of the function read
the inner value: `let x = 1; if x > 0 { let x = x + 1; total = total + x; } total + x`
answered 4 instead of 3. The record `block-let-shadowing-leaks` tracked it as
open; both emitters now save the outer value around the block and restore it at
exit, which also covers `break`, `continue` and `return` because the restore
lives in a `finally`.
"""

from __future__ import annotations

import subprocess
import sys

from backends import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse
from compiler.lowering import driver
from compiler.lowering.codegen.python_lane import PythonLane

SHADOW_IN_IF = """
fn main() -> i64 {
    let x = 1;
    let mut total = 0;
    if x > 0 {
        let x = x + 1;
        total = total + x;
    }
    total + x
}
"""

SHADOW_ACROSS_LOOPS = """
fn main() -> i64 {
    let x = 10;
    let mut total = 0;
    let mut i = 0;
    while i < 3 {
        let x = i;
        total = total + x;
        i = i + 1;
    }
    for j in 0..2 {
        let mut x = 100;
        x = x + j;
        total = total + x;
    }
    loop {
        let x = 7;
        total = total + x;
        break;
    }
    total + x
}
"""


def _reference(source: str) -> object:
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))
    return namespace["main"]()


def _lane(source: str) -> tuple[str, str]:
    code = PythonLane().emit(driver.lower_text(source))
    result = subprocess.run(
        [sys.executable, "-c", code], check=False, capture_output=True, text=True
    )
    return result.stdout.strip(), result.stderr.strip()


def test_inner_let_does_not_leak_out_of_an_if_block() -> None:
    assert _reference(SHADOW_IN_IF) == 3
    stdout, stderr = _lane(SHADOW_IN_IF)
    assert stderr == ""
    assert stdout == "3"


def test_shadowing_inside_while_for_and_loop_bodies() -> None:
    """Every block-shaped body saves and restores, not just `if`."""
    assert _reference(SHADOW_ACROSS_LOOPS) == 221
    stdout, stderr = _lane(SHADOW_ACROSS_LOOPS)
    assert stderr == ""
    assert stdout == "221"


def test_rebinding_at_the_same_level_still_wins() -> None:
    """No restore is emitted when the `let` is in the binding's own scope."""
    source = """
fn main() -> i64 {
    let x = 1;
    let x = x + 1;
    x
}
"""
    assert _reference(source) == 2
    stdout, _ = _lane(source)
    assert stdout == "2"


def test_shadow_restores_on_break() -> None:
    """The restore runs on the way out of a loop body, not only at the end."""
    source = """
fn main() -> i64 {
    let x = 5;
    let mut seen = 0;
    let mut i = 0;
    loop {
        let x = 100;
        seen = seen + x;
        i = i + 1;
        if i > 0 { break; }
    }
    seen + x
}
"""
    assert _reference(source) == 105
    stdout, _ = _lane(source)
    assert stdout == "105"


def test_shadow_restores_on_continue() -> None:
    source = """
fn main() -> i64 {
    let x = 2;
    let mut total = 0;
    let mut i = 0;
    while i < 3 {
        i = i + 1;
        let x = 10;
        if i < 3 { total = total + x; }
    }
    total + x
}
"""
    assert _reference(source) == 22
    stdout, _ = _lane(source)
    assert stdout == "22"


def test_lane_emits_a_saved_slot_only_when_it_shadows() -> None:
    shadowed = PythonLane().emit(driver.lower_text(SHADOW_IN_IF))
    assert "_pl_sh1_x" in shadowed
    plain = PythonLane().emit(
        driver.lower_text(
            """
fn main() -> i64 {
    let x = 1;
    if x > 0 { let y = 2; return x + y; }
    0
}
"""
        )
    )
    assert "_pl_sh" not in plain.split("def main():", 1)[1]


SHADOW_MUTATES_BEFORE_SHADOW = """
fn main() -> i64 {
    let mut acc: i64 = 0;
    if true {
        acc = acc - 1;
        let acc: i64 = 0;
    }
    acc - 1
}
"""


def test_shadow_does_not_lose_prior_mutation() -> None:
    """A shadowing `let` must not clobber an outer mutation made before it."""
    assert _reference(SHADOW_MUTATES_BEFORE_SHADOW) == -2
    stdout, stderr = _lane(SHADOW_MUTATES_BEFORE_SHADOW)
    assert stderr == ""
    assert stdout == "-2"
