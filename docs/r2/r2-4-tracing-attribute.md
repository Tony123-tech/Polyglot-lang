# R2-4: `#[tracing]`

Status: proposal. Cost: low. Claims no error code.

## Motivation

The project has an instrumentation lane for tests and the actor model, but no
way to ask "which calls happened, in what order, with what arguments" without
editing the program. A compile-time attribute is the smallest thing that gives
that: no library, no runtime dependency, and nothing in the output when it is
off.

## Surface

```
#[tracing]
fn parse_pair(a: &str, b: &str) -> Result<(i64, i64), ParseError> { ... }
```

With tracing enabled at compile time (`--trace calls`), every call and return
emits one line on the standard error stream:

```
trace parse_pair(a="1", b="2") -> Ok((1, 2))
```

With tracing off (the default), the attribute is erased and the generated code
is byte-identical to the untraced program. That equality is the acceptance test,
not an intention.

## Semantics

- The attribute is **compile-time only**. There is no feature flag in the
  program, no `#[cfg]`, and no run-time switch: a build either carries the
  instrumentation or does not.
- Arguments are formatted with the existing display rules, capped at 64
  characters per argument; a truncated value ends with `...`.
- Return values are printed only for functions whose return type implements the
  project's display surface; otherwise the line ends at the closing paren.
- Recursion depth is not limited and no counter is added, because a counter
  changes the timing of the program being measured.
- Errors unwinding through a traced function print `trace ... !! E002`, reusing
  the existing runtime failure code rather than inventing one.

## Backend plan

- Python lane: wrap the body in a `try/finally` that prints enter and exit, in
  the same shape as the existing runtime-failure wrapper so a failure still gets
  its code.
- Native lane: the same two print calls at function entry and before each
  `return`. Refusal is not needed; the lane can express it, and the parity test
  compares the printed lines rather than the formatting of the values.
- c99/zig/wasm: refuse by name (`E003`) in the first cut. A wasm module's
  stderr is not guaranteed, so pretending to trace there would be a false claim.

## Errors

None new. Misuse (the attribute on a non-function item, or on a function with no
body) is the existing attribute-placement diagnostic.

## Acceptance tests

1. Without `--trace`, the generated code for a traced function is identical to
   the untraced version (compare the emitted text, both lanes).
2. With `--trace`, one line per call and one per return, in call order, on both
   lanes, for a nested call.
3. An argument holding a `,` and a quote is escaped so the line stays one line.
4. A traced function that fails prints its failure code on the exit line.
5. c99/zig/wasm refuse `#[tracing]` by name.

## Risks

- **Measurement changes measurement.** The line itself is I/O, so a traced
  program is slower by construction; the benchmark set must not include a traced
  workload, and `bench/README.md` says why.
- **Argument evaluation.** If an argument expression has a side effect (an
  increment), tracing must not evaluate it twice. The wrapper formats the already
  bound parameter, never re-evaluates the call site expression; that is the
  implementation rule this proposal exists to fix in advance.
