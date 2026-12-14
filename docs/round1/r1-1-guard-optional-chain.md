# R1-1 — `guard` and optional chaining `?.`

Status: landed. `guard let`, the condition form, `?.`, `?.m(..)` and `?[` parse
and run. A condition-form guard whose operand is an `Option` now tests
`is_none`, so a `None` takes the else branch instead of falling through. A
call step (`a?.m(..)`, `a?.m { .. }`) runs the method on the payload, never on
the `Option` the chain produced; the Python lane unwraps an `Option`-returning
method the way it unwraps an `Option`-valued field, and a step that names a
member the value does not carry is E003 rather than `None`. An `#[extend]`
method is a valid call step: the chain carries the lowering helper and calls it
with the unwrapped payload. Code: E014/E003
(guard/chain misuse). SPEC target: 14.1, 13.2, 14.2.

## 1. Motivation

Polyglot makes every failure explicit (`Option`, `Result`), so a function that
unwraps three layers reads as a pyramid:

```polyglot
fn city_of(user: Option<User>) -> Option<String> {
    match user {
        Some(u) => match u.address {
            Some(a) => a.city,
            None => None,
        },
        None => None,
    }
}
```

Two constructs flatten this without giving up static safety: an early-exit
`guard`, and a chain operator that short-circuits on `None`. Both are pure
front-end desugaring; no backend gains a new runtime object.

## 2. Surface syntax

```polyglot
// value guard: bind or leave the scope
guard let u = user else { return None }

// condition guard: test or leave the scope
guard u.score >= 90 else { return None }

// chain: any None on the path yields None
let city = user?.address?.city
let first_tag = user?.tags?[0]

// chain through a borrowed receiver yields a borrowed payload
let name = (&user)?.name        // Option<&String>
```

## 3. Grammar and lexer deltas

`compiler/core/lexer.py`:

- `KEYWORDS["guard"] = TokenType.GUARD`. Migration probe required (README
  lexer budget). Fallback if a live identifier use is found: contextual
  keyword — `guard` stays `IDENT` and is recognised only when it is followed
  by `let` or by an expression followed by `else`.
- `OPERATORS` gains, sorted before `?`:
  - `(".", "?.")` → `TokenType.QUESTIONDOT` (3 chars are taken by `...`,
    `..=`, `+|` etc.; `?.` is 2 chars and must be inserted before the 1-char
    `?` and `.` entries),
  - `("?[", TokenType.QUESTIONBRACKET)`.

`compiler/core/parser.py`:

```
guard_stmt   := "guard" "let" pattern "=" expr "{" block "}"
              | "guard" expr "{" block "}"
chain_expr   := primary ( "?." IDENT | "?." IDENT "(" args ")" | "?[" expr "]" )*
```

The implementation keeps the `else` keyword (`guard ... else { ... }`) rather
than reading the block immediately: `guard` is a statement, and spelling `else`
keeps the block distinguishable from a following `if`, so the parser and the
diagnostic text both name the same token.

## 4. Typing rules

**guard `let`.** `expr` MUST have type `Option<T>` (not `Result<T, E>`; a
`Result` guard is deferred to the computation-expression batch). `pattern` is
matched against `T` with the existing pattern machinery, so `guard let
Some(x) = e` is legal and `guard let Ok(x) = e` is rejected with E014.

**guard condition.** `expr` MUST have type `bool`.

**Divergence requirement.** The `else` block MUST diverge. The accepted forms
are `return`, `break`, `continue`, `panic!(...)`, `assert!` / `assert_eq!` /
`assert_ne!` in their failing branch, `raise`, and a tail call to a function
whose declared return type is `!`. Any other tail value (including `()`) is
E014 with the message "guard else must leave the enclosing scope". `break` and
`continue` are only accepted when an enclosing `loop`/`while`/`for` exists;
otherwise E014 as well. Two `guard` statements in one block are allowed and
independent; the second does not inherit the first's bindings as an
obligation (it may use them like any other binding).

**Scoping.** Bindings introduced by `guard let` are visible from the end of
the guard statement to the end of the enclosing block, and are immutable
unless the pattern says `mut`. They are *not* visible inside the `else` block:
the `else` block may not mention the guarded name (a reference to it raises
the ordinary unknown-identifier diagnostic inside `else`). Pattern bindings
that would shadow an existing name follow the existing shadowing rule.

**Chain.** For `a?.b`:

- `a` MUST be `Option<T>`; the result is `Option<U>` where `U` is the type of
  field `b` on `T`. The field MUST exist on `T`; a missing field is E014
  listing the available fields.
- If `a` is an owned `Option<T>` place expression, the payload is **moved**
  out: the `Option<T>` is consumed by the chain, and the result carries `U`
  by value. Touching `a` after the chain is then an E009 use-after-move.
- If `a` is a `&Option<T>` (or a `&self` field access that yields a borrow),
  the result is `Option<&U>`, lifetime-bound to the borrow.
- `a?.m(args)` is the same rule with a method call on the projected payload.
  The method MUST take `self`, `&self` or `&mut self`; a `&mut self` method
  through a chain requires an owned receiver, because a chain can only
  produce a temporary.
- `a?[i]` requires `T` to be indexable and yields `Option<Elem>`; index
  expression `i` is typed as usual (`usize` after the explicit cast rule of
  SPEC 2.4.4).
- Chains are left-associative and short-circuit at the first `None`.
  Evaluation is strict along the chain: each step is evaluated at most once,
  in order, and a `None` at step *k* skips the remaining steps entirely.
  Side effects in skipped steps do not happen (documented, because it differs
  from `match`-based unwrapping where the author might expect them).
- Chains MUST NOT be used as an assignment target (`a?.b = v` is E014),
  matching the "no writes through a projection" rule the borrow checker
  already relies on.

**Precedence.** `?.` binds as tightly as `.` (postfix, highest). `?` (the
existing `Result` propagation postfix) binds next. Mixing them in one
expression — `f()?.g()?` — parses as `((f()?).g())?` and is rejected by
typing anyway, because `?.` needs `Option` and `?` needs `Result`.

## 5. Ownership and E009 interaction

- A chain holds a shared borrow of the receiver for the whole chain
  expression. Overlapping `&mut` of the same root inside the chain is E009.
- Moving a payload out of an owned `Option` is a move; the borrow checker's
  existing move tracking covers it, no new state.
- A `guard let` whose pattern binds a non-Copy payload moves it out of the
  matched `Option`. If the same `Option` is still used later in the block,
  E009 fires at that use.
- `guard` does not create a new borrow scope; `else`-branch divergence means
  the borrow checker only needs the normal path.

## 6. Lowering

**Python backend** (`backends/python/translator.py`). `Option` is a runtime
class with `is_some`/`value`. Lowering is statement-shaped:

```python
# guard let u = user else { return None }
_t0 = user
if not _t0.is_some:
    return None
u = _t0.value

# guard u.score >= 90 else { return None }
if not (u.score >= 90):
    return None

# user?.address?.city
_t1 = user
if not _t1.is_some:
    _t2 = None
else:
    _t3 = _t1.value
    if not _t3.address.is_some:
        _t2 = None
    else:
        _t2 = _t3.address.value.city
```

Temporaries are `_t<N>` from the existing temp allocator so they never
collide with source names. Nothing is allocated beyond what `Option` already
allocates.

**Native backend** (`backends/rust/codegen.py`). `guard let` emits the Rust
`let … else { … };` form, which has exactly these semantics (diverging else,
binding scope of the enclosing block). `guard cond` emits `if !cond { … }`.
The chain matches the subject once — it is the `Option` — and then takes plain
accesses for every step, so `w?.inner?.x` is one `match` and `a?.m()` is one
`match` with the call inside it. An index step is still refused by name (it
would have to clone out of `&T`), and a hop whose value is itself an `Option`
is not unwrapped here: this lane has no type-directed step rule, so the
program belongs on the Python lane until it learns the types. The emitted Rust
is written so that `rustc` sees the same borrow discipline the Polyglot checker
proved.

**c99 / zig / wasm / jit.** Same desugared shape: guard becomes a branch with
the diverging block inlined; a chain becomes nested `if` on the option tag.
c99 has an `Option` representation for scalars and `String` (SPEC 10.131,
10.135); a chain on
`Option<String>` or `Option<struct>` is refused by name with `E003` until the
matching slice lands. wasm and jit lag behind python+rust by policy (README
convention 3).

## 7. Diagnostics

**E014 — guard / optional-chain misuse.** Five-line format per SPEC 2.4.7, as
the other front-end codes use. Triggers and their `help` text:

| trigger | help |
|---------|------|
| else block does not diverge | `add return/break/continue/panic! to the else block` |
| `guard let` on `Result` | `guard matches Option; unwrap the Result first` |
| chain on a non-Option receiver | `?. needs Option<T>; use . for a direct field` |
| missing field on `T` | `available fields: …` (list from the type) |
| assignment through `?.` | `remove the chain from the assignment target` |
| `?[` on a non-indexable payload | `T cannot be indexed` |

New i18n keys in all eight catalogs:
`code.E014.title`, `code.E014.meaning`, `code.E014.tip`, `plain.E014`.

**Runtime.** Neither construct introduces a runtime failure: a chain that hits
`None` produces `None`, and a failing guard runs its own diverging block. No
new guarded-failure code is needed, so the E002 runtime surface is unchanged.

## 8. Acceptance tests

One file per concern, under `tests/`, named after the existing convention:

1. `test_r1_guard_let.py` — bind and continue; `None` leaves the function;
   non-diverging else is E014; binding not visible in `else`.
2. `test_r1_guard_cond.py` — bool test; `break` inside a loop; `break`
   outside a loop is E014.
3. `test_r1_guard_result_rejected.py` — `guard let Ok(x) = r` is E014 with
   the "unwrap the Result first" help.
4. `test_r1_optchain_fields.py` — full chain Some, first-step None, middle-step
   None; each step evaluated once (side-effect counter).
5. `test_r1_optchain_borrow.py` — `(&user)?.name` yields `Option<&String>`
   and the borrow ends at the end of the statement.
6. `test_r1_optchain_move.py` — owned `Option<User>` chain moves the payload;
   later use of `user` is E009.
7. `test_r1_optchain_assignment_rejected.py` — `a?.b = v` is E014.
8. Parity: every case above runs on python and rust with identical observable
   results; the parity harness is the existing one used by
   `tests/test_move_parity.py`.

## 9. Out of scope

- `guard let Ok(x) = r` / any `Result` pattern (computation-expression batch).
- Optional chaining as an assignment target, or as a `&mut` projection.
- `?.` into a trait-object method that is not statically known.
- Implicit `await` inside a chain.

## 10. Open questions

1. Should `guard` be a hard keyword, or contextual? Decided by the migration
   probe; both lower identically.
2. Should the chain be allowed in a `const` initialiser? Proposal: no in R1,
   because `const` evaluation of `None` short-circuit is cheap to add later
   and cheap to forbid now.
3. Does the Python backend need to mark moved-out options (to keep parity
   with E009 in the checker)? Proposal: the checker is the only authority;
   the Python runtime does not track moves today and does not need to for
   this feature.

## 11. Slice plan

- **S1** lexer: `guard`, `?.`, `?[` + parser: guard statement + chain postfix
  + AST nodes. No typing.
- **S2** typing of guard (both forms) + divergence check + scope rule.
- **S3** typing of chain (move/borrow rules) + E014 + catalogs + `explain`.
- **S4** python lowering + S1–S3 tests green on python.
- **S5** rust lowering + parity tests green on both.
- **S6** docs: SPEC 14.1/14.2, cheatsheet entry, `docs/diagnostic-spec.md`
  E014 row, CHANGELOG, baseline refresh.
