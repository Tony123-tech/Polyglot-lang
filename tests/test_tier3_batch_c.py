"""Batch C: the advanced language surface, and where it stops.

Every test pins one of six surfaces:

* `static` / `static mut` – a module global is storage, not a constant, and a
  mutable one is the first surface that is python-lane only by design.
* `move` closures – capture by value at creation, not by cell at call time.
* `dyn Trait` dispatch and `impl Trait` in return and parameter position.
* `BTreeMap` – ordered map, already wired, now pinned.
* `BinaryHeap` – a max-heap with `Option`-returning `pop`/`peek`.
* `OnceLock` – a static cell initialised exactly once.

The refusals are part of the contract: a lane that cannot lower a construct
must name it, not miscompile it.
"""

from __future__ import annotations

import ast

import pytest

from backends import get_backend
from backends.python.translator import Translator
from backends.rust.codegen import RustCodegen
from compiler.analysis.const_fold import fold_constants, program_constants
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _run(source: str, capsys) -> list[str]:
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))
    namespace["main"]()
    return [line.strip() for line in capsys.readouterr().out.strip().splitlines()]


def _python_source(source: str) -> str:
    return ast.unparse(Translator().translate_program(parse(lex(source))))


def _rust_source(source: str) -> str:
    return RustCodegen().generate(parse(lex(source)))


# ---- static ----------------------------------------------------------------

STATIC_READ = """
static LIMIT: i64 = 10;
fn main() {
    print(LIMIT);
    print(LIMIT * 2);
}
"""


def test_static_reads_like_a_global(capsys):
    assert _run(STATIC_READ, capsys) == ["10", "20"]


STATIC_MUT_NO_PRINT = """
static mut COUNTER: i64 = 0;

fn bump() -> i64 {
    COUNTER = COUNTER + 1;
    return COUNTER;
}

fn main() -> i64 {
    bump();
    bump()
}
"""

STATIC_MUT_BUMP = """
static mut COUNTER: i64 = 0;

fn bump() -> i64 {
    COUNTER = COUNTER + 1;
    return COUNTER;
}

fn main() {
    print(COUNTER);
    print(bump());
    print(bump());
}
"""


def test_static_mut_keeps_its_state_between_calls(capsys):
    assert _run(STATIC_MUT_BUMP, capsys) == ["0", "1", "2"]


def test_static_mut_survives_constant_folding(capsys):
    """`COUNTER + 1` must not be frozen into `1` by the folder."""

    program = parse(lex(STATIC_MUT_BUMP))
    folded = fold_constants(program)
    namespace = get_backend("python", trusted=True).compile(folded)
    namespace["main"]()
    assert [line.strip() for line in capsys.readouterr().out.splitlines()] == [
        "0",
        "1",
        "2",
    ]


def test_program_constants_skips_static():
    program = parse(lex(STATIC_MUT_BUMP))
    assert "COUNTER" not in program_constants(program)


def test_static_mut_writes_through_the_static_box():
    source = _python_source(STATIC_MUT_BUMP)
    assert "__static_COUNTER = _StaticBox(0)" in source
    assert ".value" in source


def test_native_lowers_static_mut_to_a_mutex():
    from backends.rust.codegen import RustCodegen

    text = RustCodegen().generate(parse(lex(STATIC_MUT_BUMP)))
    assert "static COUNTER: std::sync::Mutex<i64>" in text
    assert "*COUNTER.lock().unwrap()" in text


def test_zig_refuses_static_mut_by_name():
    with pytest.raises(Exception) as caught:
        get_backend("zig", trusted=True).compile(parse(lex(STATIC_MUT_BUMP)))
    assert "`static mut` is not lowered on the zig backend" in str(caught.value)


def test_c99_lowers_static_mut_to_file_scope_storage():
    from backends.c99.codegen import CCodeGen

    text = CCodeGen(parse(lex(STATIC_MUT_NO_PRINT))).emit()
    assert "static long long pg_const_COUNTER" in text


# ---- move closures ---------------------------------------------------------

MOVE_SNAPSHOT = """
fn main() {
    let mut n = 1;
    let f = move || n;
    n = 5;
    print(f());
    print(n);
}
"""


def test_move_snapshots_at_creation(capsys):
    assert _run(MOVE_SNAPSHOT, capsys) == ["1", "5"]


MOVE_PARAM = """
fn main() {
    let n = 10;
    let f = move |x: i64| x + n;
    print(f(1));
    print(f(2));
}
"""


def test_move_with_a_typed_parameter(capsys):
    assert _run(MOVE_PARAM, capsys) == ["11", "12"]


MOVE_UNTYPED = """
fn main() {
    let n = 10;
    let f = move |x| x + n;
    print(f(1));
}
"""


def test_move_with_an_untyped_parameter(capsys):
    assert _run(MOVE_UNTYPED, capsys) == ["11"]


def test_move_closure_parses_with_is_move():
    closure = parse(lex("fn main() { let f = move || 1; }"))
    body = closure.items[0].body.stmts[0].value
    assert getattr(body, "is_move", False) is True


def test_plain_closure_is_not_move():
    closure = parse(lex("fn main() { let f = || 1; }"))
    body = closure.items[0].body.stmts[0].value
    assert getattr(body, "is_move", False) is False


def test_move_is_still_usable_as_a_name(capsys):
    assert _run("fn main() { let move = 3; print(move); }", capsys) == ["3"]


def test_rust_emits_the_move_keyword():
    assert "move ||" in _rust_source(MOVE_SNAPSHOT)


# ---- dyn Trait / impl Trait ------------------------------------------------

DYN_DISPATCH = """
trait Greet {
    fn hello(self) -> String;
}

struct En {
    who: String,
}

impl Greet for En {
    fn hello(self) -> String {
        return f"hello {self.who}";
    }
}

fn main() {
    let g: Box<dyn Greet> = Box::new(En { who: "x" });
    print(g.hello());
}
"""


def test_dyn_trait_dispatch(capsys):
    assert _run(DYN_DISPATCH, capsys) == ["hello x"]


IMPL_TRAIT_RETURN = """
fn make(n: i64) -> impl Fn(i64) -> i64 {
    return move |x: i64| x + n;
}

fn main() {
    let f = make(3);
    print(f(4));
}
"""


def test_impl_trait_return_position(capsys):
    assert _run(IMPL_TRAIT_RETURN, capsys) == ["7"]


IMPL_TRAIT_PARAM = """
fn shout(x: impl Display) {
    print(x);
}

fn main() {
    shout(7);
}
"""


def test_impl_trait_parameter_position(capsys):
    assert _run(IMPL_TRAIT_PARAM, capsys) == ["7"]


# ---- BTreeMap --------------------------------------------------------------

BTREE_MAP = """
fn main() {
    let mut m: BTreeMap<String, i64> = BTreeMap::new();
    m.insert("a", 1);
    m.insert("b", 2);
    print(m.len());
    print(m.keys());
    print(m.get("a").unwrap());
}
"""


def test_btreemap_is_ordered_and_counted(capsys):
    assert _run(BTREE_MAP, capsys) == ["2", "['a', 'b']", "1"]


# ---- BinaryHeap ------------------------------------------------------------

BINARY_HEAP = """
fn main() {
    let mut h: BinaryHeap<i64> = BinaryHeap::new();
    h.push(3);
    h.push(9);
    h.push(5);
    print(h.len());
    print(h.pop().unwrap());
    print(h.peek().unwrap());
    print(h.is_empty());
}
"""


def test_binary_heap_is_a_max_heap(capsys):
    assert _run(BINARY_HEAP, capsys) == ["3", "9", "5", "False"]


def test_binary_heap_pop_on_empty_is_none(capsys):
    source = """
fn main() {
    let mut h: BinaryHeap<i64> = BinaryHeap::new();
    print(h.pop().is_none());
    print(h.peek().is_none());
}
"""
    assert _run(source, capsys) == ["True", "True"]


def test_binary_heap_sorted_vec_and_clear(capsys):
    source = """
fn main() {
    let mut h: BinaryHeap<i64> = BinaryHeap::new();
    h.push(1);
    h.push(8);
    h.push(4);
    print(h.into_sorted_vec());
    h.clear();
    print(h.len());
}
"""
    assert _run(source, capsys) == ["[1, 4, 8]", "0"]


def test_rust_emits_the_heap_methods():
    source = _rust_source(BINARY_HEAP)
    assert "h.push(3);" in source
    assert "h.pop()" in source


# ---- OnceLock --------------------------------------------------------------

ONCE_LOCK = """
static CACHE: OnceLock<i64> = OnceLock::new();

fn main() {
    print(CACHE.get().is_none());
    print(CACHE.get_or_init(|| { 42 }));
    print(CACHE.get().unwrap());
    print(CACHE.get_or_init(|| { 99 }));
}
"""


def test_once_lock_initialises_once(capsys):
    assert _run(ONCE_LOCK, capsys) == ["True", "42", "42", "42"]


def test_rust_emits_once_lock():
    source = _rust_source(ONCE_LOCK)
    assert "static CACHE: OnceLock<i64> = OnceLock::new();" in source
    assert "CACHE.get_or_init(|| { 42 })" in source


def test_zig_refuses_once_lock_by_name():
    with pytest.raises(Exception) as caught:
        get_backend("zig", trusted=True).compile(parse(lex(ONCE_LOCK)))
    assert "`OnceLock` is not lowered on the zig backend" in str(caught.value)
