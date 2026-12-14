# Round 1 sub-batch — design specs (R1-1 … R1-5)

Status: landed. The five documents began as a design contract; the
implementation notes at the end of this page record what shipped and where it
deviates from the first draft. The normative surface is SPECIFICATION section
14, and the per-backend matrix is `docs/backend-matrix.md`.

Round 1 is the high-priority slice of the cross-language ergonomics batch. It
was chosen because each item is front-end first, needs no new runtime, and
does not collide with the E009 ownership model or the two-backend parity rule
(SPEC 1.2, 1.7).

## The five slices

| id | feature | new codes | backend reach | risk |
|----|---------|-----------|---------------|------|
| R1-1 | `guard` + optional chaining `?.` | E014 | python, rust, c99, zig, wasm, jit | low |
| R1-2 | trailing block + Enumerable methods + `&.m` | E015 | python + rust first, others staged | medium |
| R1-3 | `with` update expression + extension methods | E016 | python + rust first | medium |
| R1-4 | units of measure | E017 | all (erased at codegen) | medium |
| R1-5 | did-you-mean hints | none (hint only) | all (compiler side) | low |

## Ordering and dependencies

```
R1-5  (independent, touches every diagnostic site — land it last so the
       hint hook sees every new code path introduced by R1-1 … R1-4)
R1-1  (independent)
R1-4  (independent, but its literal suffix rule reuses the lexer work from
       R1-2's `&.` operator table edit)
R1-2  (independent)
R1-3  (independent of R1-2 in grammar, but shares the "postfix operator
       after a complete expression" parser seam; land after R1-2 so the seam
       is written once)
```

Landing order: R1-1, R1-2, R1-3, R1-4, R1-5.

## Shared conventions for every slice

1. **One commit per slice.** The batch pushes only after `make check` and
   `make test` are green; the baseline numbers in README.md and SPEC 12.1
   stay equal (tools/check_docs_sync.py).
2. **Gates:** `make check` = `format-check lint docs-sync cross-consistency
   lint-errors skip-check`; plus `make test`. A slice that cannot keep the
   slow lane green records an explicit skip in tools/expected-skips.json
   rather than silently weakening a test.
3. **Parity first, then width.** Python and the Rust/PyO3 native backend are
   the two backends SPEC 1.2 names. Every slice must be green on both before
   it is offered to c99, zig, wasm or jit. Backends that cannot lower a
   construct refuse it *by name* with `E003` (translation error), never by
   silently doing something else (SPEC 1.7).
4. **No silent platform difference.** Anything that ends up unequal between
   backends is written into SPEC section 8 and indexed from section 10.
5. **Error codes are a shared surface.** E001–E013 are taken
   (`i18n/en.yaml`, `docs/error-codes.md`). E014–E018 were verified unused
   across the tree and are reserved here, one per slice. A code is only
   added together with all eight catalogs (`i18n/{en,es,hi,ja,ru,yue,zh-Hans,zh-Hant}.yaml`,
   keys `code.E0xx.title`, `code.E0xx.meaning`, `code.E0xx.tip`, `plain.E0xx`)
   and with a `polyglot explain E0xx` entry, because `make lint-errors`
   checks catalog completeness.
6. **Comment and doc language is English.** Source comments, spec text and
   commit messages stay English; user-facing diagnostic *strings* come from
   the catalogs, which already include Traditional Chinese and Cantonese.

## Lexer budget

Every slice that adds a token touches `compiler/core/lexer.py`:

- `KEYWORDS` (dict at line ~200) and the `TokenType` enum,
- `OPERATORS` (list at line ~250, sorted longest-first).

R1-1 adds `guard` (keyword) and `?.` / `?[` (operators). R1-2 adds nothing to
`KEYWORDS` but adds `&.`. R1-3 adds `with`. R1-4 adds no token: unit suffixes
are lexed as `NUM` + `_` + identifier. R1-5 adds nothing.

Keyword additions are breaking for identifiers. Before landing each keyword,
run the migration probe (`grep -rn "\bguard\b" examples/ tests/ stdlib/
benchmarks/ docs/`) and record the result in the slice. If a probe finds a
live use as an identifier, the keyword becomes contextual instead of hard.

## SPEC numbering proposal

Round 1 does not edit SPECIFICATION.md clause-by-clause while it is still
design. At landing time the five features become one new top-level section so
the existing 0–12 numbering stays stable:

```
14. Ergonomic surface (Round 1)
  14.1  guard
  14.2  optional chaining
  14.3  trailing block
  14.4  Enumerable collection surface
  14.5  method reference
  14.6  with update expression
  14.7  extension methods
  14.8  units of measure
  14.9  did-you-mean hints
```

Each design doc below names the clauses it will contribute and the
limitations that must be indexed from section 10.

## What this batch deliberately does not do

- No async changes (still Experimental, SPEC 10.2).
- No GC or arena work; E009 stays the only ownership authority.
- No macro/`consteval`/`comptime` interaction; those belong to the next batch
  and would change evaluation order in ways R1 does not need.
- No new trait-resolution rules; R1-3 extension dispatch is a call-site
  rewrite, not a change to `impl` search order.

## Implementation notes (2026-12-09)

Status: landed on both tier-1 lanes. The section number moved to 14, because
`SPECIFICATION.md` section 13 already holds the JIT/WASM/hard-frame contract.

Deliberate deviations from the first draft, each recorded where it belongs:

- `sort` is not part of the new surface. It already existed as an in-place
  mutation, and its copy spelling is `to_sorted`; claiming the name would have
  changed existing programs. Seven methods were added, not eight.
- `interleave` ends when the shorter input ends, so `[1, 2, 3]` interleaved with
  `[9]` is `[1, 9, 2, 3]`.
- `unit NAME = 0.001_s;` names the base with the suffix form; `unit NAME = 0.001 s;`
  also parses. A literal carries its unit as `1.0_m`, with no space, so `10_000`
  keeps its digit separator.
- `?[i]` is python-lane only in Round 1: `Vec::get` returns `&T`, so the native
  lane would need a clone decision. It refuses by name (E003).
- `guard`, `with` and `unit` became soft keywords. A hard keyword would have
  broken existing programs such as `pub fn unit()`.
- `guard` keeps the `else` keyword instead of letting the block follow the
  condition directly, so a `guard` block never reads like the body of a
  neighbouring `if`.


## Where the batch stands (2026-12)

| Slice | Python lane | Native lane | Other lanes | Bound that stays |
| --- | --- | --- | --- | --- |
| R1-1 `guard` / `?.` | landed; `?[i]` and `Option`-returning hops unwrap | `guard` landed; field/call steps landed; `?[i]` and `Option`-returning hops are E007 | E003 by name | a plain `.` after `?` names an `Option` member only; `o?.x with {..}` is E016 |
| R1-2 trailing block / Enumerable / `&.m` | landed | trailing block and `&.m` landed; seven Enumerable methods E007 | E003 by name | `sort` keeps its in-place meaning; copy spelling stays `to_sorted` |
| R1-3 `with` / `#[extend]` | landed | landed | E003 by name | `with` needs a declared struct base; two extensions for one method are E016 |
| R1-4 units | landed, erased | landed, erased | erased after check | explicit `as` only; no implicit rescaling; `usize`/non-`i64` integers are out |
| R1-5 did-you-mean | landed for identifier, keyword, type, field, method, `Option` member, unit | shared engine | shared engine | module-path segments and unimported symbols stay out of scope |

Two crossings were found after the first landing and are now fixed: a chain
result is not a struct, so `with` on it is E016 rather than a run-time
`_Option has no field`; and an `#[extend]` method is now a valid `?.` call step
because the chain carries the lowering helper instead of asking the wrapper
for an attribute. Both are pinned in
`tests/test_r1_guard_optional_chain.py`; the bug records are
`with-on-optional-chain` and `extend-method-on-optional-chain` in `NOTES.md`.

The one open backend gap is `zig-lane-refuses-late`: the seven Enumerable
methods are not refused by name on the zig lane, so `zig build-lib` reports the
failure instead of `E003`. It is recorded as an open bug record and marked open
in `docs/backend-matrix.md`, not claimed as landed.
