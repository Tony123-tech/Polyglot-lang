# Round 2 proposals

Four documents, written before any code, in the same shape Round 1 used: each
states the surface, what it lowers to, what every backend does with it, the
acceptance tests, and the risks. A proposal is not a commitment; it becomes
Round 2 work when the acceptance tests are listed in the test tree.

| id | proposal | cost | backend plan |
| --- | --- | --- | --- |
| R2-1 | [Computation expressions](r2-1-computation-expressions.md) | low | front-end desugaring only, so every backend inherits it |
| R2-2 | [Structural conformance](r2-2-structural-conformance.md) | medium | shared typing only; no lowering change |
| R2-3 | [Lazy streams](r2-3-lazy-streams.md) | high | Python lane first; native refuses by name in the first cut |
| R2-4 | [`#[tracing]`](r2-4-tracing-attribute.md) | low | attribute erased by default; opt-in lowering on both tier-1 lanes |

Order of work: R2-1, R2-4, R2-2, R2-3. The first two are cheap and they exercise
the two paths a feature can take (pure desugaring, and an attribute that
erases). R2-2 touches typing, which is the riskiest shared surface per line
changed. R2-3 is the only one that needs a new runtime object and a new set of
borrow rules, so it goes last and it goes Python-first.

## Why this order and not "all four at once"

R2-1 and R2-4 can each be reviewed without a backend diff, so a mistake stays in
one file. R2-2 changes what the type checker accepts, so a mistake changes
verdicts for programs that already compile, and it needs the cross-consistency
cases to keep agreeing (today: 16 of 18, with two unavailable without a
Rust toolchain) rather than drifting to a documented divergence. R2-3 introduces a type whose drop and
borrow behaviour is new, and the bounded borrow analysis (E009) cannot say
anything useful about it until the representation is fixed.

## Shared rules for every proposal

- A clause in `SPECIFICATION.md` lands with the implementation, not before it.
- Every proposal that adds a refusal point names the code it uses; the next free
  code is `E020`, and one proposal may claim it. `E018` was claimed by a
  proposal until the SPEC 16 placement check landed and took it; `E019` stays
  free.
- A capability that exists on one lane and is silently different on the other is
  a defect, not a gap.
