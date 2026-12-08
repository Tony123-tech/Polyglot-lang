"""Tier 2.3: the memory-model handles actually run, and `!Send` is refused.

`Rc::new` used to lower to an undefined `new()` and `Rc::clone(&a)` to a bare
`clone(a)`; `Cell` had no lowering at all. Both now reach the runtime helpers in
`backends/python/translator.py`, and `thread::spawn` refuses a captured `Rc`,
`Cell` or `RefCell` in the shared pre-pass.
"""

from __future__ import annotations

import pytest

from backends import get_backend
from backends.trait_conformance import TraitConformanceError, check_trait_conformance
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _run(source: str) -> None:
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))
    namespace["main"]()


def test_rc_clone_raises_the_count(capsys: pytest.CaptureFixture[str]) -> None:
    _run(
        """
fn main() {
    let a = Rc::new(5);
    let b = Rc::clone(&a);
    print(a.strong_count());
    print(b.strong_count());
}
"""
    )
    assert capsys.readouterr().out == "2\n2\n"


def test_method_clone_raises_the_same_count(capsys: pytest.CaptureFixture[str]) -> None:
    _run(
        """
fn main() {
    let a = Rc::new(9);
    let b = a.clone();
    print(*b);
    print(a.strong_count());
}
"""
    )
    assert capsys.readouterr().out == "9\n2\n"


def test_cell_set_is_visible_through_get(capsys: pytest.CaptureFixture[str]) -> None:
    _run(
        """
fn main() {
    let c = Cell::new(1);
    c.set(2);
    print(c.get());
}
"""
    )
    assert capsys.readouterr().out == "2\n"


def test_cell_replace_returns_the_old_value(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _run(
        """
fn main() {
    let c = Cell::new(1);
    let old = c.replace(5);
    print(old);
    print(c.get());
}
"""
    )
    assert capsys.readouterr().out == "1\n5\n"


def test_box_deref_reads_the_value(capsys: pytest.CaptureFixture[str]) -> None:
    _run(
        """
fn main() {
    let b = Box::new(7);
    print(*b);
}
"""
    )
    assert capsys.readouterr().out == "7\n"


def test_pin_deref_reads_a_copy_value(capsys: pytest.CaptureFixture[str]) -> None:
    _run(
        """
fn main() {
    let p = Pin::new(5);
    print(*p);
}
"""
    )
    assert capsys.readouterr().out == "5\n"


RC_ACROSS_THREADS = """
use std::thread;

fn main() {
    let a = Rc::new(5);
    let h = thread::spawn(|| {
        print(a.strong_count());
    });
    h.join();
}
"""

CELL_ACROSS_THREADS = """
use std::thread;

fn main() {
    let c = Cell::new(5);
    let h = thread::spawn(|| {
        c.set(6);
    });
    h.join();
}
"""

ARC_ACROSS_THREADS = """
use std::thread;

fn main() {
    let a = Arc::new(5);
    let h = thread::spawn(|| {
        print(a.strong_count());
    });
    h.join();
}
"""


def test_rc_across_threads_is_refused() -> None:
    with pytest.raises(TraitConformanceError) as caught:
        check_trait_conformance(parse(lex(RC_ACROSS_THREADS)))
    assert "cannot be sent between threads safely" in str(caught.value)
    assert "`Rc`" in str(caught.value)


def test_cell_across_threads_is_refused() -> None:
    with pytest.raises(TraitConformanceError) as caught:
        check_trait_conformance(parse(lex(CELL_ACROSS_THREADS)))
    assert "`Cell<_>`" in str(caught.value)


def test_arc_across_threads_is_allowed() -> None:
    check_trait_conformance(parse(lex(ARC_ACROSS_THREADS)))
