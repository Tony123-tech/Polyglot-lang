# Language edges and where each lane stops

`SPECIFICATION.md` is the normative text; this page is the reader's map. It
collects the shapes that are easy to assume and hard to verify — nested data,
scalar borrows, function values, trait objects, UTF-8 lengths, string formatting
and the Tier 1/2 surfaces that sit next to them — and says which lanes lower
them, which refuse them, and which test proves the claim.

The rule for this page: **a ✅ means a test executes the shape, not that the
syntax parses.** A lane that has no representation says so by name.

## The quick matrix

| Shape | Python | Native | C99 | Zig | WASM |
| --- | --- | --- | --- | --- | --- |
| Nested struct read and struct pattern | ✅ | ✅ | ✅ | — | — |
| Or-pattern with a guard and `name @ subpattern` | ✅ | ✅ | ✅ | — | — |
| Scalar `&T` / `&mut T` parameter | ✅ | ✅ | ✅ | — | — |
| `fn(A) -> R` parameter and local | ✅ | ✅ | ✅ | — | — |
| `Option::map` / `and_then` over a closure | ✅ | ✅ | — | — | — |
| `&dyn Trait` from a local borrow | ✅ | — | — | — | — |
| `Box<dyn Trait>` from a struct literal | ✅ | — | ✅ | ✅ | — |
| `String::len()` is UTF-8 byte length | ✅ | ✅ | ✅ | — | ✅ |
| `std::cmp::max` / `std::cmp::min` | ✅ | ✅ | ✅ | — | — |
| `static` / `static mut` storage | ✅ | ✅ | ✅ | — | — |
| Labelled `break` / `continue` | ✅ | ✅ | ✅ | — | — |
| Labelled block value `'name: { ... }` + `return 'name v` | ✅ | ✅ | — | — | — |
| User `IntoIterator` drives `for` | ✅ | ✅ | — | — | — |
| Fixed array of scalars | ✅ | ✅ | ✅ | — | — |
| List comprehension `[f(x) for x in xs if p(x)]` | ✅ | ✅ | — | — | — |
| Dictionary comprehension `{k => v for ...}` | ✅ | ✅ | — | — | — |
| `std:path` lexical helpers | ✅ | ✅ | — | — | — |
| `std:time` clock and `Duration` | ✅ | ✅ | — | — | — |
| Unit-only `#[repr(C)]` enum across a call | ✅ | ✅ | ✅ | — | — |

`—` means "not lowered or not claimed here", not "forbidden by the language". A
`Box<dyn Trait>` in Zig is limited to `Box::new(StructLiteral)` and a `&self`
method with no parameters and a scalar result (SPEC 8.12.30); the C99 box follows
SPEC 10.145. Native keeps Rust's own trait-object semantics but does not get a
`&dyn` lowering from this front end (SPEC 10.252), so the cell is `—`.

The tests behind these rows:

```sh
.venv/bin/python -m pytest -q tests/test_tier3_language_edges.py
.venv/bin/python -m pytest -q tests/test_c99_backend.py tests/test_tier2_language_basics.py
```

## Labelled blocks and nonlocal return

`'name: { ... }` is a value-carrying block, and `return 'name value` leaves
that block rather than the enclosing function:

```polyglot
let found = 'scan: {
    for i in 0..8 {
        if i * i > 20 {
            return 'scan i;
        }
    }
    0
};
```

The normal tail and every labelled return unify to one type; mixing `i64` with
`return 'name;` is `E003`. The exit runs the drops of every scope it crosses, so
a RAII value declared inside the block is released before the surrounding code
continues. A label must name an enclosing block in the same closure: an unknown
name, a loop label, or `return 'outer` from inside a closure is a parse error.
The python lane lowers this to a one-shot loop with a result slot and explicit
scope drops; the native lane uses Rust's own `'name:` block and `break 'name`.
C99, Zig and WASM do not claim this shape. The tests are
`tests/test_nonlocal_return.py`.

## Comprehensions and the opt-in stdlib

Both comprehension forms lower to the same iterator chain a hand-written
program would build, so there is no separate evaluator to drift:

```polyglot
let xs = vec![1, 2, 3, 4];
let ys = [x * 2 for x in xs.clone() if x > 2];
let zs = [(x + y) for x in xs.clone() for y in vec![10, 20] if y == 20];

include!("std:prelude");
let names = {x.to_string() => x * 2 for x in xs};
```

A `for` clause consumes its source like an ordinary loop, so a second use needs
`.clone()`; a second `for` clause flattens one level; `if` clauses run in source
order. A dictionary comprehension inserts into a `HashMap`, and a later
duplicate key wins. A bare variable key is cloned before the value expression,
which is what keeps `{w => w.len() for w in words}` from moving `w` too early.
The tests are `tests/test_comprehensions.py`.

`std:path` is lexical only — it never touches the filesystem — and accepts both
`/` and `\` spellings, including a `C:` drive prefix in `normalize` and
`is_absolute`. `std:time` exposes `now_ms`, `now_ns`, `sleep_blocking_ms`, and a
small `Duration`; its `__time_*` host seam exists on Python and native only.
Neither module is in `std:prelude`, because C99, Zig and WASM have no seam for
them and would otherwise fail on the include rather than at the call. The tests
are `tests/test_stdlib_path_time.py`, and both lanes print the same values.

## A condition is a `bool`, and a block binding is scoped

Two rules that every lane now implements the same way, because both were places
where the Python side quietly answered something and a native lane answered the
language.

An `if` or `while` condition must be a `bool`. An `if` in expression position
with no `else` answers `()`, so it cannot be a condition:

```polyglot
fn main() -> i64 {
    let total = 0;
    if if 3 > 100 { total = total + 1; }
    { total }
}
```

That is `E003` at the inner `if`, reported by `check` and `run` alike, with the
help line "give the condition a `bool`". Without the rule the reference lowered
the condition to `int(None)` and raised a host `TypeError`, while the shared lane
answered `None` — two wrong answers instead of one diagnostic. `Option` and
`Result` are refused as conditions for the same reason: a wrapper has no truth
value.

A `let` inside a nested block shadows only inside that block:

```polyglot
fn main() -> i64 {
    let x = 1;
    let mut total = 0;
    if x > 0 {
        let x = x + 1;
        total = total + x;
    }
    total + x
}
```

The answer is 3 on every lane. The C lane has always scoped it; the two Python
emitters share one namespace per function, so they save the outer value around
the block and restore it in a `finally`, which also covers `break`, `continue`
and `return`. `tests/test_block_scoping.py` pins `if`, `while`, `for` and `loop`
bodies.

Pattern bindings follow the same rule. A `match` arm, an `if let`, a `while
let` and a `for` target each shadow the outer name for the body they guard and
no further:

```polyglot
fn main() -> i64 {
    let v = 5;
    let mut total = 0;
    if let Some(v) = Some(2) {
        total = total + v;
    };
    total + v
}
```

The answer is 7 on every lane, and 8 for the `for` and `while let` shapes over
`[1, 2]`. Two mechanisms were wrong in opposite directions. Both Python
emitters write into one namespace per function, so the bound value overwrote the
outer one; they now save the outer slot (`_pl_shN`), run the body under a
`try`, and restore in `finally`. The C99 lane renames a shadowed binding
(`v__1`) but used to keep the rename for the rest of the function, so the
trailing read compiled to an undeclared `v__1`; the rename table is now saved
and restored around the same bodies. `tests/test_pattern_scoping.py` pins all
four constructs on both Python paths, plus `cc` compilation of the two shapes
the C99 lane can lower.

## Nested data and patterns

Reading through two struct fields and matching the same depth is one rule, not
two. This runs on Python and C99:

```polyglot
struct Inner { x: i64, y: i64 }
struct Outer { inner: Inner, z: i64 }

let o = Outer { inner: Inner { x: 1, y: 2 }, z: 3 };
let n = match o {
    Outer { inner: Inner { x: value @ (1 | 2), y }, z } if y > 1 => value + y + z,
    _ => 0,
};
```

On C99 each field test is `scrut.field`, a nested `PatStruct` recurses, a
`PatBinding` tests its inner pattern and binds the whole field, and an or-pattern
without bindings joins the alternatives. A field name that is not declared is
refused by name. The Python lane carries the same shape through its ordinary
attribute and pattern lowering. SPEC 8.23.39, 10.294, 10.295.

Not claimed: a nested **struct literal field built by moving an owned local** on
C99, and tuple/slice/enum patterns the C99 lane has no representation for. Those
are named limits in `docs/backends.md` rather than silent rewrites.

## Scalar borrows cross a call as pointers

```polyglot
fn inc(r: &mut i64) { *r = *r + 1; }
fn add_one(r: &i64) -> i64 { *r + 1 }

let mut x = 4;
inc(&mut x);       // the caller's slot is written
let y = add_one(&x); // reads the same slot
```

- Python turns an address-taken scalar local into a `_MutCell`; a `&T`/`&mut T`
  parameter is that cell, and `get`/`set` are the read and the write.
- C99 lowers a scalar `&T`/`&mut T` parameter to `const T *`/`T *`, dereferences
  on read and assignment, and passes the address of the caller's slot.
- Native uses Rust's own references.

A scalar borrow is a **language** feature. It does not make `&T` exportable
through the FFI boundary: `polyglot ffi-check` still reports `FFI001` for a
reference in a `pub fn` signature, because a foreign caller cannot honour a
lifetime. SPEC 8.23.39, 10.295; `docs/ffi.md` for the boundary rule.

## Function values are not FFI callbacks

A `fn(A) -> R` type is a first-class value inside the program:

```polyglot
fn double(x: i64) -> i64 { x * 2 }
fn apply(f: fn(i64) -> i64, x: i64) -> i64 { f(x) }

let f: fn(i64) -> i64 = double;
apply(f, 5);   // 10
apply(double, 5);
```

C99 emits a real C function pointer for the parameter and for the local, and
calls it through the pointer. Python keeps the value as a Python callable. This
is **not** the same promise as an exported callback: `fn(...)` in an FFI signature
is still `FFI003`, and `polyglot export` does not write a function-pointer
parameter. See the "Not in v1" section of [ffi.md](ffi.md).

Closures are a separate surface. C99 converts a closure over scalar captures
into a capture struct plus a static callback; a capture-free closure is already
covered by the Zig lane. `Option::map` / `and_then` over a closure value is
Python/native only; C99 refuses it by name.

## Option, Result and equality helpers

`Option` and `Result` keep their combinators on Python and native:

```polyglot
let n = Some(3).map(|v| v + 1).and_then(|v| Some(v * 2)).unwrap_or(0);
```

C99 lowers `Option<T>` and `Result<T, E>` as tagged structs for its normal
runtime, but a combinator that takes a **closure value** is outside that lane.
`is_some`/`is_none`/`unwrap_or` are not the same missing feature as `map`: check
`docs/backends.md` for the exact method list rather than assuming all of them.

The equality helpers follow the same "type-aware dispatch" rule as `Option::map`
(SPEC 5.7). A receiver whose type is not known gets no guessed rewrite.

## Trait objects

There are three different things called "dyn" in this repository:

1. **A borrow of a trait object**, `&dyn Show = &value`. Python builds a method
   table from the trait's declared items and dispatches through it. This is
   tested; native does not get this lowering from the front end.
2. **A boxed trait object**, `Box<dyn Show> = Box::new(S { .. })`. Python, C99
   and Zig lower this from a struct literal; C99 uses `void *self` plus a
   generated vtable, Zig the same shape with its allocator. A `&mut self`
   method, a missing impl or a parameterised method is refused by name on C99.
   The box is dropped by scope exit on Python and C99; Zig does **not** drop
   it, so a loop that boxes per iteration grows until the process ends
   (SPEC 10.148).
3. **`Box<dyn A + B>`**, one table or vtable with both bounds; a method declared
   by both bounds is ambiguous and rejected with `E003` (SPEC 10.252).

The FFI boundary exports none of these: `dyn` in an export signature is
`FFI003`. An exported library can take a `#[repr(C)]` struct or a scalar, not a
trait object.

## Strings and UTF-8 bytes

`String::len()` is the UTF-8 **byte** length, not the number of characters:

```polyglot
let s = String::from("é");
s.len();   // 2, not 1
```

The Python, native, C99 and WASM lanes agree on this; a test pins `"é"` and a
multi-byte emoji. C99 `String` literals compare with `==`, `!=` and ordering,
and `+` concatenation is still refused by name. `polyglot export` crosses a
`String` as `poly_string { const char *data; size_t len; }`, so `len` is already
the byte count at the boundary.

## Adjacent Tier 1/2 surfaces

These are already tested, but they are often mistaken for the Tier 3 edges:

- **`static` / `static mut`**: mutable storage on Python, native and C99. Native
  stores `static mut` in a `Mutex<T>`, C99 emits a file-scope `static`, Python
  a module global. This language does **not** require an `unsafe` block to
  write it, and there is no separate `E020` diagnostic for that write. Two
  threads writing one `static mut` are not modelled; the C99 `static` is not
  atomic. SPEC 8.23.35.
- **Labelled loops**: `break 'outer value` and `continue 'outer` reach the named
  loop on Python and native; C99 lowers them to generated `goto` labels and
  emits the drops for abandoned blocks. SPEC 10.294.
- **User `IntoIterator`**: a user impl drives `for` on Python through `__iter__`
  and on native through one `.into_iter()` call. C99 has no user iterator and
  refuses non-range iterators by name. SPEC 10.294.
- **Fixed arrays of scalars**: C99 emits `base name[N]` for a local literal,
  a parameter and index assignment; an array return or a struct field is still
  refused. Python and native carry the ordinary fixed array. SPEC 10.294.
- **`#[repr(C)]` enums**: a unit-only enum crosses a C99 call as its integer
  representation; a payload enum is refused by C99. SPEC 10.294.
- **Split borrows**: two `&mut` borrows of distinct fields or indices of one
  place are disjoint and accepted; a borrow of the whole place conflicts with
  either. Python carries a real mutable reference for a field/index place
  (`_MutRef`). SPEC 8.23.36, 10.294.
- **Numeric widths and `as`**: `i8`…`u64`, `isize`, `usize`, `i128` and `u128`
  are language types. C99 export does not carry `i128`/`u128` because it has
  no C type for them; inside the C99 runtime, an `i128` value is outside the
  tested subset. A cast follows Rust truncation/wrapping/sign rules; Python
  raises `OverflowError` at a literal that is outside the target range. SPEC
  2.5, 8.1.3.
- **`drop` / move / borrow diagnostics**: `E009` is one shared pass, not a
  per-backend check. The foreign boundary is explicitly outside that checker:
  a C caller can hold a stale `Vec` header, and the contract states the
  obligation instead of pretending a lifetime survives.

## What is deliberately not claimed

- No lane has a **garbage-collected trait object**.
- No lane has **variadic** functions or **multiple return values** at the FFI
  boundary.
- No lane exports **enums** through the FFI contract; v1 says `FFI003`.
- No lane has **async exports**.
- C99 has **no** `String` concatenation, `Vec` iteration, `Vec` of a non-scalar
  element, or `&dyn Trait`; a boxed dyn is the supported shape.
- Zig is a narrower execution subset, not a parity claim: `Option` is lowered
  only as `?T`, `Result` only as `PillarError!T`, and `Box<dyn Trait>` only from
  a struct literal with an object-safe method. The exact list is 8.12.9; a
  construct outside it may fail to compile or behave outside the contract.
- WASM is a compute-only `i64`/`bool` subset with `String`; it is not a
  general-purpose target.

When a shape is missing, the lane should refuse it **by name**; a translation
error that says only "unsupported expression" is a documentation bug in
`docs/backends.md`, not a feature. The list of open gaps is maintained in
[remaining-work.md](remaining-work.md); the commands that prove a change are in
[test-guide.md](test-guide.md).
