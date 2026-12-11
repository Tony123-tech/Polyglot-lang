# R2-3: Lazy streams

Status: proposal. Cost: high. Backend plan: Python lane first; native refuses by
name in the first cut (`E003`), recorded in `docs/backend-matrix.md`.

## Motivation

`Enumerable` methods in Round 1 materialise every step. `xs.map(f).filter(g)`
builds two vectors to answer one `len`. For large inputs and for pipelines that
stop early (`.take(3)` after a filter), the eager form does work the program
does not need. A lazy stream fixes that without changing the spelling of the
existing methods.

## Surface

```
let s: Stream<i64> = xs.stream();          // from a Vec
let first_three = s.map(|x| x * 2).filter(|x| x > 10).take(3).to_vec();
```

`Stream<T>` has `next(self) -> Option<T>`, and the adapters return new streams.
The existing eager names are not reused: `.stream()` marks the boundary, so no
program changes meaning because a method became lazy.

## Semantics

- Single pass. `next` consumes; a stream is not clonable and is not indexable.
- Adapters are lazy: `map`, `filter`, `take`, `drop`, `take_while`,
  `drop_while`, `chain`, `zip`, `enumerate`.
- `to_vec`, `fold`, `for_each`, `count`, `any`, `all` are the terminal
  operations. A stream consumed twice is a compile-time error, not a run-time
  one.
- Early exit: `take(n)` and `any`/`all` stop pulling, so a source with a
  side-effect closure is guaranteed to run it only as far as needed.

## Borrow and drop rules, stated before code

This is why the proposal is last. A stream holds a closure and possibly a
cursor into a vector, so its lifetime is tied to both:

- A stream borrowing its source (`xs.stream()`) must not outlive `xs`, and `xs`
  cannot be mutated while the stream is live. The bounded borrow analysis (E009)
  cannot prove either without a rule, so the first cut forbids both: the source
  is moved into the stream, and the stream's lifetime is the enclosing scope.
- Dropping a stream before exhaustion must not leak: the Python lane's generator
  is closed eagerly, and the native lane refuses to compile a stream that is not
  consumed on the path to its scope exit (the same shape the `#[terminates]`
  checker uses).

Both rules are deliberate restrictions, not the ideal design. They are written
here so the first implementation matches them instead of discovering them.

## Errors

- Terminal operation applied to a stream already consumed: `E020` (use after
  consume), with the two lines named, reusing the `E009` message shape.
- `Stream` used where a `Vec` is expected: `E002` boundary error, unchanged.
- Native refusal of the whole surface in the first cut: `E003` naming `Stream`.

## Acceptance tests

1. `map`/`filter`/`take` over a source that panics after element 10 answers the
   first 3 elements without reaching element 11 (proves laziness).
2. `to_vec` equals the eager `map`/`filter` result for the same input.
3. A stream moved into a function is unusable after the call (`E020`).
4. Dropping an unconsumed stream on the Python lane leaves no live generator.
5. Native refuses `Stream` by name with `E003`, and `docs/backend-matrix.md`
   records the refusal.

## Risks

- **The one new runtime object in the project.** Everything else so far lowers
  to host constructs with no state. A stream has state and a lifetime, so it is
  the first feature that can produce a leak or a use-after-free rather than a
  wrong answer.
- **Scope.** Ten adapters is a library, not a feature. The first cut should be
  `map`, `filter`, `take`, `to_vec` only, with the rest added when a test needs
  them.
