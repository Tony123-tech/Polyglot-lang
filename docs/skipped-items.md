# Skipped items from the 300-item plan

Items are removed from this table when they land; the table lists only work that would still be an architectural change.
Each entry names the item number, what was asked, and why it is not implemented.
An item is listed here only when the work would be an architectural change that
the surrounding code does not support; nothing here is a placeholder pretending
to work.

Every remaining row answers three questions: what was asked, what representation
is missing (not what effort is missing), and what has to exist first. The last
column names the SPEC section the promise lives in, or the precondition a
prerequisite has to satisfy before the row can move — a row without either does
not belong here.

| Item | Request | Why it is still open | SPEC / precondition |
| ---- | ------- | -------------------- | ------------------- |
| 23 | Language-level async timer primitives | The python lane has `sleep_ms` as a future (SPEC 8.23.24). The native lane carries `polyglot_sleep_ms` and a reactor, but no language surface maps the name, so a native build of a program using `sleep_ms` would call an undefined function. | SPEC 8.23.24; first step is a name-mapping table in the native front end, and that cannot be verified here without `cargo`. |
| 129 | `lint --fix` | Lint findings here are whole-program shapes (dead code, shadowing, unhygienic captures), not local token rewrites; a fixer would need to delete or rename declarations. | Precondition: a declaration-level rewrite with free-variable analysis, i.e. the same machinery as 130, plus the offset mapping named there (now landed, SPEC 10.308); still absent is the declaration-level rewrite. |
| 130 | `refactor --apply` | Apply needs a scope-aware splice plus free-variable renaming, the same gap the command's own help names; emitting a patch that compiles is the hard part, not detecting the pattern. | Precondition: a scope model that survives a splice, and an offset mapping from edited text back to the node it came from. The scope model now exists (`compiler/analysis/scope.py`), and so does the use list each binding carries (`scope.bindings()`), which is what a rename needs; the offset mapping also exists now (`compiler/analysis/spans.py`: `spans()`, `innermost_at()`, `binding_at_offset()`, SPEC 10.308). What is still missing is the splice itself: applying an edit to the text, reparsing, and re-running the scope walk to prove the rename stayed a single binding — the mapping says which node an offset belongs to, and says nothing about what the new text should say. |
| 147 | `debug --attach` | Attaching needs a live process protocol (pid, socket, ptrace or a cooperative hook); the debugger here runs in-process against a Python namespace and generated code carries no source lines, so there is no target to attach to. | Precondition: a source-line map from generated code back to `.poly` lines. |
| 148 | `repl --backend native` | The REPL compiles one line at a time against a live Python namespace; a native backend would have to rebuild and reload a shared library per line, and its diagnostics would then disagree with the scratchpad semantics. | Precondition: 147's line map, plus a reloadable translation unit. |
| 172 | `select!` over futures | The python lane runs the first arm to settle and cancels the rest. The native lane has no `select!` front end: its reactor polls futures but nothing parses an arm list, and its handlers would need the block form this reader refuses. | SPEC 8.23.24; precondition is a native `select!` reader, not a scheduler. |
| 174 | `spawn` returning a handle | Landed on the python lane: the handle is an asyncio task, awaits its value, and refuses to run with no loop. The native lane can enqueue a task on its reactor but has no language-level name for the handle. | SPEC 8.23.24; precondition is naming the reactor's task in the native front end. |
| 175 | `sleep` with timeout on async work | `sleep_ms(...).await` landed, and a timeout is expressible by racing a `sleep_ms` arm inside `select!`. There is no dedicated `timeout(duration, future)` helper on any lane. | SPEC 8.23.24; it is a library surface over `select!`, so 172 gates the native half. |
| 177 | `visualizer --export png` | No rasteriser is present and adding one (or shelling out to one) is outside the dependency-free server's contract. | Precondition: a rasteriser the project is willing to ship. |
| 178 | `visualizer --export svg` | The page renders live DOM, not a drawable scene; `graph --format svg` is the SVG export that exists. | Same as 177: the visualiser has no scene graph to serialise. |
| 179 | `visualizer --diff` | The diff view needs two programs loaded in one page; the server accepts one program per request today. | Precondition: a request shape that carries two modules. |
| 180 | `visualizer --explain` | The explainer text is available as `explain`; embedding it per node needs a diagnostic-to-node index the page does not build. | Precondition: stable node ids in the IR, shared by the explainer and the page. |
| 195 | `Deref` | Landed for the operator and for method lookup: `*value` calls the type's own `deref` after the owned runtime wrappers, and a name the receiver type does not declare is looked up on the `Target` (an index expression reads through the same step). Not modelled: deref coercion at a call site, where Rust would accept `&Wrapper` where `&Vec<i64>` is declared, and the refusal Rust makes for `*p` on a type with no `Deref` — that one returns the value and is recorded as a deliberate divergence. | SPEC 8.23.25 states both remaining limits. Coercion needs a site-by-site adjustment in the checker, not a codegen change. |
| 227 | `debug --break-on-panic` | Breakpoints are function-level and generated code has no source lines; a panic hook that stops the debugger would need a source-line map first. | Precondition: the line map of 147. |
| 228 | `debug --watch-locals` | The debugger inspects locals on request; watching needs a re-render loop tied to execution, which the in-process runner does not expose. | Precondition: a step callback from the runner (today it stops only at breakpoints). |
| 229 | `debug --trace-calls` | Function-call tracing needs instrumentation points in every backend. | Precondition: one hook the interpreter, c99 and zig lanes all honour. |
| 230 | `debug --profile` / `--record` | Profiling exists as `profile`; recording a session needs a trace format and a replay runner. | Precondition: a trace format; replay then rides on 229's hooks. |
| 242 | Async closures | Depends on 241 and the async model (SPEC 11.3). | Precondition: 241's suspended frame. |
| 243 | `.await` inside closures | The closure body has no suspended frame, and async closures (242) would have to exist before an `.await` inside one means anything. | Precondition: 242. |
| 245 | `impl Trait` async return | The opaque type would have to name a future, and the language has no future type until the frame in 241 exists. | Precondition: a named future type (241). |
| fuzz-1 | Integer overflow wraps at runtime | Every lane maps `i8..usize` onto a 64-bit integer, so a program that overflows a declared width wraps in the Python lane and panics in the Zig lane (`+` on `i64` is checked in safe builds). | Precondition: width-aware arithmetic in the shared IR — the IR carries the spelling but no width, so a lane cannot pick `+%` or a widening. |

## Audit, 2026-12-06

Every row was re-read against the tree rather than trusted: 24 rows, no duplicate
item number, no placeholder reason, and each reason names a missing
representation rather than a missing effort. Four rows (173, 175, 243, 245) only
said "same as" or "depends on", so they now name the gap themselves.

The claimed absences were spot-checked at the CLI: `lint` has no `--fix`,
`refactor` has no `--apply`, `debug` has no `--attach`, `--break-on-panic`,
`--watch-locals`, `--trace-calls`, `--profile` or `--record`, `test` has no
`--timeout` or `--parallel`, `visualizer` has no `--export`, `--diff` or
`--explain` (it does have `--theme`). `select!` is still refused at parse/check
time; `yield` now runs on c99, zig, python and wasm over the suspend-frame
plan. One row was inaccurate: `async fn -> Result<T, E>` (171) is
accepted by the parser and the checker, and both backends return an awaitable,
so the gap is the transfer of a `Result` out of the awaitable, not the
signature. The row's reason now says so. A misuse that the check cannot catch
(arithmetic on the awaitable) used to print a bare host `TypeError`; the CLI
now reports it as `E003` with an `await` hint, pinned by
`tests/test_diagnostic_contract.py`.

## Audit, 2026-12-22

Six rows left the table because the work they described landed, and one row's
reason was wrong rather than stale:

- 171 (`async fn -> Result<T, E>`) and 173 (`join!`) landed on the python lane and
  were already marked "Landed" — a landed row does not belong in a table of
  skipped work, so both are gone.
- 237 (`test --timeout`) and 238 (`test --parallel`) landed with the sharded
  child-process runner; the table's own header says a landed item leaves.
- fuzz-2 (`usize` cast of a negative value) landed: both the c99 and the zig lane
  now call a checked helper, refuse with the reference's sentence
  (`value -3 does not fit in usize (target width 64-bit)`) and exit 1, while the
  other integer casts still wrap as the reference wraps them. Pinned by
  `tests/test_cast_parity.py`.
- fuzz-4 (`#[extend]` on a type that is not a struct) landed, and its reason was
  factually wrong. `#[extend] impl Colour` and `#[extend] impl i64` run on the
  reference (`1` and `6`) — it does **not** reject them — so the gap was in the
  lanes, not in the reference: c99 spelled an enum receiver
  `Pl_Colour::Red_name` and both lanes refused a scalar owner outright. Both
  lanes now file methods under one key per owner (`Pl_Colour_name`,
  `Pl_i64_double`), take `self` by the owner's own type, and agree with the
  reference on struct, enum and scalar targets. Pinned by
  `tests/test_extend_targets.py`.

Two rows gained a SPEC reference and an explicit precondition (195, 172/174),
because "not modelled" without the section that says so, or "still open"
without what has to exist first, is a note rather than a reason.

The same audit re-checked the awaitable path end to end: printing an awaitable
used to print `<coroutine object work at 0x...>`, and every misuse left the
coroutine unreferenced, so the interpreter printed a `RuntimeWarning` after the
diagnostic. Printing is now the same `E003` as arithmetic, and the CLI closes
the awaitables on the failing traceback so one mistake produces one block.

## Audit, 2026-12-23

The conversion family (`int()`, `float()`) is the new 2.4.16 clause, so two of
the rows below it moved rather than being re-worded:

- fuzz-3 keeps its id and its owner, but its user-level shape is gone: `int()`
  of an `Option` or a `Result` is now an `E003` above the lanes, so a checked
  program cannot reach the reference's `int()` at all. What remains is the
  translator's own coercion, which is a hardening task, and the row says so.
- fuzz-5 (`int("42")` / `float("2.5")`) never stayed in this table: the helper
  landed the next commit. c99 parses with `strtoll` / `strtod`, zig with
  `std.fmt.parseInt` / `parseFloat`, both trim space, demand a digit, refuse
  trailing text and print the reference's own sentence, and the reference's
  magnitudes now print the same spelled decimal on every lane. SPEC 2.4.17
  states it.

The fuzz funnel changed with it: `evaluate` now applies the same type check
`run` and `check` share before it compares anything, so a program the CLI
refuses is `refused_by_front_end` rather than a `reference_divergence`. That is
what turned `0d96349493cf` from a bug into agreement.

## Audit, 2026-12-23 (second pass)

The four items the last batch named are closed or narrowed, so the table moved
rather than being annotated:

- fuzz-3 left the table. Its remaining half was the translator's own `int()` on
  a value the checker leaves untyped; that call now goes through
  `_runtime_convert`, which names the value's type and carries the call site
  instead of letting CPython raise `TypeError: int() argument must be a
  string...`. With the user-level shape already `E003` above the lanes
  (SPEC 2.4.16), nothing on the row is still open. Pinned by
  `tests/test_conversion_diagnostics.py`.
- 195 narrowed: auto-deref of method calls landed (`tests/test_tier3_deref.py`),
  index expressions included, so the row now lists only coercion at a call site
  and the no-`Deref` divergence the slice deliberately keeps.
- The G-12 shape (`for v in vec`) left `docs/backend_gaps.md` instead of being
  re-worded there: it was never the `for` statement. zig typed an unannotated
  `vec![...]` as an `i64`, and c99 refused `Vec::new()`; both lanes now run the
  program the reference runs.
- The claimed absences were re-checked at the CLI for this pass: `debug` has no
  `--attach`, `--break-on-panic`, `--watch-locals`, `--trace-calls`, `--profile`
  or `--record`; `visualizer` has no `--export`, `--diff` or `--explain`;
  `lint` has no `--fix`; `refactor` has no `--apply`; `repl` has no
  `--backend native`. Every row above still names a missing representation
  rather than missing effort.
- 130 re-checked after the identifier pass: the missing half is no longer the
  scope model. `compiler/analysis/scope.py` builds scopes per declaration, per
  block, and per arm, and `tools/name_resolution.py` resolves whole programs
  with host names supplied by the translator. An `--apply` splice still has no
  way to say "this text range came from that node", so the row stays; its
  precondition now names that mapping instead of the model.

## Audit, 2026-12-23 (third pass)

One row's precondition was met and the row still stays, for a narrower reason:

- 130: the offset mapping now exists. `compiler/analysis/spans.py` answers
  "which node is this text offset on" (`innermost_at()`), "which names enclose
  it" (`chain_at()`) and "which binding owns it" (`binding_at_offset()`), keyed
  on the *name's* extent rather than a declaration's span (SPEC 10.308). The
  language server already relies on it. What `--apply` still lacks is not
  locality but the edit itself: a splice has to rewrite text, reparse, and
  re-run the scope walk to prove the rename stayed one binding — the map says
  where to cut, not what the new text should say. The row now says exactly that.
- 129 inherits the same position, since its fixer was waiting on 130's mapping.
