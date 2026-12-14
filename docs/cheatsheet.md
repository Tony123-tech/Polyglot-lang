# Polyglot cheat sheet

One page, every snippet runnable. Each block is a whole file: paste it into
`demo.poly` and `polyglot run demo.poly`. If a block does not stand alone, it
says what it needs.

## Values and bindings

Bindings are immutable unless declared `let mut`, and every type is explicit.

```polyglot
fn main() -> i64 {
    let answer: i64 = 42;
    let mut total: i64 = 0;
    total = total + answer;
    total
}
```

Integer types do not convert implicitly. A mismatch is `E001`, and the message
names the cast to add.

```polyglot
fn main() -> i64 {
    let xs = [1, 2, 3].to_vec();
    xs.len() as i64
}
```

## Functions

```polyglot
fn add(a: i64, b: i64) -> i64 {
    a + b
}

fn main() -> i64 {
    add(add(1, 2), 3)
}
```

A `#[terminates]` attribute asks the checker to prove the recursion stops, and
a call that does not decrease its argument is `E002`.

```polyglot
#[terminates]
fn countdown(n: i64) -> i64 {
    if n > 0 { countdown(n - 1) } else { 0 }
}

fn main() -> i64 {
    countdown(5)
}
```

A trailing parameter may carry a literal default, and a call may name its
arguments. Positional arguments still come first; a default fills only the
trailing parameters a call omits:

```polyglot
fn between(low: i64, high: i64 = 10, step: i64 = 1) -> i64 {
    low + high + step
}

fn main() {
    println!("{}", between(1));
    println!("{}", between(step = 5, low = 1));
}
```

Two free functions with one name are refused: overloading by parameter type is
not part of the call model.

## Control flow

```polyglot
fn main() -> i64 {
    let mut total: i64 = 0;
    for i in 0..5 {
        total = total + i;
    }
    let mut n: i64 = 3;
    while n > 0 {
        total = total + 1;
        n = n - 1;
    }
    total
}
```

`loop` with `break` and `continue`, including a labelled target:

```polyglot
fn main() -> i64 {
    let mut i: i64 = 0;
    loop {
        i = i + 1;
        if i == 4 { break; }
    }
    i
}
```

## Structs and enums

```polyglot
struct Point {
    x: i64,
    y: i64,
}

enum Shape {
    Dot,
    Line(i64),
}

impl Point {
    fn norm(self) -> i64 {
        self.x * self.x + self.y * self.y
    }
}

fn main() -> i64 {
    let p = Point { x: 3, y: 4 };
    p.norm()
}
```

## Option and Result

`?` returns early on `None`/`Err` from a function whose return type allows it.

```polyglot
fn first_positive(xs: Vec<i64>) -> Option<i64> {
    for x in xs {
        if x > 0 { return Some(x); }
    }
    None
}

fn main() -> i64 {
    match first_positive([-1, 2, 3].to_vec()) {
        Some(x) => x,
        None => 0,
    }
}
```

```polyglot
fn checked_add(a: i64, b: i64, limit: i64) -> Result<i64, String> {
    let sum: i64 = a + b;
    if sum > limit { Err("over the limit") } else { Ok(sum) }
}

fn load(a: i64, b: i64) -> Result<i64, String> {
    let sum: i64 = checked_add(a, b, 10)?;
    Ok(sum)
}

fn main() -> i64 {
    match load(1, 2) {
        Ok(n) => n,
        Err(_message) => 0,
    }
}
```

## Round 1 ergonomics

`guard` leaves the scope on failure, so the rest of the body uses the checked
value without another branch:

```polyglot
fn first_positive(xs: Vec<i64>) -> i64 {
    guard let v = xs.first() else { return 0 };
    v
}

fn main() {
    println!("{}", first_positive([-1, 2, 3].to_vec()));
}
```

`?.` steps through an `Option`; a missing hop answers `None`. A plain `.`
after a hop belongs to the `Option`, so write another `?.` to keep going:

```polyglot
struct Inner { x: i64 }
struct Outer { inner: Inner }

fn depth(o: Option<Outer>) -> i64 {
    o?.inner?.x.unwrap_or(0)
}

fn main() {
    println!("{}", depth(Option::Some(Outer { inner: Inner { x: 7 } })));
    println!("{}", depth(Option::None));
}
```

A trailing block is the last closure argument; `&.m` is a method reference:

```polyglot
fn main() {
    let xs = [1, 2, 3].to_vec();
    let doubled = xs.map { |x| x * 2 };
    println!("{}", doubled.len());

    let ss = ["ab", "cde"].to_vec();
    let lengths = ss.map(&.len);
    println!("{}", lengths[1]);
}
```

`with` copies a record and replaces fields; `#[extend]` adds methods. A chain
answers `Option`, so `o?.x with { .. }` is E016 — unwrap first:

```polyglot
struct Point { x: i64, y: i64 }

#[extend] impl Point {
    fn moved(self) -> Point { self with { x: self.x + 1 } }
}

fn bump(p: Point) -> Point { p with { y: p.y + 1 } }

fn main() {
    let p = Point { x: 1, y: 2 };
    println!("{}", p.moved().x);
    println!("{}", bump(p).y);
}
```

Units are checked and then erased. Only dimensions and scales are tracked;
there is no implicit rescaling, so convert with `as`:

```polyglot
unit m;
unit cm = 0.01_m;
unit s;

fn speed(d: f64<m>, t: f64<s>) -> f64<m/s> { d / t }

fn main() {
    let d: f64<m> = 250.0_cm as f64<m>;
    println!("{}", speed(d, 2.0_s));
}
```

## Collections

```polyglot
fn main() -> i64 {
    let mut xs = [3, 1, 4, 2].to_vec();
    xs.sort();
    let first: i64 = xs[0];
    first
}
```

```polyglot
fn main() -> i64 {
    let mut counts: HashMap<String, i64> = HashMap::new();
    counts.insert("a", 1);
    counts.get("a").unwrap_or(0)
}
```

## Strings

```polyglot
fn main() -> String {
    let text = String::from("one, two");
    let parts = text.split(", ");
    parts.join(" | ")
}
```

`println!` prints and returns nothing; `main`'s return value is printed too.

```polyglot
fn main() -> i64 {
    println!("hello, {}", "world");
    0
}
```

## Ownership

Strings and vectors move when passed by value. A use after the move is `E009`
with both sites named. Either clone at the move, or lend the value.

```polyglot
fn take(s: String) -> i64 {
    s.len() as i64
}

fn main() -> i64 {
    let text = String::from("hi");
    let n = take(text.clone());
    println!("{}", text);
    n
}
```

`drop(x)` releases explicitly, and using `x` afterwards is also `E009`.

```polyglot
fn main() -> i64 {
    let text = String::from("hi");
    drop(text);
    0
}
```

## Includes

`include!("other.poly")` splices items in at the top level. A cycle is `E005`.

```polyglot
// needs shared.poly beside this file, containing `fn add(a: i64, b: i64) -> i64`
include!("shared.poly");

fn main() -> i64 {
    add(1, 1)
}
```

## Errors and tools

| Code | Meaning | First thing to try |
| --- | --- | --- |
| `E001` | type mismatch | add the cast the message names |
| `E002` | termination not proved | drop `#[terminates]`, or make the argument decrease |
| `E003` | construct has no lowering for this backend | try `--backend python` |
| `E004` | generated Rust failed to compile | a compiler bug; report with the source |
| `E005` | cyclic include | keep the graph one-directional |
| `E006` | include file missing | fix the path |
| `E007` | feature gate | the attribute is not enabled here |
| `E008` | literal out of range | choose a narrower or wider type |
| `E009` | ownership | `.clone()` or lend with `&x` |

```sh
polyglot check demo.poly        # diagnose without running
polyglot fix demo.poly          # apply the edit the message offers
polyglot explain E009           # the rule, with a wrong and a fixed example
polyglot run demo.poly --watch  # re-run on every save
polyglot repl                   # try a line at a time
polyglot doctor                 # which toolchains this machine has
```
