# The reference lane and the lowering lane

The Python lane exists twice on purpose. This note records what each one is,
what keeps the pair honest, and what has to be true before either can be
retired. It is a posture, not a plan with dates: nothing here is scheduled.

## The two paths

`backends/python/translator.py` is the **reference**. It reads the parsed AST and
walks it directly: every `Expr` becomes Python source, every refusal is a
`TranslateError` raised at the node that caused it. It is the lane the language's
own semantics are written against, and the lane the documentation's examples
were measured on.

`compiler/lowering/` is a **shared IR** with a `python_lane.py`. The AST is
lowered to one representation, and the lanes that want a different target
(`c99_lane.py`, `zig_lane.py`) read the same representation, so a change to a
`match` arm or to `for` over a `Vec` is made once rather than once per target.

## Why both stay

`tools/fast_fuzz.py` compares the two. That comparison is the only mechanical
check that the shared IR means what the reference means, and it has found shapes
the tests did not: a `println!` whose holes were never filled, a `vec![...]`
that lost its element type, an `int()` that reached CPython. Removing the
reference would remove the oracle, and the differential fuzzer would have
nothing to compare the IR against — the three targets would then be checked only
against each other, which is how a shared misunderstanding survives.

So the reference is not technical debt to be deleted. It is the second opinion.

## What would have to be true before retiring the reference

1. Every `_METHOD_HANDLER_NAMES` entry, every macro in `MACRO_MAP`, and every
   E-code the translator raises has an equivalent in the IR lane, and a test
   that names it.
2. `tools/fuzz_corpus.py` plus the harvested corpus produce no
   `reference_divergence` for a full campaign with the reference answering every
   case — because the check is then the IR lane against itself, so the honest
   substitute for the oracle has to exist first.
3. The IR lane carries the diagnostics the reference carries: the five-line
   `error[E003]` shape, the span, the `did you mean` suggestion. A lane that
   lowers correctly but reports worse is not a replacement.
4. `docs/backend_gaps.md` no longer needs "reference only" as a column value.

Until then the rule is: a behaviour lands in the reference first, the IR lane
follows, and a divergent case becomes a bug record rather than a silent
difference. `docs/skipped-items.md` is where a behaviour that only one path
implements is written down.
