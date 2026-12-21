"""`yield from` delegation: the value, the send path, and the block tail.

A delegated generator is not a special runtime object. It is the same suspend
frame with one more link in the chain, so the three things that can break are:

* the resume path (an element produced by the inner frame must reach the outer
  caller unchanged, in order, and twice in a row when delegated twice),
* the send path (a value sent to the outer frame must land in the inner frame's
  `yield` expression, not be swallowed at the delegation boundary),
* the value of the delegating expression (the inner frame's tail is the value of
  `yield from`, which a `let` or a `println!` then consumes).

The Python lane delegates to CPython's own generator protocol, so those three
paths are the same code path as a plain `yield`. The reference backend is the
oracle here: every case below runs on both and must print the same lines.

The consumer patterns matter as much as the producer. `loop { match
g.resume() { Some(v) => ..., None => break } }` puts an expression statement in
a block tail and a `break` inside a match arm, which used to lose the whole
`match` (turning the loop into a spin) and emit `_t = break` respectively. The
consumer cases pin that down.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from compiler.lowering import driver
from compiler.lowering.codegen.c99_lane import C99Lane
from compiler.lowering.codegen.python_lane import PythonLane
from compiler.lowering.codegen.zig_lane import ZigLane

ROOT = Path(__file__).resolve().parent.parent


def _lane(source: str) -> str:
    """Emit the source through the Python lane and run it."""
    text = PythonLane().emit(driver.lower_text(source))
    result = subprocess.run(
        [sys.executable, "-c", text],
        cwd=str(ROOT),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _reference(tmp_path: Path, name: str, source: str) -> str:
    """Run the same source on the reference backend, the differential oracle."""
    path = tmp_path / f"{name}.poly"
    path.write_text(source, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path)],
        cwd=str(ROOT),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _parity(tmp_path: Path, name: str, source: str, expected: str) -> None:
    reference = _reference(tmp_path, name, source)
    lane = _lane(source)
    assert reference == expected
    assert lane == expected


DELEGATE_TWICE = """\
fn inner() -> Iterator<i64> { yield 1; yield 2; }
fn outer() -> Iterator<i64> {
    yield from inner();
    yield from inner();
}
fn main() {
    let mut g = outer();
    loop {
        let n = g.resume();
        match n {
            Some(v) => println!("{}", v),
            None => break,
        }
    }
}
"""


def test_delegating_twice_replays_the_inner_sequence(tmp_path: Path) -> None:
    """The second delegation starts a fresh frame, not a finished one."""
    _parity(tmp_path, "delegate_twice", DELEGATE_TWICE, "1\n2\n1\n2\n")


THREE_LEVELS = """\
fn leaf() -> Iterator<i64> { yield 1; yield 2; }
fn middle() -> Iterator<i64> { yield from leaf(); yield 3; }
fn outer() -> Iterator<i64> { yield 0; yield from middle(); yield 4; }
fn main() {
    for x in outer() { println!("{}", x); }
}
"""


def test_three_levels_flatten_in_order(tmp_path: Path) -> None:
    _parity(tmp_path, "three_levels", THREE_LEVELS, "0\n1\n2\n3\n4\n")


DELEGATE_THEN_SEND = """\
fn inner() -> Iterator<i64> {
    let got = yield 0;
    yield got * 3;
}
fn outer() -> Iterator<i64> {
    yield 100;
    yield from inner();
}
fn main() {
    let mut g = outer();
    let a = g.resume();
    println!("first {}", a.unwrap_or(-1));
    let b = g.resume();
    println!("second {}", b.unwrap_or(-1));
    let c = g.send(4);
    println!("third {}", c.unwrap_or(-1));
}
"""


def test_send_after_a_delegation_boundary_reaches_the_inner_yield(
    tmp_path: Path,
) -> None:
    """A send targets the `yield` that produced the current element."""
    _parity(
        tmp_path,
        "delegate_then_send",
        DELEGATE_THEN_SEND,
        "first 100\nsecond 0\nthird 12\n",
    )


SEND_TWO_LEVELS = """\
fn inner() -> Iterator<i64> {
    let a = yield 1;
    let b = yield a + 10;
    yield b + 100;
}
fn outer() -> Iterator<i64> { yield from inner(); }
fn main() {
    let mut g = outer();
    println!("{:?}", g.resume());
    println!("{:?}", g.send(5));
    println!("{:?}", g.send(7));
}
"""


def test_send_travels_down_two_delegation_levels(tmp_path: Path) -> None:
    _parity(
        tmp_path,
        "send_two_levels",
        SEND_TWO_LEVELS,
        "Some(1)\nSome(15)\nSome(107)\n",
    )


DELEGATE_RETURN_VALUE = """\
fn inner() -> Iterator<i64> {
    yield 1;
}
fn outer() -> Iterator<i64> {
    let r = yield from inner();
    println!("{:?}", r);
    yield 2;
}
fn main() {
    for x in outer() { println!("{}", x); }
}
"""


def test_delegation_expression_value_is_the_child_completion(
    tmp_path: Path,
) -> None:
    """`let r = yield from inner()` reads the child's completion value.

    `Iterator<T>` declares the element only, so that value is unit in the typed
    language: both backends hand back `None`, and neither invents an element.
    """
    _parity(
        tmp_path,
        "delegate_return_value",
        DELEGATE_RETURN_VALUE,
        "1\nNone\n2\n",
    )


VALUE_TAIL_IS_NOT_A_GENERATOR_RETURN = """\
fn inner() -> Iterator<i64> {
    yield 1;
    42
}
fn main() { }
"""


def test_a_generator_cannot_declare_a_completion_value(tmp_path: Path) -> None:
    """The annotation surface has one parameter, so a value tail is an error.

    Pinned deliberately: `Iterator<i64>` fixes the element type and nothing
    says what the frame returns, so a `42` tail is rejected rather than typed
    as the completion value. Adding that would need a second type parameter,
    which the annotation grammar does not have today.
    """
    path = tmp_path / "value_tail.poly"
    path.write_text(VALUE_TAIL_IS_NOT_A_GENERATOR_RETURN, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "check", str(path)],
        cwd=str(ROOT),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode != 0
    assert "expected Iterator<i64>" in result.stderr


DELEGATE_OVER_VEC = """\
fn dump(v: Vec<i64>) -> Iterator<i64> {
    yield from v;
}
fn main() {
    let v = vec![5, 6, 7];
    for x in dump(v) { println!("{}", x); }
}
"""


def test_delegation_accepts_any_iterator_not_only_a_generator(tmp_path: Path) -> None:
    _parity(tmp_path, "delegate_over_vec", DELEGATE_OVER_VEC, "5\n6\n7\n")


DELEGATE_EMPTY = """\
fn empty() -> Iterator<i64> { }
fn outer() -> Iterator<i64> {
    yield 1;
    yield from empty();
    yield 2;
}
fn main() {
    for x in outer() { println!("{}", x); }
}
"""


def test_delegating_an_empty_generator_continues_the_outer_body(
    tmp_path: Path,
) -> None:
    _parity(tmp_path, "delegate_empty", DELEGATE_EMPTY, "1\n2\n")


DELEGATE_BROKEN_CONSUMER = """\
fn inner() -> Iterator<i64> { yield 1; yield 2; yield 3; }
fn outer() -> Iterator<i64> {
    yield from inner();
    yield 9;
}
fn main() {
    for x in outer() {
        println!("{}", x);
        if x == 2 { break; }
    }
}
"""


def test_breaking_out_of_a_consumer_leaves_the_delegation(tmp_path: Path) -> None:
    _parity(tmp_path, "delegate_break_early", DELEGATE_BROKEN_CONSUMER, "1\n2\n")


DELEGATE_IN_CONDITIONAL = """\
fn inner(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n { yield i; i = i + 1; }
}
fn outer(pick: bool) -> Iterator<i64> {
    if pick {
        yield from inner(3);
    } else {
        yield from inner(1);
    }
    yield 99;
}
fn main() {
    let mut g = outer(true);
    loop {
        let n = g.resume();
        match n {
            Some(v) => println!("{}", v),
            None => break,
        }
    }
}
"""


def test_delegation_inside_a_branch_keeps_the_outer_tail(tmp_path: Path) -> None:
    """The branch body ends in `yield from`, followed by a real tail."""
    _parity(
        tmp_path,
        "delegate_in_branch",
        DELEGATE_IN_CONDITIONAL,
        "0\n1\n2\n99\n",
    )


def test_native_lanes_name_the_frame_they_do_not_model() -> None:
    """`yield from` is refused as a generator, not as an unknown node.

    The refusal has to be the same one a plain `yield` gets, because the two
    need the same missing thing: a suspended frame. A distinct message here
    would send a reader looking for a delegation-specific bug.
    """
    source = """\
fn inner() -> Iterator<i64> { yield 1; }
fn outer() -> Iterator<i64> { yield from inner(); }
fn main() { }
"""
    lowered = driver.lower_text(source)
    for lane in (C99Lane(), ZigLane()):
        try:
            lane.emit(lowered)
        except Exception as error:
            message = str(error)
            assert "suspended frame" in message, message
        else:  # pragma: no cover - a lane that grows generator support lands here
            raise AssertionError(f"{type(lane).__name__} accepted a generator")


def test_lowering_keeps_delegation_as_its_own_ir_node() -> None:
    """`yield from` must not be flattened into a plain `yield` in the IR.

    Flattening at lowering time would lose the inner frame's tail value and the
    send path, so the node has to survive into codegen.
    """
    from compiler.lowering import ir as irl

    source = """\
fn inner() -> Iterator<i64> { yield 1; }
fn outer() -> Iterator<i64> { yield from inner(); }
fn main() { }
"""
    module = driver.lower_text(source)
    kinds = _all_expr_types(module)
    assert irl.EYieldFrom in kinds
    assert irl.EYield in kinds


def _all_expr_types(module) -> set[type]:
    """Every expression class reachable from the lowered module."""
    import dataclasses

    found: set[type] = set()

    def walk(value) -> None:
        if value is None or isinstance(value, (str, int, float, bool)):
            return
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            if isinstance(value, irl_expr_base()):
                found.add(type(value))
            for field in dataclasses.fields(value):
                walk(getattr(value, field.name, None))
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)

    walk(module)
    return found


def irl_expr_base():
    from compiler.lowering import ir as irl

    return irl.Expr


SEND_THROUGH_TWO_BOUNDARIES = """\
fn inner() -> Iterator<i64> {
    let got: i64 = yield 1;
    yield got + 10;
}

fn middle() -> Iterator<i64> {
    yield from inner();
    yield 100;
}

fn main() {
    let g: Iterator<i64> = middle();
    let first: Option<i64> = g.resume();
    let a: i64 = match first { Some(v) => v, None => -1 };
    let second: Option<i64> = g.send(5);
    let b: i64 = match second { Some(v) => v, None => -1 };
    let third: Option<i64> = g.resume();
    let c: i64 = match third { Some(v) => v, None => -1 };
    println!("{}", a * 100 + b * 10 + c);
}
"""


def test_a_send_crosses_every_delegation_boundary(tmp_path: Path) -> None:
    """Two links in the chain, one `yield` at the end: the value arrives."""
    _parity(
        tmp_path,
        "send_through_two_boundaries",
        SEND_THROUGH_TWO_BOUNDARIES,
        "350\n",
    )
