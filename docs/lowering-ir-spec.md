# Lowering seam contract (spec)

This page defines what "the same language, several targets" means in practice,
and what a lane promises when it accepts a feature. It is the written form of
`api/lowering_adapter.py`; the code is the authority and this page must match
it, the way `docs/lowering-coverage.md` must match the seam table.

## 1. Terms

- **Reference tree**: the parsed AST (`compiler/core/parser.py`), before any
  lane desugars anything. A feature is "in the reference tree" when its node
  kind exists there — `OptionalChain`, `RecordUpdate`, `GuardBind`,
  `GuardCheck`, `UnitLiteral` today.
- **Surface**: one R1 feature plus the seam each lane promised for it.
- **Seam**: a substring a lane's emitted code must still contain when it lowers
  that feature. It is a tripwire, not a signature: it proves the lane still
  performs the lowering itself instead of quietly dropping the feature.
- **Erasure contract**: for features whose whole point is disappearing
  (`UnitLiteral` puts `10_ms` through as `10`), the contract is the absence
  of the marker (`10_ms` must not survive), and the seam list is empty.

## 2. The table

| Feature | Reference kind | Python seam | Rust seam |
| --- | --- | --- | --- |
| `OptionalChain` | `OptionalChain` | `_opt_chain(` | `Option::None => Option::None` |
| `RecordUpdate` | `RecordUpdate` | `_struct_with(` | `let mut _with_` |
| `GuardBind` | `GuardBind` | `_polyglot_guard_` | `let Some(` |
| `GuardCheck` | `GuardCheck` | `if not ` | `if !(` |
| `UnitLiteral` | `UnitLiteral` | *(erasure)* | *(erasure)* |

Adding a third lane means adding one key to every surface's `seams` and one
entry to `LANES`. It does not mean branching inside the diff.

## 3. What the checker guarantees

For each case file and each selected lane, `polyglot lowering diff` reports one
of four states per surface:

| State | Meaning |
| --- | --- |
| `match` | reference tree carries the feature and the lane output carries its seam (or, for erasure, the marker is gone). |
| `expected` | the seam is missing and the pair is not allowlisted: drift. |
| `skipped` | the surface does not apply to this case, or the lane was not selected. |
| `erased` | erasure contract holds. |

`expected` is the only state that may fail the build: by default it prints and
exits 0 so a report stays readable, and `--strict` turns it into a failure so
CI can gate on it. Nothing is ever silently downgraded from `expected` to
`skipped`.

An allowlist entry may accept a pair explicitly:

```toml
[[allow]]
feature = "OptionalChain"
lane = "rust"
status = "pending"          # ok | pending | blocked
issue = "…"                 # what is still missing
reason = "…"                # why it is acceptable for now
target = "…"                # when it should hold
```

Unknown feature, unknown lane, unknown status and a duplicated pair are
`ValueError`, not a warning. `blocked` is recorded but never accepted: a
blocked pair still reports `expected` so the gap stays visible.

## 4. Deliberate non-goals

- **No shared codegen.** The table pins what each lane does; taking lowering
  away from the lanes and running one shared emitter was considered and
  refused: a half takeover is a second interpreter, and a silent fallback is
  a comment. The lanes keep their own desugaring.
- **No implicit conversions in the contract.** A lane that changes its seam
  breaks one table, on purpose, so a reader sees it.
- **No claim about semantics.** A seam proves the lane still lowers the
  feature, not that the result behaves like the reference; behaviour lives in
  `tests/cases/` and the parity suites.

## 5. How the table stays honest

- `tests/test_lowering_diff.py` checks that every `reference_kind` really
  appears in the reference tree, so a renamed node breaks a test rather than
  passing on a stale marker.
- `tests/test_lowering_adapter.py` checks the table's shape (`LANES`,
  `versions()`, no lane missing from a surface).
- `tools/lowering_golden.py` snapshots the report per canonical case; a
  change to any seam shows up as a golden diff instead of a silent edit.
- `tools/lowering_coverage.py` regenerates `docs/lowering-coverage.md` from
  the same table and fails when the page and the table disagree.

## 6. Commands

```bash
polyglot lowering diff tests/cases/lowering/r1_surface.poly
polyglot lowering diff tests/cases/lowering/r1_surface.poly --json
polyglot lowering diff tests/cases/lowering/r1_surface.poly --lane rust --strict
polyglot lowering diff tests/cases/lowering/r1_surface.poly --allowlist lowering_allowlist.toml
make lowering-diff
make check-lowering
```

`make check-lowering` runs the five lowering test files, the whole-case
report, the golden comparison and the coverage check in one go.

## 7. Adding a feature

1. Add a `Surface` entry with the reference kind and a seam per lane.
2. Add a canonical case under `tests/cases/lowering/` that exercises it.
3. Refresh the snapshot: `tools/lowering_golden.py --update`.
4. Regenerate the coverage page: `tools/lowering_coverage.py`.
5. If a lane lags, add an allowlist entry with `status`, `issue`, `reason`
   and `target` instead of weakening the table.

## 8. The emitting half — `compiler/lowering`

The observer in `api/lowering.py` answers "what does the front end mean?" and
is read by nobody. The emitting half is a second, separate package,
`compiler/lowering/`, that three lanes *do* read:

| Piece | What it owns |
|-------|--------------|
| `ir.py` | One node per construct, total over the AST: an unknown node becomes `EUnsupported`/`SUnsupported`/`IUnsupported` carrying the AST class name, so a hole is reportable instead of invisible. |
| `types.py` | Every type fact a lane could need, computed once: `Expr.ty` and `Pat.ty` are filled for assignment values, match/range patterns, impl methods, top-level constants and `if` branches with a `Some`/`None` arm (`common()` merges `opt(unknown)` into `opt(T)`). A lane reads types; it never infers them. |
| `lower.py` | AST to IR, including the erasures the lanes agree on: a unit literal keeps its base value and drops its unit. |
| `driver.py` | `lower_text` (parse, lower, annotate), `emit` / `try_emit` by lane name, `gaps`, `capabilities`, `LANE_CLASSES`. |
| `codegen/base.py` | `Lane`, `Emitter`, `NotLowered(lane, node, detail, loc)` and the string/format helpers. `NotLowered` prints as `error[E002]`-shaped prose naming the lane, the node and the line. |

The lanes are peers, not fallbacks:

- `python_lane.py` reads like the reference backend, because it is checked
  against it: same stdout on every corpus case, `Vec`, `str`, `Result`, `?`,
  guards, chains, `with`, enums with payloads, defer/errdefer/catch/raise.
  `errdefer` there is function-scoped, as it is in the reference: the marker is
  emitted by the error handler and never in the statement suite, so it does not
  run on a clean exit, it runs once when the function leaves with an Err --
  through `?` or a written-out `return Err(..)` (`_pl_exit_err` raises the same
  propagation the handler owns) -- and a marker a nested block owns is inert,
  which is what the reference answers for it.
- `c99_lane.py` spells values it cannot hold in an expression as GNU statement
  expressions, uses a tagged struct for enums, typedef'd `_PlOpt_*`/`_PlRes_*`
  and a small `_PlVec_*` runtime, and refuses exceptions.
- `zig_lane.py` targets Zig 0.17, where `@cImport` and `std.fs.File` are gone:
  it declares `extern fn fwrite` for stdout, uses `_Vec(T)`/`_Res(T)` generics,
  `?T` with `orelse`, and labeled blocks for values.

A loop or an `if` in statement position is emitted as a statement, not wrapped
in `({ ... })`: gcc warns (`-Wsequence-point`) when a statement expression's
loop condition reads a variable its body writes, and the warning is right —
the value is thrown away anyway.

Refusal is the interface for a hole. `polyglot lowering emit x.poly --lane c99`
on a program with `raise`/`catch` exits 1 with `error[E002]: the c99 lane has no
lowering for IError at 1:1: exception needs the raise/catch path this lane
omits` and a note listing the remaining IR holes. Nothing is guessed, and no
lane silently degrades to another language.

`tests/test_shared_lowering.py` is the contract: every corpus case lowers with
`gaps == {}`; the Python lane matches the reference stdout (or the written
expectation for `defers`, which the reference rejects); the C99 and Zig lanes
compile with `-Wall -Werror` and match that same stdout; both refuse `defers`
by name. Toolchain-missing cases skip rather than fail.
