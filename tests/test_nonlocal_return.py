"""Ultimate nonlocal return: `'label: { ... }` with `return 'label value`."""

from __future__ import annotations

import pathlib

import pytest

from backends.python.translator import PythonBackend
from backends.rust.compiler import NativeBackend
from compiler.core.lexer import lex
from compiler.core.parser import ParseError, parse
from compiler.types.framework import typecheck_infer_expressions

_BUILD = pathlib.Path(__file__).resolve().parents[1] / "build"
_BUILD.mkdir(parents=True, exist_ok=True)


def _run(source: str) -> int:
    namespace = PythonBackend(trusted=True).compile(parse(lex(source)))
    return namespace["main"]()


def _diagnostics(source: str) -> list[str]:
    result = typecheck_infer_expressions(parse(lex(source)))
    return [item.message for item in result.diagnostics]


def test_nested_loops_exit_the_labelled_block_with_a_value() -> None:
    source = """
fn pick(n: i64) -> i64 {
    'out: {
        for i in 0..n {
            for j in 0..n {
                if i * j == 6 {
                    return 'out i * 10 + j;
                }
            }
        }
        99
    }
}

fn main() -> i64 { pick(4) }
"""
    assert _run(source) == 23


def test_labelled_block_tail_is_the_fallthrough_value() -> None:
    source = """
fn main() -> i64 {
    let value = 'block: { 7 };
    value
}
"""
    assert _run(source) == 7


def test_shadowed_labels_resolve_to_the_innermost_block() -> None:
    source = """
fn main() -> i64 {
    'again: {
        let inner = 'again: { return 'again 1; };
        return 'again inner + 1;
    }
}
"""
    assert _run(source) == 2


def test_assignment_and_statement_positions() -> None:
    source = """
fn main() -> i64 {
    let mut total = 0;
    total = 'sum: {
        let inner = 'sum: { return 'sum 5; };
        return 'sum inner + 2;
    };
    'unit: {
        for i in 0..10 {
            if i == 2 {
                return 'unit;
            }
        }
    }
    total
}
"""
    assert _run(source) == 7


def test_match_and_while_can_leave_the_block() -> None:
    source = """
fn main() -> i64 {
    let mut i = 0;
    let found = 'scan: {
        while i < 5 {
            match i {
                3 => { return 'scan i * 2; },
                _ => { i = i + 1; }
            }
        }
        0
    };
    found
}
"""
    assert _run(source) == 6


DROP_STRUCT = """
struct S { name: i64 }

impl Drop for S {
    fn drop(&mut self) {
        print(self.name);
    }
}
"""


def test_drop_runs_for_every_scope_left_behind(
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = (
        DROP_STRUCT
        + """
fn main() -> i64 {
    let value = 'out: {
        let a = S { name: 1 };
        {
            let b = S { name: 2 };
            return 'out a.name + b.name;
        }
    };
    print(value);
    value
}
"""
    )
    assert _run(source) == 3
    assert capsys.readouterr().out == "2\n1\n3\n"


def test_unknown_label_is_a_parse_error() -> None:
    source = """
fn main() -> i64 {
    let x = 'out: { return 'nope 1; };
    0
}
"""
    with pytest.raises(ParseError, match="does not name an enclosing labelled block"):
        parse(lex(source))


def test_return_cannot_cross_a_closure_boundary() -> None:
    source = """
fn main() -> i64 {
    let x = 'out: { let f = || { return 'out 1; }; 2 };
    0
}
"""
    with pytest.raises(ParseError, match="cannot cross a closure boundary"):
        parse(lex(source))


def test_loop_labels_are_not_valid_return_targets() -> None:
    source = """
fn main() -> i64 {
    'loop: for i in 0..2 {
        return 'loop 1;
    }
    0
}
"""
    with pytest.raises(ParseError, match="does not name an enclosing labelled block"):
        parse(lex(source))


def test_tail_and_return_types_must_agree() -> None:
    source = """
fn main() -> i64 {
    let x = 'b: { if true { return 'b 1; } "text" };
    0
}
"""
    messages = _diagnostics(source)
    assert any("type mismatch" in message for message in messages), messages


@pytest.mark.native
@pytest.mark.slow
def test_native_lane_returns_the_same_value() -> None:
    source = """
fn pick(n: i64) -> i64 {
    'out: {
        for i in 0..n {
            for j in 0..n {
                if i * j == 6 {
                    return 'out i * 10 + j;
                }
            }
        }
        99
    }
}

fn main() -> i64 { pick(4) }
"""
    namespace = NativeBackend(cache_dir=_BUILD / "nonlocal-return-native").compile(
        parse(lex(source))
    )
    assert namespace["main"]() == 23
