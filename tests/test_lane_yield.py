"""`yield` reaches the Python lane as `EYield`, not as an unsupported node.

The generator is the one construct whose Python form is the construct itself:
the frame really does suspend. The native lanes refuse it and say why, so the
fuzz report's `lowering` bucket loses the `Yield` row it used to carry.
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


def _run(source: str) -> str:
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


def test_a_yield_inside_a_while_suspends_the_frame() -> None:
    source = """fn count_up(n: i64) -> i64 {
    let mut i: i64 = 0;
    while i < n {
        yield i;
        i = i + 1;
    }
    0
}

fn main() {
    let mut total: i64 = 0;
    for x in count_up(3) {
        total = total + x;
    }
    println!("{}", total);
}
"""
    assert _run(source) == "3\n"


def test_yield_from_forwards_every_value() -> None:
    source = """fn inner() -> i64 {
    yield 1;
    yield 2;
    0
}

fn outer() -> i64 {
    yield from inner();
    0
}

fn main() {
    let mut total: i64 = 0;
    for x in outer() {
        total = total * 10 + x;
    }
    println!("{}", total);
}
"""
    assert _run(source) == "12\n"


def test_the_native_lanes_refuse_a_generator_by_name() -> None:
    source = """fn gen() -> i64 {
    yield 1;
    0
}
"""
    module = driver.lower_text(source)
    for lane in (C99Lane(), ZigLane()):
        try:
            lane.emit(module)
        except Exception as exc:  # the point is the message
            assert "suspended frame" in str(exc)
        else:  # pragma: no cover - a lane that stops refusing needs a test
            raise AssertionError(f"{lane.name} emitted a generator")


def test_a_generator_resumes_and_takes_a_sent_value() -> None:
    """`resume`/`send` return `Option`: None once the frame is finished."""
    source = """fn ask() -> Iterator<i64> {
    let a: i64 = yield 10;
    yield a + 15;
}

fn main() -> i64 {
    let g: Iterator<i64> = ask();
    let first: Option<i64> = g.resume();
    let a: i64 = match first { Some(v) => v, None => 0 };
    let second: Option<i64> = g.send(5);
    let b: i64 = match second { Some(v) => v, None => 0 };
    a + b
}
"""
    assert _run(source) == "30\n"


def test_option_none_as_a_value_is_not_an_attribute() -> None:
    source = """struct Box2 { b: i64 }

fn main() {
    let none: Option<Box2> = Option::None;
    println!("{}", none.is_some());
}
"""
    assert _run(source) == "false\n"


def test_a_for_over_an_absent_option_runs_zero_times() -> None:
    source = """struct Point { x: i32 }

fn main() {
    let o: Option<Point> = None;
    for v in o?.into_iter() {
        println!("{}", v?.x);
    }
    println!("done");
}
"""
    assert _run(source) == "done\n"


def test_standard_constructors_have_literals() -> None:
    source = """fn main() {
    let s: String = String::new();
    println!("{}", s.len());
    let v: Vec<i64> = Vec::new();
    println!("{}", v.len());
    let b: Box2 = Box2 { b: 4 };
    let boxed = Box::new(b);
    println!("{}", boxed.b);
}

struct Box2 { b: i64 }
"""
    assert _run(source) == "0\n0\n4\n"


def test_a_guard_on_an_option_asks_whether_it_is_there() -> None:
    """`guard p else …` must test presence, not Python truthiness."""
    source = """struct Point { x: i64 }

fn pick(p: Option<Point>) -> i64 {
    guard p else { return -1 };
    p.unwrap().x
}

fn main() {
    println!("a={} b={}", pick(None), pick(Some(Point { x: 5 })));
}
"""
    assert _run(source) == "a=-1 b=5\n"
