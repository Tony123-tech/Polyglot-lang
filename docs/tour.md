# Five minutes with polyglot-lang

This tour is one file per step. Each file runs with the Python backend, so it
needs no compiler, no `Cargo.toml` and no build directory. By the end you will
have printed values, used an `Option`, walked a `Vec` iterator and rendered a
small GUI to a PPM image.

## 0. Install

With Homebrew, once the tap is published:

```sh
brew install Tony123-tech/polyglot-lang/polyglot-lang
```

If that command cannot find the tap yet, use a checkout. This path works today
and is also what the release formula installs:

```sh
git clone https://github.com/Tony123-tech/Polyglot-lang
cd Polyglot-lang
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
```

Check that the command resolves:

```sh
polyglot --help
```

`polyglot run` needs Python 3.10 or later. `polyglot build` and
`polyglot run --backend native` additionally need `cargo` on `PATH`; this tour
does not use them.

## 1. Print something

Create `hello.poly`:

```polyglot
fn main() {
    print("hello from polyglot");
    print(1, "hello", true, sep = " | ");
}
```

Run it:

```sh
polyglot run hello.poly
```

```text
hello from polyglot
1 | hello | true
```

`print` is part of the language, not a library function. Positional values are
separated by one space by default; `sep` and `end` are named arguments and must
come last. A string can interpolate expressions directly:

```polyglot
print("1 + 2 = {1 + 2}");
```

## 2. Bindings and mutation

Create `values.poly`:

```polyglot
fn main() {
    let count: i64 = 3;
    let mut total: i64 = 0;
    total = total + count;

    let name = "polyglot";
    print("{name} counted to {total}");
}
```

```text
polyglot counted to 3
```

A `let` binding is immutable unless it says `mut`. Types can be written out
(`i64`) or inferred from the initialiser (`name` is a `String`). Integer width
is explicit: there is no silent promotion from `i64` to `f64`, and `as` covers
only the conversions the language defines.

## 3. `if let` and `Option`

Create `maybe.poly`:

```polyglot
fn lookup(found: bool) -> Option<i64> {
    if found {
        Some(42)
    } else {
        None
    }
}

fn main() {
    let maybe = lookup(true);

    if let Some(value) = maybe {
        print("found {value}");
    } else {
        print("nothing there");
    }
}
```

```text
found 42
```

`Option<T>` is ordinary data, not an exception. `if let` binds the payload only
in the matching arm, so `value` cannot be read when the lookup failed. When a
failure is an error rather than absence, return `Result<T, E>` and use `?` to
propagate it:

```polyglot
fn double(x: i64) -> Result<i64, String> {
    if x < 0 {
        Err("negative".to_string())
    } else {
        Ok(x * 2)
    }
}

fn show() -> Result<(), String> {
    let value = double(21)?;
    print("{value}");
    Ok(())
}

fn main() {
    match show() {
        Ok(_) => (),
        Err(message) => print("error: {message}"),
    };
}
```

The `?` only compiles when the operand is `Option` or `Result`; a plain `i64`
is rejected before the program runs, with the offending type in the message.
On an `Option` the same `?` means "carry `None` out of this function", so an
`Option`-returning function can chain a lookup without a `match`:

```polyglot
fn first_positive(values: Vec<i64>) -> Option<i64> {
    for v in values.iter() {
        if v > 0 {
            return Some(v);
        }
    }
    None
}

fn doubled_first(values: Vec<i64>) -> Option<i64> {
    let v = first_positive(values)?;
    Some(v * 2)
}

fn main() {
    match doubled_first(vec![-1, 0, 3]) {
        Some(v) => print("doubled {v}"),
        None => print("nothing positive"),
    }
    match doubled_first(vec![-1, -2]) {
        Some(v) => print("doubled {v}"),
        None => print("nothing positive"),
    }
}
```

```text
doubled 6
nothing positive
```

## 4. Walk a `Vec` with an iterator

Create `total.poly`:

```polyglot
fn main() {
    let values = vec![1, 2, 3, 4, 5];
    let mut total: i64 = 0;

    for value in values.iter().skip(1) {
        total = total + value;
    }

    print("total = {total}");
}
```

```text
total = 14
```

`vec![...]` builds a `Vec<i64>`. `.iter()` borrows the elements, and adapters
such as `.skip(1)`, `.rev()`, `.intersperse(0)` and `.filter(...)` can be
chained before the loop. `intersperse` puts its separator between neighbours
and nowhere else: `vec![1, 2, 3].iter().intersperse(0).collect()` is
`[1, 0, 2, 0, 3]`, one element stays `[7]`, and an empty vector stays empty.
A chain that ends in a value instead of a loop uses the same adapters:
`.fold(init, |acc, v| ...)`, `.count()`, `.sum()` and `.filter(...)` all run
wherever an expression is allowed:

```polyglot
fn main() {
    let values = vec![1, 2, 3, 4, 5];
    let total = values.iter().fold(0, |acc: i64, v: i64| acc + v);
    let evens = values.iter().filter(|v: i64| v % 2 == 0).count();
    print("total = {total}, evens = {evens}");
}
```

```text
total = 15, evens = 2
```

`.collect()` turns a chain back into a `Vec`, and the element type comes from
the binding it lands in — here a `Vec<Result<i64, i64>>`, so the `filter`
afterwards can ask each element `is_ok()`:

```polyglot
fn parse(x: i64) -> Result<i64, i64> {
    if x % 3 == 0 { Err(x) } else { Ok(x * 10) }
}

fn main() {
    let values = vec![1, 3, 4, 6, 7];
    let parsed: Vec<Result<i64, i64>> = values.iter().map(|v: i64| parse(v)).collect();
    let oks = parsed.iter().filter(|r: Result<i64, i64>| r.is_ok()).count();
    let kept: Vec<i64> = values.iter().filter(|v: i64| v % 2 == 1).collect();
    print("oks = {oks}, kept = {kept.len()}");
}
```

```text
oks = 3, kept = 3
```

A `for` loop over a generator can propagate an error out of the loop body: `?`
inside the body leaves the whole function, not just the iteration.

```polyglot
fn numbers(limit: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < limit {
        yield i;
        i = i + 1;
    }
}

fn checked(x: i64) -> Result<i64, i64> {
    if x == 3 { Err(0 - x) } else { Ok(x * 2) }
}

fn total(limit: i64) -> Result<i64, i64> {
    let mut sum: i64 = 0;
    for v in numbers(limit) {
        sum = sum + checked(v)?;
    }
    Ok(sum)
}

fn main() {
    println!("{:?}", total(4));
    println!("{:?}", total(2));
}
```

```text
Err(-3)
Ok(2)
```

The Python and native backends share this surface; the C99 and WASM lanes
currently reject non-range `for` loops, generator bodies and `collect` with an
explicit error instead of guessing (`docs/backend_gaps.md` lists each row).

## 5. Draw a window without a toolkit

Create `gui.poly`:

```polyglot
include!("std:gui");

fn clicked(id: i64) {
    println!("clicked {}", id);
}

fn main() {
    let mut app = App::new("Hello".to_string(), 320, 160);
    app.panel(Rect::new(10, 10, 300, 140), Color::hex(0xffffff));

    let title = app.label("Hello, polyglot!".to_string(), Color::hex(0x20242c), 2);
    app.place(title, Rect::new(24, 30, 260, 20));

    let button = app.button("Click me".to_string(), clicked);
    app.place(button, Rect::new(24, 70, 140, 36));

    match app.save_ppm("hello.ppm".to_string()) {
        Ok(_) => (),
        Err(message) => print("could not write image: {message}"),
    };
}
```

Render it without opening a window:

```sh
polyglot run gui.poly
```

Open `hello.ppm` in any image viewer. The raster, bitmap font and widget tree
are implemented by `std:gui` itself: no Qt, GTK, SDL, Cocoa or browser is
linked. On macOS, Linux/X11 and Windows you can open the same `App` in a real
window:

```sh
polyglot window gui.poly
```

The windowed presenter supplies the frame; `std:gui` supplies every client
pixel. Mouse clicks, Tab focus, button activation and text boxes are handled by
the library, not by the host toolkit.

## Where next

- [examples/](../examples/) — runnable programs for FFI, generators, `Option`,
  `Result`, hash maps and the GUI.
- [docs/cheatsheet.md](cheatsheet.md) — the syntax you will reach for most.
- [docs/language-edges.md](language-edges.md) — which construct runs on which
  backend, and which ones are explicit refusals.
- [SPECIFICATION.md](../SPECIFICATION.md) — the normative rules behind the tour.
