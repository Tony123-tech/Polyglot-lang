# Skipped items from the 300-item plan

Items are removed from this table when they land; the table lists only work that would still be an architectural change.
Each entry names the item number, what was asked, and why it is not implemented.
An item is listed here only when the work would be an architectural change that
the surrounding code does not support; nothing here is a placeholder pretending
to work.

| Item | Request | Reason |
| ---- | ------- | ------ |
| 23 | Language-level async timer primitives | The python lane has `sleep_ms` as a future (SPEC 8.23.24). The native lane carries `polyglot_sleep_ms` and a reactor, but no language surface maps the name, so a native build of a program using `sleep_ms` would call an undefined function; wiring it is unverifiable here without `cargo`. |
| 129 | `lint --fix` | Lint findings here are whole-program shapes (dead code, shadowing, unhygienic captures), not local token rewrites; a fixer would need to delete or rename declarations, which is a refactor with free-variable analysis. |
| 130 | `refactor --apply` | Apply needs a scope-aware splice plus free-variable renaming, the same gap the command's own help names; emitting a patch that compiles is the hard part, not detecting the pattern. |
| 147 | `debug --attach` | Attaching needs a live process protocol (pid, socket, ptrace or a cooperative hook); the debugger here runs in-process against a Python namespace and generated code carries no source lines, so there is no target to attach to. |
| 148 | `repl --backend native` | The REPL compiles one line at a time against a live Python namespace; a native backend would have to rebuild and reload a shared library per line, and its diagnostics would then disagree with the scratchpad semantics. |
| 171 | `async fn -> Result<T, E>` | Landed: the python lane transfers the `Result` out of the awaitable, so `f().await?` chains (SPEC 8.23.24, `tests/test_tier3_async_drivers.py`). Still refused: none of the other lanes has an awaitable to transfer it from. |
| 172 | `select!` over futures | The python lane runs the first arm to settle and cancels the rest (SPEC 8.23.24). Not on the native lane: its reactor polls futures but has no `select!` front end, and handlers there would need the block form this reader refuses. |
| 173 | `join!` over futures | Landed on the python lane (`gather` on one private loop). Not on the native lane, whose enqueue path is internal. |
| 174 | `spawn` returning a handle | Landed on the python lane: the handle is an asyncio task, awaits its value, and refuses to run with no loop. The native lane can enqueue a task on its reactor but has no name for it. |
| 175 | `sleep` with timeout on async work | `sleep_ms(...).await` landed, and a timeout is now expressible by racing a `sleep_ms` arm inside `select!`. There is no dedicated `timeout(duration, future)` helper on any lane. |
| 177 | `visualizer --export png` | No rasteriser is present and adding one (or shelling out to one) is outside the dependency-free server's contract. |
| 178 | `visualizer --export svg` | The page renders live DOM, not a drawable scene; `graph --format svg` is the SVG export that exists. |
| 179 | `visualizer --diff` | The diff view needs two programs loaded in one page; the server accepts one program per request today. |
| 180 | `visualizer --explain` | The explainer text is available as `explain`; embedding it per node needs a diagnostic-to-node index the page does not build. |
| 195 | `Deref` | Landed for the operator: `*value` calls the type's own `deref` after the owned runtime wrappers (SPEC 8.23.25). Not modelled: auto-deref of method calls (`w.len()` where `Wrapper: Deref<Target = Vec<_>>`), deref coercion at call sites, and the refusal Rust makes for `*p` on a type with no `Deref` — that one returns the value and is recorded as a deliberate divergence. |
| 227 | `debug --break-on-panic` | Breakpoints are function-level and generated code has no source lines; a panic hook that stops the debugger would need a source-line map first. |
| 228 | `debug --watch-locals` | The debugger inspects locals on request; watching needs a re-render loop tied to execution, which the in-process runner does not expose. |
| 229 | `debug --trace-calls` | Function-call tracing needs instrumentation points in every backend. |
| 230 | `debug --profile` / `--record` | Profiling exists as `profile`; recording a session needs a trace format and a replay runner. |
| 237 | `test --timeout` | Landed: the cases run in killable child processes and a shard that misses the deadline is killed with its process group and reported as a timeout (SPEC 8.23.26). `--parallel` shares the mechanism. |
| 238 | `test --parallel` | Landed: the cases are sharded across child processes and the merged output matches a serial run, including failure order (SPEC 8.23.26). |
| 242 | Async closures | Depends on 241 and the async model (SPEC 11.3). |
| 243 | `.await` inside closures | The closure body has no suspended frame, and async closures (242) would have to exist before an `.await` inside one means anything. |
| 245 | `impl Trait` async return | The opaque type would have to name a future, and the language has no future type until the frame in 241 exists. |
| fuzz-1 | Integer overflow wraps at runtime | Every lane maps `i8..usize` onto a 64-bit integer, so a program that overflows a declared width wraps in the Python lane and panics in the Zig lane (`+` on `i64` is checked in safe builds). Fixing it needs width-aware arithmetic in the shared IR: the IR carries the spelling but no width, so a lane cannot pick `+%` or a widening. |
| fuzz-2 | `usize` cast of a negative value | `-3 as usize` is rejected by the reference at run time (range check) while the lanes emit `int(-3)` and continues. The cast helper exists in the reference runtime, not in the shared IR, so agreeing means moving the range check into a lane-independent helper. |
| fuzz-3 | Reference-side crash on `int(None)` | `reference_divergence 9e73128963db`: the reference translator computes `int()` of a `None` while settling a `let` type and raises `TypeError`. The lane prints the program's own output, so this is a defect in the reference, not a lane gap, and is recorded in `bugs.md` rather than fixed here. |
| fuzz-4 | `#[extend]` on a type that is not a struct | Two extend blocks are now rejected above the lanes (E016), but the reference also rejects an extend whose target is an enum or a scalar; the lowering check only compares method names per owner, so those programs still reach a lane. |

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
