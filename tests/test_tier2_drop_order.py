"""Tier 2.4: drop runs where Rust runs it, not where CPython's refcount does.

CPython runs `__del__` when the last reference dies, which for a `let` inside a
loop body is frame exit. The translator now records the droppable bindings each
block owns and emits `_scope_drop(name)` at block end, and before `break` /
`continue`, so the printed order matches the language contract.
"""

from __future__ import annotations

import pytest

from backends import get_backend
from backends.borrow_checker import BorrowError
from backends.move_check import check_moves
from compiler.core.lexer import lex
from compiler.core.parser import parse

DROP_STRUCT = """
struct S { name: i64 }

impl Drop for S {
    fn drop(&mut self) {
        print(self.name);
    }
}
"""


def _run(source: str) -> str:
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))
    namespace["main"]()
    return ""


def test_a_nested_block_drops_before_the_next_statement(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _run(
        DROP_STRUCT
        + """
fn main() {
    let a = S { name: 1 };
    {
        let c = S { name: 3 };
    }
    print(9);
}
"""
    )
    assert capsys.readouterr().out == "3\n9\n1\n"


def test_locals_drop_in_reverse_declaration_order(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _run(
        DROP_STRUCT
        + """
fn main() {
    let a = S { name: 1 };
    let b = S { name: 2 };
    print(9);
}
"""
    )
    assert capsys.readouterr().out == "9\n2\n1\n"


def test_break_drops_the_loop_body_binding_at_the_break(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _run(
        DROP_STRUCT
        + """
fn main() {
    let mut i = 0;
    while i < 3 {
        let s = S { name: i };
        if i == 1 {
            break;
        }
        i = i + 1;
    }
    print(9);
}
"""
    )
    # The first iteration's binding drops at the end of its body, the second
    # at the `break`, and both before `print(9)`.
    assert capsys.readouterr().out == "0\n1\n9\n"


def test_continue_drops_the_iteration_binding(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _run(
        DROP_STRUCT
        + """
fn main() {
    let mut i = 0;
    while i < 3 {
        let s = S { name: i };
        i = i + 1;
        continue;
    }
    print(9);
}
"""
    )
    assert capsys.readouterr().out == "0\n1\n2\n9\n"


def test_a_struct_drops_itself_then_its_fields_in_order(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _run(
        """
struct Inner { id: i64 }

impl Drop for Inner {
    fn drop(&mut self) {
        print(self.id);
    }
}

struct Outer { first: Inner, second: Inner }

impl Drop for Outer {
    fn drop(&mut self) {
        print(99);
    }
}

fn main() {
    let o = Outer { first: Inner { id: 1 }, second: Inner { id: 2 } };
    print(0);
}
"""
    )
    assert capsys.readouterr().out == "0\n99\n1\n2\n"


def test_mem_forget_suppresses_the_destructor(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _run(
        DROP_STRUCT
        + """
fn main() {
    let a = S { name: 1 };
    mem::forget(a);
    print(0);
}
"""
    )
    assert capsys.readouterr().out == "0\n"


def test_mem_forget_ends_the_binding() -> None:
    with pytest.raises(BorrowError) as caught:
        check_moves(
            parse(
                lex(
                    DROP_STRUCT
                    + """
fn main() {
    let a = S { name: 1 };
    mem::forget(a);
    print(a.name);
}
"""
                )
            )
        )
    assert caught.value.code == "E009"
    assert "moved" in caught.value.headline
