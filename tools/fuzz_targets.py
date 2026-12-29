"""Seeds and mutations for the fast differential fuzzer.

Every program here is valid Polyglot that the reference backend accepts, so a
mutation that fails to parse is a wasted sample and nothing else.  The seeds
are tagged with the lowering features they exercise, which lets the coverage
cache weight the seeds whose lane methods have not been hit yet.

Two mutation families live here, and they are not the same tool:

* the *lexical* ones (``numbers``, ``strings``, ``optional``, ``try``,
  ``compare``, ``method``, ``conditions``) rewrite tokens in place. They are
  the havoc pass, and on a structured input most of their output still parses,
  which is why they are cheap.
* the *structural* ones (``insert_stmt``, ``wrap_block``, ``add_helper``,
  ``add_struct``) splice a whole construct the grammar already knows how to
  build. A blind bit flip usually dies in the lexer; a spliced ``for`` loop
  reaches the type checker, the lowering and three emitters. That is where the
  interesting bugs are, so half the cases are asked for one structural change.

``repair`` is the other half of the same idea: when a mutation *does* break the
grammar, the diagnostic says which token the parser wanted and where. Splicing
that token in is cheap, and it turns a wasted case into a near-miss case.

`generate_case(seed, index)` is deterministic: the same pair yields the same
bytes, so a candidate can always be reproduced from the index alone.
"""

from __future__ import annotations

import random
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

DEFAULT_SEED = 1

_NUMBER = re.compile(r"(?<![\w.])-?\b\d+\b")
_STRING = re.compile(r'"([^"\\\n]*)"')
_METHOD = re.compile(
    r"\.(unwrap_or|unwrap|len|first|last|pop|is_some|is_none|is_ok|is_err|to_upper|to_lower)\("
)
_OPTIONAL = re.compile(r"(?<=[A-Za-z0-9_)\]])\??\.(?=[A-Za-z_])")
_TRY = re.compile(r"\)\?")
_CONDITION = re.compile(r"(?<=\bif )([^\{]+)\{|(?<=\bwhile )([^\{]+)\{")
_COMPARISON = re.compile(r" (<=|>=|==|!=|<|>) ")


@dataclass(frozen=True)
class Seed:
    """One valid program plus the lane methods it is meant to reach."""

    name: str
    feature: str
    expects: tuple[str, ...]
    source: str


@dataclass(frozen=True)
class Case:
    """One generated program, reproducible from ``(seed, index)``."""

    seed: int
    index: int
    name: str
    feature: str
    expects: tuple[str, ...]
    source: str
    mutations: tuple[str, ...]


SEEDS: tuple[Seed, ...] = (
    Seed(
        "surface",
        "r1_surface",
        ("chain", "guard", "update", "unit"),
        """struct Point { x: i64, y: i64 }
unit ms;

fn make(flag: bool) -> Option<Point> {
    if flag {
        Some(Point { x: 1, y: 2 })
    } else {
        None
    }
}

fn total(limit: i64) -> i64 {
    guard limit > 0 else { return 0; };
    let t = 10_ms;
    let p = make(limit > 1);
    let x = p?.x;
    guard let Some(v) = x else { return -1; };
    let q = Point { x: 3, y: 4 };
    let moved = q with { x: 9 };
    println!("v={} moved={} t={}", v, moved.x, t);
    v + moved.x + t
}

fn main() -> i64 {
    total(2) + total(0) + total(1)
}
""",
    ),
    Seed(
        "chains",
        "optional_chain",
        ("chain", "method"),
        """struct Box { v: i64 }

impl Box {
    fn doubled(self) -> i64 { self.v * 2 }
}

fn mk(flag: bool) -> Option<Box> {
    if flag { Some(Box { v: 7 }) } else { None }
}

fn main() -> i64 {
    let b = mk(true);
    let n = b?.doubled();
    let c = mk(false);
    let m = c?.doubled();
    let arr = Some([1, 2, 3]);
    let first = arr?[0];
    println!("{} {} {}", n.unwrap_or(-1), m.unwrap_or(-2), first.unwrap_or(-3));
    n.unwrap_or(0) + m.unwrap_or(0) + first.unwrap_or(0)
}
""",
    ),
    Seed(
        "chain_field_chain",
        "optional_chain",
        ("chain", "field"),
        """struct Inner { value: i64 }
struct Outer { inner: Option<Inner> }

fn get(flag: bool) -> Option<Outer> {
    if flag { Some(Outer { inner: Some(Inner { value: 6 }) }) } else { None }
}

fn main() -> i64 {
    let a = get(true);
    let b = a?.inner?.value;
    let c = get(false);
    let d = c?.inner?.value;
    b.unwrap_or(0) + d.unwrap_or(9)
}
""",
    ),
    Seed(
        "guard_chain",
        "guard",
        ("guard", "chain"),
        """fn pick(flag: bool) -> Option<i64> {
    if flag { Some(4) } else { None }
}

fn main() -> i64 {
    let a = pick(true);
    guard let Some(x) = a else { return 0; };
    guard x > 0 else { return -1; };
    let b = pick(false);
    guard let Some(y) = b else { return x; };
    x + y
}
""",
    ),
    Seed(
        "match_case",
        "match",
        ("match", "range", "pattern"),
        """fn classify(n: i64) -> i64 {
    match n {
        0 => 10,
        1..=9 => 20,
        _ => 30,
    }
}

fn main() -> i64 {
    let o = Some(4);
    let v = match o { Some(x) => x, None => 0 };
    classify(0) + classify(5) + classify(99) + v
}
""",
    ),
    Seed(
        "enums",
        "enums",
        ("enum", "match", "pattern"),
        """enum Shape { Circle(i64), Square(i64), Empty }

fn area(s: Shape) -> i64 {
    match s {
        Shape::Circle(r) => r * r * 3,
        Shape::Square(a) => a * a,
        Shape::Empty => 0,
    }
}

fn main() -> i64 {
    area(Shape::Circle(2)) + area(Shape::Square(3)) + area(Shape::Empty)
}
""",
    ),
    Seed(
        "results",
        "result",
        ("result", "try", "if"),
        """fn positive(x: i64) -> Result<i64, i64> {
    if x > 0 { Ok(x) } else { Err(0 - x) }
}

fn add_one(x: i64) -> Result<i64, i64> {
    let y = positive(x)?;
    Ok(y + 1)
}

fn main() -> i64 {
    add_one(2).unwrap() + add_one(-1).unwrap_or(0) + add_one(0).unwrap_or(100)
}
""",
    ),
    Seed(
        "vectors",
        "vectors",
        ("vec", "method", "index"),
        """fn main() -> i64 {
    let mut v = [1, 2, 3];
    v.push(4);
    let n = v.len() as i64;
    let first = v.first();
    let last = v.last();
    let missing = v.get(99);
    println!("{} {} {} {}", n, first.unwrap_or(-1), last.unwrap_or(-1), missing.unwrap_or(-7));
    n + first.unwrap_or(0) + last.unwrap_or(0) + missing.unwrap_or(0)
}
""",
    ),
    Seed(
        "while_let",
        "while_let",
        ("while_let", "vec", "pattern"),
        """fn pop_all(v: Vec<i64>) -> i64 {
    let mut total = 0;
    let mut source = v;
    while let Some(x) = source.pop() {
        total = total + x;
    }
    total
}

fn main() -> i64 {
    pop_all([5, 6, 7])
}
""",
    ),
    Seed(
        "strings",
        "strings",
        ("macro", "method", "str"),
        """const GREETING: i64 = 3;

fn main() -> i64 {
    let s = "hello";
    let upper = s.to_upper();
    let n = s.len();
    println!("{} {} {}", upper, n, GREETING);
    if s.contains("ell") { n } else { 0 }
}
""",
    ),
    Seed(
        "loops",
        "loops",
        ("loop", "while", "for"),
        """fn main() -> i64 {
    let mut total = 0;
    for i in 0..5 { total = total + i; }
    let mut j = 0;
    while j < 3 { j = j + 1; }
    let mut k = 0;
    loop {
        k = k + 1;
        if k >= 4 { break; }
    }
    total + j + k
}
""",
    ),
    Seed(
        "defers",
        "exception",
        ("defer", "catch", "raise"),
        """exception Bad { code: i64 }

fn risky(n: i64) -> i64 {
    if n < 0 { raise Bad { code: 0 - n }; }
    n
}

fn main() -> i64 {
    let mut total = 0;
    defer { println!("frame done"); }
    catch {
        total = risky(3);
        total = total + risky(-2);
    } handle e: Bad {
        println!("caught {}", e.code);
        total = total + e.code;
    }
    total
}
""",
    ),
    Seed(
        "iflet",
        "if_let",
        ("if_let", "pattern", "option"),
        """fn take(v: Option<i64>) -> i64 {
    if let Some(x) = v { return x + 1; }
    0
}

fn main() -> i64 {
    take(Some(5)) + take(None)
}
""",
    ),
    Seed(
        "pair_struct",
        "struct",
        ("struct", "field", "binary"),
        """struct Pair { a: i64, b: i64 }

fn main() -> i64 {
    let p = Pair { a: 3, b: 4 };
    p.a + p.b
}
""",
    ),
    Seed(
        "nested_update",
        "record_update",
        ("update", "struct"),
        """struct Inner { a: i64, b: i64 }
struct Outer { i: Inner }

fn main() -> i64 {
    let o = Outer { i: Inner { a: 1, b: 2 } };
    let moved = o with { i: Inner { a: 5, b: 6 } };
    moved.i.a + moved.i.b
}
""",
    ),
    Seed(
        "float_math",
        "floats",
        ("float", "cast", "binary"),
        """fn main() -> i64 {
    let x = 1.5;
    let y = 2.25;
    let z = x * y + 0.5;
    z as i64
}
""",
    ),
    Seed(
        "option_none_join",
        "option",
        ("if", "option", "struct"),
        """struct P { x: i64 }

fn maybe(flag: bool) -> Option<P> {
    if flag { Some(P { x: 1 }) } else { None }
}

fn main() -> i64 {
    let a = maybe(true)?.x;
    let b = maybe(false)?.x;
    a.unwrap_or(2) + b.unwrap_or(3)
}
""",
    ),
    Seed(
        "labels",
        "labels",
        ("loop", "break", "label"),
        """fn main() -> i64 {
    let mut total = 0;
    'outer: loop {
        let mut i = 0;
        while i < 3 {
            i = i + 1;
            if i > 1 { continue; }
            total = total + 1;
        }
        break;
    }
    total
}
""",
    ),
    Seed(
        "mut_ref",
        "borrow",
        ("param", "struct", "field"),
        """struct Counter { n: i64 }

fn bump(c: &mut Counter) -> i64 {
    c.n = c.n + 1;
    c.n
}

fn main() -> i64 {
    let mut c = Counter { n: 0 };
    bump(&mut c) + bump(&mut c)
}
""",
    ),
    Seed(
        "shadowing",
        "names",
        ("let", "var", "binary"),
        """fn main() -> i64 {
    let x = 1;
    let x = x + 2;
    let y = x * 3;
    y
}
""",
    ),
    Seed(
        "int_math",
        "ints",
        ("binary", "cast"),
        """fn main() -> i64 {
    let a = 0 - 7;
    let b = 2;
    let q = a / b;
    let r = a % b;
    println!("{} {}", q, r);
    q * 10 + r
}
""",
    ),
    Seed(
        "index_edge",
        "vectors",
        ("index", "vec", "chain"),
        """fn main() -> i64 {
    let v = [3, 4, 5];
    let last = v[2];
    let first = v[0];
    println!("{} {}", first, last);
    first + last
}
""",
    ),
    Seed(
        "index_var",
        "vectors",
        ("index", "vec", "let"),
        """fn main() -> i64 {
    let v = [3, 4, 5];
    let i = 1;
    let hit = v[i];
    hit * 10
}
""",
    ),
    Seed(
        "vec_mut",
        "vectors",
        ("vec", "push", "pop", "while"),
        """fn main() -> i64 {
    let mut v = [1, 2];
    v.push(3);
    let total = 0;
    let mut k = v.len();
    while k > 0 {
        total = total * 10 + v.pop().unwrap();
        k = k - 1;
    }
    total
}
""",
    ),
    Seed(
        "string_ops",
        "strings",
        ("str", "method", "len"),
        """fn main() -> i64 {
    let s = "hello world";
    let n = s.len();
    let up = s.to_upper();
    println!("{} {}", n, up);
    n
}
""",
    ),
    Seed(
        "match_option",
        "match",
        ("match", "option", "pattern"),
        """fn pick(v: Option<i64>) -> i64 {
    match v {
        Some(x) => x + 1,
        None => 0,
    }
}

fn main() -> i64 {
    pick(Some(4)) + pick(None)
}
""",
    ),
    Seed(
        "nested_blocks",
        "control_flow",
        ("block", "branch", "let"),
        """fn main() -> i64 {
    let x = 1;
    let mut total = 0;
    if x > 0 {
        let x = x + 1;
        total = total + x;
    }
    total + x
}
""",
    ),
    Seed(
        "generator_loop",
        "generator",
        ("yield", "loop", "break", "for"),
        """fn numbers(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n {
        yield i;
        i = i + 1;
    }
}

fn naturals() -> Iterator<i64> {
    let mut i: i64 = 0;
    while true {
        yield i;
        i = i + 1;
    }
}

fn main() -> i64 {
    let mut total: i64 = 0;
    for value in numbers(4) { total = total + value; }
    for value in naturals() {
        if value > 2 { break; }
        total = total + value;
    }
    total
}
""",
    ),
    Seed(
        "generator_send",
        "generator",
        ("yield", "resume", "send", "match", "option"),
        """fn ask() -> Iterator<i64> {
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
""",
    ),
    Seed(
        "generator_delegate",
        "generator",
        (
            "yield",
            "yield_from",
            "generator",
            "delegate",
            "for",
            "while",
        ),
        """fn leaf(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n {
        yield i * 2;
        i = i + 1;
    }
}

fn relay(n: i64) -> Iterator<i64> {
    yield 100;
    yield from leaf(n);
    yield 200;
}

fn main() -> i64 {
    let mut total: i64 = 0;
    for v in relay(3) { total = total + v; }
    total
}
""",
    ),
    Seed(
        "exception_defer",
        "exception",
        (
            "exception",
            "raise",
            "catch",
            "defer",
            "error",
            "ERaise",
            "SCatch",
            "SDefer",
            "IError",
            "stmt_catch",
        ),
        """exception Bad { code: i64 }

fn risky(n: i64) -> i64 {
    if n < 0 { raise Bad { code: 0 - n }; }
    n
}

fn main() -> i64 {
    let mut total: i64 = 0;
    defer { total = total + 1; }
    catch {
        total = total + risky(3);
        total = total + risky(-2);
    } handle e: Bad {
        total = total + e.code;
    }
    total
}
""",
    ),
    Seed(
        "result_contract",
        "result",
        ("unwrap_or", "is_ok", "is_err", "result", "branch_value"),
        """fn classify(n: i64) -> Result<i64, i64> {
    if n < 0 { Err(0 - n) } else { Ok(n * 2) }
}

fn main() -> i64 {
    let a: Result<i64, i64> = classify(4);
    let b: Result<i64, i64> = classify(0 - 3);
    let mut total: i64 = 0;
    total = total + a.unwrap_or(0);
    total = total + b.unwrap_or(7);
    if b.is_err() { total = total + 1; }
    if a.is_ok() { total = total + 2; }
    total
}
""",
    ),
    Seed(
        "result_try",
        "result",
        ("try", "question", "result", "early_return", "function"),
        """fn narrow(n: i64) -> Result<i64, i64> {
    if n > 10 { return Err(0 - n); }
    Ok(n)
}

fn twice(n: i64) -> Result<i64, i64> {
    let v: i64 = narrow(n)?;
    Ok(v * 2)
}

fn main() -> i64 {
    let good: Result<i64, i64> = twice(4);
    let bad: Result<i64, i64> = twice(40);
    let mut total: i64 = 0;
    total = total + good.unwrap_or(0);
    total = total + bad.unwrap_or(5);
    total
}
""",
    ),
    Seed(
        "result_expect",
        "result",
        ("expect", "result", "method"),
        """fn main() -> i64 {
    let r: Result<i64, i64> = Ok(6);
    let v: i64 = r.expect("boom");
    v
}
""",
    ),
    Seed(
        "option_pop_chain",
        "option",
        ("pop", "option", "is_none", "unwrap_or"),
        """fn main() -> i64 {
    let mut items: Vec<i64> = [3, 5];
    let a: Option<i64> = items.pop();
    let b: Option<i64> = items.pop();
    let c: Option<i64> = items.pop();
    let mut total: i64 = c.unwrap_or(7);
    total = total + b.unwrap_or(0);
    total = total + a.unwrap_or(0);
    if c.is_none() { total = total + 1; }
    total
}
""",
    ),
    Seed(
        "option_branch_tail",
        "option",
        ("option", "branch_value", "match", "expr_if"),
        """fn label(n: i64) -> Option<i64> {
    if n > 0 { Some(n) } else { None }
}

fn main() -> i64 {
    let a: Option<i64> = label(4);
    let b: Option<i64> = label(0 - 1);
    let mut total: i64 = 0;
    total = total + a.unwrap_or(0);
    total = total + b.unwrap_or(9);
    match b { Some(v) => { total = total + v; }, None => { total = total + 2; } }
    total
}
""",
    ),
    Seed(
        "option_map_closure",
        "option",
        ("map", "option", "closure", "unwrap_or", "unwrap_or_else"),
        """fn main() -> i64 {
    let a: Option<i64> = Some(4);
    let b: Option<i64> = None;
    let doubled: Option<i64> = a.map(|x: i64| x * 2);
    let made: Option<i64> = b.map(|x: i64| x * 2);
    let fallback: i64 = None.unwrap_or_else(|| 99);
    doubled.unwrap_or(0) + made.unwrap_or(3) + fallback
}
""",
    ),
    Seed(
        "result_question_chain",
        "result",
        ("try", "question", "result", "chain", "function"),
        """fn step_one(n: i64) -> Result<i64, i64> {
    if n > 20 { return Err(1); }
    Ok(n + 3)
}

fn step_two(n: i64) -> Result<i64, i64> {
    let a: i64 = step_one(n)?;
    let b: i64 = step_one(a)?;
    Ok(a + b)
}

fn main() -> i64 {
    let hit: Result<i64, i64> = step_two(2);
    let miss: Result<i64, i64> = step_two(30);
    hit.unwrap_or(0) + miss.unwrap_or(4)
}
""",
    ),
    Seed(
        "option_question_none",
        "option",
        ("try", "question", "option", "early_return", "function"),
        """fn half(n: i64) -> Option<i64> {
    if n < 2 { return None; }
    Some(n / 2)
}

fn twice(n: i64) -> Option<i64> {
    let a: i64 = half(n)?;
    let b: i64 = half(a)?;
    Some(a + b)
}

fn main() -> i64 {
    let yes: Option<i64> = twice(12);
    let no: Option<i64> = twice(1);
    yes.unwrap_or(0) + no.unwrap_or(9)
}
""",
    ),
    Seed(
        "option_iflet_whilelet",
        "option",
        ("if_let", "while_let", "option", "pattern_binding", "match"),
        """fn pick(n: i64) -> Option<i64> {
    if n > 2 { Some(n) } else { None }
}

fn main() -> i64 {
    let mut total: i64 = 0;
    if let Some(v) = pick(7) { total = total + v; } else { total = total + 1; }
    let mut items: Vec<i64> = Vec::new();
    items.push(2);
    items.push(5);
    while let Some(v) = items.pop() { total = total + v; }
    match pick(0) { Some(v) => { total = total + v; }, None => { total = total + 3; } }
    total
}
""",
    ),
    Seed(
        "result_early_in_loop",
        "result",
        ("early_return", "loop", "match", "option", "result"),
        """fn first_big(items: Vec<i64>, limit: i64) -> Result<i64, i64> {
    let mut i: i64 = 0;
    while i < 3 {
        let at: Option<i64> = items.pop();
        match at {
            Some(v) => { if v > limit { return Ok(v); } },
            None => { return Err(0 - 1); },
        }
        i = i + 1;
    }
    Err(0 - 2)
}

fn main() -> i64 {
    let mut a: Vec<i64> = Vec::new();
    a.push(1);
    a.push(9);
    a.push(3);
    let mut b: Vec<i64> = Vec::new();
    b.push(1);
    first_big(a, 5).unwrap_or(0) * 10 + first_big(b, 5).unwrap_or(7)
}
""",
    ),
    Seed(
        "vec_option_mix",
        "vectors",
        ("while_let", "vec", "option", "pop", "unwrap_or"),
        """fn drain(items: Vec<i64>) -> i64 {
    let mut total: i64 = 0;
    let mut rest: Vec<i64> = items;
    while let Some(v) = rest.pop() {
        let doubled: Option<i64> = Some(v * 2);
        total = total + doubled.unwrap_or(0);
    }
    total
}

fn main() -> i64 {
    let mut items: Vec<i64> = Vec::new();
    items.push(2);
    items.push(3);
    items.push(4);
    let lost: Option<i64> = items.pop();
    drain(items) + lost.unwrap_or(100)
}
""",
    ),
    Seed(
        "option_closure_return",
        "option",
        ("closure", "option", "unwrap_or_else", "method", "capture"),
        """fn main() -> i64 {
    let base: i64 = 4;
    let mk = |n: i64| -> Option<i64> { if n > base { Some(n) } else { None } };
    let high = mk(9).unwrap_or_else(|| 0 - 1);
    let low = mk(2).unwrap_or_else(|| 7);
    high + low
}
""",
    ),
    Seed(
        "iter_adapter_fold",
        "vectors",
        ("method", "vec", "for", "closure"),
        """fn main() -> i64 {
    let xs = vec![1, 2, 3, 4, 5];
    let folded = xs.fold(0, |acc: i64, x: i64| acc + x);
    let evens = xs.iter().filter(|x: i64| x % 2 == 0).count();
    let tail = xs.iter().skip(1).take(2).sum();
    folded + evens + tail
}
""",
    ),
    Seed(
        "option_nested_iflet",
        "option",
        ("if_let", "match", "option", "pattern_binding"),
        """fn pick(a: Option<i64>, b: Option<i64>) -> i64 {
    match a {
        Some(x) => {
            if let Some(y) = b {
                if x > y { x - y } else { y - x }
            } else {
                x
            }
        }
        None => 0,
    }
}

fn main() -> i64 {
    pick(Some(9), Some(4)) + pick(Some(3), None) + pick(None, Some(5))
}
""",
    ),
    Seed(
        "result_question_match",
        "result",
        ("try", "match", "result", "while_let", "early_return"),
        """fn take_first(xs: Vec<i64>) -> Result<i64, i64> {
    let mut i = 0;
    while i < xs.len() {
        let v = xs[i];
        if v > 2 {
            return Ok(v);
        }
        i = i + 1;
    }
    Err(0 - 1)
}

fn head_or_zero(xs: Vec<i64>) -> Result<i64, i64> {
    let v = take_first(xs)?;
    Ok(v * 2)
}

fn main() -> i64 {
    let a = match head_or_zero(vec![1, 2, 3]) {
        Ok(v) => v,
        Err(e) => e,
    };
    let b = match head_or_zero(vec![1, 2]) {
        Ok(v) => v,
        Err(e) => 0 - e,
    };
    a + b
}
""",
    ),
    Seed(
        "result_question_in_arm",
        "result",
        ("try", "match", "result", "unwrap_or"),
        """fn parse(n: i64) -> Result<i64, i64> {
    if n > 0 { Ok(n) } else { Err(0 - n) }
}

fn choose(a: i64, b: i64) -> Result<i64, i64> {
    match a {
        0 => Ok(0),
        _ => { let v = parse(a)?; Ok(v + b) }
    }
}

fn main() -> i64 {
    let x = choose(3, 4).unwrap_or(0 - 1);
    let y = choose(0, 9).unwrap_or(0 - 2);
    let z = choose(0 - 2, 1).unwrap_or(5);
    x + y + z
}
""",
    ),
    Seed(
        "named_capture_print",
        "print",
        ("print", "println", "option", "result"),
        """fn main() {
    let total = 10;
    let label = "ok";
    let r: Result<i64, i64> = Ok(3);
    print("total = {total}");
    println!("label = {label}");
    println!("{} then {total}", label);
    println!("{{kept}} {total}");
    println!("{}");
    print("res = {r:?} n = {total:>4}|");
}
""",
    ),
    Seed(
        "format_specs",
        "print",
        ("print", "println", "match", "option"),
        """fn fmt(a: i64) -> i64 {
    println!("w = [{:>5}]", a);
    println!("hex = {:#x}", a);
    println!("pad = [{:05}]", a);
    println!("dbg = {:?}", a);
    println!("named = [{a:>3}]");
    a
}

fn pick(o: Option<i64>) -> i64 {
    match o {
        Some(v) => fmt(v),
        None => fmt(0),
    }
}

fn main() -> i64 {
    pick(Some(3)) + pick(None)
}
""",
    ),
    Seed(
        "gen_question",
        "generator",
        ("generator", "yield", "for", "try", "result"),
        """fn numbers(limit: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < limit {
        yield i;
        i = i + 1;
    }
}

fn checked(x: i64) -> Result<i64, i64> {
    if x == 3 {
        Err(0 - x)
    } else {
        Ok(x * 2)
    }
}

fn total(limit: i64) -> Result<i64, i64> {
    let mut sum: i64 = 0;
    for v in numbers(limit) {
        sum = sum + checked(v)?;
    }
    Ok(sum)
}

fn main() {
    let r: Result<i64, i64> = total(4);
    println!("{}", r.unwrap_or(0 - 1));
    let ok: Result<i64, i64> = total(2);
    println!("{}", ok.unwrap_or(0 - 1));
}
""",
    ),
    Seed(
        "iter_result_mix",
        "iterator",
        ("iterator", "result", "filter", "fold", "map", "sum"),
        """fn main() {
    let xs: Vec<Result<i64, i64>> = vec![Ok(1), Err(2), Ok(3), Err(4)];
    let oks = xs.iter().filter(|r: Result<i64, i64>| r.is_ok()).count();
    let errs = xs.iter().filter(|r: Result<i64, i64>| r.is_err()).count();
    let folded = xs.iter().fold(0, |acc: i64, r: Result<i64, i64>| acc + r.unwrap_or(0));
    let mapped = xs.iter().map(|r: Result<i64, i64>| r.unwrap_or(0 - 1)).sum();
    println!("{} {} {} {}", oks, errs, folded, mapped);
}
""",
    ),
    Seed(
        "nonlocal_result",
        "result",
        ("while", "return", "result", "to_string"),
        """fn pair_sum(values: Vec<i64>, target: i64) -> Result<i64, String> {
    let mut i: usize = 0;
    while i < values.len() {
        let mut j: usize = 0;
        while j < values.len() {
            if values[i] + values[j] == target {
                return Ok(target);
            }
            j = j + 1;
        }
        i = i + 1;
    }
    Err("missing".to_string())
}

fn main() {
    let values: Vec<i64> = vec![1, 2, 3, 4];
    println!("{}", pair_sum(values, 7).unwrap_or(0 - 1));
    let other: Vec<i64> = vec![1, 2, 3, 4];
    println!("{}", pair_sum(other, 99).unwrap_or(0 - 2));
    let third: Vec<i64> = vec![1, 2, 3, 4];
    match pair_sum(third, 4) {
        Ok(v) => println!("found {}", v),
        Err(message) => println!("none {}", message),
    };
}
""",
    ),
    Seed(
        "vec_collect_result",
        "iterator",
        ("vec", "result", "push", "filter", "fold", "collect"),
        """fn parse(x: i64) -> Result<i64, i64> {
    if x % 3 == 0 {
        Err(x)
    } else {
        Ok(x * 10)
    }
}

fn main() {
    let values: Vec<i64> = vec![1, 3, 4, 6, 7];
    let mut results: Vec<Result<i64, i64>> = Vec::new();
    for v in values.iter() {
        results.push(parse(v));
    }
    let oks = results.iter().filter(|r: Result<i64, i64>| r.is_ok()).count();
    let errs = results.iter().filter(|r: Result<i64, i64>| r.is_err()).count();
    let total = results.iter().fold(0, |acc: i64, r: Result<i64, i64>| acc + r.unwrap_or(0));
    println!("{} {} {}", oks, errs, total);
    let collected: Vec<Result<i64, i64>> = values.iter().map(|v: i64| parse(v)).collect();
    println!("{}", collected.iter().filter(|r: Result<i64, i64>| r.is_ok()).count());
    let first = results.first().unwrap_or(Err(0 - 1));
    println!("{}", first.unwrap_or(0 - 9));
}
""",
    ),
    Seed(
        "match_guard_complex",
        "match",
        ("match", "guard", "option", "nested", "closure"),
        """fn pick(v: i64, n: i64) -> i64 {
    match v {
        x if x > n && x % 2 == 0 => x * 2,
        x if x > n => x + 1,
        0 => 0 - 1,
        _ => v,
    }
}

fn nested(a: i64) -> Option<Option<i64>> {
    if a > 0 {
        Some(Some(a))
    } else {
        None
    }
}

fn main() {
    println!("{} {} {} {}", pick(10, 3), pick(9, 3), pick(0, 3), pick(2, 3));
    let deep = nested(5).map(|inner: Option<i64>| inner.unwrap_or(0)).unwrap_or(0 - 1);
    let shallow = nested(0 - 2).map(|inner: Option<i64>| inner.unwrap_or(0)).unwrap_or(0 - 2);
    println!("{} {}", deep, shallow);
    let matched = match nested(7) {
        Some(Some(v)) if v > 5 => v * 100,
        Some(Some(v)) => v,
        Some(None) => 0 - 3,
        None => 0 - 4,
    };
    println!("{}", matched);
}
""",
    ),
    Seed(
        "conversion_after_unwrap",
        "conversion",
        ("option", "unwrap", "convert", "let"),
        """fn pick(flag: bool) -> Option<i64> {
    if flag { Some(41) } else { None }
}

fn main() {
    let n = pick(true).unwrap();
    let m = pick(false).unwrap_or(1);
    println!("{} {}", int(n) + 1, int(m) * 2);
    let f = float(n) / 2.0;
    println!("{}", f);
}
""",
    ),
    Seed(
        "result_conversion_guard",
        "conversion",
        ("result", "match", "convert", "guard"),
        """fn parse(v: i64) -> Result<i64, String> {
    if v >= 0 { Ok(v) } else { Err("negative") }
}

fn main() {
    let a = match parse(7) {
        Ok(v) => v,
        Err(_) => 0,
    };
    let b = match parse(0 - 1) {
        Ok(v) => v,
        Err(_) => 0 - 1,
    };
    println!("{} {}", int(a) + 1, int(b) - 1);
}
""",
    ),
    Seed(
        "string_conversion_round_trip",
        "conversion",
        ("str", "convert", "parse", "print"),
        """fn label(v: i64) -> String {
    if v > 0 { "7" } else { "  -3  " }
}

fn main() {
    let doubled = int(label(1)) * 2;
    let shifted = int(label(0 - 1)) + 1;
    println!("{} {}", doubled, shifted);
    println!("{}", float(label(1)) / 2.0);
}
""",
    ),
    Seed(
        "option_conversion_paths",
        "conversion",
        ("option", "convert", "unwrap", "match"),
        """fn pick(flag: bool) -> Option<i64> {
    if flag { Some(7) } else { None }
}

fn main() -> i64 {
    let a = pick(true).unwrap_or(0);
    let b = pick(false).unwrap_or(3);
    let c = match pick(true) {
        Some(v) => v,
        None => 0,
    };
    let d = match pick(false) {
        Some(v) => v,
        None => 0 - 1,
    };
    println!("{} {}", int(a), int(b));
    int(c) + int(d)
}
""",
    ),
    Seed(
        "value_loops",
        "value_position",
        (
            "expr_for",
            "expr_while",
            "expr_loop",
            "expr_block",
            "while_let",
            "printf_value",
            "block_to_lines",
        ),
        """fn sum_to(limit: i64) -> i64 {
    let mut total = 0;
    for i in 0..limit {
        total = total + i;
    }
    total
}

fn countdown(n: i64) -> i64 {
    let mut left = n;
    while left > 0 {
        left = left - 1;
    }
    left
}

fn first_some(start: Option<i64>) -> i64 {
    let mut it = start;
    let mut seen = 0;
    while let Some(v) = it {
        seen = v;
        it = if v > 2 { None } else { Some(v + 1) };
    }
    seen
}

fn scoped(x: i64) -> i64 {
    let inner = {
        let doubled = x * 2;
        doubled + 1
    };
    inner
}

fn main() -> i64 {
    let a = sum_to(4);
    let b = countdown(3);
    let c = first_some(Some(1));
    let d = scoped(2);
    println!("{} {} {} {}", a, b, c, d);
    println!("{}", "text");
    a + b + c + d
}
""",
    ),
    Seed(
        "llm_json",
        "std_llm",
        ("parse",),
        r"""include!("std:llm");

fn main() -> i64 {
    let body = "{\"choices\":[{\"message\":{\"content\":\"hi\"},\"finish_reason\":\"stop\"}],\"error\":null}";
    match parse_chat_response(body.to_string()) {
        Ok(r) => { println!("{}", r.text()); 0 }
        Err(e) => { println!("err {}", describe(e)); 1 }
    }
}
""",
    ),
    Seed(
        "llm_stream",
        "std_llm",
        ("parse",),
        r"""include!("std:llm");

fn main() -> i64 {
    let text = "data: {\"choices\":[{\"delta\":{\"content\":null}}]}\ndata: [DONE]\n";
    match parse_stream_response(text.to_string()) {
        Ok(chunks) => { println!("{}", collect_stream_text(chunks)); 0 }
        Err(e) => { println!("err {}", describe(e)); 1 }
    }
}
""",
    ),
    Seed(
        "llm_chat_json",
        "std_llm",
        ("parse",),
        r"""include!("std:llm");

fn main() -> i64 {
    let config = LlmConfig::new("http://localhost/v1/chat".to_string(), "m".to_string());
    let mut messages: Vec<Message> = Vec::new();
    messages.push(Message::user("hi".to_string()));
    let canned = |r: String| -> Result<String, String> {
        Ok("{\"choices\":[{\"message\":{\"content\":\"prefix {\\\"a\\\": \\\"} still string {\\\"} suffix\"}}]}".to_string())
    };
    match chat_json(config, messages, canned) {
        Ok(v) => { println!("{}", v); 0 }
        Err(e) => { println!("err {}", describe(e)); 1 }
    }
}
""",
    ),
    Seed(
        "value_position_iflet",
        "value_position",
        (
            "expr_iflet",
            "c99:expr_iflet",
        ),
        """fn main() -> i64 {
    let opt = Some(3);
    let y = if let Some(v) = opt { v + 1 } else { 0 };
    println!("{}", y);
    0
}
""",
    ),
    Seed(
        "compound_assign",
        "compound",
        (
            "ir:ECompoundAssign",
        ),
        """fn main() -> i64 {
    let mut x = 1;
    x += 1;
    let mut arr = [1, 2, 3];
    arr[1] -= 2;
    println!("{}", x + arr[1]);
    0
}
""",
    ),
    Seed(
        "tuples_chars",
        "literals",
        (
            "ir:ETuple",
            "ir:PTuple",
            "ir:EChar",
        ),
        """fn main() -> i64 {
    let (a, b) = (1, "ok");
    let c = 'x';
    println!("{}", a);
    0
}
""",
    ),
    Seed(
        "array_repeat",
        "literals",
        (
            "ir:ERepeat",
        ),
        """fn main() -> i64 {
    let buf = [0; 4];
    println!("{}", buf.len());
    0
}
""",
    ),
    Seed(
        "byte_literals",
        "literals",
        (
            "ir:EBytes",
        ),
        """fn main() -> i64 {
    let raw = b"hi";
    println!("{}", raw.len());
    0
}
""",
    ),
    Seed(
        "advanced_patterns",
        "patterns",
        (
            "ir:POr",
            "ir:PStruct",
        ),
        """struct Point { x: i64, y: i64 }

fn main() -> i64 {
    let val = 2;
    let r = match val { 1 | 2 => 10, _ => 0 };
    let p = Point { x: 1, y: 2 };
    let Point { x, y } = p;
    println!("{}", r + x + y);
    0
}
""",
    ),
    Seed(
        "trait_impl",
        "traits",
        (
            "ir:ITrait",
        ),
        """trait T { fn f(&self) -> i64; }
struct S { v: i64 }
impl T for S { fn f(&self) -> i64 { self.v } }

fn main() -> i64 {
    let s = S { v: 2 };
    println!("{}", s.f());
    0
}
""",
    ),
    Seed(
        "item_syntax",
        "items",
        (
            "ir:IUse",
            "ir:IMod",
            "ir:ITypeAlias",
            "ir:IImport",
        ),
        """use math::extra as m;
type Num = i64;
import helpers;
mod inner { fn f() -> i64 { 1 } }

fn main() -> i64 {
    0
}
""",
    ),
    Seed(
        "union_item",
        "items",
        (
            "ir:IUnion",
        ),
        """union Bits { a: i64, b: i64 }

fn main() -> i64 {
    defer { println!("frame"); }
    0
}
""",
    ),
    Seed(
        "await_async",
        "async",
        (
            "ir:EAwait",
        ),
        """async fn work() -> i64 {
    7
}

fn main() -> i64 {
    let x = await work();
    x
}
""",
    ),
    Seed(
        "try_block",
        "value_position",
        (
            "ir:EUnsupported",
        ),
        """fn main() -> i64 {
    let x = 1;
    let y = try { x };
    y
}
""",
    ),
    Seed(
        "pattern_forms",
        "patterns",
        (
            "ir:PBind",
            "ir:PBox",
            "ir:PMacro",
            "ir:PRef",
            "ir:PRest",
            "ir:PSlice",
        ),
        """fn main() -> i64 {
    let x = 2;
    let y @ 2 = x;
    let &z = y;
    let box w = z;
    let v = [1, 2, 3];
    let first = match v { [a, ..] => a };
    let mac = match x { m!(q) => 1, _ => 2 };
    first + mac
}
""",
    ),
    Seed(
        "errdefer_stmt",
        "exception",
        (
            "ir:SErrDefer",
        ),
        """fn main() -> i64 {
    errdefer { println!("failed"); }
    0
}
""",
    ),
    Seed(
        "local_item",
        "items",
        (
            "ir:SItem",
        ),
        """fn main() -> i64 {
    use math;
    0
}
""",
    ),
)

_NUMBER_CHOICES: tuple[int, ...] = (0, 1, 2, 3, 5, 9, 10, 99, -1, -3, 100, 255)
_STRING_CHOICES: tuple[str, ...] = ("", "a", "ell", "HELLO", "x y", "{}")
_METHOD_MAP: dict[str, str] = {
    "unwrap_or": "unwrap",
    "unwrap": "unwrap_or",
    "first": "last",
    "last": "first",
    "is_some": "is_none",
    "is_none": "is_some",
    "is_ok": "is_err",
    "is_err": "is_ok",
    "to_upper": "to_lower",
    "to_lower": "to_upper",
}
_MUTATIONS: tuple[str, ...] = (
    "numbers",
    "strings",
    "optional",
    "try",
    "compare",
    "method",
    "conditions",
    "llm_payload",
)

#: Grammar-aware operators. Each splices a construct the grammar already
#: accepts, so the case survives the lexer and reaches the parts that matter.
_STRUCTURAL: tuple[str, ...] = (
    "insert_stmt",
    "wrap_block",
    "add_helper",
    "add_struct",
    "add_impl",
    "add_while_let",
    "add_iterator",
    "add_enum_match",
    "generator_break",
)
#: Most cases get a structural change before the lexical havoc pass, so coverage
#: of structured constructs (enums, while-let, iterators, methods) keeps growing.
STRUCTURAL_SHARE = 0.7

_FN_HEAD = re.compile(r"\bfn\s+[A-Za-z_]\w*\s*\([^)]*\)[^{;]*\{")


def _apply_outside_strings(text: str, transform: object, rng: random.Random) -> str:
    """Rewrite only the segments between string literals, leaving literals alone."""
    parts = _STRING.split(text)
    out: list[str] = []
    for index, part in enumerate(parts):
        is_literal = index % 2 == 1
        if is_literal:
            out.append(part)
            continue
        out.append(transform(part, rng))
    result = ""
    for index, part in enumerate(out):
        if index == 0:
            result += part
        elif index % 2 == 1:
            result += f'"{part}"'
        else:
            result += part
    return result


def _mutate_numbers(segment: str, rng: random.Random) -> str:
    def swap(match: re.Match[str]) -> str:
        raw = match.group(0)
        if raw.startswith("-"):
            return f"-{rng.choice(_NUMBER_CHOICES)}"
        return str(rng.choice(_NUMBER_CHOICES))

    return _NUMBER.sub(swap, segment)


def _mutate_strings(text: str, rng: random.Random) -> str:
    def swap(match: re.Match[str]) -> str:
        return f'"{rng.choice(_STRING_CHOICES)}"'

    return _STRING.sub(swap, text)


def _mutate_optional(text: str, rng: random.Random) -> str:
    def swap(match: re.Match[str]) -> str:
        return "." if match.group(0) == "?." else "?."

    return _OPTIONAL.sub(swap, text)


def _mutate_try(text: str, rng: random.Random) -> str:
    def swap(match: re.Match[str]) -> str:
        return ")" if match.group(0) == ")?" else ")?"

    return _TRY.sub(swap, text)


def _mutate_compare(text: str, rng: random.Random) -> str:
    def swap(match: re.Match[str]) -> str:
        opposite = {"<": "<=", "<=": "<", ">": ">=", ">=": ">", "==": "!=", "!=": "=="}
        return f" {opposite[match.group(1)]} "

    return _COMPARISON.sub(swap, text)


def _mutate_method(text: str, rng: random.Random) -> str:
    def swap(match: re.Match[str]) -> str:
        name = match.group(1)
        other = _METHOD_MAP.get(name, name)
        return f".{other}("

    return _METHOD.sub(swap, text)


def _mutate_conditions(text: str, rng: random.Random) -> str:
    def swap(match: re.Match[str]) -> str:
        return f"if {rng.choice(_NUMBER_CHOICES)} > {rng.choice(_NUMBER_CHOICES)} {{"

    return _CONDITION.sub(swap, text)


# -- structural operators -------------------------------------------------


def _brace_pairs(text: str) -> list[tuple[int, int]]:
    """Every ``{ ... }`` in *text*, as (open, close), ignoring strings.

    A seed is full of ``println!("{} {}", ...)``, so counting braces without
    skipping literals would pair the wrong ones and splice a statement into the
    middle of a string.
    """
    pairs: list[tuple[int, int]] = []
    stack: list[int] = []
    index = 0
    in_string = False
    in_comment = False
    while index < len(text):
        char = text[index]
        if in_comment:
            if char == "\n":
                in_comment = False
        elif in_string:
            if char == "\\":
                index += 1
            elif char == '"':
                in_string = False
        elif char == "/" and text[index : index + 2] == "//":
            in_comment = True
            index += 1
        elif char == '"':
            in_string = True
        elif char == "{":
            stack.append(index)
        elif char == "}" and stack:
            pairs.append((stack.pop(), index))
        index += 1
    return pairs


def _function_bodies(text: str) -> list[tuple[int, int]]:
    """(open, close) of every function body, in source order."""
    closes = dict(_brace_pairs(text))
    bodies: list[tuple[int, int]] = []
    for match in _FN_HEAD.finditer(text):
        open_at = match.end() - 1
        close_at = closes.get(open_at)
        if close_at is not None:
            bodies.append((open_at, close_at))
    return bodies


def _statement(rng: random.Random) -> str:
    """One grammatically complete statement, with fresh names."""
    tag = rng.randint(100, 99999)
    value = rng.choice(_NUMBER_CHOICES)
    shape = rng.choice(("let", "loop", "option", "match", "print"))
    if shape == "let":
        return f"let probe_{tag}: i64 = {value};"
    if shape == "loop":
        return (
            f"let mut acc_{tag}: i64 = 0;\n"
            f"    for step_{tag} in 0..=3 {{ acc_{tag} = acc_{tag} + step_{tag}; }}"
        )
    if shape == "option":
        return (
            f"let opt_{tag}: Option<i64> = Some({value});\n"
            f"    let got_{tag} = opt_{tag}.unwrap_or(-1);"
        )
    if shape == "match":
        return f"let picked_{tag}: i64 = match {value} {{ 0 => 1, _ => {value} }};"
    return f'println!("probe {tag} = {{}}", {value});'


def _mutate_insert_stmt(text: str, rng: random.Random) -> str:
    """Splice one whole statement into the *top* of a random function body.

    The top, not the tail: a function whose last line is its return value would
    otherwise start returning the spliced statement, and both lanes would then
    fail in agreement — a case that costs a run and teaches nothing.
    """
    bodies = _function_bodies(text)
    if not bodies:
        return text
    open_at, _ = rng.choice(bodies)
    return f"{text[: open_at + 1]}\n    {_statement(rng)}{text[open_at + 1 :]}"


def _mutate_wrap_block(text: str, rng: random.Random) -> str:
    """Evaluate a function's trailing expression inside a nested block.

    Only the trailing expression can be wrapped: a block expression accepts
    ``let``, assignment and expressions, so wrapping a body that holds a
    ``for`` or a ``guard`` would be refused by the checker and the case would
    be a generator artifact rather than a finding.
    """
    bodies = _function_bodies(text)
    if not bodies:
        return text
    open_at, close_at = rng.choice(bodies)
    body = text[open_at + 1 : close_at]
    tail = body.rstrip().splitlines()[-1].strip() if body.strip() else ""
    if not tail or tail.endswith((";", "{", "}")):
        return text
    at = text.rfind(tail, open_at, close_at)
    if at < 0:
        return text
    return f"{text[:at]}{{ {tail} }}{text[at + len(tail) :]}"


def _mutate_add_helper(text: str, rng: random.Random) -> str:
    """Append a small function: new signature, new body, new monomorphisation."""
    tag = rng.randint(1000, 99999)
    return (
        f"{text}\n"
        f"fn helper_{tag}(a: i64, b: i64) -> i64 {{\n"
        f"    let c = a + b;\n"
        f"    if c > 0 {{ c }} else {{ 0 - c }}\n"
        f"}}\n"
    )


def _mutate_add_struct(text: str, rng: random.Random) -> str:
    """Append a struct plus the function that builds and reads it."""
    tag = rng.randint(1000, 99999)
    return (
        f"{text}\n"
        f"struct Probe{tag} {{ a: i64, b: i64 }}\n"
        f"\n"
        f"fn probe_{tag}(seed: i64) -> i64 {{\n"
        f"    let made = Probe{tag} {{ a: seed, b: 2 }};\n"
        f"    made.a + made.b\n"
        f"}}\n"
    )


def _mutate_add_impl(text: str, rng: random.Random) -> str:
    """Append a struct with a method, and a caller that dispatches on it."""
    tag = rng.randint(1000, 99999)
    return (
        f"{text}\n"
        f"struct Store{tag} {{ value: i64 }}\n"
        f"\n"
        f"impl Store{tag} {{\n"
        f"    fn bump(&self, by: i64) -> i64 {{ self.value + by }}\n"
        f"}}\n"
        f"\n"
        f"fn store_probe_{tag}(seed: i64) -> i64 {{\n"
        f"    let held = Store{tag} {{ value: seed }};\n"
        f"    held.bump(2)\n"
        f"}}\n"
    )


def _mutate_add_while_let(text: str, rng: random.Random) -> str:
    """Append a `while let` drain over a Vec, a pattern nothing else splices."""
    tag = rng.randint(1000, 99999)
    return (
        f"{text}\n"
        f"fn drain_{tag}(seed: i64) -> i64 {{\n"
        f"    let mut items: Vec<i64> = [seed, seed + 1, seed + 2].to_vec();\n"
        f"    let mut total: i64 = 0;\n"
        f"    while let Some(value) = items.pop() {{ total = total + value; }}\n"
        f"    total\n"
        f"}}\n"
    )


def _mutate_llm_payload(text: str, rng: random.Random) -> str:
    """Mutate JSON payloads inside std:llm seeds."""
    if "\"error\": null" in text:
        text = text.replace("\"error\": null", "\"error\": \"fake\"")
    if "\"content\": null" not in text:
        text = text.replace("\"content\": \"hi\"", "\"content\": null")
    text += f"\n// milli={rng.choice((-9223372036854775808, 0, -1, 2001))}\n"
    return text


def _mutate_add_iterator(text: str, rng: random.Random) -> str:
    """Append a generator and the for loop that drives it."""
    tag = rng.randint(1000, 99999)
    return (
        f"{text}\n"
        f"fn stream_{tag}(n: i64) -> Iterator<i64> {{\n"
        f"    let mut i: i64 = 0;\n"
        f"    while i < n {{ yield i; i = i + 1; }}\n"
        f"}}\n"
        f"\n"
        f"fn stream_sum_{tag}(seed: i64) -> i64 {{\n"
        f"    let mut total: i64 = 0;\n"
        f"    for value in stream_{tag}(3) {{ total = total + value + seed; }}\n"
        f"    total\n"
        f"}}\n"
    )


def _mutate_generator_break(text: str, rng: random.Random) -> str:
    """Append nested generators with heap values and early break."""
    tag = rng.randint(1000, 99999)
    return (
        f"{text}\n"
        f"fn gen_inner_{tag}() -> Iterator<i64> {{\n"
        f"    let mut i: i64 = 0;\n"
        f"    while true {{\n"
        f"        let s = format!(\"v{{}}\", i);\n"
        f"        yield i;\n"
        f"        i = i + 1;\n"
        f"    }}\n"
        f"}}\n"
        f"\n"
        f"fn gen_outer_{tag}() -> Iterator<i64> {{\n"
        f"    yield from gen_inner_{tag}();\n"
        f"}}\n"
        f"\n"
        f"fn consume_{tag}() -> i64 {{\n"
        f"    let mut total: i64 = 0;\n"
        f"    let mut n: i64 = 0;\n"
        f"    for v in gen_outer_{tag}() {{\n"
        f"        total = total + v;\n"
        f"        n = n + 1;\n"
        f"        if n >= 2 {{ break; }}\n"
        f"    }}\n"
        f"    total\n"
        f"}}\n"
    )


def _mutate_add_enum_match(text: str, rng: random.Random) -> str:
    """Append an enum and a match that binds its payload."""
    tag = rng.randint(1000, 99999)
    return (
        f"{text}\n"
        f"enum Choice{tag} {{ Empty, Taken(i64) }}\n"
        f"\n"
        f"fn choice_probe_{tag}(seed: i64) -> i64 {{\n"
        f"    let held = if seed > 0 {{ Choice{tag}::Taken(seed) }} else {{ Choice{tag}::Empty }};\n"
        f"    match held {{ Choice{tag}::Empty => 0, Choice{tag}::Taken(v) => v + 1 }}\n"
        f"}}\n"
    )


_STRUCTURAL_FUNCS: dict[str, object] = {
    "insert_stmt": _mutate_insert_stmt,
    "wrap_block": _mutate_wrap_block,
    "add_helper": _mutate_add_helper,
    "add_struct": _mutate_add_struct,
    "add_impl": _mutate_add_impl,
    "add_while_let": _mutate_add_while_let,
    "add_iterator": _mutate_add_iterator,
    "add_enum_match": _mutate_add_enum_match,
    "generator_break": _mutate_generator_break,
}


def _choose_mutations(
    rng: random.Random, text: str = "", limit: int = 3
) -> tuple[str, ...]:
    """Pick one change, sometimes structural, never the same one twice.

    The operators are filtered by *text*: a wrapper-only swap in a program with
    no wrapper is a misuse the front end rejects, so spending a case on it
    teaches nothing.
    """
    count = rng.randint(1, limit)
    choices = _mutations_for(text)
    chosen: list[str] = []
    if rng.random() < STRUCTURAL_SHARE:
        chosen.append(rng.choice(_STRUCTURAL))
    while len(chosen) < count:
        name = rng.choice(choices)
        if name not in chosen:
            chosen.append(name)
    return tuple(chosen)


#: Operators that only make a well-formed program where a wrapper is present.
#: Swapping `.` for `?.` in a program with no `Option` anywhere is a misuse the
#: front end now rejects by name (E014), so the case never reaches a lane and
#: costs a run without teaching anything.
_WRAPPER_MUTATIONS = frozenset({"optional", "try"})

_WRAPPER_MARKERS: tuple[str, ...] = (
    "Some(",
    "None",
    "Option",
    "Ok(",
    "Err(",
    "Result",
    "unwrap",
)


def _has_wrapper(text: str) -> bool:
    """Whether *text* mentions a wrapper at all, so `?.` / `?` can be legal."""
    return any(marker in text for marker in _WRAPPER_MARKERS)


INCLUDE_LLM_MUTATIONS = False


def _mutations_for(text: str) -> tuple[str, ...]:
    """The lexical operators that can apply to *text* without a misuse."""
    pool = _MUTATIONS
    if not INCLUDE_LLM_MUTATIONS:
        pool = tuple(name for name in pool if name != "llm_payload")
    if _has_wrapper(text):
        return pool
    return tuple(name for name in pool if name not in _WRAPPER_MUTATIONS)


def _apply_mutation(name: str, text: str, rng: random.Random) -> str:
    if name in _STRUCTURAL_FUNCS:
        return _STRUCTURAL_FUNCS[name](text, rng)  # type: ignore[operator]
    if name == "numbers":
        return _apply_outside_strings(text, _mutate_numbers, rng)
    if name == "strings":
        return _mutate_strings(text, rng)
    if name == "optional":
        return _apply_outside_strings(text, _mutate_optional, rng)
    if name == "try":
        return _apply_outside_strings(text, _mutate_try, rng)
    if name == "compare":
        return _mutate_compare(text, rng)
    if name == "method":
        return _apply_outside_strings(text, _mutate_method, rng)
    if name == "conditions":
        return _mutate_conditions(text, rng)
    if name == "llm_payload":
        return _mutate_llm_payload(text, rng)
    raise ValueError(f"unknown mutation {name!r}")


def seed_names() -> tuple[str, ...]:
    """Return the seed names in declaration order."""
    return tuple(seed.name for seed in SEEDS)


def seed_for(name: str) -> Seed:
    """Return the seed called ``name``."""
    for seed in SEEDS:
        if seed.name == name:
            return seed
    raise KeyError(f"unknown seed {name!r}")


def parse_error(source: str) -> str:
    """The front end's complaint, or ``""`` when the program is accepted.

    Returning the message rather than a bool is what makes ``repair`` possible:
    the message carries the token the grammar wanted and where it wanted it.

    Any exception counts, not only ``ParseError``: the front end rejects some
    programs from the parser itself (``E017`` for a unit suffix on a hex
    literal, for instance), and a caller that only caught the two parse errors
    crashed on the first such program it met.
    """
    from compiler.core.lexer import Lexer
    from compiler.core.parser import Parser

    try:
        Parser(Lexer(source).lex()).parse_program()
    except Exception as error:
        return str(error)
    return ""


def _offset(text: str, line: int, col: int) -> int:
    """Turn a 1-based (line, column) diagnostic into a 0-based offset."""
    if line <= 0 or col <= 0:
        return -1
    lines = text.splitlines(keepends=True)
    if line > len(lines):
        return -1
    return sum(len(item) for item in lines[: line - 1]) + col - 1


#: The token that satisfies each "expected ..." the parser can explain.
_REPAIRS: dict[str, str] = {
    "expression": "0",
    "block": "{ }",
    "statement": "0;",
    "a block after `try`": "{ }",
}


def repair(source: str, message: str) -> str:
    """Solve the wall *message* describes, or return ``""`` if it cannot.

    This is the cmplog half of the generator: a comparison the input failed is
    also a comparison that says what would have passed. Only the walls that are
    solvable by inserting one token are attempted — a wrong guess would trade
    one parse error for another.
    """
    from tools import fuzz_oracles

    for wall in fuzz_oracles.walls(message):
        if wall.kind != "parse":
            continue
        token = _REPAIRS.get(wall.want)
        if token is None:
            continue
        offset = _offset(source, wall.line, wall.col)
        if offset < 0:
            continue
        patched = f"{source[:offset]}{token} {source[offset:]}"
        if not parse_error(patched):
            return patched
    return ""


#: One assigning statement. Group 2 is the target, group 3 the value; both are
#: kept so the rewrite can decide whether shadowing is a fair trade.
_ASSIGN_LINE = re.compile(
    r"^(?P<indent>[ \t]*)(?P<name>[A-Za-z_]\w*) = (?P<value>[^;{}]+);$", re.MULTILINE
)


def _rewrite_assign_as_let(source: str, rng: random.Random) -> str:
    """Turn one plain assignment into a shadowing ``let``.

    ``x = x + 1;`` and ``let x = x + 1;`` mean the same thing here, but the
    second is a binding and the first is an assignment node. Lanes that have the
    binding and not the assignment accept the rewrite, which is the whole point:
    a case that used to die at the emitter now runs to its assertion.
    """
    matches = list(_ASSIGN_LINE.finditer(source))
    if not matches:
        return ""
    pick = matches[rng.randrange(len(matches))]
    name = pick.group("name")
    if name in _RESERVED_NAMES:
        return ""
    line = f"{pick.group('indent')}let {name} = {pick.group('value')};"
    return f"{source[: pick.start()]}{line}{source[pick.end() :]}"


#: Keywords that look like identifiers to :data:`_ASSIGN_LINE`.
_RESERVED_NAMES = frozenset(
    {"if", "while", "for", "match", "return", "let", "else", "in", "loop", "break"}
)

#: `v.iter().count()` counts a borrowed view to say what `v.len()` says, so the
#: lane's missing `iter` lowering can be routed around by deleting the view.
_ITER_COUNT = re.compile(r"(?P<base>[A-Za-z_]\w*)\.iter\(\)\.count\(\)")
#: `for x in v.iter()` and `for x in v` iterate the same elements here.
_ITER_FOR = re.compile(r"\bin (?P<base>[A-Za-z_]\w*)\.iter\(\)")


def _drop_iter_count(source: str, rng: random.Random) -> str:
    """Rewrite one ``v.iter().count()`` as ``v.len()``."""
    matches = list(_ITER_COUNT.finditer(source))
    if not matches:
        return ""
    match = matches[rng.randrange(len(matches))]
    head = source[: match.start()]
    return f"{head}{match.group('base')}.len(){source[match.end() :]}"


def _drop_iter_for(source: str, rng: random.Random) -> str:
    """Rewrite one ``for x in v.iter()`` as ``for x in v``."""
    matches = list(_ITER_FOR.finditer(source))
    if not matches:
        return ""
    match = matches[rng.randrange(len(matches))]
    return f"{source[: match.start()]}in {match.group('base')}{source[match.end() :]}"


#: What each refusal node can be routed around, in the source, without touching
#: a backend. Only the nodes with a proven equivalent appear here: a rewrite that
#: still refuses the same node is worse than no rewrite, because it costs a case
#: and reports nothing. Every candidate is re-lowered and re-emitted before it is
#: accepted, so a rewrite that a future lane stops needing simply stops firing.
_LOWERING_REWRITES: dict[str, tuple[object, ...]] = {
    "EAssign": (_rewrite_assign_as_let,),
    "EMethod": (_drop_iter_count, _drop_iter_for),
}

_REFUSAL = re.compile(r"no lowering for (?P<node>\w+)")


def refused_node(message: str) -> str:
    """The IR node a lane refused to lower, or ``""`` for any other message."""
    match = _REFUSAL.search(message or "")
    return match.group("node") if match else ""


def _still_refuses(source: str, node: str) -> bool:
    """True when the Python lane still refuses *node* on this source."""
    from compiler.lowering import driver
    from compiler.lowering.codegen.python_lane import PythonLane

    try:
        module = driver.lower_text(source)
        PythonLane().emit(module)
    except Exception as exc:  # a refusal names its node; anything else does not
        return node in refused_node(str(exc))
    return False


def lowering_repair(source: str, message: str, rng: random.Random | None = None) -> str:
    """Rewrite *source* so the lane stops refusing the node *message* names.

    The generator cannot implement a missing emitter branch, but it can usually
    say the same thing in syntax the lane already has. Each candidate is checked
    by lowering and emitting it again: a candidate that still refuses the same
    node is discarded, so this never returns a case that trades one refusal for
    another. ``""`` means no rewrite is known — the caller marks the case
    ``diff_exempt`` and leaves the node on the backend backlog instead.
    """
    node = refused_node(message)
    if not node:
        return ""
    chooser = rng or random.Random(0)
    for rewrite in _LOWERING_REWRITES.get(node, ()):
        candidate = rewrite(source, chooser)  # type: ignore[operator]
        if not candidate or candidate == source:
            continue
        if parse_error(candidate):
            continue
        if not _still_refuses(candidate, node):
            return candidate
    return ""


def _parses(source: str) -> bool:
    """Reject mutations that produce an ungrammatical program.

    They would only trip the lexer and waste a whole case; the driver also
    counts them, so keeping them out of the sample is a straight speed win.
    """
    return not parse_error(source)


def generate_case(
    seed: int, index: int, weights: Sequence[float] | None = None
) -> Case:
    """Build one deterministic case from ``(seed, index)``.

    ``weights`` lets the coverage cache push seeds whose lane methods are still
    unused; without it the seeds are sampled uniformly.
    """
    rng = random.Random(f"{seed}:{index}")
    if weights is None or len(weights) != len(SEEDS):
        base = SEEDS[index % len(SEEDS)]
    else:
        base = rng.choices(SEEDS, weights=weights, k=1)[0]
    # One case in ten is the untouched seed: a seed that already exposes a
    # defect is the cheapest bug there is, and mutations can hide it.
    chosen = (
        ()
        if rng.random() < 0.1
        else _choose_mutations(rng, base.source, limit=3 if rng.random() < 0.7 else 2)
    )
    source = base.source
    applied: tuple[str, ...] = ()
    for name in chosen:
        mutated = _apply_mutation(name, source, rng)
        if _parses(mutated):
            source, applied = mutated, (*applied, name)
    return Case(
        seed=seed,
        index=index,
        name=base.name,
        feature=base.feature,
        expects=base.expects,
        source=source,
        mutations=applied,
    )


def iter_cases(
    seed: int, count: int, weights: Sequence[float] | None = None
) -> Iterator[Case]:
    """Yield ``count`` deterministic cases."""
    for index in range(count):
        yield generate_case(seed, index, weights)


__all__ = [
    "DEFAULT_SEED",
    "SEEDS",
    "STRUCTURAL_SHARE",
    "Case",
    "Seed",
    "generate_case",
    "iter_cases",
    "parse_error",
    "repair",
    "seed_for",
    "seed_names",
]
