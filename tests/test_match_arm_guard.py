"""Focused tests for match arm guards.

A guard is the optional ``if cond`` clause on a match arm.  These tests pin
parsing, type checking, evaluation, binding visibility inside the guard, and
cross-lane agreement for the target syntax::

    match value {
        Some(v) if v > 10 => ...
        Some(v) if v <= 10 => ...
        None => ...
    }
"""

from __future__ import annotations

import shutil

import pytest

from backends.c99 import C99Backend, C99UnsupportedError
from backends.registry import get_backend
from compiler.core.ast_nodes import MatchArm, MatchExpr
from compiler.core.lexer import lex
from compiler.core.parser import parse

# Reuse the helpers from the c99 backend test module.
from tests.test_c99_backend import _c99, _python


def _program(source: str):
    return parse(lex(source))


# ---------------------------------------------------------------------------
# AST parsing
# ---------------------------------------------------------------------------


def test_ast_parses_guard_and_binding():
    source = "fn f(x: Option<i64>) -> i64 { match x { Some(v) if v > 10 => 100, _ => 0 } }"
    fn = _program(source).items[0]
    match = fn.body.tail if hasattr(fn.body, "tail") else None
    assert isinstance(match, MatchExpr)
    assert len(match.arms) == 2
    assert isinstance(match.arms[0], MatchArm)
    assert match.arms[0].guard is not None
    assert match.arms[1].guard is None


def test_ast_guard_text_for_nested_pattern():
    source = (
        "fn f(o: Outer) -> i64 { "
        "match o { Outer { inner: Inner { x: n @ (1 | 2), y }, z } if y > 1 => n + y + z, _ => 0 } }"
    )
    # Just ensure it parses without error.
    _program(source)


# ---------------------------------------------------------------------------
# Guard evaluation and binding visibility
# ---------------------------------------------------------------------------


def test_target_syntax_python_and_c99():
    source = (
        "fn main() -> i64 {\n"
        "    let x: Option<i64> = Some(15);\n"
        "    let r: i64 = match x { Some(v) if v > 10 => 100, Some(v) if v <= 10 => 50, None => 0 };\n"
        "    r\n"
        "}"
    )
    assert _python(source)["main"]() == 100
    assert _c99(source)["main"]() == 100


def test_target_syntax_values():
    for value, expected in [(15, 100), (5, 50), (None, 0)]:
        if value is None:
            src = (
                "fn main() -> i64 {\n"
                "    let x: Option<i64> = None;\n"
                "    let r: i64 = match x { Some(v) if v > 10 => 100, Some(v) if v <= 10 => 50, None => 0 };\n"
                "    r\n"
                "}"
            )
        else:
            src = (
                "fn main() -> i64 {\n"
                f"    let x: Option<i64> = Some({value});\n"
                "    let r: i64 = match x { Some(v) if v > 10 => 100, Some(v) if v <= 10 => 50, None => 0 };\n"
                "    r\n"
                "}"
            )
        assert _python(src)["main"]() == expected
        assert _c99(src)["main"]() == expected


def test_wildcard_guard():
    source = "fn g(x: i64) -> i64 { match x { _ if x > 0 => 1, _ => 0 } }"
    c99 = _c99(source)
    python = _python(source)
    for value, expected in [(5, 1), (-1, 0), (0, 0)]:
        assert c99["g"](value) == python["g"](value) == expected


def test_non_mutually_exclusive_guards():
    source = "fn f(n: i64) -> i64 { match n { v if n > 5 => 1, v if n > 0 => 2, _ => 0 } }"
    c99 = _c99(source)
    python = _python(source)
    for value, expected in [(10, 1), (3, 2), (-1, 0)]:
        assert c99["f"](value) == python["f"](value) == expected


def test_binding_inside_guard():
    source = "fn f(n: i64) -> i64 { match n { v if v > 10 => v * 2, _ => 0 } }"
    c99 = _c99(source)
    python = _python(source)
    for value, expected in [(15, 30), (5, 0), (-1, 0)]:
        assert c99["f"](value) == python["f"](value) == expected


# ---------------------------------------------------------------------------
# Native lane
# ---------------------------------------------------------------------------


@pytest.mark.native
def test_native_target_syntax():
    source = (
        "fn main() -> i64 {\n"
        "    let x: Option<i64> = Some(15);\n"
        "    let r: i64 = match x { Some(v) if v > 10 => 100, Some(v) if v <= 10 => 50, None => 0 };\n"
        "    r\n"
        "}"
    )
    backend = get_backend("native", trusted=True)
    ns = backend.compile(_program(source))
    assert ns["main"]() == 100


# ---------------------------------------------------------------------------
# Zig: explicit unsupported diagnostic instead of a crash
# ---------------------------------------------------------------------------


def test_zig_supports_guard():
    if shutil.which("zig") is None:
        pytest.skip("no zig on PATH")
    source = (
        "fn main() -> i64 {\n"
        "    let x: Option<i64> = Some(15);\n"
        "    let r: i64 = match x { Some(v) if v > 10 => 100, Some(v) if v <= 10 => 50, None => 0 };\n"
        "    r\n"
        "}\n"
    )
    ns = get_backend("zig", trusted=True).compile(_program(source))
    assert ns["main"]() == 100
    ns = get_backend("zig", trusted=True).compile(_program(source))
    assert ns["main"]() == 100

def test_zig_guard_false_falls_through():
    if shutil.which("zig") is None:
        pytest.skip("no zig on PATH")
    source = (
        "fn main() -> i64 {\n"
        "    let x: Option<i64> = Some(5);\n"
        "    let r: i64 = match x { Some(v) if v > 10 => 100, Some(v) if v <= 10 => 50, None => 0 };\n"
        "    r\n"
        "}\n"
    )
    ns = get_backend("zig", trusted=True).compile(_program(source))
    assert ns["main"]() == 50


def test_zig_binding_inside_guard():
    if shutil.which("zig") is None:
        pytest.skip("no zig on PATH")
    source = (
        "fn f(n: i64) -> i64 { match n { v if v > 10 => v * 2, _ => 0 } }\n"
    )
    # zig backend does not support integer match guards via the general path? It does.
    src = "fn main() -> i64 {\n" + "    " + source.strip() + "\n" + "    0\n" + "}\n"
    # Use direct function call instead:
    source2 = "fn f(n: i64) -> i64 { match n { v if v > 10 => v * 2, _ => 0 } }"
    ns = get_backend("zig", trusted=True).compile(_program(source2))
    assert ns["f"](15) == 30
    assert ns["f"](5) == 0


def test_c99_rejects_nothing_extra():
    # Ensure the c99 backend still compiles a guarded match end to end.
    source = "fn f(x: i64) -> i64 { match x { v if v > 0 => 1, _ => 0 } }"
    assert _c99(source)["f"](3) == 1
    assert _c99(source)["f"](-1) == 0
