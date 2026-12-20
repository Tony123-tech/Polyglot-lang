"""Tier 3, fourth slice: `*value` projects through `impl Deref`.

Before this, `*w` lowered to `_runtime_deref(w)` and that helper returned the
value unchanged for anything it did not recognise, so a struct with

    impl Deref for Wrap { type Target = i64; ... }

printed `Wrap(inner=5)` for `*w` instead of `5`. The helper recognised the
runtime wrappers it owned (`Rc`, `Cell`, `Pin`, `ManuallyDrop`) and treated
every user type as a reference — the identity on this lane.

This slice keeps that fallback and adds the projection: a value whose class
carries a `deref` method is projected through it. Auto-deref of method calls
and coercions is not modelled, and `*w` on a type without `Deref` still
returns the value rather than being refused.
"""

from __future__ import annotations

from backends import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _run(source: str) -> None:
    get_backend("python", trusted=True).compile(parse(lex(source)))["main"]()


WRAPPED = """
struct Wrap {
    inner: i64,
}

impl Deref for Wrap {
    type Target = i64;
    fn deref(&self) -> &i64 {
        &self.inner
    }
}

fn main() {
    let w = Wrap { inner: 5 };
    print(*w);
}
"""

ARITHMETIC = """
struct Wrap {
    inner: i64,
}

impl Deref for Wrap {
    type Target = i64;
    fn deref(&self) -> &i64 {
        &self.inner
    }
}

fn main() {
    let w = Wrap { inner: 5 };
    print(*w + 1);
}
"""

REFERENCE = """
fn main() {
    let x = 7;
    let r = &x;
    print(*r);
}
"""

NO_DEREF = """
struct Plain {
    inner: i64,
}

fn main() {
    let p = Plain { inner: 1 };
    print(*p);
}
"""


def test_deref_project_through_the_impl(capsys):
    _run(WRAPPED)

    assert capsys.readouterr().out.splitlines() == ["5"]


def test_deref_result_flows_into_arithmetic(capsys):
    _run(ARITHMETIC)

    assert capsys.readouterr().out.splitlines() == ["6"]


def test_a_reference_still_derefs_to_its_referent(capsys):
    _run(REFERENCE)

    assert capsys.readouterr().out.splitlines() == ["7"]


def test_a_type_without_deref_keeps_the_identity_fallback(capsys):
    """Recorded as a divergence: Rust refuses this, this lane returns the value."""
    _run(NO_DEREF)

    assert capsys.readouterr().out.splitlines() == ["Plain { inner: 1 }"]
