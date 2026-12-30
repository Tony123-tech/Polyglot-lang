# Long fuzz campaign summary

Date: 2026-12-30

## Campaign
- Backend: in-house generator (Grammarinator unavailable in this environment).
- Run: multiple rounds via `tools/fuzz_loop.py` and `tools/fast_fuzz.py`, with
  `--keep-going`, `--bias-for-missing-coverage`, `--minimize`, C99 and Zig
  lanes sampled every 5th agreeing case, bytecode lane sampled every 5th case.
- Corpus: corner cases merged into persistent corpus; deduplicated by semantic
  fingerprint; invalid/unparseable seeds pruned.

## Coverage
- Main lanes: 170 / 205 labels reached (82.9%).
- Bytecode lane: 21 / 51 labels reached (41.2%).
- Missing labels: 35 (mostly Zig/C99 codegen labels plus `ir:IUnion`, which is
  unreachable by construction because the Python lane refuses C-style unions).

## Suspects triaged
- `lane_refuses` bfe2e57f5242: C-style union refused by the Python lane.
  Classification: expected lane refusal (not a bug). Already recorded in
  `SEED_LANE_REFUSALS`.
- `stdout_mismatch` ea1b1133c917: defer running on error exit. Classification:
  known defer semantics (covered by `SEED_KNOWN_DEFECTS` history; no new
  parity bug). No change to oracle parity semantics.

## New bugs
- None confirmed. No new real parity bugs found.

## SEED_LABEL_CASES / SEED_KNOWN_DEFECTS
- Added `defers` to `SEED_LABEL_CASES` for `ir:ERaise`, `ir:IError`,
  `ir:SCatch`, `ir:SDefer`.
- `SEED_KNOWN_DEFECTS` remains empty; no seed currently pins a wrong answer.
- `SEED_LANE_REFUSALS` unchanged (`union_item` -> `ir:IUnion`).

## Corpus changes
- Merged `tests/cases/bug` (corner cases) into `build/fuzz/corpus`.
- Deduplicated by semantic fingerprint (`fuzz_artifacts.semantic_fingerprint`).
- Pruned invalid/unparseable seeds.
- Added fuzz seeds for narrow integers, f32/f64, and char constructs.

## Follow-up: the fingerprint kept literal whitespace

The first `semantic_fingerprint` normalised whitespace over the finished text,
which flattened the inside of every literal as well: a seed printing `"a  b"`
and one printing `"a b"` produced the same fingerprint, and `prune_duplicates`
deleted one of them. The normalisation now stops at the quote
(`_collapse_outside_literals`), and four tests pin the behaviour: layout and
comments collapse to one seed, `"a  b"` and `"a b"` stay two, `'\n'` and `' n'`
stay two, and a `//` inside a string is data rather than a comment.
