"""Zig has no shadowing, so the lane refuses rather than emits dead code.

Zig rejects a local that shadows an outer local inside the same function:
`error: local constant 'x' shadows local constant from outer scope`. The lane
could rename, but a rename has to rewrite every reference in the scope, and that
needs a scope-aware renamer it does not have yet. Refusing keeps `zig_refused`
honest instead of handing back a program that fails to build.

A sibling block is a different matter: Zig only forbids shadowing, so two
neighbouring blocks may each declare the same name and the lane must still take
the program.
"""

from __future__ import annotations

import pytest

from compiler.lowering import driver
from compiler.lowering.codegen.base import NotLowered

SHADOWED = """fn count(x: i64) -> i64 {
    let total = 0;
    if x > 0 {
        let x = x + 1;
        total = total + x;
    }
    total + x
}

fn main() {
    println!("{}", count(1));
}
"""

SIBLINGS = """fn pick(x: i64) -> i64 {
    let total = 0;
    if x > 0 {
        let bump = 1;
        total = total + bump;
    }
    if x < 0 {
        let bump = 2;
        total = total + bump;
    }
    total
}

fn main() {
    println!("{}", pick(1));
}
"""


def zig(source: str) -> str:
    return driver.emit(driver.lower_text(source), "zig", source_name="shadow.poly")


def test_a_shadowing_local_is_refused_with_a_reason():
    with pytest.raises(NotLowered) as caught:
        zig(SHADOWED)
    assert "shadows" in str(caught.value)


def test_sibling_blocks_may_reuse_a_name():
    text = zig(SIBLINGS)
    assert text.count("bump") >= 2, "both sibling declarations survive"
