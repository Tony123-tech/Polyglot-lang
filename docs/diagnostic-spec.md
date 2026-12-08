# Diagnostic contract

Every error a user can see has one shape, whichever layer produced it: the
lexer, the parser, a backend translation, or the CLI. This file records the
shape so a new error cannot invent a fifth one.

## Codes

The public surface is E001–E009 and is closed. `runtime/diagnostics.py` holds
the mapping in a read-only dict, so adding an experimental pillar does not add
a code: pillars reuse the nearest existing one.

| Code | Meaning |
| ---- | ------- |
| E001 | type, layout, or ABI boundary |
| E002 | semantic proof or termination obligation |
| E003 | translation, AST, or API misuse |
| E004 | compiler or native toolchain failure |
| E005 | dependency cycle |
| E006 | missing module, snapshot, or artifact |
| E007 | unsupported native pattern or platform feature |
| E008 | malformed serialized state or literal encoding |
| E009 | ownership, move, drop, or borrow violation |

## Text form

Five lines, in this order, and nothing else on a normal (non-verbose) run:

```
error[E00X]: <headline>
  reason: <the same headline, split from a multi-line message>
  help: <the one action that fixes it>
  note: <the rule that was violated, or the runtime failure marker>
  at: line <n>, column <m>
```

When the error carries a span and the source text is available, the CLI appends
a caret frame below those five lines. The five lines themselves never change
shape: tests pin them, and `polyglot explain` reads them.

Rules:

- `at: line <n>, column <m>` is 1-based. `at: <unknown>` is printed when no
  location is known, rather than omitting the line and shifting the block.
- An error without a code prints `error: <headline>` instead of
  `error[E00X]:`. An uncoded error is a gap, not a style.
- `help:` names one action. "fix the reported error and try again" is the
  fallback, not a goal: a new error should ship a specific help line.
- `note:` never carries a Python exception class name. `note: TypeError` is a
  leak, not a diagnostic.

## JSON form

`--format json` prints one object to stderr:

| Field | Type | Meaning |
| ----- | ---- | ------- |
| `code` | string or null | E001–E009 |
| `message` | string | headline without the `error[E00X]:` prefix |
| `line` | int or null | 1-based line |
| `col` | int or null | 1-based column |
| `span` | `[start, end]` or null | byte offsets into the source |
| `source` | string or null | path, source line text, or the origin that named the location |
| `fix` | object or null | machine-applicable hint from `fix_hint` |

The JSON form and the text form describe the same error; a test in
`tests/test_diagnostic_contract.py` compiles the same bad source and asserts
both.

## Backend parity

Both backends check the same boundary at the same node:

- **Integer boundary.** An implicit conversion between two integer types is
  E001; the fix is an explicit `as`. `usize`/`isize` against `i64` is a
  boundary too.
- **Scalar family.** A literal of one scalar family (numeric, `bool`, `char`,
  `String`) assigned to an annotation of another family is E001. Integer
  literals are exempt: `let n: usize = 5;` is legal and pinning the literal to
  `i64` first would report a false error.
- **Location.** Both backends report the annotation's line and column, and
  carry the initializer's span when there is one, so the caret lands on the
  literal.

The shared helpers live in `backends/errors.py` (`scalar_family_mismatch`,
`literal_type_name`, `LiteralTypeError`); each backend calls them rather than
keeping a private copy. A private copy is how the two backends drift.

## Trait conformance

An `impl` that does not match its trait, a higher-ranked binder that is never
used, and a generic call whose argument type is written down but does not
implement the bound are all `E001`, and they are checked once in
`backends/trait_conformance.py` before either backend lowers the program, so
both lanes report the same headline and the same line. The rules and their
exact wording are in `docs/traits-and-bounds.md`.

## Awaitables

`async fn` returns an awaitable in both backends, so the function's result is
the awaited value, not the call. Arithmetic or comparison on the call itself is
a misuse, and the CLI reports it as `E003` with the headline "the value is an
awaitable, not the async function's result" and an `await` hint. The host
phrase (`unsupported operand type(s) for +: 'coroutine' and 'int'`) and
`note: TypeError` do not reach the user. A `TypeError` raised by an invariant
guard that is not about a coroutine keeps its own sentence; rewriting it would
hide the only line the user needs.

## Why this is a gate, not a convention

`let x: i64 = "text";` used to reach the Python backend's `_runtime_cast`, call
`ord("text")`, and surface as `error: ord() expected a character` with no code,
no location, and `note: TypeError`. The type system had the information; the
boundary check skipped it because a string literal had no known type. The test
below pins the E001 that replaced it.
