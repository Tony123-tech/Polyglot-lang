# Architecture boundaries

The audit's first recommendation is to keep experimental framework code from
growing into the core compiler. This file states where the line is today, how
to tell when a change crosses it, and the order in which a real split would
happen. It is a boundary document, not a refactor: no module physically moves
until the criteria below are met.

## Diagram

```mermaid
flowchart LR
  Source[.poly source] --> Core[compiler/core: lexer, parser, AST]
  Core --> Analysis[compiler/analysis: checks]
  Analysis --> Python[backends/python]
  Analysis --> Native[backends/rust]
  Analysis --> C99[backends/c99]
  Analysis --> Zig[zig]
  Analysis --> WASM[backends/wasm]
  Analysis --> JIT[backends/jit]
  Python --> CLI[api/cli.py]
  Native --> CLI
  C99 --> CLI
  Zig --> CLI
  WASM --> CLI
  JIT --> CLI
```

## What is core

Core is everything a program's meaning depends on, in the order the compiler
runs it:

| Stage | Modules | Rule |
| --- | --- | --- |
| Lexing and parsing | `compiler/core/lexer.py`, `parser.py`, `ast_nodes.py` | No backend may re-parse or reinterpret syntax. |
| Shared analysis | `compiler/units.py`, `compiler/core/divergence.py`, `suggest.py`, move checking, termination, traits, monomorphisation | Runs before any lowering, so every backend sees the same verdict and the same code. |
| Lowering | `backends/python/translator.py`, `backends/rust/codegen.py` | Owns its target's spelling, never the language's rules. |
| Diagnostics | `backends/errors.py`, `i18n/*.yaml`, `api/cli.py` explainers | One code, one meaning, one place. |

The core contract is the one in SPEC 1.7: the same source produces the same
answer and the same diagnostic on every backend, or a backend refuses the
construct by name.

## What is peripheral

These are experiments that happen to live in the same repository. They are
allowed to be incomplete, and they must not be able to make a core gate fail:

- the cluster and split-brain model
- DST and chaos injection
- hot patching and its runtime
- symbol verification
- the AArch64 JIT lane
- benchmark and fuzz harnesses

A peripheral feature is acceptable when it is **additive**: it reads core
structures and emits its own artifacts, and a core test passes whether or not
that feature exists. It is a defect when core code grows a branch whose only
purpose is to serve one experiment.

## How to tell a change crossed the line

Ask these in order. Any "yes" means the change belongs behind an interface, not
inline in the core path:

1. Does `compiler/core/*` or `compiler/*` need to import anything from a
   peripheral module?
2. Does a core gate (`make check`, the fast suite) need an optional tool to
   pass?
3. Does a lowering path have a branch keyed on a feature flag of an experiment?
4. Does a diagnostic exist only because one experiment can produce that state?

## Split order, when it happens

1. **Extract the seam, do not move files.** Give each peripheral feature an
   entry point (one module or one CLI subcommand) and make the core call it
   through that entry point only. Cheap, reversible, and it makes the next step
   mechanical.
2. **Separate the test lanes.** Fast suite = core only, no optional tools. Each
   peripheral feature gets its own marker and its own job, so a broken
   experiment cannot hide a core regression and vice versa.
3. **Move directories.** Only after 1 and 2, and only with the import graph
   already one-directional. A move is a rename plus a lockfile change; if it
   needs behavioural edits, the seam was not finished.
4. **Freeze the public surface.** Record what a peripheral module may consume
   from core, and treat anything outside that list as a breaking change.

## Current status

Step 1 of the split order is done for imports: `tools/boundaries.py` walks
`compiler/` and `backends/`, parses every file, and fails when an absolute
import names a peripheral path. `make boundaries` runs it as the third step of
`make check`, and it writes `build/reports/boundaries.json`.

It found seven edges on its first run, and each is now a seam in
`tools/boundary-seams.json` with the reason it is allowed:

- `compiler/framework_manifest.py` imports the rollout tables of four lanes
  (`diagnostics`, `runtime.concurrency`, `runtime.hotpatch`, `zig`). The module
  renders an index of every batch; it is imported by no lowering path, and a
  missing lane would only shorten the report.
- `compiler/termination/framework.py` imports `security.sandbox` for the
  deterministic fuel meter, the only bound on evaluating a loop body.
- `backends/auto.py` and `backends/registry.py` import `zig.backend`. The lane
  chooser owns the decision that saturating operators go to Zig, and the
  registry imports it inside the `name == "zig"` branch.

A seam needs a reason, an entry with no reason aborts the run, and an entry
that matches no import is reported — the list cannot grow into a blanket
permission nobody re-reads. `runtime.diagnostics` and `runtime.feature_gates`
are core seams, not peripheral ones: every stage raises the same error type and
asks the same gate, so they are not edges.

What the rule does not cover yet: a lowering path branching on an experiment's
feature flag, which is question 3 in the list above. That one needs a check on
behaviour rather than on imports, and no such check exists.

## Borrow checker status

The shared ownership/borrow pass (`compiler/analysis`/`backends/borrow_checker.py`)
now checks: use-after-move, double drop, borrow-vs-move, partial moves out of
struct fields, reborrow of `&mut`, shared-vs-mutable conflicts, nested field
borrows, NLL last-use, branch-merged borrows, loop-carried borrows, borrow
passed to/returned from/stored in functions and structs, explicit and elided
lifetimes, lifetime mismatch, and dangling references to locals. Every rejection
raises `E009` with borrow and use spans plus a fix hint.

Still refused (not modelled): interior mutability (`Cell`/`RefCell`/`UnsafeCell`
are runtime rules, see SPEC 10.46/10.55), Send/Sync and thread boundaries
(textual check in async pass), higher-ranked lifetimes, and aliasing of two
references to one value (no `E0499`-style exclusivity). These stay out of scope
by SPEC and are not silently accepted as sound.
