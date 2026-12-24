# pyright: reportAttributeAccessIssue=false, reportOptionalMemberAccess=false
"""A language enum as a `Result` error, on both lanes.

The reference lane models a fallible function as a Python call that raises, so
the error is always an exception. The native lane does not have to: inside the
program a `Result<T, E>` whose `E` is a declared enum keeps its Rust type, an
`Err` arm binds the variant and its payload, and `?` propagates without
rendering anything. Only the exported name converts, through the generated
`From<E> for PyErr`, and the message it carries is the variant rendered as text.

Both lanes are observed from outside, so the assertion is the same string.
"""

from __future__ import annotations

import pytest

SOURCES = {
    "native_enum_result": """
enum ErKind {
    Bad(String),
    Count(i64),
    Pair(String, i64),
    Empty,
}

fn er_inner(x: i64) -> Result<i64, ErKind> {
    if x < 0 {
        return Err(ErKind::Bad("negative".to_string()));
    }
    if x > 100 {
        return Err(ErKind::Count(x));
    }
    if x == 7 {
        return Err(ErKind::Pair("seven".to_string(), 7));
    }
    if x == 0 {
        return Err(ErKind::Empty);
    }
    Ok(x * 2)
}

fn er_outer(x: i64) -> Result<i64, ErKind> {
    let value = er_inner(x)?;
    Ok(value + 1)
}

fn er_kind(kind: ErKind) -> String {
    match kind {
        ErKind::Bad(message) => format!("bad: {}", message),
        ErKind::Count(count) => format!("count: {}", count),
        ErKind::Pair(message, count) => format!("pair: {}/{}", message, count),
        ErKind::Empty => "empty".to_string(),
    }
}

fn er_describe(x: i64) -> String {
    match er_outer(x) {
        Ok(value) => format!("ok {}", value),
        Err(error) => er_kind(error),
    }
}

fn er_from_binding(x: i64) -> String {
    let outcome = er_outer(x);
    match outcome.clone() {
        Ok(value) => format!("ok {}", value),
        Err(error) => er_kind(error),
    }
}

fn er_fail(x: i64) -> Result<i64, ErKind> {
    let value = er_inner(x)?;
    Ok(value)
}
""",
}


def _run_python():
    from backends.python.translator import compile_rust
    from compiler.core.lexer import lex
    from compiler.core.parser import parse

    source = "\n".join(SOURCES.values())
    return compile_rust(parse(lex(source)))


@pytest.mark.parametrize(
    ("argument", "expected"),
    [
        (-1, "bad: negative"),
        (200, "count: 200"),
        (7, "pair: seven/7"),
        (0, "empty"),
        (5, "ok 11"),
    ],
)
def test_python_enum_error_dispatch(argument, expected):
    namespace = _run_python()
    assert namespace["er_describe"](argument) == expected


@pytest.mark.parametrize(
    ("argument", "expected"),
    [
        (-1, "bad: negative"),
        (200, "count: 200"),
        (7, "pair: seven/7"),
        (0, "empty"),
        (5, "ok 11"),
    ],
)
@pytest.mark.native
def test_native_enum_error_dispatch(native_ns, argument, expected):
    assert native_ns["er_describe"](argument) == expected


@pytest.mark.native
def test_native_enum_error_through_a_binding(native_ns):
    # `.clone()` of a `Result` needs `Clone` on the error type; a payload enum
    # carries the derive so this stays ordinary code.
    assert native_ns["er_from_binding"](-1) == "bad: negative"
    assert native_ns["er_from_binding"](6) == "ok 13"


@pytest.mark.native
def test_native_enum_error_crosses_the_boundary_as_text(native_ns):
    # The exported name is a `PyResult`: the variant is rendered, not raised as
    # an opaque object. `ErKind::Bad(negative)` is the same text the collapsed
    # form used to produce.
    with pytest.raises(Exception, match=r"ErKind::Bad\(negative\)"):
        native_ns["er_fail"](-1)
    assert native_ns["er_fail"](3) == 6
