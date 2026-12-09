# R2-1: Computation expressions

Status: proposal. Cost: low. Claimed error code: none (E018 stays free).

## Motivation

`guard` handles early exit and `try` handles one `Result` at a time. Neither
composes a chain of fallible steps without either a nested `match` ladder or a
statement-per-step sequence that hides the data flow. F# computation
expressions and Rust's `?` solve the same problem from opposite ends; this
proposal takes F#'s shape and adds `?` as the sugar inside it.

## Surface

A builder type declares the two operations:

```
trait ResultBuilder<E> {
    fn bind<T, U>(self, value: Result<T, E>, next: Fn(T) -> Result<U, E>) -> Result<U, E>;
    fn wrap<T>(self, value: T) -> Result<T, E>;
}

impl ResultBuilder<ParseError> for ResultScope {
    fn bind<T, U>(self, value, next) = match value { Ok(v) => next(v), Err(e) => Err(e) };
    fn wrap<T>(self, value) = Ok(value);
}
```

and a scope names it:

```
fn parse_pair(a: &str, b: &str) -> Result<(i64, i64), ParseError> {
    result {
        let! x = parse_one(a);
        let! y = parse_one(b);
        return (x, y);
    }
}
```

`result` is the builder instance in scope, so this is not a new keyword: a
scope expression is `BUILDER { ... }` where the builder resolves like any other
path, and `{ ... }` after it is neither a block nor a struct literal.

Three keywords inside the braces: `let!`, `return`, `return!`. `yield` is left
for a later sequence builder; this proposal does not define it.

## Lowering

Pure desugaring, before any backend sees the tree:

```
result { let! x = e1; let! y = e2; return t }
```

becomes

```
Builder::bind(result, e1, |x| Builder::bind(result, e2, |y| Builder::wrap(result, t)))
```

`return! e` becomes `e` when it is the last statement, and `Builder::bind` when
it is not. `?` inside the braces is accepted as sugar for one `let!` with a
generated name, which is why a builder that only implements `bind` and `wrap`
also supports `expr?`.

Because this is AST-to-AST, the Python and native backends inherit it with no
change, and the parity risk is zero. The cost is in the parser (a scope
expression vs a struct literal vs a block) and in the name resolution of the
builder path.

## Errors

- Builder path does not resolve to a type with `bind` and `wrap`: `E016`
  (existing "no such method on this type"), not a new code.
- `let!` outside a scope, or a scope with no builder: `E014` shape (misplaced
  construct), message names the statement.
- `return` without a value inside a scope: `E015` (arity mismatch).

No new code is introduced, which is why this one goes first.

## Acceptance tests

1. A two-step `let!` chain produces the same value as the hand-written nested
   `match`, on both lanes, for the `Ok` path and for the `Err` path at step one
   and step two.
2. `?` and the `let!` spelling produce the same tree (`ast_to_json` equality).
3. A builder missing `wrap` is rejected before lowering, with the code above.
4. Nesting a scope inside a scope closes the inner builder at the inner brace.

## Risks

- Closure capture: the desugaring introduces one closure per `let!`, so the
  existing capture analysis must accept them; a `&mut` captured across a step
  is the case most likely to surprise.
- Error message quality: a diagnostic pointing at the desugared code is useless.
  Every check must run before desugaring, or carry the original span.
