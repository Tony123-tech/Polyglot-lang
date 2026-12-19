"""Seeds and mutations for the fast differential fuzzer.

Every program here is valid Polyglot that the reference backend accepts, so a
mutation that fails to parse is a wasted sample and nothing else.  The seeds
are tagged with the lowering features they exercise, which lets the coverage
cache weight the seeds whose lane methods have not been hit yet.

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
)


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


def _choose_mutations(rng: random.Random, limit: int = 3) -> tuple[str, ...]:
    count = rng.randint(1, limit)
    return tuple(rng.sample(_MUTATIONS, count))


def _apply_mutation(name: str, text: str, rng: random.Random) -> str:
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


def _parses(source: str) -> bool:
    """Reject mutations that produce an ungrammatical program.

    They would only trip the lexer and waste a whole case; the driver also
    counts them, so keeping them out of the sample is a straight speed win.
    """
    from compiler.core.lexer import Lexer, LexError
    from compiler.core.parser import ParseError, Parser

    try:
        Parser(Lexer(source).lex()).parse_program()
    except (LexError, ParseError):
        return False
    return True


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
        else _choose_mutations(rng, limit=3 if rng.random() < 0.7 else 2)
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
    "Case",
    "Seed",
    "generate_case",
    "iter_cases",
    "seed_for",
    "seed_names",
]
