# R1-2 — trailing block, Enumerable surface, method reference `&.m`

Status: landed — the trailing block, `&.m` and all eight Enumerable methods
(`drop_while`, `each_cons`, `each_slice`, `chunk_while`, `group_by`, `tally`,
`interleave`, and the pre-existing in-place `sort` alongside its copy spelling
`to_sorted`) run on the python lane, and the native lane refuses the python-only
seven by name with E007. A method reference resolves to the language method when
the element type is known and to a runtime field-or-method lookup otherwise, so
`map(&.x)` reads fields. This document is kept as the design record; where the
prose below and SPEC 14.3–14.5 disagree, the SPEC and `docs/backend-matrix.md`
are the promise and this file says so in §9. Code: E015.
SPEC target: 14.3, 14.4, 14.5.

## 1. Motivation

Three cheap ergonomics with one shared goal: stop writing ceremony around
callables and around collection plumbing.

- A call whose last parameter is a function should not need the function
  *inside* the parentheses.
- The collections the language already ships should answer the questions
  people actually ask (`group_by`, `tally`, `each_cons`) instead of pushing
  every author into a hand-written `while` loop.
- `|x| x.name()` is the longest way to say "call `name`".

None of the three require a runtime object that Polyglot does not already
have.

## 2. Surface syntax

```polyglot
// trailing block: last parameter is a callable
items.each { |item| print(item) }
values.map { |v| v * 2 }

// with an explicit argument list, block still last
retry(3) { |attempt| probe(attempt) }

// method reference: a one-argument callable that invokes the method
let names = users.map(&.name)
let upper = words.map(&.to_upper)

// proposed additions to the collection surface
let by_grade   = students.group_by { |s| s.grade }
let histogram  = words.tally
let pairs      = values.each_cons(2)
let pages      = lines.each_slice(80)
let merged     = a.interleave(b)
let trimmed    = values.drop_while { |v| v < 0 }
let sorted     = values.sort
```

## 3. Grammar and lexer deltas

`?.` and `?[` from R1-1 sit next to the new operator:

- `OPERATORS` gains `("&.", TokenType.AMP_DOT)` inserted before `&`. The
  existing `&&` (`ANDAND`) and `&` (`AMP`) entries keep their longest-first
  positions, so `&&`, `&x`, `&mut x` all still lex exactly as today.

No new keywords: `each`, `sort`, `tally` and friends are ordinary method
names, not reserved words.

Parser additions, all in the postfix chain of a call expression:

```
call_expr      := postfix_expr [ "(" args ")" ]
trailing_block := call_expr "{" "|" ident {"," ident} "|" block "}"
method_ref     := "&." IDENT          // only as a value expression
```

**Ambiguity rule (hard requirement).** A `{` after a completed call expression
starts a trailing block *only* when all three hold:

1. the expression is in a tail position the grammar already allows blocks in:
   an expression statement, a `let`/`mut` initialiser, a `return` operand, or
   a call argument that is itself the last argument of a trailing block;
2. the parser is not inside the header of `if` / `while` / `for` / `match`
   (those headers own their `{`);
3. the call target's last parameter type is a callable type — otherwise the
   `{` is a parse error, not a trailing block (this keeps `foo(x) { ... }`
   from becoming a valid spelling of a struct literal or a block statement
   in a position where the writer meant something else).

Point 3 cannot be decided in the parser alone, so the parser records a
"tentative trailing block" node and the type checker confirms or rejects it.
This mirrors how the existing struct-literal-versus-block ambiguity is solved
and is not new machinery.

Grammar choice to be explicit about: the block uses `{ |a, b| ... }` with
pipes, exactly like the existing closure syntax, so no second closure spelling
enters the language. `items.each { print(_) }` is therefore *not* the spelling;
`items.each { |item| print(item) }` is.

## 4. Typing rules

**Trailing block.**

- Let the callee type be `fn(..., last: F) -> R`. The block must type as an
  `F` with arity equal to the declared closure arity. Arity mismatch is E015
  reporting both arities.
- The resulting call has type `R`; nothing else changes.
- A trailing block on a call whose last parameter is not a callable is E015
  ("the last parameter of `each` is not a function" / "this call takes no
  trailing block").
- A call already given the closure positionally plus a trailing block is E015
  (duplicate argument).
- A trailing block on a method call (`recv.m(args) { … }`) is allowed under the
  same rules, with `args` typed as if the closure were the last argument.

**Method reference.**

`&.m` types as `fn(T) -> R` where `T` is the receiver type inferred from
context and `m` is a method or field on `T`:

- Inference comes from the expected type at the use site (a callable
  parameter, a `let` with an annotation, a `match` arm, a collection method's
  callable parameter). If no expected type is available, the reference is
  E015 ("`&.m` needs an expected function type").
- Only zero-argument members resolve: methods taking `self`, `&self` or
  `&mut self`, and fields. A member requiring arguments is E015 listing the
  arity.
- Byte-equivalent to `|x: T| x.m()`; the type checker may desugar it
  immediately and keep no new AST node past the checking phase.

**Collection additions.** Each must exist on `Vec<T>` and on the iterator
adapters the language already exposes, with these exact types:

| method | signature | notes |
|--------|-----------|-------|
| `drop_while` | `fn drop_while(self, f: fn(&T) -> bool) -> Vec<T>` | stops dropping at the first `false`; the rest is kept in order |
| `each_cons` | `fn each_cons(self, n: usize) -> Vec<Vec<T>>` | overlapping groups of `n`; yields `len - n + 1` groups; `n == 0` is E015 |
| `each_slice` | `fn each_slice(self, n: usize) -> Vec<Vec<T>>` | non-overlapping groups; the last group may be short; `n == 0` is E015 |
| `chunk_while` | `fn chunk_while(self, f: fn(&T, &T) -> bool) -> Vec<Vec<T>>` | adjacent pairs decide whether to keep the group open |
| `group_by` | `fn group_by<K>(self, f: fn(&T) -> K) -> Vec<(K, Vec<T>)>` | requires `K: Eq + Hash`; group order = first appearance; stable within a group |
| `tally` | `fn tally(self) -> Vec<(T, i64)>` | requires `T: Eq + Hash`; counts in first-appearance order; count type is `i64`, not `usize` |
| `interleave` | `fn interleave(self, other: Vec<T>) -> Vec<T>` | alternates, exhausting the longer sequence at the end |
| `sort` | `fn sort(&mut self) -> ()` (already landed) | total order; requires `T: Ord`; stable; in place. The copy spelling is the existing `to_sorted`, never a value-returning `sort` |

All seven additions are value-returning (`self` consumed) and leave the
receiver unchanged; `sort` is the one in-place member and is listed above only
because it shares the table. Where the receiver is `&Vec<T>`, the receiver is
borrowed and the result is a fresh `Vec`; the existing method dispatch already
handles that split, so no new rule.

`group_by` / `tally` need `Eq + Hash`; the existing derive surface (Batch A,
`#[derive(Hash)]`, `#[derive(Eq)]`) supplies them, and a missing bound is the
ordinary trait-bound error, not E015.

## 5. Ownership and E009 interaction

- The block is a closure and captures by the existing closure rules (by value
  for Copy and owned moves, by borrow otherwise). A block that mutably
  captures a variable already borrowed for the receiver is E009, exactly as
  `items.map(|x| x)` with a live `&items` is today.
- `each_cons`, `each_slice`, `chunk_while` produce `Vec<Vec<T>>` — owned, not
  borrowed views. This is a deliberate choice: borrowed views would need a
  lifetime-carrying iterator type the language does not have, and a
  `Vec<Vec<T>>` is cheap enough for the sizes these helpers are used at. The
  alternative is recorded in Open questions.
- `tally` and `group_by` require `T: Eq + Hash` and clone nothing; they move
  the receiver's elements into the result groups.
- `&.m` on a `&mut self` method is allowed only when the expected type is a
  callable over `&mut T`; the resulting callable is `FnMut`-like and follows
  the existing closure mutability rule.

## 6. Lowering

**Trailing block.** Pure parse-time rewrite: `recv.m(a) { |x| body }` becomes
`recv.m(a, |x| body)`. No backend sees a trailing block, so no backend needs
new code. This is the main reason this slice is cheap.

**`&.m`.** Also a rewrite to `|x| x.m()`, or to a named free function
`__mref_m` in the common case where the expected type is concrete. Backends
receive the closure they already know how to lower (c99 closure conversion,
Batch M3k).

**Collection additions.** Front-end plus per-backend implementation:

- Python backend: the methods are added to the Vec method table in
  `backends/python/translator.py` (the dict around line 8580 that maps a
  method name to handler chains). Each handler can be written as a small
  runtime helper over `list`, matching the existing style
  (`_runtime_vec_flat_map` at line 1305).
- Rust backend: `backends/rust/codegen.py` emits the equivalent `Vec`
  adapter chain. `group_by` and `tally` emit an insertion-ordered map
  accumulation, because the language has no `HashMap` in its surface type
  system yet; the ordered `Vec<(K, Vec<T>)>` result keeps parity with Python
  dict ordering.
- Native (Rust): **refused by name** with E007
  (`ROUND1_PYTHON_ONLY_METHODS`), one message per method, because stable Rust's
  `Vec` has no such method.
- c99 / zig / wasm / jit: **refused by name** with E003 in this slice, one
  `E003` message per method ("`each_cons` is not lowered by the c99 backend"),
  until a follow-up parity slice lands. This is the documented staging policy
  from the batch README, and it must be added to `docs/backend-matrix.md`.

## 7. Diagnostics

**E015 — callable-and-block misuse.** Triggers: trailing block on a
non-callable last parameter, block/parameter arity mismatch, duplicate closure
argument, trailing block in a forbidden header position, `&.m` without an
expected type, `&.m` on a member that needs arguments, `n == 0` for
`each_cons`/`each_slice` (this one is a compile-time constant check only; a
runtime `n` is a guarded failure on the existing E002 path, since
`each_slice(0)` would otherwise loop forever).

Catalogs: `code.E015.title` ("callable argument mismatch"), `meaning`,
`tip`, `plain.E015` in all eight files.

`docs/backend-matrix.md` gains a row per new method with the four backends'
status, and `docs/diagnostic-spec.md` gains the E015 row.

## 8. Acceptance tests

1. `test_r1_trailing_block_basic.py` — `items.each { |i| print(i) }` and
   `values.map { |v| v * 2 }` produce the same result as the in-parens form.
2. `test_r1_trailing_block_arity.py` — arity mismatch is E015 with both
   arities in the message.
3. `test_r1_trailing_block_positions.py` — allowed in statement, initialiser,
   `return`; rejected in `if`/`while`/`for`/`match` headers with E015 (and
   the diagnostic points at the `{`).
4. `test_r1_trailing_block_noncallable.py` — `xs.push(1) { … }` is E015.
5. `test_r1_mref.py` — `users.map(&.name)`, `words.map(&.to_upper)`, field
   reference, `&mut self` reference, missing expected type is E015,
   member-with-arguments is E015.
6. `test_r1_enumerable.py` — one case per new method, including edge cases
   (`each_cons` shorter than `n`, `each_slice` remainder, `interleave`
   unequal lengths, `tally` first-appearance order, `group_by` stability,
   `drop_while` all-dropped).
7. `test_r1_enumerable_bounds.py` — `group_by`/`tally` without `Eq + Hash`
   produce the trait-bound error, not E015.
8. `test_r1_enumerable_c99_refused.py` — each new method on c99 is E003 with
   the method name in the message.
9. Parity: python vs rust for cases 1, 5 and 6.

## 9. Out of scope

- Borrowed slice views (`windows`/`chunks` already return owned `Vec`s here;
  no `&[T]` view types in R1).
- Method references with arguments (`&.m(1)`), partial application, or
  operator sections.
- Lazy adapters: every new method is eager and returns `Vec`. Lazy streams
  belong to the Haskell-inspired batch, not R1.
- Custom collection types participating in `Enumerable`.

## 10. Open questions

1. `Vec<Vec<T>>` versus a borrowed view for `each_cons`/`each_slice`: R1 picks
   owned; if the lazy batch lands a view type, these can gain a borrowed
   variant without breaking the signatures above.
2. Should `sort` shadow the existing `sort_by` dispatch or be a distinct
   method? Proposal: distinct (`sort` with no argument, `sort_by` with one);
   the existing dispatch already keys on name and arity.
3. Should `tally` count in `i64` or `usize`? Proposal `i64`, because
   `usize` in the surface language is pointer-sized and the existing
   arithmetic rules make `i64` the natural counter; this is recorded as a
   deliberate asymmetry with `len()`.
4. Python dict-vs-list parity for `group_by`: R1 emits `Vec<(K, Vec<T>)>` on
   both backends; Python must not expose a `dict` to the program, so the
   handler builds a list of pairs and only uses a dict internally.

## 11. Slice plan

- **S1** lexer `&.` + parser `method_ref` + parser trailing-block nodes with
  the tentative flag. Grammar-only tests.
- **S2** typecheck: trailing block confirmation, arity, positions; `&.m`
  inference. E015 + catalogs + `explain`.
- **S3** python: the eight collection methods + their tests.
- **S4** rust: the same eight + parity tests.
- **S5** c99/zig/wasm/jit refusal by name + matrix rows + refusal tests.
- **S6** docs: SPEC 14.3–14.5, cheatsheet, diagnostic-spec, CHANGELOG,
  baseline refresh.
