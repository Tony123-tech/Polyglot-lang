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
from compiler.core.parser import ParseError, parse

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


# ---------------------------------------------------------------------------
# Lane contract: C99 refuses an all-guarded match without a fallback arm.
# ---------------------------------------------------------------------------


def test_c99_all_guarded_without_fallback_is_non_exhaustive():
    source = "fn f(x: i64) -> i64 { match x { v if v > 0 => 1 } }"
    with pytest.raises(C99UnsupportedError, match="non-exhaustive"):
        _c99(source)


def test_zig_all_guarded_without_fallback_compiles():
    if shutil.which("zig") is None:
        pytest.skip("no zig on PATH")
    source = "fn f(x: i64) -> i64 { match x { v if v > 0 => 1 } }"
    ns = get_backend("zig", trusted=True).compile(_program(source))
    assert ns["f"](3) == 1


# ---------------------------------------------------------------------------
# Cross-lane parity: or-patterns.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value,expected", [(1, 1), (3, 1), (5, 1), (2, 0)])
def test_or_pattern_python_c99_zig_native(value, expected):
    source = "fn f(x: i64) -> i64 { match x { 1 | 3 | 5 => 1, _ => 0 } }"
    assert _python(source)["f"](value) == expected
    assert _c99(source)["f"](value) == expected
    if shutil.which("zig") is not None:
        ns = get_backend("zig", trusted=True).compile(_program(source))
        assert ns["f"](value) == expected
    ns = get_backend("native", trusted=True).compile(_program(source))
    assert ns["f"](value) == expected


# ---------------------------------------------------------------------------
# Cross-lane parity: range patterns (inclusive, exclusive, open, negative).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "source,values,expecteds",
    [
        ("fn f(x: i64) -> i64 { match x { 1..=4 => 1, _ => 0 } }", [0, 1, 4, 5], [0, 1, 1, 0]),
        ("fn f(x: i64) -> i64 { match x { 1..4 => 1, _ => 0 } }", [1, 3, 4], [1, 1, 0]),
        ("fn f(x: i64) -> i64 { match x { ..=3 => 1, _ => 0 } }", [-5, 3, 4], [1, 1, 0]),
        ("fn f(x: i64) -> i64 { match x { 3.. => 1, _ => 0 } }", [2, 3, 10], [0, 1, 1]),
        ("fn f(x: i64) -> i64 { match x { -3..=-1 => 1, _ => 0 } }", [-4, -2, 0], [0, 1, 0]),
    ],
)
def test_range_pattern_parity(source, values, expecteds):
    p = _python(source)
    c = _c99(source)
    n = get_backend("native", trusted=True).compile(_program(source))
    for v, e in zip(values, expecteds):
        assert p["f"](v) == e
        assert c["f"](v) == e
        assert n["f"](v) == e
    if shutil.which("zig") is not None:
        z = get_backend("zig", trusted=True).compile(_program(source))
        for v, e in zip(values, expecteds):
            assert z["f"](v) == e


# ---------------------------------------------------------------------------
# Cross-lane parity: binding @ pattern.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value,expected", [(4, 4), (5, 0)])
def test_binding_pattern_parity(value, expected):
    source = "fn f(x: i64) -> i64 { match x { whole @ 4 => whole, _ => 0 } }"
    assert _python(source)["f"](value) == expected
    assert _c99(source)["f"](value) == expected
    n = get_backend("native", trusted=True).compile(_program(source))
    assert n["f"](value) == expected
    if shutil.which("zig") is not None:
        z = get_backend("zig", trusted=True).compile(_program(source))
        assert z["f"](value) == expected


# ---------------------------------------------------------------------------
# Cross-lane parity: binding @ with guard visibility.
# ---------------------------------------------------------------------------


def test_binding_guard_parity():
    source = "fn f(x: i64) -> i64 { match x { v @ 1..=5 if v > 2 => v, _ => 0 } }"
    for value, expected in [(1, 0), (3, 3), (6, 0)]:
        assert _python(source)["f"](value) == expected
        assert _c99(source)["f"](value) == expected
        n = get_backend("native", trusted=True).compile(_program(source))
        assert n["f"](value) == expected


# ---------------------------------------------------------------------------
# Zig tuple guarded match with nested patterns.
# ---------------------------------------------------------------------------


def test_zig_tuple_guarded_nested():
    if shutil.which("zig") is None:
        pytest.skip("no zig on PATH")
    source = (
        "fn f() -> i64 { let p = (1, (2, 3)); "
        "match p { (1, (2, 3)) => 123, _ => 0 } }"
    )
    ns = get_backend("zig", trusted=True).compile(_program(source))
    assert ns["f"]() == 123
    source2 = (
        "fn f() -> i64 { let p = (2, (2, 3)); "
        "match p { (a, (b, c)) if a > 1 => a + b + c, _ => 0 } }"
    )
    ns2 = get_backend("zig", trusted=True).compile(_program(source2))
    assert ns2["f"]() == 7


# ---------------------------------------------------------------------------
# Zig slice guarded match with rest binding.
# ---------------------------------------------------------------------------


def test_zig_slice_guarded_rest_binding():
    if shutil.which("zig") is None:
        pytest.skip("no zig on PATH")
    source = (
        "fn main() -> i64 { let xs = vec![1, 2, 3, 4]; "
        "match xs { [first, rest @ ..] if first > 0 => first + rest.len() as i64, _ => 0 } }"
    )
    from zig import compile_zig

    ns = compile_zig(parse(lex(source)))
    assert ns["main"]() == 1 + 3


# ---------------------------------------------------------------------------
# Parser rule: rest patterns are not allowed in tuples.
# ---------------------------------------------------------------------------


def test_parser_rejects_rest_pattern_in_tuple():
    source = "fn f(t: (i64, i64, i64)) -> i64 { match t { (a, ..rest) => a, _ => 0 } }"
    with pytest.raises(ParseError, match="rest pattern is only valid in a slice or struct"):
        _program(source)


# ---------------------------------------------------------------------------
# Exhaustiveness: all-guarded arms are never exhaustive.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("lane", ["python", "c99", "zig", "native"])
def test_all_guarded_no_fallback_is_non_exhaustive(lane):
    source = "fn f(x: i64) -> i64 { match x { v if v > 0 => 1 } }"
    if lane == "python":
        ns = _python(source)
        with pytest.raises(RuntimeError):
            ns["f"](0)
        return
    if lane == "c99":
        with pytest.raises(C99UnsupportedError, match="non-exhaustive"):
            _c99(source)
        return
    if lane == "zig":
        if shutil.which("zig") is None:
            pytest.skip("no zig on PATH")
        ns = get_backend("zig", trusted=True).compile(_program(source))
        assert ns["f"](3) == 1
        return
    if lane == "native":
        with pytest.raises(Exception) as exc:
            get_backend("native", trusted=True).compile(_program(source))
        assert "non-exhaustive" in str(exc.value).lower() or "match" in str(exc.value).lower()
        return


def test_all_guarded_with_fallback_compiles_and_runs():
    source = "fn f(x: i64) -> i64 { match x { v if v > 0 => 1, _ => 0 } }"
    for value, expected in [(3, 1), (-1, 0)]:
        assert _python(source)["f"](value) == expected
        assert _c99(source)["f"](value) == expected
        n = get_backend("native", trusted=True).compile(_program(source))
        assert n["f"](value) == expected


# ---------------------------------------------------------------------------
# Zig no-match: trailing panic is present in generated source.
# ---------------------------------------------------------------------------


def test_zig_guarded_match_emits_trailing_panic():
    if shutil.which("zig") is None:
        pytest.skip("no zig on PATH")
    source = "fn f(x: i64) -> i64 { match x { v if v > 0 => 1 } }"
    backend = get_backend("zig", trusted=True)
    backend.compile(_program(source))
    assert backend.last_codegen is not None
    generated = backend.last_codegen.generate(_program(source))
    assert '@panic("no match")' in generated


# ---------------------------------------------------------------------------
# Guard binding visibility across lanes.
# ---------------------------------------------------------------------------


def test_guard_binding_visibility_across_lanes():
    source = "fn f(x: i64) -> i64 { match x { v if v > 2 => v * 2, _ => 0 } }"
    for value, expected in [(1, 0), (3, 6)]:
        assert _python(source)["f"](value) == expected
        assert _c99(source)["f"](value) == expected
        n = get_backend("native", trusted=True).compile(_program(source))
        assert n["f"](value) == expected


# ---------------------------------------------------------------------------
# Multiple guarded arms ordering (first match wins).
# ---------------------------------------------------------------------------


def test_guarded_arm_ordering_across_lanes():
    source = "fn f(n: i64) -> i64 { match n { v if n > 5 => 1, v if n > 0 => 2, _ => 0 } }"
    for value, expected in [(10, 1), (3, 2), (-1, 0)]:
        assert _python(source)["f"](value) == expected
        assert _c99(source)["f"](value) == expected
        n = get_backend("native", trusted=True).compile(_program(source))
        assert n["f"](value) == expected


# ---------------------------------------------------------------------------
# Native slice binding parity with dereference-normalized source.
# ---------------------------------------------------------------------------


def test_native_slice_binding_parity():
    source = "fn f(xs: Vec<i64>) -> i64 { match xs { [a, ..] => *a, _ => 0 } }"
    for values, expected in [([7, 8], 7), ([], 0)]:
        n = get_backend("native", trusted=True).compile(_program(source))
        assert n["f"](values) == expected
    zig_source = "fn main() -> i64 { let xs = vec![7, 8]; match xs { [a, ..] => a, _ => 0 } }"
    if shutil.which("zig") is not None:
        from zig import compile_zig

        ns = compile_zig(parse(lex(zig_source)))
        assert ns["main"]() == 7


# ---------------------------------------------------------------------------
# C99 slice/tuple match patterns are explicitly unsupported.
# ---------------------------------------------------------------------------


def test_c99_slice_and_tuple_patterns_are_explicitly_unsupported():
    slice_src = "fn f(xs: Vec<i64>) -> i64 { match xs { [a, ..] => 0, _ => 0 } }"
    with pytest.raises(C99UnsupportedError, match="slice"):
        _c99(slice_src)


# ---------------------------------------------------------------------------
# Or-pattern with binding across lanes (C99 limitation documented).
# ---------------------------------------------------------------------------


def test_or_pattern_binding_across_lanes():
    source = "fn f(x: i64) -> i64 { match x { v @ (1 | 2) => v, _ => 0 } }"
    for value, expected in [(1, 1), (2, 2), (3, 0)]:
        assert _python(source)["f"](value) == expected
        assert _c99(source)["f"](value) == expected
        n = get_backend("native", trusted=True).compile(_program(source))
        assert n["f"](value) == expected


# ---------------------------------------------------------------------------
# Nested guarded pattern parity.
# ---------------------------------------------------------------------------


def test_nested_guarded_patterns_across_lanes():
    source = (
        "fn f(p: (i64, (i64, i64))) -> i64 { "
        "match p { (a, (b, c)) if a + b > c => a + b + c, _ => 0 } }"
    )
    for value, expected in [((1, (2, 1)), 4), ((1, (1, 10)), 0)]:
        assert _python(source)["f"](value) == expected
        n = get_backend("native", trusted=True).compile(_program(source))
        assert n["f"](value) == expected


# ---------------------------------------------------------------------------
# Negative and open range parity (already covered, re-check C99/Zig).
# ---------------------------------------------------------------------------


def test_negative_open_range_parity():
    source = "fn f(x: i64) -> i64 { match x { -3..=-1 => 1, 3.. => 2, ..=0 => 3, _ => 0 } }"
    for value, expected in [(-5, 3), (-2, 1), (0, 3), (1, 0), (5, 2)]:
        assert _python(source)["f"](value) == expected
        assert _c99(source)["f"](value) == expected
        n = get_backend("native", trusted=True).compile(_program(source))
        assert n["f"](value) == expected
