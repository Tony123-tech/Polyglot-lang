# Changelog

## Unreleased

### Breaking Changes

- No breaking language changes.

### Migration Guide

- Existing commands keep their flags. New flags are additive.
- `polyglot version` and `polyglot self-update` are new helper commands.

### Added

- SARIF 2.1.0 output, baselines, ignore rules, `reproduce`, and diagnostic
  statistics.
- New CLI helpers: `init`, `clean`, `shell-completions`, `man`, `self-update`
  and `version`.
- Generated stdlib docs under `docs/stdlib/` and per-code error docs.
- 100 new stdlib helpers across `math`, `str_utils`, and `algo` (numeric,
  string, sequence, bitwise, trig, conversion). Documented in `docs/stdlib.md`.
- More docs, release workflows, SBOM and signing workflow steps.

The fuzzer measures and reaches more, and costs less per case:

- Coverage can credit `zig:*` labels: they join the denominator only when zig
  is asked for, and the hit snapshot is taken after the differential pass.
  A zig link that fails on the host's `stdout`/`stderr` spelling is a status
  (`runtime seam not linked`), not a `zig_build` bug.
- `--differential-every N` samples the zig build on its own cadence, cheaper
  than `--diff-every`, which still runs zig and C at `-O2`.
- `--target @uncovered` and `--target @pending` spend a run on labels the
  store has never reached, or on labels the compiler moved under.
- `--audit-allow` reports stale excuses: unknown kinds, features no seed has,
  dead fingerprints, missing reasons, overbroad entries and expired dates.
- Deep C builds are cached under `build/fuzz/ccache`, keyed by emitted C and
  flags, so replays, minimization and resumed runs skip `cc`.
- The minimizer removes line chunks (largest first, then halve), splits a
  line that holds several statements, and replaces an expression with a
  literal, instead of only deleting whole lines and shrinking numbers.
- The mutation table gains `add_impl`, `add_while_let`, `add_iterator` and
  `add_enum_match`, and the template window also draws on `examples/` and
  `stdlib/` programs the front end accepts.


The C lane prints a bool as a word:

- `println!("{}", true)` emitted `printf("%d\n", true)` and printed `1`, while
  the reference printed `true`. The deep fuzz mode found it (`c99_mismatch`,
  seed `display-normalises-a-bool`); the fix is `%s` over a ternary, so both
  lanes agree on what a program prints. Pinned by
  `test_a_bool_prints_as_a_word_on_the_c_lane`.

A rename that proves itself, and completion that knows the locals:

- `polyglot refactor --rename OLD=NEW --at LINE:COLUMN` renames one binding —
  a local, parameter, catch name or type parameter — from the scope walk's use
  list, so a same-spelling local in another function is untouched and a string
  literal is never a candidate. After splicing it re-parses and re-walks the
  result, and writes only if the binding signature is the old one with exactly
  one name replaced; four cases are refused by name (an `item`, a name already
  bound in that scope, a position the walk does not bind, a non-identifier).
  `--apply` writes; without it the edits are printed and nothing changes.
- language-server completion now offers the enclosing function's locals,
  parameters and type parameters first, with `local: i64`-style detail and
  filtered to declarations above the cursor, before module symbols and
  snippets. One stated limit: scopes do not record line extents, so a `let`
  whose block has closed can still be offered.

The bundled standard library grew by about fifty helpers:

- `std:math` adds float min/max/clamp, sign and parity checks, `factorial`,
  `fibonacci`, power-of-two helpers, floor division and remainder, and
  `isqrt`. Fallible cases return `Option`.
- `std:str_utils` adds character counts, ASCII/digit/letter tests,
  character-indexed search, truncation, word splitting, centring and prefix
  removal. Search counts characters, not bytes.
- `std:algo` adds merging of sorted vectors, lower/upper bounds, right
  rotation, take/drop, mean, even counts, sum of squares, partitioning,
  order-preserving dedup and index-of-extreme.
- `std:collections` adds `MapI64`, an insertion-ordered i64 map, and extends
  `Counter` with `add_many`, `remove`, `values` and `merge`.
- `docs/stdlib.md` lists the modules and the new names. Both backends run the
  new helpers; `tests/test_stdlib.py` checks them.

Hover answers "what type is this, and where did it come from":

- `compiler/analysis/spans.py` is the one place an offset becomes a position and
  a node: `offset_of()`/`position_of()` (characters, not bytes), `spans()`,
  `innermost_at()`, `chain_at()`, and `binding_at_offset()`. The last one matches
  the *name's* extent, not the declaration node's span — a function's span runs
  to its closing brace, so span containment alone answered the function for a
  cursor on a local.
- `Binding` now carries the declared type (`let x: i64`, a parameter's `ty`) and
  the scope it belongs to carries the enclosing function's name. Hover on a local
  states `let x: i64`, the binder kind, the function and the declaration line; an
  unannotated `let x = 1;` says `no type annotation; the type is whatever codegen
  infers` instead of guessing. A multi-name pattern drops the annotation, because
  `let (a, b): (i64, i64)` types the tuple, not `a`.
- `definition`, `references`, `rename` and hover all locate their binding by
  character offset now, so a line holding a character outside the BMP no longer
  risks a column/UTF-16 mismatch.

The C lane refuses a loop used as a value:

- `let x = for i in 0..3 { i };` (and `while`/`while let`/`loop` in that
  position) used to emit `void x = ({ ... })`, which no C compiler accepts. The
  reference types a loop as `()`, so the program is already `E003` there; the c99
  lane now refuses with `a loop used as a value` and names the binding, instead
  of handing invalid C to `cc`.

Navigation answers "which `x`" instead of "some `x`":

- `compiler/analysis/scope.py` keeps one `Binding` per binder and, for each, the
  identifiers that resolve to it. A shadowed name is two bindings with disjoint
  use lists, not one name used twice. `bindings()` returns them and
  `binding_at(line, column)` answers a 1-based position.
- the language server uses it: `definition` on a local variable now finds its
  `let` (it used to work for module declarations only), `references` lists the
  clicked binding's uses, and `rename` rewrites only that binding instead of
  every identifier of the same spelling in the file. `referencesProvider` is
  advertised. A function or type still renames lexically, because a `Path`
  segment (`pkg::name`) is not a use the scope walk reads.

Nine skipped rows landed, and three were narrowed to the half that is open:

- `polyglot lint --fix` deletes an unused `let` whose initialiser is literals
  only and inserts `#[inline]` for a hint. It refuses an initialiser that names
  a value or calls a function, refuses shadowing and uncalled functions, and
  writes only after the edited file checks.
- `polyglot refactor --apply` extracts a repeated block into one function and
  replaces every occurrence with a call. The block must declare every name it
  uses (strings and comments are stripped before the scan), must not jump out,
  must be one statement per line, and must be the same text at every
  occurrence. The language server's own document check gates the write, and
  loop-to-for stays a suggestion.
- the extract check no longer reads text inside a string literal as a name, and
  it knows the builtin call forms, so `print("same")` no longer counts as a
  free variable `same`.
- `polyglot visualizer --export svg FILE` writes a static tree drawing with a
  240-node cap; `--diff BEFORE AFTER` writes the AST diff page for two programs;
  `--explain FILE` pairs each diagnostic with the nodes on its line. All three
  are dependency-free files and name the program they did not run.
- `timeout(ms, future)` joins the async drivers on the python lane: `Ok(value)`
  inside the budget, `Err("timed out after N ms")` on expiry, the losing future
  cancelled, and a settled value refused by name.
- `debug` gains `--break-on-panic`, `--watch-locals`, `--trace-calls`,
  `--profile`, `--record FILE` and `--replay FILE`; a session can be recorded
  as JSONL and rendered later without running the program.
- `repl --backend native` rebuilds one Rust translation unit per line and
  prints a bare expression's value.
- the native lane maps `sleep_ms` to `polyglot_sleep_ms`, so an exported async
  function can await a timer instead of calling an undefined name. The rest of
  the driver surface (`block_on`, `spawn`, `select!`) still needs an internal
  plain-Rust future and is not claimed.
- the python backend stamps each generated declaration with the `.poly` line
  it came from and exposes the mapping as `last_source_map`. A debugger stop, a
  traced line and a runtime failure now name the source line, not the generated
  module's line 1. `debug --attach` still stays in the skip table, because a
  process protocol is what it lacks now.

A replay can now change a bug's row, and a seed is one line however often it is
harvested:

- harvested seeds are keyed by content hash (`source_digest`, the same hash the
  corpus uses to drop duplicates), so a program kept in three batches is one
  entry with the batch it first arrived in, instead of a count that grows when
  the same seed comes back. `history schema` 3; a page written by schema 2 is
  read, its count kept as `plus N counted by an older page`, and upgraded on the
  next save.
- `tools/fuzz.py --replay DIR --update-report` re-runs the kept cases and folds
  the verdict into the campaign page: `fixed` when the case now agrees,
  `confirmed` while it still fails, `replayed_at` on the row, and
  `not on the page` for a fingerprint the page never listed. The bug table gains
  a `status` column. Without the flag, `--replay` behaves exactly as before.
- `tools/fuzz_report.RunStats.seed_hashes` and the driver's two harvest sites
  record hash and stamp, which is what makes the merge possible.

A campaign outlives the sweep that found part of it:

- `build/fuzz/reports.md` is a page across runs, not a report per run. Each
  sweep appends a batch, labels merge to their best state (once `covered`,
  always `covered`), a bug is keyed by fingerprint so a second sighting adds a
  hit rather than a line, and coverage is recomputed from the union instead of
  adding two percentages. `tools/fuzz_history.py` writes both that page and
  `history.json`, each through a temp file, and copies the previous page to
  `reports.md.bak` before replacing it.
- `--report-reset` clears the page and its history but keeps the corpus and the
  store, `--report-overwrite` starts a fresh page from one batch, and
  `--report-summary` prints the page without running anything.
- Ctrl+C no longer costs the budget. `SIGINT` stops scheduling, writes a
  checkpoint, appends the partial batch marked `interrupted`, and says how much
  is left; the same checkpoint is written every 1 000 cases and every five
  seconds, so a hard kill is at most one interval stale.
- `tools/fuzz_resume.py` keeps the remaining allowance in
  `build/fuzz/resume.json` — budget targets, cases and seconds spent, mode and
  compiler version — so the next run asks only for the remainder:
  `resuming a fast campaign: 907 of 5000 cases done, 4093 cases and 593s left`.
  `--no-resume` ignores it, `--clear-resume-state` deletes it, a mode change is
  refused outright, and a compiler-version change needs `--force-append`.
- `tests/test_fuzz_history.py` pins the merge rules, the backup, the corrupt and
  wrong-schema paths, and the four report flags plus resume end to end through
  `tools/fuzz.py`.

A chain step reaches the method table, and a condition has to be a decision
(SPEC 3.1.6, 5.3.2):

- `xs?.len()` and `s?.to_upper()` answered `E003` while `xs.len()` ran: a chain
  step read the host object with `getattr`, so the language's method table was
  never consulted. Both paths now route a chain call through that table
  (`_pl_method` in the lane, `_runtime_chain_method` in the reference), which
  answers `Option` for `first`/`last`/`get` and raises the same `E003` for a
  name that is not a method.
- `{:?}` on an `Option` or a `Result` fell through to `repr()` in the reference
  and printed `Some('HELLO')` / `Ok(2)`'s Python spelling next to the lane's
  `Some("HELLO")`. `_runtime_debug` now has both branches and the two agree.
- `if ()` / `while ()` was refused by `check` and by the reference, and read as
  falsy by a lane that never ran the type checker: the same program raised on
  one path and took the wrong arm on the other. The lowering runs the
  condition rule above the lanes, so both answer `E001 expected bool, found ()`.
  A call answering unit stays accepted, as the reference accepts it.
- `intersperse` joins the iterator adapters: the separator sits between
  neighbours and never around them, on a `Vec` and on an `iter()` alike.
- `async fn main` ran nowhere: the reference called it, dropped the coroutine,
  and warned "never awaited" while the lane ran it to the end. The entry point
  now drives the coroutine, so an async program answers its output on both
  paths.
- the LSP hover answers a generator's element type: `let g = ticker();` used to
  hover as the bare name, and now reads `let g: gen<i64>` with a `yields i64`
  line under it.
- `tools/update_homebrew.py` pins the formula's `url`, `sha256` and `version`
  to one release and reports a stale formula with `--check` without writing.

A closure keeps its temp, and a constant has to fit its type (SPEC 2.4.9):

- a `?.` chain answers through a temp, and a lambda body holds no statements, so
  a chain inside a closure emitted its temp line in the enclosing function:
  `xs.iter().map(|v: Option<i64>| v?.unwrap_or(1))` raised `NameError: name
  'v' is not defined` before the closure was ever called. A closure body that
  needs a statement now becomes a nested `def`, the same way an `if` or a
  `match` body already did.
- `let i: usize = -3;` was accepted by `check` and refused at run time by the
  reference alone; the lane then ran it with the negative value in place. The
  constant folder now refuses a negative constant bound to an unsigned type, so
  every lane sees the same diagnostic and naming the same rule.
- `tools/fast_fuzz.py` and `tools/fuzz_oracles.py` fold constants before either
  side runs, so a program the front end refuses is not stored as a divergence.
- `Emitter.rollback` drops the lines written after a mark, which is how a
  caller asks "did this expression stay an expression?" without guessing.

Guards and vec accessors in the shared lowering (SPEC 5.3.2, 6.2.9):

- a `match` guard and a `while let` guard now read the names the pattern binds.
  Both paths tested the guard before running the bindings: the Python lane
  emitted `if v > 1:` above `v = ...` and raised `UnboundLocalError`, and the
  reference wrapped the arm in `if guard:` with the assignments inside, so
  `match xs.get(2) { Some(v) if v > 1 => .. }` failed with `unknown name`. The
  lane folds the bindings into the condition as assignment expressions, the
  reference does the same in `translate_match_stmt`, and `while let` runs its
  bindings before the guard.
- `first`, `last`, `get` and `pop` answer a conditional expression, and a
  conditional is not an atom: `xs.first().unwrap_or(-1)` lowered to
  `A if C else B.unwrap_or(-1)`, so the call bound to the default and the value
  printed as `Some(10)` instead of `10`. The three sites are parenthesised.
- `str::to_string` joins the lane's identity conversions, so
  `Err("missing".to_string())` runs instead of `E002`.
- `collect()` joins the adapter table and the adapter typing: a chain that ends
  in `.collect()` answers the list the adapters built, and the binding's element
  type carries through to the `.iter()` that follows.
- `split_format` splits `{name:spec}` and `{:spec}` as fields, not as text, and
  `split_format_fields` hands each lane the spec it must honour. `c99` and `zig`
  accept `{}` and `{:?}` on a scalar and refuse `{:>5}`, `{:05}` and `{:#x}`
  with a message naming the spec — the older message claimed the placeholder
  count was wrong, which was the splitter's fault, not the program's.
  `docs/backend_gaps.md` records every remaining lane gap with a priority and an
  estimate.
- `tools/fuzz_oracles.py` parses through `expand_inline_args` and
  `expand_byte_strings`, the same front end `polyglot run` uses. Without it the
  funnel's reference arm saw an uninterpolated template and raised
  `KeyError: 'total'`, which the run recorded as a lane divergence.
- five seeds join the corpus (`gen_question`, `iter_result_mix`,
  `nonlocal_result`, `vec_collect_result`, `match_guard_complex`), 54 in total,
  all agreeing; the tour gains a `collect` example and a generator whose `?`
  leaves the loop.

Format-string holes in the shared lowering (SPEC 8.27.3):

- `%` keeps the dividend's sign even when the operand has no type: a closure
  parameter reaches `expr_binary` untyped, so `|x: i64| x % 100 == -3` used
  Python's modulo (97) instead of Rust's (-3) and a filter counted zero
  matches. `_pl_mod` now decides on the value, including the `f64` case
  (`math.fmod`, NaN on a zero divisor).

- `lower_text` now runs `expand_inline_args`, the front-end pass `polyglot run`
  has always run, so a `{name}` or `{name:spec}` hole reaches a lane as a
  positional slot with the expression appended as an argument. Before this the
  lowering started from the raw parse tree, so the Python lane printed
  `total = {total}` where the reference printed `total = 14`. `c99` and `zig`
  get the same fix because the pass sits above all three lanes.
- `_pl_fmt` gains `_pl_format`: a slot's spec is applied instead of dropped, so
  `{:>5}`, `{:#x}`, `{:05}` and `{:?}` all render. `_slot_count` replaces the
  `split_format(...) + count("{:?}")` pair, which missed every spec other than
  `?` and treated the whole template as literal text when one appeared.
- the reference runtime gives `_Result` and `_Option` a `__format__`, so
  `println!("{:?}", r)` prints `Ok(3)` instead of raising `TypeError:
  unsupported format string passed to _Result.__format__`.
- `tools/fast_fuzz.py` builds its programs through the same front end, so the
  oracle and `run` answer the same question; two seeds join the corpus
  (`named_capture_print`, `format_specs`), 49 in total, all agreeing.

Iterator adapters in the shared lowering (SPEC 5.7):

- the Python lane lowers `fold`, `filter`, `map`, `flat_map`, `skip`, `take`,
  `rev`, `chain`, `zip`, `enumerate`, `count`, `sum`, `any` and `all` over a
  Vec and over the list `iter()` returns; `fold` and the predicates call two
  prelude helpers, the lazy adapters are comprehensions. `skip` and `take`
  clamp a negative count at zero, which is what the reference does and what
  Python's negative slice is not.
- `types.py` types an adapter chain: `iter`/`into_iter`/`clone` answer the
  receiver, the lazy adapters answer it unchanged, `fold` answers its init,
  `sum` the element type, `count` `i64`, `any`/`all` `bool`. Before this an
  adapter chain was `unknown`, which is the branch `Option::map` occupies, so
  `xs.iter().map(..)` was lowered as an `Option` map.
- a `match` arm whose body is a block keeps the block's value: the branch temp
  is copied from the block's temp instead of being left at `None`.
- a closure whose body is an `if` or a `match` becomes a nested `def` built
  where the lambda would have been, so its statements stay inside the closure;
  the emitted module used to raise `NameError` on the closure's own parameter.
- five seeds join the corpus (`option_closure_return`, `iter_adapter_fold`,
  `option_nested_iflet`, `result_question_match`, `result_question_in_arm`),
  47 in total, and all of them agree with the reference.

Generator parity and safety follow-up (SPEC 10.301):

- wasm gains `f64`: literal, unary negation, `+ - * /`, comparison, the
  `f64` frame local slot via `reinterpret`, `__gen_value_f64`,
  `__gen_f64_to_i64`, and `Iterator<f64>` through `for`, `resume` and `send`.
- c99 now releases an owned generator handle at scope exit and marks the
  binding moved when `for value in g` consumes it, removing both the direct
  handle leak and the double-dispose path; an AddressSanitizer regression
  test compiles and runs the generator unit with leak detection.
- the expression type checker now checks every `yield` value against the
  declared `Iterator<T>` element and every `send` argument against the same
  element; `send` arity is diagnosed as `E003`.
- LSP hover appends the driving protocol for `fn` and `async fn` that
  contain `yield`/`yield from`, naming `resume()`/`send()`.
- two generator seeds join the fuzz corpus: a loop/break generator and a
  `resume`/`send` round trip.
- a `send` lexically before every `resume` on the same handle is diagnosed
  as `E003` instead of reaching Python's `TypeError` while the native lanes
  silently start the generator.
- `std:iter` adds `sum`, `product`, `count` and `contains` over
  `Iterator<i64>`; the wasm lane accepts `Iterator<T>` parameters so the
  same helper source runs on python, c99, wasm and zig.
- async generators are driven through `asend` on the python lane, pinned by
  a round-trip test.

Native generator hardening (SPEC 10.301):

- c99 adds a macOS pthread coroutine path beside POSIX `ucontext` and Win32
  fibers, so the deprecated `ucontext` is no longer used on Apple platforms.
- c99 and zig generator wrappers are typed: `i64`, `f64`, `bool` and
  `String` elements round-trip through `resume` and `send`, with explicit
  bit-punning instead of implicit pointer/integer conversion.
- wasm `resume`/`send` write into a static Option cell owned by the call
  site; repeated calls no longer `__poly_alloc(16)`, and two live results
  from different call sites do not alias.
- wasm `for` cleanup now frees the generator frame on `break`, matching the
  normal exit path; the previous branch-only exit leaked the frame.
- wasm `match` over a runtime Option accepts arbitrary expressions and
  blocks in both arms, not only `Some(v) => v` and `None => 0`.
- wasm generator frames place locals from offset 16 (the Option cell moved
  out of the frame), and the typed value helpers cover String and bool.
- the zig graph build path forwards `link_libc` into the build description
  and the cache key, so a libc build cannot reuse a non-libc artifact.
- cross-compilation guards pin the c99 generator unit for
  `x86_64-windows-gnu` and `aarch64-macos`, and the wasm tests cover
  `Option<String>`, `Option<bool>`, two outstanding Options, and break
  cleanup.

Native generator follow-up (SPEC 10.301):

- the wasm lane now lowers a generator to a suspended frame instead of an
  eager buffer: a pc at offset 0, a step-table index at offset 4, a value/sent
  slot at offset 8, and one slot per WAT local. `__gen_step` dispatches through
  `call_indirect`, `for` advances one `yield` at a time, and an infinite
  generator terminates when the consumer `break`s.
- `resume` and `send` are available on wasm and answer an `Option` handle;
  `match` on that handle lowers to a tag test plus a value load. `yield from`
  forwards the caller's `send` into the delegated frame on c99, zig and wasm.
- c99 places the `ucontext` stack after an `mmap` guard page where available,
  falls back to `malloc`, and marks a frame done when `swapcontext` fails.

Native generators on the suspend-frame plan (SPEC 8.23.43, 10.300, 10.301):

- c99 emits a stackful `ucontext` coroutine per generator: `pg_gen_next`,
  `pg_gen_send` and `pg_gen_resume` answer `Option<i64>`, `yield` keeps the
  source `while`/`if`/`break`/`continue` shape, `for..in` disposes the frame,
  and `yield from` forwards values.
- zig drives generators with an x86_64 libc-free coroutine: a page-allocated
  stack plus a saved-register context, swapped by `yield` and `resume`. The
  shared object links neither `std.Thread` nor libc. `resume`,
  `send` and `yield from` match the c99 answers.
- the python lane maps `g.resume()` and `g.send(v)` to `_gen_resume`/`_gen_send`
  so all three native spellings answer `Option`; `yield from` lowers to a real
  Python `yield from`.
- the wasm lane lowers a generator to a suspended frame with a pc dispatch
  loop and a step table; `for` advances one `yield` at a time, `resume`/`send`
  answer an `Option` handle, and `yield from` forwards a `send`.
- the type checker accepts `async fn ... -> AsyncIterator<T>` generators, and
  the python lane runs them; other lanes still refuse `async fn`.

Suspend-frame planning foundation (SPEC 8.23.43, 10.300):

- `yield` is now first-class in HIR and MIR (`HirExpr("yield")` and a `yield`
  instruction), so the frame planner can see every suspension instead of an
  opaque `op` statement.
- `compiler/ir/suspend.py` discovers `yield`/`await` points, computes the live
  set immediately after each point, and emits a per-function frame layout with
  a `u32` pc, four state tags, one locals struct, input/output slots and a
  `Pin<Box<SuspendFrame<Out, In>>>` handle.
- Liveness is instruction-precise and uses upward-exposed block uses, so a
  temporary defined after a suspension, or defined before a branch and reused
  later, is not captured.
- `suspend_frame_plan` skips functions with no suspension and lists one layout
  per generator/async function. This plans frames only; native emission is the
  next step, so c99, zig and wasm still refuse `yield` by name.

HM phase 1: rank-1 type schemes (SPEC 8.23.42, 10.299):

- `TypeScheme` stores quantified type variables plus the type; `_generalize`
  removes variables still free in the environment, and `_instantiate` makes
  fresh ones at every identifier lookup.
- A non-`mut`, unannotated closure binding is generalized:
  `let id = |x| x;` accepts both `id(1)` and `id("s")` in one body.
- `let mut id = ...` and `let id: fn(i64) -> i64 = ...` stay monomorphic, so a
  mutable cell cannot change type through a polymorphic alias.
- `_ExpressionInferrer` now infers `Closure` values and `_infer_call` applies a
  function-typed value to its arguments; previously only named signatures and
  enum variants were callable in the inferrer.
- This is rank-1 let-generalization only. No top-level schemes, no rank-N and no
  generalization of non-closure values.

Type inference now covers reassignment (SPEC 8.23.41, 10.298):

- An unannotated `let` already took its type from the initializer, and `let mut
  x; x = 42;` already inferred at run time; the missing check was that later
  assignments could change the type without a diagnostic.
- `Assign` and `CompoundAssign` now unify the target and the value at the
  assignment node, so `let mut x = 1; x = "hello";` is `E003` before translation
  instead of a host `TypeError`.
- The expected/inferred order at the context check was reversed; a String in an
  i64 binding now prints `expected i64, found String`, not the reverse.
- `typecheck_assignment_diagnostics` is the narrow view used by `polyglot check`;
  it filters the known reference and trait-object false positives out of the
  whole-program inferrer.
- Function signatures remain explicit. This batch adds no let-generalization
  and no top-level inference.

Python-lane `yield` generators (SPEC 8.23.40, 10.297):

- `yield expr;` and `yield;` are now real syntax: the lexer has a `YIELD`
  keyword, the AST has a `Yield` node, and `parse_prefix` accepts both a
  statement and an expression form.
- The python backend lowers the node to a Python `ast.Yield`, so a function
  whose body contains one is a Python generator. Callers write
  `for value in numbers()` against an `Iterator<i64>` return type and never
  write a state machine or call `next()`.
- The type checker requires a yielding function to annotate `Iterator<T>` or
  `Generator<T>` and reports `E003` for any other return type. The check is
  shape-only today: `T` is not yet unified with the yielded expression.
- Async generators and native-lane generators are refused by name. C99 and WASM
  reject the surface, and Zig walks the tree before codegen and raises
  `ZigUnsupportedError` naming the missing suspended frame.
- `examples/yield_demo.poly` is the runnable example; `yield` was removed from
  the "refused at parse time" audit row, while item 244 stays open for native.

Version history derived from SPECIFICATION.md Section 11.

Scratch GUI stack (`std:gui`, SPEC 8.25):

- A new opt-in standard-library module draws a GUI from scratch: a packed-ARGB
  software raster (`Image`, `Color`, `Rect`), clipped rect/line/circle/rounded
  rect primitives, integer source-over alpha and a blit.
- Text is an embedded public-domain 8x8 bitmap font (`font8x8_basic`, Daniel
  Hepper). `draw_text`, `text_width` and `text_height` are library code, not a
  host font lookup; a non-ASCII byte renders as `?`.
- `Node`/`App` provide a flat panel/label/button tree, `column` layout,
  reversed-order hit testing, hover/pressed/focus state, Tab/Enter routing and
  a 34-pixel titlebar. `render()` returns the image and `save_ppm()` writes a
  Netpbm P3 capture through `std:fs`.
- `tests/test_stdlib_gui.py` pins clipping, 50% alpha = 127, exact font metrics
  and pixel count, layout geometry, click cancellation, disabled nodes,
  keyboard activation and the PPM header/pixel count.
- `std:gui` is not in `std:prelude`; C99 refuses the module because it cannot
  store `Vec<Node>` with `fn` fields.

Platform presenters (SPEC 8.26):

- `gui_platform/presenter.h` defines one C ABI for a window, an ARGB frame and
  `CLOSE`/`EXPOSE`/`RESIZE`/`MOVE`/`DOWN`/`UP`/`KEY` events. Presenters own no
  widgets; `render_content()` is the client area and `render()` stays the
  headless capture.
- `presenter_x11.c` uses Xlib, creates a 24-bit XImage and pumps pointer and
  keyboard events. It is built and tested under Xvfb by
  `tests/test_gui_presenter.py`, including a pixel read back with `XGetImage`.
- `presenter_win32.c` uses user32/gdi32 and a top-down 32-bit DIB;
  `presenter_cocoa.m` uses AppKit/CoreGraphics and a flipped CoreGraphics
  draw. Both are shipped source but are not executed on this Linux VM.
- `polyglot window FILE` calls a top-level `app() -> App`, opens the presenter,
  forwards events, and supports `--frames N` and `--capture PATH`. Missing
  `app()`, a display, or a compiler is an error, not a silent PPM fallback.



Tier 3 language edges:

- A `&mut` scalar now crosses a call as a real pointer. The python lane wraps
  an address-taken local in `_MutCell` and passes that cell, so `inc(&mut x)`
  updates `x` and a second call sees the first write. The c99 lane emits
  `const T *`/`T *` parameters, dereferences reads and assignments, and passes
  the caller's address.
- The c99 lane lowers nested struct patterns recursively, including a nested
  `PatStruct`, `name @ (1 | 2)` fields and guards over inner bindings.
- `std::cmp::max` and `std::cmp::min` lower on c99 instead of falling through
  to the enum-variant path.
- A `fn(A) -> R` type lowers on c99 as a C function pointer, as a parameter
  (`apply(double, 5)`) and as a local (`let f: fn(i64) -> i64 = double`).
- `tests/test_tier3_language_edges.py` pins nested structs, nested or-patterns,
  scalar borrows, UTF-8 `len` and `std::cmp` on both lanes, plus the python
  `Option` helper, `dyn Trait` and function-pointer cases that already worked.

Tier 2 language basics land across the lanes that claim them:

- `static`/`static mut` are mutable storage on python, native and c99. Native
  uses `std::sync::Mutex<T>` with a copy helper; c99 emits a file-scope
  `static` instead of `static const`. Zig and wasm still refuse.
- Labelled `break`/`continue` lower in c99 to generated `goto` labels, with
  exit drops for the scopes being left.
- A user `IntoIterator` now drives `for` on python (an `__iter__` bridge) and
  native (one `.into_iter()` drain), instead of only built-in ranges and `Vec`.
- `#[repr(C)]` on a unit enum is emitted on Rust, accepted by c99, and a
  payload enum is refused by c99 rather than lowered as an integer.
- Two `&mut` borrows of disjoint fields of one struct are accepted; a whole
  value borrow still conflicts. Python now carries a real mutable reference for
  field/index places so `*r = v` writes the field instead of a copy.
- `pub use` re-exports, `self::`/`super::` paths and facade modules resolve in
  the flattened module tree; a facade pulls its own dependency even when the
  root imports only the facade.
- Fixed arrays of scalars lower in c99 (`base name[N]`, parameters, indexing and
  index assignment); array returns and struct fields are still refused.
- `tests/test_tier2_language_basics.py` runs each shape, compiles and executes
  the c99 cases through `cc`.

- The C99 lane now carries every scalar width (`i8`…`i64`, `u8`…`u64`,
  `isize`, `usize`, `f32`, `f64`), with C literal suffixes so narrow arithmetic
  wraps at the declared width. `panic("...")` lowers to a `stderr` line plus
  `abort()`, and `match` arms accept or-patterns, guards and binding patterns.
  A foreign caller test compiles and executes each shape.
- `let mut x: T;` without an initializer is now checked path by path: an `if`
  without `else`, a loop that may run zero times, or a branch that does not
  always reach the read is `E019` (`UninitializedReadError`) instead of a
  runtime `None` or `0`. Initializing at the declaration, assigning on every
  path, or returning from the other branch stays accepted.
- `polyglot export` now carries `Option<usize>`, `Result<i64, String>` and
  `#[repr(C)]` structs with scalar fields into the C99 backend. The public
  header mirrors each shape as its own typedef, and the wrapper converts
  field-by-field to the lane's internal `pg_*` type, so a caller never links
  two differently named struct tags by accident. Structs with `String`, `Vec`,
  enum or nested struct fields are still refused for C99.
- `polyglot build FILE --all` writes the Python, C99 and Zig export artifacts
  in one command, sharing the `export_file` path and refusing a backend whose
  shape it cannot carry.
- Long fuzz runs publish `artifacts/progress.json` every 1,000 cases and on
  every five seconds, rewritten atomically; `tools/fuzz_watch.py` renders
  cases, rate, ETA and the latest fingerprints, and `--follow` refreshes it
  in place. SIGINT/SIGTERM now stop the loop cleanly so `state.json` is saved
  instead of losing the whole run. A killed 1M attempt with no state was the
  reason this exists.
- Function parameters may carry a trailing literal default, and calls may use
  named arguments (`between(step = 5, low = 1)`). The front end rewrites every
  call into parameter order and fills omitted defaults before either tier-1
  lane, so the Python and Rust lanes share one calling convention; the native
  lane fills method defaults too. Positional-after-named, duplicate, unknown,
  missing and dynamic defaults are refused at the call or the declaration.
  Overloading by parameter type stays out: two private functions with one name
  are a parse error, while duplicate `pub` exports keep the FFI surface
  checker's `FFI005`.
- `with` on an optional chain is now E016 at check time: `o?.x with { y: 9 }`
  used to compile and then fail at run time with `_Option has no field 'y'`,
  because the payload's struct type was mistaken for the chain's own type.
- An `#[extend]` method is now a valid `?.` step: `o?.moved()` calls the
  module-level helper with the unwrapped payload, so it works on `Some` and
  short-circuits on `None` instead of failing with `moved is not a method on
  P` or an `AttributeError`.
- R1-5's did-you-mean now covers methods a user struct declares in its `impl`
  block: `p.norn()` on `impl Point { fn norm(..) }` is E003 with
  `did you mean norm?` instead of a run-time `AttributeError`.
- The progress checkpoint now runs before every `continue`, so a run whose
  cases all agree no longer reports `0/1,000,000` for minutes. Pool workers
  reset SIGTERM after fork, so `pool.terminate()` stops a pathological case
  instead of hanging `join()`. `_check_host_arity` now carries a seen-set,
  matching the other AST walks, so a repeated node cannot be rescanned
  recursively.
- `?` on an `Option` or on an optional chain is now E014 at check time. It
  used to lower to `.__try__` and fail at run time with
  `AttributeError: '_Option' object has no attribute '__try__'`. The supported
  spelling is `guard let Some(v) = value else { ... }` or `match`; a trailing
  `?` after `o?.x` is refused for the same reason.
- Fuzz reductions now carry the candidate's `feature` and `sanitize` flags,
  because the fingerprint includes the feature and an omitted one could never
  match. `manifest.json` records `deep`/`sanitize`, and the new
  `tools/fuzz_triage.py` (also `make fuzz-triage`) re-proves a candidate and
  writes `minimized.poly` after the run instead of spending fuzz budget.

- A `Vec` index is now normalised and bounds-checked in the C99 lane: a
  negative index counts from the end (`v[-1]` is the last element), and an
  index outside `[0, len)` exits with `index out of bounds` instead of reading
  the allocation's tail or the bytes before it. The fuzzer's 22 ASan
  `heap-buffer-overflow` fingerprints (`v[-3]` lowering to `data[-3]`) all
  disappear; the 10,000-case deep run after the fix reports 0 distinct bugs.
- The shared Python lane now refuses an assignment to an immutable binding and
  a `.field` access on an `Option` before emitting code, matching the
  reference checker. Two `false_diag` fingerprints are gone at the source
  rather than allow-listed.

- `as` between two scales of the same dimension now folds the factor at run
  time: `250.0_cm as f64<m>` is `2.5`, and `2.0_km as f64<m>` is `2000.0`.
  The value keeps the unit it is written in (`let x: f64<cm> = 250.0_cm`
  prints `250.0`), while an explicit cast is the only way to change scale.
  This closes the gap the `unit-as-conversion-refused` record described.
- A misspelled type annotation one edit away from a builtin or a declared
  type is now E003 with a hint: `Strng` suggests `String`, `Piont` suggests
  `Point`. An unrelated unknown annotation is still erased, because refusing
  every external type would be a semantic change rather than a hint.
- The C99 export backend now carries `String` parameters, `String` and
  `Vec<i64>` returns, with `poly_string` / `poly_vec_i64` and
  `<stem>_string_free` / `<stem>_vec_i64_free`. The generated `.c` and `.h`
  are compiled and executed in the test suite, so the boundary is exercised
  rather than described. `Option`, `Result`, `Vec` parameters and structs are
  still refused by name.
- The exporter is fuzzed over 30 return/parameter type mutations: every input
  ends as a contract refusal or a written artifact, never as a backend crash.
- `pub fn` now has a second, stricter meaning at the foreign-call boundary.
  `docs/ffi.md` writes the v1 contract: scalars, `String`, `Option`, `Result`,
  `Vec` and `#[repr(C)]` structs may cross; references, generics, enums and
  plain structs are refused with `FFI001`–`FFI005`, because a lifetime, an
  unnameable instantiation or an unvetted tag layout cannot be honoured by a
  Python, C99 or Zig caller. `polyglot ffi-check` (and `make ffi-check` in the
  gate) enforces it over `examples/ffi`; the checker itself is fuzzed 120
  mutations deep so it cannot crash on the input it is meant to judge.
- An unknown bare identifier is now refused by `check`, not only by `run`.
  `fn main() -> i64 { let total = 3; totl + 1 }` used to pass `check` and die
  at run time with a `NameError` the CLI re-labelled E003; the translator now
  refuses it at the identifier, using the same permissive known-name set as the
  free-call check (host names, prelude names, builtins and `include!` names
  stay allowed) and offering `did you mean \`total\`?` when a near candidate
  exists. The check is a `check` diagnostic, not a compile rule: `compile`
  stays permissive because an inline-language closure legitimately reads
  names from the enclosing Python module, and a `select!` arm binder exists
  only as macro token text — neither is visible in the pre-expansion AST.
- A misspelled item keyword now names the keyword: `stuct Point { .. }` reports
  `did you mean \`struct\`?` in the five-line block. Only the item position is
  hinted, where a bare identifier is never legal; statement positions are not,
  because a valid identifier there must not be refused to produce a hint.
- `polyglot why E017` now explains the code instead of reading `E017` as a
  path and failing with E006. A code argument that names no existing file goes
  through the `explain` table; a file still gets the diagnostic trace.
- `make smoke` is the short edit loop (ruff, the FFI gate, and the R1 / export
  tests, about five seconds here); `make check` remains the commit gate.
- `polyglot export <file> --out-dir build/ffi` now writes the boundary artifacts.
  Python gets an importable `<stem>.py` whose wrappers turn `Option` into
  `None | T`, `Result` into a return or a raised `Error`, and a `Vec` into a
  list; the module is imported and called in `tests/test_ffi_export.py`. C99
  gets `<stem>.c` (functions renamed `<stem>_<fn>`) plus a `<stem>.h` that is
  scalar-only today, compiled with `cc -std=c99` in the same test file; a file
  exporting `Option`/`Vec`/`String`/struct is refused for C99 with the reason
  printed and a non-zero exit. Zig gets the lane's `<stem>.zig` with its
  `export fn __cabi_<fn>` wrappers; this VM has no `zig`, so the test asserts
  the symbol instead of claiming a build.
- A call whose callee nothing declares is now refused by `check`, at the call.
  `println("hi")`, `str::concat("a", "b")` and `std::math::sqrt(4.0)` all
  returned 0 from `polyglot check` and 1 from `polyglot run` with
  `error[E003]: unknown name` at `<unknown>`: the generic tail of the `Call`
  branch lowered the callee without asking what it was, `check` stopped before
  `exec` and never resolved the name, and only `run`'s Python ran into
  `NameError`. `_require_resolvable_callee` now inspects the emitted callee and
  refuses an `ast.Name` no binder answers, with the node's span, a
  `did you mean` over the call candidates, and three messages that name the
  shape (`unknown function`, `is a method of a receiver`, `nothing defines it`).
  The binders come from a new coarse walk in `compiler/analysis/names.py`;
  `mod`-local functions, names `#[cfg]` dropped (now recorded on `Program` as
  `cfg_dropped`, 10.202), `pyo3::exceptions::X::new_err` and the REPL's own
  namespace each got an answer instead of a hole. Values are not covered:
  `totl` in a `println!` still passes `check`, and `unknown-name-passes-check`
  keeps that half open.
- A unit written in an annotation is now resolved even when nothing next to it
  carries a unit. `f64<mss>` in a `let`, a parameter or a return type used to
  pass `check` whenever the initialiser was a bare `5.0`; `_require_known_unit`
  resolves every written unit and raises `E017`, with a `did you mean` tail when
  a declared unit is one edit away (`mss` -> `ms`) and no guess when it is not.
  A bare name in type position (`let t: mss = 5;`) is still a type-name hole and
  stays with the open `unknown-name-passes-check` record.
- `docs/lowering-ir-spec.md` writes the seam contract down: the five surfaces,
  the four report states, what an allowlist entry may say, the deliberate
  non-goals (no shared codegen, no silent fallback) and how a feature or a lane
  is added. [docs/overview.md](docs/overview.md) links it beside the coverage
  page.
- The entry documents speak more than English. `README.md` is published beside
  itself as `README.zh-Hant.md`, `README.zh-Hans.md` and `README.ja.md`, and
  `CONTRIBUTING.md` as `CONTRIBUTING.zh-Hant.md`; each opens with a fingerprint
  line and a language switcher. `tools/md_i18n.py` proves the fingerprint
  matches the English, the heading skeleton and the link set are the source's,
  and the switcher lists only pages that exist; `make md-i18n-check` joins
  `make check`, and twelve tests in `tests/test_md_i18n.py` hold the rules.
  A missing translation is reported as coverage, not refused, so a language can
  land one document at a time. The policy is `docs/i18n/README.md`.
- Phase 3 of the lowering observer: the seam table moved to
  `api/lowering_adapter.py` so the diff, the coverage page and the allowlist
  validator read one source; the allowlist gained `status` (`ok`/`pending`
  accepted, `blocked` still fails) plus `issue`/`target`, with unknown
  feature, lane, status and duplicate pairs rejected by name.
  `polyglot lowering diff` gained `--lane` (read one lane, the other reports
  `skipped`) and `--strict` (a drift the allowlist calls `expected` fails too).
  `tests/lowering_canon/` holds a report snapshot per canonical case
  (`tools/lowering_golden.py`, `--update` to rewrite), and
  `docs/lowering-coverage.md` is generated by `tools/lowering_coverage.py --check`
  from the same table. `make check-lowering` runs all of it. Codegen still
  belongs to the lanes: no `--lowering=shared` flag exists, because a switch
  that cannot be taken back is a second interpreter.
- `polyglot lowering diff <file>` reports, per R1 feature, whether both lanes
  still desugar through the same named seam. `api/lowering_diff.py` compares
  seams rather than trees — Python's `_opt_chain(...)` and Rust's `match` are
  both correct — and reports `match` / `drift` / `not-in-source` /
  `lane-error`, plus `expected` for a pair listed in `lowering_allowlist.toml`.
  The unit check asks for a *numeric literal with the unit suffix* rather than
  a bare `_ms` substring, because both lanes carry helpers containing it.
  `--json` prints rows, `--emit-record` prints the NOTES bug block, exit code
  1 on drift. `make lowering-diff` runs the report; `make check-lowering` adds
  its eleven tests and joins `make check`.
- `polyglot lowering <file>` prints the canonical lowering tree — Phase 0 of a
  shared lowering layer that observes before it replaces. `api/lowering.py`
  turns the AST into one IR tree and names the R1 surface (`OptionalChain`,
  `RecordUpdate`, `GuardBind`, `GuardCheck`, `UnitLiteral`); `--summary` prints
  counts per kind, `--json` the tree, and
  `tests/cases/lowering/r1_surface.summary.json` pins the counts. No backend
  reads this tree and no desugaring moved: the command exists so a later phase
  can compare lanes against one record.
- A method typo on a typed container or string is E003 at check time instead of
  a run-time `AttributeError`. `xs.lengh()` on a `Vec` and `s.lenth()` on an
  inferred string used to compile and then die with `'list' object has no
  attribute 'lengh'`; the tail of `_handle_tail_methods` — the one place a name
  would become `recv.method(...)` untouched — now consults R1-5's matcher
  against the dispatch table plus the host object's own surface (`dir(list)`,
  `dir(str)`, `dir(dict)`, the runtime `_VecDeque`), so `reverse`, `sort` and
  `clear` stay legal while a near-miss is refused with a `help:` line. A name
  far from every real one stays a host attribute error; refusing it would be a
  guess.
- `tools/audit_comments.py` prunes its walk (`.git`, `.venv`, `build`,
  `node_modules`, caches) instead of walking everything and filtering after
  `rglob`; on a tree that has just run the gate that is three seconds instead of
  a timeout.
- `make check-fast` runs the static half of `make check` — format, lint, pylint,
  docs sync, parity, bug index, corner cases — in seconds, leaving `check`
  and `make finish` (which re-run the suite for the skip inventory) as the
  pre-commit gate.

- `polyglot doc <topic>` answers where something is written down: a code prints
  the explainer entry `explain` owns (so the two cannot drift) plus its page, a
  SPEC clause number quotes the clause up to the next heading of the same level,
  and any other word searches the entry pages and `docs/*.md` with headings
  ranked first. `--json`, `--limit`, `--lines`, `--full` and `--lang` are
  honoured; a topic nothing mentions exits 1 with the two commands that would
  find it. `api/manual.py` holds the lookup, `tests/test_doc_command.py` the
  fourteen cases.
- `tools/audit_deps.py` (and `make audit-deps`) checks the pins against the
  files that use them: a `requires-python` floor the ruff target does not parse
  is an error, one project declared with two different floors is an error, a
  CI toolchain literal that disagrees with `rust-toolchain.toml` is an error,
  and two Zig versions in the workflows are an error. A bare dev requirement is
  a note unless `--strict` is passed, because the dev extra is allowed to float
  and saying so is cheaper than pinning it for the sake of a green line.
- `with` now checks that its base is a record. `xs with { len: 1 }` on a `Vec`
  (or on a scalar, an `Option<T>` or a host type) is E016 naming the type, where
  it used to emit a field read and die with a codeless
  `AttributeError: list has no field 'len'`.
- Two `#[extend]` blocks that declare the same method on the same type are
  E016, as SPEC 14.6 says; before, the later block silently replaced the
  earlier helper and the program ran the second body with no diagnostic.
- Backend refusals carry the code they promise. `api/cli.py` printed a code only
  for runtime failures, so the c99, wasm and jit lanes and
  `WasmUnavailableError` (whose docstring keeps `E013` for a host to branch on)
  all printed codelessly. The formatter now prints any declared `code`, and the
  three construct-refusal classes declare `E003`; a host that cannot run a lane
  at all (`JITUnavailableError`) stays codeless on purpose.
- `?.` chain subjects now cover three call shapes: a free function, an
  associated function (`Point::make()`) and a method call on a known receiver
  (`p.get()`). `_method_return_nodes` records each `impl`/`#[extend]` answer,
  so `p.get()?.missing` is E003 at check time. A callee the call's spelling
  does not name (a function in a binding) still answers at run time.
- `_OPTION_MEMBERS` is read off `_Option` at import instead of copied by hand,
  so the member check cannot lose a method the wrapper gains.
- One gap is recorded open rather than claimed fixed: `zig-lane-refuses-late`.
  The Round-1 collection methods are not refused by name on the zig lane — a
  small literal lowers to an anonymous struct, the call is emitted verbatim and
  `zig build-lib` fails in its own words. The index is 31 records, 30 fixed,
  23 templates, 54 cases.
- `Option` is a sequence on the python lane. `_Option.__iter__` yields the
  payload at most once, so `for v in o` and `for v in o.into_iter()` work;
  before, `into_iter` handed the wrapper back and the loop died with a codeless
  `TypeError: '_Option' object is not iterable` while `o.iter()` worked because
  it answers a list.
- A call can be the subject of a `?.` chain. Pass 1 keeps the return type node
  of every free function, so `make()?.missing` is E003 naming `Point` at check
  time instead of surfacing from the run-time helper at line 0, and
  `make_plain()?.x` is E014 instead of printing the field. Associated functions
  (`Point::make()`), collections and undeclared callees still answer at run
  time, so the check never guesses.
- SPEC 14.4 and the two 14.9 cells that promised `E003` for the native lane's
  refusals now say `E007`, matching Section 10.31 and the binary; a new test
  pins both codes. The R1-2 design note records the eight methods as landed and
  14.4's `interleave` row now describes the tail the code actually keeps. The
  record index is 27 records / 49 cases.
- The two remaining `?.` refusals are wired. `?.` on a value that is not an
  `Option` is now E014 naming the type it found: before, a struct subject
  silently degraded the operator to a `.` and printed the field, and the
  specification's E014 was never raised. And a `.` after a `?.` hop is checked
  against the wrapper's API, so `a?.b.len()` is E003 that names both ways out
  (write `?.len()` as a further hop, or `.unwrap()` first) instead of a run-time
  `object of type '_Option' has no len()`, with `is_some`, `unwrap`, `map` and
  the rest still working. The E014 explainer and all six catalogs gained the
  `?.` face, and `test_option_member_table_matches_the_runtime_class` reads
  `_Option` so the member list cannot drift. `optional_chain_plain_subject` and
  `dot_after_chain_wrapper` take the index to 24 records / 43 cases.
- A field name is now checked against the struct that declares it: `p.missing`
  and `p?.missing` are `E003` at check time, with the declared fields offered
  when a name is close. Before, the plain form fell over at run time with an
  `AttributeError` carrying no code, and the chain form answered
  `Option::None`, so a misspelled field passed for an empty optional and the
  program took the `None` path. The check covers the load and the store path,
  follows a chain's field steps once the payload type is known (`Option<T>`
  annotations, `Some(..)` values, parameters), and the runtime helper raises
  `OptionalChainMemberError` for a missing field instead of returning `None`.
  `unknown_field_passes_check` takes the index to 22 records / 38 cases.
- Optional chaining gained a call step: `a?.m(..)` and `a?.m { .. }` run the
  method on the value inside the `Option`, so a `None` subject skips the call
  instead of asking the `Option` to be callable (it used to raise
  `'_Option' object is not callable`). The Python lane unwraps an
  `Option`-returning method the way it already unwrapped an `Option`-valued
  field, and a step naming a member the value does not carry keeps `E003` with
  the chain's position instead of passing for `None`. The native lane now
  matches the subject once rather than wrapping an already-optional subject in
  `Option::Some(..)`. `optional_chain_call_step` takes the index to 21 records.
- The corner-case generator grew into a ledger: every record now either
  produces cases or carries a `Template-note` saying why it cannot, and
  `--report` prints one row per record. Nine templates were added
  (`extend_method_helper`, `method_reference_member`, `guard_option_none`,
  `unit_declared_scale`, `unit_suffix_on_hex`, `scope_question_bind`,
  `derive_attribute_list`, `rtld_handle_value`, `antibug_rule_ids`), which took
  the index from 14 records/14 cases to 20 records/32 cases with 15 covered.
  Probes now evaluate against a published namespace table instead of a
  hand-written dict, so a template cannot quietly depend on a module the runner
  does not bind.
- The six defects found by probing the R1/R2 surfaces are fixed: `#[extend]`
  registers its methods as module-level helpers with the receiver passed first,
  `&.m` resolves a language method or a runtime member lookup instead of a bare
  field value, a condition `guard` over an `Option` tests `is_none`, `as` between
  declared unit scales folds the factor (the message names the declared-scale
  form), `let x = e?;` inside a scope desugars to the bang-let, and a unit suffix
  on a hex/binary/octal literal reports `E017`. `tests/test_probe_regressions.py`
  is ordinary tests now, and all six `NOTES.md` records are closed
- The five R1/R2 documents lose their stale `Status: design` line, which was
  written before the features landed; they now state what is implemented.
- `llvm/` is excluded from `pylint -E` with a reason in `pyproject.toml`: it is
  the standalone LLVM experiment and keeps its own `compiler.py`, so astroid
  resolved its `from compiler import compile_source` against the real package.
  Every `subprocess.run` in that tree now states `check=False`, and `ruff check`
  plus `ruff format` are clean across the tree again.
- The skip gate recognises a missing LLVM toolchain the way it already
  recognised a missing `cargo` or `zig`; before this, a host without `llvm-as`
  failed `make check` on skips that were honest. It also stops counting an
  `xfail` as a skip: the xfail plugin reports the call as skipped, so the six
  open records would have appeared as unreviewed skips forever. The gate now
  reads `report.wasxfail` and prints `0 reviewed skip(s), 62 toolchain skip(s)`.
- Source comments are audited for CJK. The house rule — comments in English,
  Chinese only in product strings, docs and fixtures — was enforced by reading
  diffs, which is not a gate. `tools/audit_comments.py` tokenizes the ten
  source suffixes the repository ships (`.py` through `tokenize`, the rest by
  their own comment syntax), ignores code spans inside backticks (a comment may
  quote a string that really ships), and exits 1 listing file, line and text for
  the rest. It runs as `make lint-comments`, sits in `make check` right after
  `ruff`, and `--verbose` also lists CJK outside comments as a report rather
  than a failure.
- Region-GC placement check (`E018`, SPEC 16): `Gc<T>` names an experimental
  memory model with two regions — the borrow-checked Linear one and the
  Collectable one behind the handle. The one-way rule is enforced before any
  collector exists: a `Gc` payload that mentions a borrow or a lifetime, a
  struct or enum used as a `Gc` payload with a reference field, and a borrow
  written into a `Gc` value are all `E018`, while a program that is well placed
  is refused by name (`E003`) instead of being compiled into a type nothing
  owns. `E018` was reserved by the R2-2 and R2-3 proposals; they now claim
  `E020`. Two rows of the negative-case list — a borrow returned by a method
  and one that arrives through a closure capture — are named as awaited in
  `compiler/analysis/region_gc.py` rather than claimed.
- Bug records: every defect that reached a commit now carries a
  `<!-- BUG: id -->` block beside its `NOTES.md` narrative — area, symptom,
  root, fixed, fix commit, the section it belongs to, and the generator
  template it should expand into. `docs/bug-records.md` states the format and
  what the corner-case generator does with it;
  `tools/bug_index.py` validates ids, required fields, `Fixed` against
  `Fix-commit`, `Note-section` against the headings that actually exist, and
  template spelling. `make bug-index` runs it as the second step of
  `make check` and writes `build/reports/bugs.json`. Nine records seeded from
  incidents already documented (`scope-body-misparse`, `string-new-bare-new`,
  `rtld-default-not-null`, `derive-list-ignored`,
  `parity-stage-missing-backend`, `incremental-rebuild-warm-scope`,
  `python-310-grammar`, `wasm-string-heap-overlap`, `antibug-cite-wrong-id`);
  eight template names specify the generator contract, one record says `none`
  and explains why.

- Corner-case generator: `tools/corner_cases.py` expands the bug records into
  runnable cases — `make corner-cases` writes `tests/cases/bug/`, and
  `make corner-cases-check` (third step of `make check`) fails when the
  manifest is stale, when a `Gen-template` name has no implementation, or when
  an implementation no record names (`AB-098`, in both directions). Eight
  templates cover the shipped incidents and the four front-end defects;
  fourteen cases come out and all pass, with a `control` case beside each so
  the surrounding behaviour keeps being asserted. `tests/test_corner_cases.py` runs every case without a
  hand-copied fixture; `tests/test_bug_index.py` shows each validation failing
  on a fixture.

- Architecture boundary lint: `tools/boundaries.py` parses `compiler/` and
  `backends/` and fails when an absolute import names a peripheral path — the
  cluster model, DST, hot patching, the sandbox, the Zig lane, the benches.
  It is the "lint that fails when core imports a peripheral module" that
  `docs/architecture-boundaries.md` ended by asking for, and `make boundaries`
  is the third step of `make check`. Seven edges existed on the first run, and
  each is now a seam in `tools/boundary-seams.json` with its reason; a seam
  without a reason aborts, and a seam that no import needs is reported.
  `tests/test_boundaries.py` fails the gate on a fixture, so the rule cannot
  quietly stop running.

- Five front-end defects, all four queued by the bug records and fixed in one
  change: `parse_statement_kind` classified `defer` as `unknown` (the method
  table, not the keyword table, lacked the entry); `_token_span` and
  `_group_end` measured a token as `pos + len(value)`, which stops short of a
  string literal's closing quote because the value is decoded, so every
  literal span was wrong and `parse_struct_fields` published them;
  `_split_groups` compared closers against a flat set, reading `{ [1, 2) }` as
  one group instead of an error and keeping `}` as field text; the struct body
  was the first `{` in the file, so an attribute's brace was taken as the body
  and `struct Empty;` reported a missing brace it never had; and
  `parse_arm_guard_simple` sliced `tokens[1:]`, relying on the lexer emitting
  no trivia. Each fix has a named test in `tests/test_frontend_parsing.py`,
  and the generated cases that named them now pass.

- `docs/antibug/rules.md`: 100 rules against the classes of bug this project
  actually shipped, grouped by layer (lexer/parser, AST, shared analysis,
  lowering, diagnostics, tests, gates). Each rule carries an id, says whether
  `make antibug` enforces it (`auto`) or a reviewer must (`review`), and cites
  the concrete slip that motivated it. `tools/antibug.py` implements the nine
  `auto` rules that are decidable from the tree alone: rule-sheet numbering,
  error-table contiguity, emitted-vs-documented error codes, eight-catalogue
  key parity, `print` outside an entry point, a broad `except` that neither
  raises nor records the failure, markers without an issue reference, test
  modules without a docstring, and `CORE_ONLY_MODULES` entries with no test file.
  `tools/antibug-allow.json` holds the two justified exceptions, both with a
  reason, and an entry without one aborts the run. `make antibug` joins
  `make check` as its cheapest step; `tests/test_antibug.py` shows every rule
  failing on a fixture, so a rule cannot silently stop running.

- Round 1 ergonomics are in, on both tier-1 lanes (SPECIFICATION.md 14).
  `guard let PAT = EXPR else BLOCK` and `guard COND else BLOCK` leave the
  scope on failure, so the code after them may use the checked value; an else
  block that falls through is E014. `x?.field` and `x?[i]` walk an `Option` and
  answer `Option::None` at the first missing step, including an index out of
  range. A block written after a call (`xs.map { |x| x * 2 }`) is passed as the
  last argument and lowers to the same closure as the parenthesised form; a
  non-callable last parameter is E015. `base with { field: value }` builds a
  new record and refuses an unknown field (E016). `#[extend] impl T { .. }`
  adds methods exactly as a plain `impl` does. `&.m` is a one-parameter
  closure that calls `m` on its argument.

- Seven sequence methods landed with the trailing-block spelling:
  `drop_while`, `each_cons`, `each_slice`, `chunk_while`, `group_by`, `tally`
  and `interleave`. A window size of zero or less is E015. The native lane
  refuses all seven by name (E003) in Round 1, because Rust's `Vec` does not
  carry them; the gap is recorded in `docs/backend-matrix.md` rather than
  papered over. `sort` keeps its existing in-place meaning, so the copy
  spelling stays `to_sorted`.

- Units of measure: `unit s;`, `unit ms = 0.001_s;`, `f64<m>`, `f64<m/s>`, and
  the `1.0_m` literal suffix. `+`, `-`, `%`, comparison, `as`, assignment and
  `return` are checked; a mismatch is E017, as are an unknown base unit, a
  duplicate declaration and a declaration cycle. The check is conservative on
  purpose (it only fires when both sides carry a known unit) and a scale
  difference is not converted implicitly. Code generation erases the unit, so
  no runtime value changes shape.

- Unknown fields, variants and names now carry a did-you-mean hint built on a
  banded Levenshtein distance: at most three candidates, ordered by distance,
  length difference and name, so the hint is identical on every run and on
  every backend. Hinting adds a `help:` line to an existing code and never
  introduces a new one. Four new explainers (E014-E017) are in `polyglot
  explain` and in all eight catalogues.

- Readiness documentation, from the same audit that scored the project 8.2/10.
  `SECURITY.md` now carries the threat model in one place: what the checker
  does not prove (bounded borrow approximation, conservative `#[terminates]`,
  mutual recursion unimplemented), what each backend refuses, host-language
  leakage at the Python and PyO3 boundaries, and the statement that the
  built-in sandbox is an application filter rather than an isolation boundary.
  `E014`-`E017` reached `docs/error-codes.md` and the generated
  `docs/error-codes.html`. `CONTRIBUTING.md` gained an order-of-work section
  (clause, failing parity test, shared analysis, gate/matrix/commit) with the
  two rules that cost this repository the most: a skip is not a pass, and a
  test that needs an optional tool must not sit in the fast gate.
  `docs/architecture-boundaries.md` states where core ends and the experimental
  frameworks begin, the four questions that detect a change crossing the line,
  and the split order (seam, then test lanes, then directories, then a frozen
  surface). `tools/cross_consistency.py --report PATH` writes the per-case
  outcome table so the evidence survives the CI log.

- Tooling for reviewing, not gating. `make list-skipped` inventories every skip
  on this host, split into toolchain gaps and capability gaps, with a JSON
  record; `tools/check_skips.py` still owns the gate, because the two questions
  ("did a new skip appear?" and "what is standing right now?") are different.
  `make bench` measures four workloads (`loop_sum`, `vec_pipeline`,
  `string_build`, `group_by`) on the Python lane, records a checksum per
  workload, and writes `build/reports/bench.json` with the host block, because
  a benchmark that got faster by doing less work is worse than none.
  `docs/triage.md` fixes the label taxonomy and the four rules that matter more
  than the labels.

- The first defect the benchmark set found: `String::new()` lowered to a bare
  `new()` on the Python lane (a `NameError` at run time, where `Vec::new()` had
  an explicit branch). Fixed next to `String::from`, covered by
  `tests/test_python_lane_specials.py`.

- Round 2 proposals, written before code: `docs/r2/` holds computation
  expressions (front-end desugaring, so every backend inherits it), structural
  conformance (shared typing, claims `E018` for an ambiguous candidate), lazy
  streams (Python first, native refuses by name, and the borrow and drop rules
  are stated in advance), and `#[tracing]` (erased by default, byte-identical
  output when off).

- Round 2-1, computation expressions: `result { .. }` and `option { .. }`
  scopes with `let!`, `return`, `return!`, plain statements between bindings and
  nesting. The parser rewrites the scope into an ordinary `match` (SPEC 15), so
  both tier-1 lanes carry it with no backend code and cannot disagree about it.
  `?` inside a scope is refused rather than aliased, because it exits the
  enclosing function; `let!`/`return!` outside a scope and a `return` that is not
  the last statement are parse errors with the original line and column. A
  user-defined builder (`bind`/`wrap`) is deferred to Round 3 (SPEC 15.5) because
  it would need generic associated methods that the native lane cannot be
  verified for on this host.

- The everyday library names answer instead of leaking the host object. Text
  gains `slice` (a signed index clamps the way a reader expects), `index_of`
  and `last_index_of` (`-1` for a miss), `includes`, `concat`, `replace_all`,
  `char_at` (empty past the end), `pad_start`/`pad_end`, `to_lower`/`to_upper`.
  Sequences gain `at`, `slice`, `to_reversed`, `to_sorted`, `with_index`,
  `join`, `includes`, `index_of`, `last_index_of`, `every`, `find_last`,
  `find_last_index` and `reduce_right`. Every one of these used to compile to
  `<value>.name(..)` and fail with a host `AttributeError`; `join` also
  stringifies each element, so `[1, 2, 3].join("-")` is `1-2-3` rather than a
  `TypeError`. `to_reversed`, `to_sorted` and `with_index` return a copy, so
  the original binding is untouched.

- `slice`, `index_of`, `last_index_of`, `includes`, `at`, `concat`, `char_at`,
  `pad_start`, `pad_end`, `to_lower`, `to_upper` and `replace_all` are answered
  by the value itself when a binding carries no annotation: one lowering asks a
  `String` for text and a sequence for elements, so `let v = ...; v.slice(1)`
  works for either without the type being guessed.

- `take(n)`, `drop(n)` and `to_array()` read from an iterator chain or a list
  and answer one: `v.iter().take(2)` is `[1, 2]` without draining the rest of
  the source, and `v.iter().drop(2)` is what is left. A count at or past the
  ends clamps instead of raising. `take` keeps Rust's lazy iterator on the
  native lane, so there it wants a `.collect()`; `drop`/`to_array` are named
  and refused there, because they materialise and `std` has no such member.

- `encode_uri_component` / `decode_uri_component` quote every reserved
  character, which is what one path segment or query value needs, while
  `encode_uri` / `decode_uri` keep the delimiters that structure a URI
  (`/ : ? # & =`) literal. All four answer `String`.

- `f64::PI`, `E`, `TAU`, `SQRT2`, `SQRT1_2`, `LN2`, `LN10`, `LOG2E` and
  `LOG10E` fold to literals beside the existing `NAN`, `INFINITY`, `EPSILON`,
  `MAX` and `MIN`. Scalars gain `floor`, `ceil`, `round`, `trunc`, `sqrt`,
  `cbrt`, `log`, `log2`, `log10`, `exp`, `sin`/`cos`/`tan`, their inverses and
  the hyperbolic pairs, `abs`, `sign`, `clamp`, `pow`, `hypot`, `min`, `max`,
  and the formatters `to_string_base`, `to_fixed`, `to_exponential`
  and `to_precision`. `min`/`max` still read as the sequence reductions when
  the receiver is a `Vec`.

- `static` declares storage: `static LIMIT: i64 = 10;` reads as a module global
  from any function, and `static mut COUNTER: i64 = 0;` can be written from one,
  including a nested one, with each write visible to the next read. The folder
  had been treating a `static` as a compile-time constant, which froze
  `COUNTER = COUNTER + 1` into `COUNTER = 1` and lost every bump after the
  first. `static mut` is python-lane only: native refuses it with `E007`, zig
  with a named refusal, c99 names `static mut`, wasm names the global.

- `move |args| body` parses with or without parameter types and captures by
  value when the closure is created: a later write to the binding is invisible
  inside it, and the binding stays readable outside. A plain closure keeps
  reading the variable, so it sees the write. The native lane emits `move`.

- `BinaryHeap<T>` is a max-heap: `push`, `pop` and `peek` work on the greatest
  element, `pop` and `peek` answer `Option` (`None` when empty), and `len`,
  `is_empty`, `clear` and `into_sorted_vec` match the other containers. `.len()`
  used to raise `TypeError` because it lowers to the host `len()` builtin.

- `OnceLock<T>` holds a static that is initialised once: `get_or_init(|| ..)`
  keeps the first value and skips later initialisers, `get()` is `Option`. The
  native lane already has the real type; zig refuses the declaration by name.

- `f64::NAN`, `f64::INFINITY`, `f64::NEG_INFINITY`, `f64::EPSILON`, `f64::MAX`
  and `f64::MIN` are constants, and `is_nan()`, `is_infinite()`, `is_finite()`
  answer for a float without a comparison, because `NaN == NaN` cannot ask the
  question. `f64::NAN.is_nan()` is `true`; printing still says `nan`.

- `LinkedList`, `FrozenSet` and `BitSet` exist. A list pushes and pops at both
  ends, reads `front`/`back` as `Option`, and has no index, because the real
  container has none. A frozen set is built by `set.freeze()` and is hashable;
  a bit set holds indices and counts set bits. `LinkedList` lowers to
  `std::collections::LinkedList`; the native lane refuses the other two and
  `freeze()` by name with `E007`.

- `a..<b` parses as the half-open range wherever `..` does, and `(1..<4).count()`
  is `3` — an argument-less `count()` is a length, not python's two-argument
  `range.count`.

- `f"hi {name}, n={n}"` splices values into a string. Holes are expressions,
  `{{`/`}}` are literal braces, and a bool renders as `true`/`false`. The value
  lowers to plain string concatenation, so the native lane needs only
  `format!("{}", ..)`. Format specifications are not part of it.

- `42.to_string()` lexes as an integer, a dot and a name, instead of a float
  literal with a stray name, which used to be `E003 expected RPAREN`. `1.` is
  still a float and `1..5` is still a range.

- Exceptions are declarable and catchable: `exception Name { field: Type }`,
  `raise expr;` and `catch { .. } handle e: T { .. }`, with `e.field` readable,
  `raise e;` rethrowing, and `e.cause()` returning the handled exception through
  `__context__`. An exception that escapes is `E002` at the line and column of
  the `raise`; `panic` now carries its position too, so `at: <unknown>` is gone.
  Native, zig, wasm and c99 refuse the declaration, the `raise` or the `catch`
  by name instead of failing inside their toolchains.

- `transpose()` moves the nesting both ways: `Ok(Some(1))`, `Ok(None)`,
  `Some(Ok(2))`, `None`, refusing a value whose inner type is the wrong shape.

- `try { ... }` is an expression of `Result<T, E>`. A `?` inside it failed the
  whole enclosing function before; the block now catches its own error and
  yields `Err(e)`. `try { Ok(1) }` is `Ok(1)`, not `Ok(Ok(1))`. `return`,
  `break` and `continue` are refused inside it by name, because a block
  expression cannot leave a frame.

- `const fn` parses, and a call whose arguments are all literals is folded at
  translation time: `square(4)` appears as `16` in the generated source.
  `square(v)` still calls. Compile-time evaluation is still literal folding and
  arithmetic over literals, not a general constant evaluator.

- `(a, ..rest)` binds a tuple of the remaining elements instead of the single
  element under the rest, and `(a, ..mid, d)` reads `d` from the end.

- `VecDeque` exists on the python lane (`push_back`, `push_front`, `pop_back`,
  `pop_front`, `front`, `back`, `get`, iteration, `rotate_*`), and the native
  lane emits `std::collections::VecDeque` as itself. c99, zig and wasm refuse it
  by name; zig used to reach its emitter and fail as a build error.

- Comparing two structs with `<` without `#[derive(Ord)]`, or using one as a
  `HashMap` key without `#[derive(Hash)]`, is `E001` at the expression, naming
  the derive. It used to be a bare `TypeError` at run time with no position.
  A hand-written `impl Ord` or `impl Hash` does not provide the operators and
  is refused by that name.

- `polyglot test --timeout SECONDS` runs the generated cases in child processes
  and kills a shard that misses the deadline, so a looping function becomes a
  timeout instead of a skip. A run without a deadline still skips it.

- `polyglot test --parallel N` splits the same cases across N processes and
  prints the serial output, failure order included; a source error still prints
  the checker's five-line diagnostic.

- `*value` projects through `impl Deref`. The runtime helper returned every user
  type unchanged, so a wrapper read as itself under the operator; it now calls
  the type's own `deref` after the wrappers it already owned (`Rc`, `Cell`,
  `Pin`, `ManuallyDrop`). Auto-deref of method calls is still not modelled, and
  `*p` on a type without `Deref` still returns the value instead of being
  refused.

- `sleep_ms(ms)` is a future, not a stall. Awaiting it suspends the frame and
  hands the loop to another task; the value is clamped at zero like the native
  helper.

- `spawn(future)` returns a handle. The task starts when the loop next runs and
  `handle.await` gives its value; calling it with no loop running is refused by
  name instead of returning a dead object.

- `select! { name = future => handler, ... }` waits for the first arm to settle,
  runs its handler and cancels the rest. Handlers are expressions.

- `async fn -> Result<T, E>` carries the `Result` through the awaitable, so a
  chain of `f().await?` works.

- `expr.await` parses. `await` is a keyword token, and the postfix `.` branch
  only accepted an identifier, so `work().await` was `expected field or method
  name after '.'` and the only usable spelling was the prefix `await work()`.

- `await` inside an `async fn` lowers to `await`. The `Await` branch refused
  every occurrence with `Await requires async context`, including the legal
  ones, so an `async fn` body could not await anything; the translator now
  tracks how deep inside `async fn` it is, and the refusal only fires below
  that, naming `async fn` and `block_on`.

- `block_on(future)`, `join!(a, b)` and `yield_now().await` drive frames. An
  `async fn` called from `main` used to hand back a coroutine object that
  nothing could run; `block_on` runs one on a private loop, `join!` runs two and
  returns their results, and `yield_now` is the suspension point that makes the
  interleaving visible.

- `iter().count()` and `iter().flat_map(f)` are iterator operations. Neither
  name was in the method registry, so translation fell through to the receiver
  and Python ran `list_iterator.count()`, which asks for an argument; `flat_map`
  did not exist at all.

- `BTreeSet::new()` is a `set()`, not a bare `new()`. `HashSet` already worked,
  so the ordered set was the only collection whose constructor reached the
  undefined name; its binding type is normalised to `HashSet` on the python lane,
  which does not model ordering.

- `[first, ..rest]` parses and binds the tail. Every `..` used to become a bare
  rest pattern without consuming the name, so the shape was a parse error even
  though both backends already knew how to bind it.

- Scope exits drop, on the Python lane. `drop(x)`, an `impl Drop` at the end of
  a block, the field order inside a dropping struct and the drop before
  `return` were already right, but `break` and `continue` left the loop body's
  locals alive until the function returned, so their destructors ran in the
  wrong order. The translator now records the droppable bindings of every open
  block and emits the reverse-order drop at the block tail and before a
  `break`/`continue` that leaves it. `mem::forget(x)` is supported and is a
  move: the destructor never runs, and using `x` afterwards is `E009`.

- `for x in &v { v.push(1); }` is refused. The loop's borrow has no binding, so
  the pass never saw it and the mutation went through, although rustc answers
  E0502. The synthetic holder covers the whole body and closes with the loop,
  and a list of `&mut self` methods now conflicts with a live shared borrow
  however that borrow was made.

- Trait conformance is now a shared pre-pass (`backends/trait_conformance.py`),
  so an impl that does not match its trait and a call that cannot satisfy a
  bound are `E001` on both lanes, with the same headline and the same line:
  an associated type the trait never declared, a GAT whose lifetime arity
  differs from the declaration, a required associated type the impl omits, a
  `for<'a>` binder the bound never uses (or binds twice), a generic call whose
  argument type is written down but has no `impl`, and a closure whose declared
  parameter does not match `for<'a> Fn(&'a T) -> R`.

- `Self::Item<'a>` parses: a lifetime may occupy a type-argument slot, and a
  parameter may write `&'a self`. Before this, a GAT use site failed with
  "expected pattern, got LIFETIME" even though the declaration itself parsed.

- The borrow check now refuses the four shapes it used to pass by. A second
  `&mut` of a place with a live borrow, any use of a place under a live `&mut`,
  a `&local` returned from a function, and a parameter returned under a
  lifetime the return type does not promise each get a five-line `E009`;
  two-input elision without a named lifetime is refused as "cannot infer" rather
  than guessed. The rule is one branch in the shared pass, so both backends
  refuse the same program with the same text; `tests/test_tier2_borrow_regions.py`
  covers ten shapes and `tests/consistency-cases.json` grew to twelve cases.

- `RefCell`'s run-time guard speaks the same `E009` as the pass. A refused
  `borrow` or `borrow_mut` used to surface as `error: already borrowed` plus a
  `RuntimeError` note; the CLI now maps it to a five-line diagnostic that names
  the earlier guard and tells you to drop it first.

- `Vec::new()` lowers to an empty list on the python lane. `HashMap::new` and
  `HashSet::new` had lowering branches; `Vec::new` did not, so a program that
  compiled produced `name 'new' is not defined` at run time — every
  `let mut v: Vec<i64> = Vec::new(); v.push(x);` in the docs was broken on
  execution while `check` stayed green. `Vec::with_capacity(n)` takes the same
  branch, since the list has no capacity to honour.

- `Pin<T>` lands with the one rule it can honestly keep: `Pin::new(value)` moves
  a value in, `*p` reads a `Copy` value and refuses to move anything else out
  with a five-line `E009`, and `&mut *p` is refused with its own sentence
  (SPEC 8.23.20, 10.263). The rule is one branch in the shared move checker, so
  the python and native backends reject the same program with the same text;
  native backs it with `PolyglotPin<T>` (`Deref`, no `DerefMut`, so Rust's
  E0507 says the same thing) and python with a `_Pin` that proxies reads. c99
  and wasm refused the type by name already; zig accepted it, reached its
  emitter and failed as "Zig build-lib failed", and now refuses it by name too.

- The three-way parity stage refuses to report on a backend it cannot run. CI
  installed `.[dev]`, which excludes `wasmtime`, while the stage asked for `wasm`
  on all four fixed seeds: each case recorded `E007` as an outcome, the
  comparison read `14` against `None` as a divergence, and the run looked like a
  nondeterministic numeric bug rather than a missing dependency (issue #5).
  `run_three_way_parity` now names the requirement before the first case —
  `the wasm backend needs wasmtime; install polyglot-lang[wasm]` — and the CLI
  exits 2 with that line instead of exiting 1 with a mismatch (SPEC 9.20, 11.67).

- `pylint -E` becomes a gate next to ruff, in `tools/finish.py`, `make check`
  and CI. The repository had listed pylint as a dev dependency for months and
  had never run it; turning it on with errors and fatals only — no convention,
  refactor or warning class, and no repository-wide disable list — found two
  real bugs on the first run. A `while let` loop called `self._infer_block`,
  which is named `_walk_block`, so every `while let` raised `AttributeError`
  before it could report a diagnostic; and a function with a declaration but no
  body and no `extern "C"` reached a diagnostic path that passed the line
  position for a keyword-only parameter, so it raised `TypeError` instead of
  `E003`. Turning the gate on also retired nine messages that were true
  statements about the code: `_fail` helpers annotated `-> None` although they
  always raise (now `NoReturn`), a protocol method whose implementations take
  two more keywords (now an overload), and four tests that assumed a dictionary
  value's type instead of asserting it (SPEC 9.24, 11.66).

- A c99 artifact loads on Darwin. The linker stamps the output path into a
  Mach-O library as its `install_name`, and the build wrote the library under
  a temporary name and renamed it, so the stamp named a file that never
  existed: a second translation unit linked and then aborted in the loader
  with a path no one had heard of. The build now stamps
  `-Wl,-install_name,@rpath/libpolyglot_c99.so`, the library's own name, and
  lets `-rpath` supply the directory — the same shape ELF already gets by
  recording no soname at all (SPEC 10.262).

- The C-linkage symbol assertions read `nm` the way each host spells it: GNU
  binutils wants `-D --defined-only`, Apple's `nm` has no `-D` and wants `-gU`,
  and Mach-O prefixes every C symbol with an underscore. Asking one way made
  the test pass only on a Linux runner, so the macOS job compared against an
  empty table (SPEC 10.262).

- `asm!` is scoped to x86-64 hosts. The template is the caller's text in AT&T
  syntax, and aarch64 has no AT&T mode, so the three host-compiler backends
  emit text the assembler rejects with a message about `%rax` — which is what
  the macOS arm64 runner saw from c99, zig and rust alike. `require_assembler`
  now refuses the call by name, naming the host, before any code is emitted
  (SPEC 8.23.18, 10.260).

- `#[derive(Hash)]` and `#[derive(Ord)]` join `Copy`, `Debug`, `Clone`,
  `PartialEq` and `Eq`: a hashed struct is a `HashMap` key on both backends and
  `Ord` compares fields in declaration order. `Ord` pulls in `PartialEq`, `Eq`
  and `PartialOrd`; a `f64` field is refused by name, because `NaN` would make
  the hash and the order disagree with Rust. A trait the program also
  implements by hand is dropped from the derive instead of duplicated, so a
  written `.clone()`, `{:?}` (`impl Debug` returning `String` from `fmt`) and
  `hash()` are what run (SPEC 8.23.19, 10.261).

- `asm!("template", [outputs], [inputs], [clobbers])` runs on three backends
  from one contract: the template is AT&T with `{k}` placeholders numbered
  outputs first, every output is read-write, and only `cc` and `memory` are
  legal clobbers. gcc spells it `__asm__ volatile ("add %1, %0" : "+r"(z) :
  "r"(w) : "cc")`, zig names its operands `%[o0]`/`%[i1]` and passes clobbers
  as `.{ .cc = true }`, rust keeps `{k}` and adds `options(att_syntax)`.
  Python and wasm refuse the call by name, because neither owns a register
  file (SPEC 8.23.18, 10.260).

- Lanes and masks arrive as `Vector<T, N>` and `Mask<N>`: the lane count is a
  value in the type, the binding must be annotated, and the surface is eleven
  static calls (`Vector::{splat,add,sub,mul,lt,gt,eq}`, `Mask::{select,any,all,count}`)
  plus the existing index forms. Python and native agree lane for lane; c99,
  zig and wasm refuse the type by name, zig pointing at its `SimdN<T>` mode.
  Masked loads and stores over memory are out of scope, because a `ptr` does
  not promise contiguous element layout (SPEC 8.23.17, 10.259).

- An annotated `[T; N]` binding now lowers to a Rust array on the native
  backend: `vec![...]` is a `Vec` and never unified with `[T; N]`, so
  `let a: [i64; 4] = [1, 2, 3, 4];` did not compile there and fixed-size
  arrays existed on the Python backend alone. Indices that are not `usize`
  are now converted instead of passed through, because Rust indexes with
  `usize` only and `a[i]` with `i: i64` failed the same way. `Vec` bindings
  are untouched (SPEC 10.258, 11.61).

- `Condvar` pairs with `Mutex`: `wait(guard)` hands the mutex back while the
  thread parks and returns the guard re-acquired, so the caller keeps exclusive
  access across the wait. The notification is sticky — `notify_one`/`notify_all`
  increment a counter the next `wait` consumes — so a notify that arrives before
  anyone waits is not lost and a `wait` with a pending notification returns
  without parking. That is deliberately not the platform contract, and it is
  what lets python and native agree without a scheduler (SPEC 8.23.16, 10.257).
  The c99 and zig backends now refuse the whole thread and lock layer by name
  instead of failing inside `cc`/`zig` with "unknown enum variant".

- The native `Mutex` stopped wrapping `RwLock`: `*m.lock()` now reads and writes
  through a guard over a real `std::sync::Mutex`, which is also the handle
  `Condvar::wait` hands back. Before this the native backend failed to compile
  any program that dereferenced a mutex guard.

- `union` is one storage with several views, and the four backends agree on
  bits rather than on fields: `union U { a: i64, b: f64 }` written through `a`
  and read through `b` reinterprets the same bytes on Python (`bytearray` +
  `struct`), C99 (`typedef union`), Zig (`extern union`) and Rust
  (`#[repr(C)] pub union`, field access in `unsafe`). Fields are scalars only —
  a `String` field would turn the overlap into an ownership question with no
  shared answer — unions cannot be generic, and a union value cannot cross the
  Python module boundary: C99 keeps the symbol but drops it from its `ctypes`
  binding and Rust refuses the signature. The wasm backend has no overlapping
  storage and now refuses the declaration instead of reading the wrong offset
  (SPEC 8.23.14, 10.255).

- `#[no_mangle]` and `extern "C"` make a symbol part of the C ABI, and the test
  is another translation unit linking against the artifact: C99 drops its `pg_`
  prefix, Zig emits `export fn ... callconv(.c)`, Rust emits
  `#[no_mangle] pub extern "C" fn`, and `nm -D` shows the plain name. A
  body-less `extern "C" fn llabs(x: i64) -> i64;` is the import half — C99 and
  Zig emit a prototype, Rust an `unsafe extern "C"` block with `unsafe` calls,
  and the program resolves the real libc symbol at load time. Python has no
  linker, so it type-checks the call (including arity) and raises at run time;
  `check` still catches `llabs(1, 2)`. Two functions cannot claim one symbol and
  a generic function cannot be a C export. The wasm backend refuses both a
  foreign declaration and a C-ABI export at the declaration (SPEC 8.23.15,
  10.256).

- SIMD masking and inline assembly stay on the skip list with sharper reasons:
  both need a type-system-level answer (vector and mask types; a register
  allocation contract) that Python and C99 cannot express, and a Zig/Rust-only
  version would break backend parity.

- English is the shipped default for `explain` and for the diagnostic block, and
  `--lang` is the switch everywhere it matters: `check`, `run`, `build` and
  `fix` now all carry the flag that only `explain` and `check` had, with
  `POLYGLOT_LANG` as the shell-wide equivalent. `--lang zh-Hant` prints the
  Chinese frame — the catalog's own title/meaning/tip, the compiler's sentence
  kept verbatim under `原文` — while any catalog without an envelope and any
  uncoded diagnostic keep the English block untouched. LSP diagnostics,
  `--json` and exception text stay English (SPEC 8.23.13, 10.254, and the
  revised 10.120).

- Test policy: JIT tests carry a `jit` marker and run in a dedicated macOS
  arm64 job that asserts the host before starting; external-checkout audits are
  marked `integration` and host-dependent hotpatch probes are isolated there
  too; `python tools/check_skips.py` fails on any skip that is not in the
  reviewed allowlist. The default suite is now 4015 passed, 0 skipped.

- `Box<dyn A + B>` keeps both bounds through parsing and lowers to one merged
  vtable on Python, C99 and Zig; a concrete value must implement every bound
  and a repeated bound or a method shared by two bounds is rejected
  (SPEC 10.252).

- `#[non_exhaustive]` survives parsing on `EnumDecl` and is emitted by the
  Rust backend; `Iterator::map` on `v.iter()` is now a lazy generator/`Map`
  that only runs on consumption, while `Vec::map` stays eager; and
  `Fn`/`FnMut`/`FnOnce` generic bounds stay generic, lowering to real Rust
  callable bounds instead of defaulting `F` to `i64` (SPEC 10.249-10.251).

- Added the type-system foundations for higher-ranked bounds, generic
  associated types and field-level borrow splitting: `for<'a> Fn(&'a T)` and
  GAT signatures survive parsing, `check` validates unused binders and duplicate
  parameters, and `&mut s.a` / `&mut s.b` are tracked as disjoint place paths
  while a whole-struct borrow still conflicts with a field borrow (SPEC
  10.246-10.248).

- The Rust/PyO3 GIL module gained twenty extension helpers: detach/attach state
  aliases, a static transition graph, nesting checks, batch snapshots and owned
  handles, borrow-to-owned conversion, refcount audits, RAII guard maps, nested
  drop order, resource cleanup skeletons, extended async `Send`/`Sync` and
  lifetime checks, capture plans, contention and cost models, plan validation,
  a compile check, a line-numbered audit report, and a documentation example
  (SPEC 10.56.1-10.56.20).

- `ptr::alloc` returns a `Copy` pointer handle with `read`, `write` and
  `free` (SPEC 10.245).

- `thread::spawn` runs a closure on a real thread and `join` returns its
  value; `Barrier` makes threads meet (SPEC 10.243, 10.244).

- `MaybeUninit<T>` starts without a value; `write` fills it and
  `assume_init` reads it once (SPEC 10.242).

- `mpsc::channel` carries `i64` from a sender to a receiver; `recv` yields
  `None` instead of blocking (SPEC 10.241).

- `AtomicI64`/`AtomicBool` and friends take an `Ordering` token, and
  `Mutex`/`RwLock` hand out guards over one value (SPEC 10.239, 10.240).

- `RefCell<T>` checks borrows at runtime, `UnsafeCell<T>` writes without
  checking, and `ManuallyDrop<T>` suppresses a destructor until `take`
  (SPEC 10.238).

- `Box<T>`, `Rc<T>` and `Arc<T>` are owning pointers: `*x` reads through,
  auto-deref reaches methods, `Rc::strong_count` counts clones, and a struct
  field may hold one (SPEC 10.237).

- A user `fn drop(&mut self)` is the type's destructor: it runs at scope exit
  in reverse order, on an explicit `drop(x)`, and when a by-value callee
  returns, on both backends (SPEC 10.236). A drop type cannot derive `Copy`.

- `PhantomData<T>` is a real marker: a struct may declare a marker field, and
  the value is `Copy` for every `T`; `{:?}` prints `PhantomData` on both
  backends (SPEC 10.235).

- `#[derive(Copy)]` makes a struct a value type: it survives a move, a `drop`
  and a by-value parameter, and mutating a copy leaves the original alone on
  both backends (SPEC 10.234). An owned field such as `String` is rejected.

- `#[derive(Debug, Clone, PartialEq, Eq)]` is emitted by the native backend and
  `{:?}` prints the same text on both backends (SPEC 10.233).
- Bool `{}` output is `true`/`false` on the Python backend too.

- `polyglot new NAME --workspace` writes a `polyglot.toml` workspace with
  `core`/`app` members, and `polyglot workspace list|check` reads it
  (SPEC 10.232).

- `catch_unwind(|| expr)` recovers a panic as `Err(message)` on both backends
  (SPEC 10.230).
- A closure body carrying statements is rejected by the Python backend instead
  of silently losing them (SPEC 10.231).

- `Result::context(message)` prefixes an error layer, so chained calls read
  outermost first on both backends (SPEC 10.229).
- An `Err(e)` arm in a match expression binds the message, not the native
  exception object (SPEC 10.229).

- `docs --export DIR` writes a self-contained HTML bundle (escaped, one page
  per markdown file plus an index), `docs --watch` re-lists on changes, and
  `docs --serve --open` opens the bound URL (SPEC 10.228).

- `visualizer --theme dark|light|auto`; `light`/`auto` append a palette override
  and `auto` follows `prefers-color-scheme` (SPEC 10.227).

- `bench` takes `--iterations` (alias of `--rounds`), `--warmup N`, `--profile`
  and `--compare FILE`; all remain informational (SPEC 10.226).

- `#[verify]` is now a compile-time gate: the marked function must lie in
  Frame H's bounded scalar subset and every explored path must be decidable,
  otherwise compilation stops with `E002` or `E003` (SPEC 10.225).

- `polyglot test --generate --filter NAME` narrows the generated cases to
  functions whose name contains `NAME`, and lists the excluded functions in the
  skipped section with that reason (SPEC 10.224).

- `Option::filter` takes its closure by reference on the Rust lowering, and an
  `Err(e)` arm binds the error message instead of the `PyErr` display, so both
  backends print the same text (SPEC 10.222).
- `?` on a carrier different from the function's return type is rejected by one
  shared check with the same `E003` text on both backends, instead of a Python
  `AttributeError` and a rustc `E0277` (SPEC 10.223).

- A user type implementing `trait Iterator { fn next(&mut self) -> Option<i64>; }`
  now drives `for x in it`: the Python lowering gives the type `__iter__`/
  `__next__`, the Rust lowering drains it with `while let Some(x) = temp.next()`,
  and `for x in vec` is recorded as the consuming `IntoIterator` form whose later
  use is `E009` (SPEC 10.220, 10.221).

- `if`/`match` branches are block-valued: a branch may hold statements and
  yields its tail, or `()` when it has no tail. The front end no longer raises
  `E003` for a branch with statements, and the Python lowering keeps the
  branch value instead of falling through to `None` (SPEC 2.10, 10.219).

- `Option::Some(x)` and `Option::None` as paths now produce option values on
  the Python lowering too; a returned `Option::Some` used to raise `NameError`
  (SPEC 10.218).

- `filter`, `take_while`, `skip_while`, `collect` and chained adapters now agree
  on both lowerings; `filter` had been rejected by the Rust compiler because
  the iterator hands a reference (SPEC 10.217).

- `module_path!()` folds per file to that file's module name, the same stem
  the namespacing pass gives an imported module (SPEC 10.216).

- Byte strings `b"..."` lower to a vec of byte values, and `include_bytes!`
  folds a file's contents into the same shape at compile time (SPEC 10.214,
  10.215).

- Format macros accept inline holes: `println!("n = {n}")` substitutes the
  binding, and `{x:.2}` means two decimals on both the Python and Rust
  lowerings (SPEC 10.212, 10.213).

- Integer arithmetic folds through named integer `const` values as well as
  literals, and overflow names the operands whichever spelling was used
  (SPEC 10.211).

- An array length in a type annotation is now enforced: a `const N` is
  resolved into `[T; N]` and an initialiser of the wrong length is a compile
  error (SPEC 10.210).

- `if let` chains (`if let A = x && let B = y`) test left to right, evaluate
  the next value only after the previous pattern matched, and run the `else`
  once on any failure (SPEC 10.209).

- Triple-quoted and raw string literals are specified to span lines, with
  tests pinning the newline and escape behaviour (SPEC 10.208).

- `tools/finish.py` (also `make finish`) runs the finishing gates, prints the
  head commit and the worktree state, and only says GREEN when everything
  passed and nothing is uncommitted.

- `while let` takes a guard: the loop binds the pattern, tests the guard and
  ends when the guard is false (SPEC 10.207).

- Integer arithmetic over literals folds at compile time and rejects a result
  outside i64 instead of wrapping it per backend (SPEC 10.206).

- `static_assert!` folds a constant condition at compile time: false stops
  the build, true leaves no statement (SPEC 10.205).

- `lsp --port N` serves the language server over loopback TCP, and
  `--log FILE` records requests and notifications (SPEC 10.204).

- `where T: A + B` on functions, structs and impl blocks folds into the
existing generic bound list (SPEC 10.203).

- `--cfg KEY=VALUE` drives `#[cfg(...)]` item gating and folds `cfg!(...)`
  to a boolean; unconfigured keys are false (SPEC 10.202).

- `test --coverage --json/--html` and `test --generate --fail-fast` (SPEC 10.201).

- Builtin expression macros are folded before code generation:
  `stringify!`, `concat!`, `line!`, `column!`, `file!`, `env!`,
  `option_env!`, `include_str!` and `compile_error!` (SPEC 10.200).

- Attribute arguments keep their quotes and the keyed `#[name = "…"]` form
  round-trips, so `#[deprecated(note=…)]`, `#[doc(hidden)]` and
  `#[must_use = "…"]` reach the Rust backend as written (SPEC 10.199).

- Batch 29 verifies the shared `--json/--color/--save-as/--compare/--section`
  surface on telemetry, timings and cache; custom derives are skipped.

- Batch 28 records the position/string builtin macros as skipped and verifies
  the visualizer transport flags.

- Batch 27 records the parsing-time builtin macros as skipped; the `check`
  flags stay one command.

- `bench --json` reports the stage medians as one object while keeping the
  informational contract (SPEC 10.63); cfg/include_str/env macros and the
  remaining bench flags are skipped.

- Batch 25 records the callable/generator traits as skipped and verifies the
  docs server flags as one command.
- Batch 24 records the atomic/memory-wrapper types and the test-runner
  transport flags as skipped; coverage stays a text report.

- Batch 23 records the locking, channel, thread-spawn and debugger-trace items
  as skipped; the debugger stays function-level.

- Batch 22 records PhantomData/Box/Rc/RefCell/Arc and the LSP transport
  flags as skipped; `telemetry --section hotpatch` is verified.

- Batch 21 verifies `impl Trait` returns and the stdin/result-file surface
  (`exec --stdin/--result-file`, `compile --stdin --backend ... --trusted`,
  `run/build --error-format json`); where clauses, multi-bound `dyn` and GATs
  are recorded as skipped.

- `Default` impls run on Python and Zig, unused Zig parameters are discarded
  rather than renamed, and the skip table is audited for reasons
  (SPEC 10.197).

- Batch 19 pins the trait checker's builtin table, its container
  over-approximation and its documented gaps (SPEC 10.196); the docs views
  `--test/--coverage/--json/--search/--index` are verified as one command.

- Batch 18 records the async and visualizer-export items as skipped with
  reasons (SPEC 11.3 keeps async parity tests out while the model is
  Experimental; `graph --format svg` remains the SVG export).

- Batch 17 re-checks that `check --fix/--watch/--quiet/--json` and
  `explain --json` are one command surface rather than duplicates
  (items 166-170); error-chain items are in `docs/skipped-items.md`.

- `new --template hello|counter|math|starter` writes a runnable starter for
  each shape; the counter template prints only what it can interpolate
  (SPEC 10.195).

- `debug --watch` re-runs the debugger on file changes, and `repl --history`
  appends session lines to a history file (SPEC 10.193-10.194).

- `polyglot fmt` formats files with the same whitespace rules as the LSP:
  `--check` reports drift without writing, `--config` sets the indent width
  (SPEC 10.192).

- Trait impls (`From`, `Clone`, `PartialEq`, `Hash`) run on the Zig backend
  too: `&self` receivers became `*const T`, `P::from` resolves to the impl's
  free function, and `==` dispatches to `eq`. `parity --json` and
  `graph --format dot|json|svg` joined the machine-readable surface
  (SPEC 10.189-10.191).

- Function attributes `#[inline(always)]`, `#[cold]`, `#[track_caller]` and
  `#[allow(...)]` now reach the Rust backend as written, and `check` gained
  `--json`, `--quiet` and `--watch`; `explain --json` and `rename --dry-run`
  complete the machine-readable surface (SPEC 10.186-10.188).

- LSP: `textDocument/formatting` runs the shared whitespace formatter over the
  whole document, `textDocument/rename` rewrites a document-local name from
  lexer tokens (comments and strings untouched), and folding groups runs of
  import/use/mod lines (SPEC 10.183-10.185).

- `polyglot run` gained `--benchmark --rounds N` (min/median/max, labelled as
  host timing) and `--coverage` (function coverage after one `main()` run);
  `polyglot check --fix` applies the first safe `fix` edit and re-checks;
  `polyglot new --minimal` omits the README (SPEC 10.179-10.182).

- DX: `docs --json/--coverage/--index/--search/--test` views over the `///` reference (SPEC 10.173-10.177); constant expressions confirmed by test (SPEC 10.178).

- DX: `profile --hotspots` shows only the program's functions (SPEC 10.172); match ergonomics confirmed with an explicit test (SPEC 10.171).

- Core: `async fn` is accepted in trait signatures and impl bodies (syntax and check level only; no scheduler) (SPEC 10.165).
- LSP: prepare-rename, linked editing, moniker, file-watch republishing and operator semantic tokens (SPEC 10.166-10.170).

- Core: associated type names are kept on `TraitItem` and an `impl` that omits one reports E006; `Self::Item` parses in signatures (SPEC 10.161).
- LSP: dead bindings are published with the Unnecessary tag, and range/on-type formatting are implemented with a whitespace-only formatter (SPEC 10.162-10.164).

- DX: `explain --example`, function-level `test --coverage`, and `repl --load` (SPEC 10.158-10.160).

- LSP: workspace symbols, call hierarchy and type hierarchy over the open buffers (SPEC 10.157).

- LSP: document highlight and selection ranges (SPEC 10.156).

- Language server: inlay hints report the reconstructed type after an
  unannotated `let` (SPEC 10.153); `mod foo;` loads a sibling module file and
  names it after the declaration (SPEC 10.154); `use module::name [as alias];`
  binds the mangled symbol in the declaring module (SPEC 10.155).

- LSP: completion expands an enum path into its variants (`EnumMember` items with
  the qualified payload in the detail), and the server answers
  `textDocument/signatureHelp` for free and associated calls with the active
  argument; method calls resolve by name across every `impl` (SPEC 10.151-10.152).

- WASM: the backend now owns a linear memory (exported as `memory`) with
  `polyglot_alloc`/`polyglot_free`/`polyglot_reset`: a first-fit allocator over
  16-byte `[size][next]` headers, 8-byte aligned, with page-granular growth and
  a free list (SPEC 13.2.9). `String` is an `i32` pointer to
  `[i32 len][utf-8 bytes]`, literals are packed into the data segment, and
  `len`, `+`, `==`/`!=` lower to memory operations (SPEC 13.2.8).

- WASM: `print`/`println` lower to four `env` host imports (`i64`, `bool`,
  `String`, newline), a zero-argument `main` is additionally exported as
  `polyglot_run`, host-I/O requests raise the new `E013`
  (`WasmUnavailableError`) naming the construct and its span, and
  `polyglot build --backend wasm --emit-wasm --emit-source-map` writes the
  binary and a JSON function-to-source map (SPEC 13.2.10-13.2.12). Covered by
  `tests/test_wasm_memory.py` (wasmtime) and `tests/test_wasm_browser_abi.py`
  (Node `WebAssembly`).

- README split into layers: the front page keeps the intro, Quick Start,
  positioning and test status under 80 lines; the CLI reference and verification
  commands move to `docs/cli.md`, the tier/parity/Zig/C99/boundary material to
  `docs/backends.md`, and the E001-E012 table to `docs/error-codes.md`. Text is
  moved, not rewritten, and the cross-references in README, GUIDE, SPEC and
  NOTES follow the new homes.

- Zig: `Vec<T>` is a value type with the structural methods, `Vec` indexing,
  indexed assignment and `for` iteration lower to it, and a local vector is
  released only when an escape scan proves the buffer stays in the function
  (SPEC 8.12.24, 10.149).

- Zig: enum variants with multi-field payloads lower to named payload structs,
  `match` binds payloads with `=> |x|` and exhaustive switches drop the
  unreachable `else` prong (SPEC 8.12.25).

- Zig: `String` equality, ordering and concatenation lower to `std.mem.eql`,
  `std.mem.lessThan` and `std.mem.concat` instead of being refused
  (SPEC 8.12.26).

- Zig: generic function calls pass the type arguments inferred from the call
  site (SPEC 8.12.28), capture-free closures lift to a top-level function and
  bind as a function pointer, and a capturing closure is refused with `E008`
  naming the variable (SPEC 8.12.29, 10.147).

- Zig: `Box<dyn Trait>` lowers to a `Dyn<Trait>` value holding a data pointer
  and a vtable generated per (trait, impl), with owner-qualified impl function
  names so two impls of one trait no longer collide; boxed trait objects are
  not freed at scope exit (SPEC 8.12.30, 10.148).

- Zig: slice patterns over a `Vec<T>` lower to element-count checks with
  index-read bindings, for both a whole-pattern slice and a nested
  `Vec<Vec<T>>` element (SPEC 8.12.27, 10.150).

- Telemetry redaction now covers macOS's resolved `/private/tmp` prefix. pytest
  basetemp arrives as `/private/tmp/...` because `/tmp` is a symlink, and the
  scrubber matched only `/tmp`, so a snapshot could carry the real temp path.

- Slice patterns now match through a `Vec` at the position where the slice
  lives: a struct field, an enum payload and a `Vec<Vec<i64>>` element all lower
  to the right slice view on the native backend, so the previously skipped
  payload, field and nested cases run on both backends. One slice arm plus a
  wildcard fallback is supported; a second slice arm or a guard is refused
  (SPEC 8.4, 10.4, 10.146).

- C99: `Box<dyn Trait>` lowers to a malloc'd value plus a generated vtable. A
  trait impl becomes receiver-first functions plus one vtable slot per method,
  both derived from the same body; boxed values are freed by the existing
  scope-exit drop registry. `&mut self`, method parameters, non-scalar results
  and impls for structs with owning fields are refused by name (SPEC 10.145).

- Trait objects now erase through one `_lower_to_type` entry at every site that
  knows a declared type, and they also survive as enum payloads, answer
  `downcast::<T>()` with an `Option`, and mutate through a `&mut self` method
  (SPEC 10.143-10.144).

- `[T; N]` annotations, `pair.0` tuple fields (read and write), generic type
  aliases with parameter substitution, and `Vec<Box<dyn Trait>>` /
  `Box<dyn Trait>` struct fields all work on the Python backend (SPEC
  10.140-10.142).

- `Box<dyn Trait>` now dispatches at run time on the Python backend: a dyn
  annotation boxes the concrete value behind a method table built from the
  trait, a dyn parameter or factory result answers the concrete impl's method,
  and a missing impl names the trait item instead of raising a bare
  `AttributeError`. A plain `Box::new(v)` is the value itself (SPEC 10.139).

- A trait method with a body is now a default: an `impl` that omits it still
  answers the call, an impl body overrides it, and a bodyless declaration
  raises `NotImplementedError` at the call instead of vanishing (SPEC 10.138).

- C99 `v.rotate_left(n)` / `v.rotate_right(n)` rotate through a temporary
  buffer that is freed in the helper, abort above `len`, and work on element
  pointers (SPEC 10.137).

- C99 `String` gains `starts_with`, `ends_with` and `contains` as borrowed
  `strncmp`/`strcmp`/`strstr` predicates that never copy (SPEC 10.136).

- C99 `Result::ok()` / `Result::err()` return the payload as `Option`, and
  `Option::take()` empties the slot and returns the old value; both need a
  named receiver (SPEC 10.135).

- C99 `v.sort()` performs a pointer-only insertion sort, ordering numbers with
  `>` and strings with `strcmp`, duplicates preserved and the O(n^2) cost
  documented; a shared `&Vec` is refused (SPEC 10.134).

- C99 `v.insert(i, x)`, `v.remove(i)` and `v.reverse()` lower to per-element
  helpers with `memmove` tail shifting and an abort on a bad index; a shared
  `&Vec` is refused (SPEC 10.133).

- C99 `v.swap(i, j)` exchanges two Vec slots through a per-element helper
  that aborts on an out-of-range index; a shared `&Vec` and a wrong
  argument count are refused (SPEC 10.132).

- The C99 backend lowers `Option`/`Result` tag predicates and fallbacks:
  `is_some`, `is_none`, `is_ok`, `is_err` compare the variant tag, and
  `unwrap_or` selects the success payload or the supplied default; closure
  taking `map`/`unwrap_or_else` stay unsupported (SPEC 10.131).

- The LSP answers `textDocument/foldingRange`: one region per brace block
  and one per consecutive comment run, from a conservative line scan
  (SPEC 10.130).

- C99 `let Pt { x, y } = p;` copies scalar and borrowed-`String` fields out
  of a temporary; an owning field or a nested pattern is refused by name, and
  tuple destructuring stays a documented C99 exemption (SPEC 10.129).

- A CLI command writing to a closed pipe (`polyglot explain E001 | head`) exits
  141 quietly instead of printing a `BrokenPipeError` traceback (SPEC 10.128).

- C99 `Vec::get(i)` returns `Option<T>` with a bounds test: a negative index
  and an index at or past `len` are `None`, and the helper is generated per
  element instantiation (SPEC 10.127).

- C99 `match` accepts `_` in a payload slot: `Some(_)`, `Ok(_)`, `Err(_)` and
  `Shape::Pair(_, b)` test the tag and bind nothing, so `Vec<String>::pop`
  results are consumable (SPEC 10.126).

- C99 `Vec::pop()`, `Vec::first()` and `Vec::last()` return `Option<T>`:
  one generated helper per element instantiation, `None` on an empty vector,
  `pop` needs a mutable receiver, and `pop` on a borrowed `Vec` is refused by
  name (SPEC 10.125).

- C99 `Vec::is_empty()` and `Vec::contains(x)` land: one `<vec>_contains`
  helper per element type, `strcmp` for `String` elements, both usable on a
  borrowed receiver (SPEC 10.124).
- C99 enum variants may carry several scalar payload fields: the union member
  becomes an anonymous `struct { f0, f1, ... }`, construction and destructuring
  take one argument per field, arity mismatches are refused by name, and drop
  arms cover each owning field (SPEC 10.123).
- C99 struct returns transfer ownership: a struct with a `Vec` field gets a
  generated `__poly_drop_<Name>`, the callee moves the returned local out of
  its frame, the caller drops the result, and building a field from an
  existing owned local is refused by name (SPEC 10.122).
- C99 struct parameters whose fields own no buffer cross by value as the
  `pg_<Name>` typedef; a `Vec` field is refused by name because a copy would
  duplicate the buffer pointer (SPEC 10.121).
- Traditional Chinese is the default message language: `--lang`, then
  `POLYGLOT_LANG`, then `zh-Hant`; `--lang en` still serves the generated
  English catalog, and the explainer labels are translated (SPEC 10.120).
- C99 `&mut Vec<T>` parameters borrow a non-const pointer: `push`, element
  assignment and `len` work through it, an existing `&mut` parameter forwards,
  and borrow-kind or temporary misuse is refused by name (SPEC 10.119).

- C99 `&Vec<T>` parameters are borrowed const pointers: `len` and read-only
  indexing work through the pointer; `push`, element assignment, `&mut` and
  temporaries are refused by name. A `-> Vec<T>` return transfers ownership to
  the caller, which drops the vector at scope exit (SPEC 10.118).
- C99 `Vec<T>` instantiates one `pg_vec_<element>` struct per element type
  (`i64`, `bool`, `f64`, and borrowed `Vec<String>`); `push`, index, `len` and
  scope-exit drops follow that instantiation (SPEC 10.117).
- C99 `own s: String` parameters take ownership: the callee frees the buffer
  at every exit, and the caller moves an owned value in (SPEC 10.116). Borrowed
  arguments such as literals are refused by name.
- A String-returning function whose result is an allocating concatenation now
  returns `char *` and transfers ownership; a `let` bound to that call frees it
  at scope exit (SPEC 10.115).
- C99 `let`-bound String concatenation is owned: `pg_string_concat`, `char *`
  binding and `__poly_drop_owned_String` at every scope exit; other positions
  are still refused by name (SPEC 10.114).
- C99 folds adjacent string literals (`"foo" + "bar"`) at compile time;
  variable concatenation is still refused by name (SPEC 10.113).
- `#[lock(rank = N)]` on functions and structs is enforced statically: a
  lower-rank call to a higher rank is `E010` with a witness chain (SPEC 10.112).
- Struct fields must be `pub` to be constructed or destructured from another
  module (`E011`); `value.field` stays out of scope (SPEC 10.110).
- LSP go-to-definition now jumps across `import` using the symbol table
  (SPEC 10.111).
- The stdlib now uses the same per-file name spaces as any import: `math::abs_i64`
  resolves, `include!`-spliced prelude copies stay in the includer's scope
  (SPEC 10.109).
- Mangled import names now have a symbol table: `Program.symbols` maps them
  back to `file::name`, `polyglot symbols` prints it, and verbose tracebacks
  and diagnostics demangle before printing (SPEC 10.108).
- `import` now creates a name space: imported declarations are mangled with the
  file stem, unqualified uses resolve when exactly one file exports the name,
  and `file::name` disambiguates. Two files exporting the same name unqualified
  raise `E012` (SPEC 10.107). `include!` and the stdlib stay flat.
- `pub` is enforced across imports: using a non-`pub` declaration from
  another `.poly` file raises `E011`, naming the declaring file. Private items
  remain callable inside their own module; namespacing is still flat
  (SPEC 10.106).

- `import name;` / `import name.poly;` without quotation marks, resolved
  local-first (`name.poly`, `name/index.poly`), then `~/.polyglot/lib`, then
  stdlib. A same-named module in a later root produces a shadow warning; a
  missing import suggests near-miss module names (E006). Visibility and
  namespacing are still flat — see SPEC 10.105.

### Language

- `#[terminates]` accepts mutual recursion when every call in the cycle keeps
  each integer parameter non-increasing and decreases at least one; cycles
  without a common measure still report `E002`.
- `let` tuple and struct destructuring bind on both backends instead of `E003`
  on Python.
- `while let Some(x) = it.next()` drains `Vec::iter()` on both backends;
  `Iterator::next` exhaustion becomes `None`.
- Constant patterns are covered by parity tests on both backends. `box` patterns
  remain Python-only: the language has no `Box<T>` type, recorded as an
  exemption (SPEC 10.103).
- Version 0.5.0.

- Function-level change plans hash each function's shape and expand changed
  functions through callers; the language server skips re-publishing diagnostics
  when the hashes are unchanged. Checking itself remains whole-program and the
  plan says so.
- `polyglot lint --cross-file ROOT` decides uncalled functions over every file
  under the root and lists unparseable files as skipped.
- `polyglot refactor` suggests loop-to-for rewrites and extract-function
  candidates without editing anything.
- `polyglot game` is one plain-text level: an `E001` width mismatch, two edits,
  and the chosen edit checked by the compiler.
- `polyglot parity --report --out FILE` writes the comparison as a standalone
  HTML page with agree/differ/unavailable status.
- `polyglot fix --cross-backend` runs a file on both backends and, when Python
  accepts it and native rejects it, prints the native code with one verified
  next move. A missing toolchain is exit 2 (unavailable), never a mismatch.
- LSP completion appends type-aware snippets: `vpush` on a `Vec<i64>` receiver
  expands to `v.push($1)`; an invisible receiver gets nothing.
- `polyglot test --stub` emits one empty `#[test]` per modelled signature, with a
  body that has the declared return type, and lists signatures it cannot stub.
- `polyglot graph <file> --out deps.svg` writes a dependency-free SVG call graph,
  laid out by distance from a root and terminating on cycles.
- `polyglot why --file` reports declared vs reconstructed types for every typed
  binding, marks literal adaptation separately from conflicts, and says the walk
  is reconstructed because the checker records no unification steps.
- `polyglot docs --generate PATH --out FILE` builds a Markdown API reference from
  `///` blocks, pairing each block with the declaration directly below it and
  ending it at a blank line. Signatures are rebuilt from the AST, and public
  items without a block are listed under "Missing docs" rather than omitted.
- `tools/perf_regression.py` compares the median of five runs of a fixed workload
  against `tools/perf-baseline.json` and fails past a 1.35 ratio. `--record`
  rewrites the baseline with the host and version; the tool is a tripwire for
  accidental slowdowns, not a cross-machine benchmark.
- Diagnostic prose is extracted into `i18n/en.yaml` and `i18n/zh-Hant.yaml`;
  `polyglot explain --lang` and `polyglot check --beginner --lang` read them and
  state that code samples and inline compiler messages stay English. An unknown
  language exits 2 with the list of available ones. The catalogs are a flat
  key/value YAML subset, so no new runtime dependency was added.
- `polyglot diff --animate --out FILE` writes a self-contained page that marks
  changed and removed declarations and steps through them. It says in its footer
  that it highlights declarations rather than re-laying out the tree.
- `polyglot explain --wiki --out FILE` generates `docs/error-codes.html` from the
  same explainer table the CLI prints, with one anchored section per code and
  every field HTML-escaped.
- `polyglot parity <file>` runs the same file on the Python and native backends
  and compares stdout, exit status, error code and `main()`'s value. A missing
  toolchain is reported as unavailable (exit 2), a one-sided code is explained
  as a coverage limit, and equal codes with different output are called a parity
  bug.
- The language server answers `textDocument/codeLens` with caller and test counts
  above every function and `impl` method, resolved through `codeLens/resolve`.
  The lenses are read-only: there is no `workspace/executeCommand` handler and
  the server does not pretend otherwise.
- `assert_type::<T>(expr)` is checked at compile time against the inferred type,
  fails with `E001` naming found and expected, and produces no runtime value. It
  gets its own diagnostic text because a cast is not the fix for a wrong assertion.
- `polyglot check --beginner` keeps the standard block and adds a plain-language
  paragraph that names the kind of mistake. It never presents a cast or a guard
  as the fix, and it says so when a code has no plain text.
- `polyglot debug <file>` is a REPL debugger with function-level breakpoints,
  `step`, `continue`, `locals`, `print <name>`, `where`, and `quit`. Breakpoints
  are function-level because generated code carries no source lines; inspection
  is by name rather than by evaluating an expression in the live frame.
- `polyglot profile` compiles outside the measurement and then runs `main()` under
  `cProfile`, labelling the file's own functions apart from the runtime helpers
  the translator injects. Self and inclusive times are both shown; the output
  states that instrumentation overhead is included.
- `polyglot diff <before> <after>` compares declarations by shape: signatures,
  modifiers, attributes, struct fields, enum variants, constant values, impl
  trait, and body structure. A body change is reported as a node-count delta,
  or as an equal count with a different structure — never as a line diff.
- `polyglot test --generate` derives boundary-value cases from each signature,
  varying one parameter at a time, and checks termination, the declared return
  type and repeatability. It does not check correctness; there is no oracle,
  and the output says so. Loops and recursion are skipped, not timed.
- `polyglot migrate` applies versioned rewrite rules, re-checking each result
  with the translator and dropping an edit that does not compile. The 0.4 to
  0.5 set contains one rule — `mut` on a binding the function never assigns —
  because that is the only difference the repository can prove.
- `polyglot rename <old> <new>` rewrites one identifier across every `.poly`
  file under `--root`, using the lexer's token positions so comments and string
  contents are never touched. It refuses a keyword, an invalid new name, or a
  name that already occurs in the target file (unless `--force`), and `--check`
  reports the occurrence count without writing. Lexical by design: same-named
  bindings in unrelated scopes move together.
- `polyglot lint` reports unused `let` bindings and functions never called from
  another function, exempting `main`, `pub`, `#[no_mangle]`, and `_`-prefixed
  names, and suggests `#[inline]` for a function at or below 20 AST nodes with
  two or more call sites. Warnings go to stderr, exit 0; `--no-inline` and
  `--inline-only` split the halves. A macro-token use reads as unused — a name
  scan, not a resolver.
- `polyglot hoist` finds loop-body `let`s whose value cannot vary across
  iterations and prints where they belong; `--apply` moves them above the loop
  header and `--check` exits 1 when there is work. Calls are not hoisted, and
  neither is a value that reads the loop variable or a name assigned inside the
  loop.
- `polyglot why` prints the five-line diagnostic and then, for `E001` only, a
  three-step reconstruction of how the two types met: the annotation, the shape
  of the initialiser, and the no-implicit-integer-conversion rule. The output
  states that the checker records no unification steps, so this is an
  explanation, not a trace.
- `docs/cheatsheet.md` is one page: bindings, functions, control flow, structs,
  enums, `Option`/`Result`, collections, strings, ownership, includes, and the
  nine error codes with the first thing to try. Every block is a whole file and
  the test suite runs it through `polyglot run`; the one block that needs a
  second file says so in its own comment instead of pretending to stand alone.
- Every example carries comments that explain what it demonstrates and why the
  form was chosen — the `#[terminates]` guard, the move-then-clone, the
  saturating add. Comments only: the example runner still compiles and runs each
  file, and `hello.poly` still prints exactly `5`.
- `polyglot docs` lists the documentation; `polyglot docs --serve` serves it
  from `127.0.0.1` with the standard library `http.server`, prints the URL, and
  accepts `--port 0` so tests bind a free port. Requests cannot leave the docs
  directory: `..` is refused with 404, and the tests assert it.
- `polyglot upgrade` reads the version from `pyproject.toml`, asks the package
  index once with a timeout, and prints the exact `pip install -U` line or an
  offline message. It never installs anything, and the offline path exits 0.
- `editors/vscode` is a declarative extension skeleton: manifest, language
  configuration with `//` comments, a TextMate grammar for keywords, builtin
  types, attributes, macros and strings, and snippets with unique prefixes. No
  build step, no `node_modules`, no compiled artefact; the language server is
  documented as the piece this skeleton deliberately does not wire up.

- Hover, go-to-definition, and document symbols answer from one index
  (`api/symbols.py`): items, struct fields, enum variants, `impl` methods,
  parameters, and `let` bindings, each with the name's own line and column.
  Hover shows the declared type and the declaration site; definition resolves
  functions, methods, parameters, and bindings, preferring the nearest earlier
  declaration so a shadowed `let` resolves to the binding the use actually
  sees. Document symbols nest fields and methods under the struct or `impl`,
  rather than returning a flat list. The index is not a scope resolver, and the
  module says so: a name used in a branch of a different function is not
  resolved unless it is the only declaration of that name.
- The language server emits semantic tokens with delta encoding over nine
  declared types. Identifiers are classified from the same index, so a
  declaration is marked with the `declaration` modifier and a use is coloured by
  what it resolves to. Comments are scanned separately (the lexer drops them)
  and skipped inside string literals. Strings, numbers, and keywords are
  emitted; `operator` is declared in the legend but not emitted, and the
  README says so rather than leaving an editor to guess.

- `polyglot repl` is a line-at-a-time session on the Python backend: bindings
  persist, a bare expression prints its value, and each line goes through the
  same front end as a file, with the diagnostic rebased onto the line the user
  typed. A line that would reach the host interpreter (`eval`, `exec`, `open`,
  dunder attributes, and the rest of the closed list) is refused with a message
  instead of executed. Cross-line inference is explicitly not attempted: the
  unit of checking is one line, and a value whose type the wrapper cannot see
  fails on a later line.
- `polyglot doctor` reports the interpreter and the optional toolchains
  (`cargo`, `rustc`, `zig`, `wasmtime`, `cc`, `valgrind`) with the version each
  prints, or `not found`, and exits 0 when the Python lane works. A missing tool
  disables that backend, not the language.
- `polyglot bench` times lex, parse, translation, and compile+run over a 21-line
  sample and prints the median of `--rounds` runs. Informational by design: no
  threshold, no CI gate, and the output says so.
- `polyglot run <file> --watch` (`--interval`, default 0.25s) re-runs on every
  save using only the standard library — `st_mtime_ns` plus `st_size`. A broken
  edit prints the same diagnostic a one-shot run prints and the loop keeps
  going; Ctrl-C exits 0.
- `polyglot new <dir> --tutorial` adds `TUTORIAL.md` and
  `exercises/cast.poly`. `main.poly` stays runnable; the exercise is broken on
  purpose on line 5, the tutorial names that line, and `polyglot fix` repairs it
  in one step.

- The language server answers `textDocument/codeAction` from one handler, with
  `quickfix` (the same edit `polyglot fix` and `--error-format json` carry,
  offered when the requested range overlaps the diagnostic) and
  `refactor.extract` (whole self-contained lines, refused unless the edited
  document still checks clean). `initialize` advertises both kinds and
  `context.only` filters are honoured.
- `polyglot explain` gives every code a wrong example and a fixed one, and
  labels the second half `Fixed:` rather than `Right:`. The prose entries
  (`E003`–`E005`) now show the program or command shape they mean. The
  `E001`, `E002` and `E009` examples are compiled by
  `tests/test_explain.py`: the wrong one must produce the code it documents,
  and the fixed one must check clean.
- `polyglot fix <file>` applies the fix hint the compiler already produced for
  the first diagnostic: the `E001` explicit cast, the `E009` `.clone()`, in
  place, through the same LSP `TextEdit` payload `--error-format json` and the
  language server carry. `--check` reports the edit without writing. A clean
  file is a no-op, a hint that is only prose is printed and the file left
  untouched, and an edit that would not parse is refused rather than written.
  Overlapping edits are refused instead of reordered.
- Text diagnostics gained a source frame. After the five-line block, `check`
  and `run` print the offending line inside a gutter with a caret run under the
  span, and `E009` prints the ownership path: `moved here` at the move and
  `used after move` at the use, or `released here` for a `drop`, merged into
  one excerpt when the lines are close and split with `...` when they are not.
  The five lines themselves are unchanged, byte for byte; `--error-format json`
  carries no frame.
- `E009` now says what to do, not only what went wrong. A use-after-move names
  the line that moved the value and the line that uses it again, then offers
  the two rewrites that keep both uses working: `x.clone()` at the move site,
  or lending the value (`&x`) when the callee takes a reference. Use-after-drop
  names the `drop(x)` line and asks for the use to be deleted or the release
  moved later; a double drop names the second `drop(x)`; a move or drop of a
  borrowed value names the borrower and its last use line.
- `--error-format json` grows a `fix` edit for `E009`: the `.clone()` insertion
  at the move site, in the same LSP `TextEdit` shape `E001` already used. No
  edit is produced when the move span came from an included file, and
  `BorrowError` gained `headline`/`move_span` so the borrow/drop pass reports
  the same payload as the move pass.
- Both ownership passes print the same `note: ownership rules enforced before
  lowering`; the borrow pass used to name the function, so the same violation
  said two different things depending on which pass caught it first.
- Two under-reports fixed in `backends/borrow_checker.py`: arguments of a macro
  (`println!("{}", s)`) are now read, so a use after `drop(s)` is reported; and
  an unannotated `let s = String::from("hi")` is now tracked as owned (the old
  `not _is_copy(None) and (... or ...)` was dead code for every unannotated
  binding, so `drop(s)` there was a no-op).

- The experimental `c99` backend now lowers inclusive `for i in start..=end`
  ranges to a C loop with a `<= end` condition, matching the Python backend's
  `range(start, end + 1)`. Exclusive ranges and the existing rejection surface
  are unchanged.
- It also lowers integer `match` guards: an arm `pat if guard => body` combines
  the pattern test and the guard with `&&`, and a guarded wildcard is a branch
  rather than the fallback. Non-literal patterns remain rejected.
- The release gate now re-enables the slow marker filter for the WASM framework
  suite the same way it already did for the cross-backend parity suite; its
  tests are demoted to `slow` by the conftest, so running the suite standalone
  previously collected nothing and exited 5.
- The experimental `c99` backend lowers String ordering (`<`, `<=`, `>`, `>=`)
  onto `strcmp` comparisons, matching the Python backend's code-point order;
  equality and `len` are unchanged, and concatenation is still refused.
- Top-level `const` items are now lowered as file-scope `static const` objects,
  so a function body reads them without a parameter. Initialisers are limited to
  compile-time forms (literals, earlier constants, `-`/`!`, arithmetic and
  comparison, casts); a forward reference, a call, an aggregate type, or an
  assignment to a constant is refused by name.
- The `c99` backend now runs the front-end monomorphization pass before emitting,
  so generic functions and generic structs reach it as concrete declarations: `max<T>` becomes `max_i64` and `max_f64`, `Box<T>` becomes `Box_i64` and
  `Box_f64`. A struct that crosses the FFI boundary is still refused.
- The `c99` backend lowers unit enums to a C `typedef enum`: `enum Choice { A, B }`
  renders `typedef enum { pg_Choice_A, pg_Choice_B } pg_Choice;`, a `Choice::B`
  constructor becomes the `pg_Choice_B` constant, and a `Choice::A` match arm
  tests `scrut == pg_Choice_A`. A match over an enum is exhaustive once every
  variant is covered, without a wildcard arm. Enum parameters and return values
  stay refused.
- It also lowers single-scalar payload variants to a tagged struct:
  `enum Maybe { Some(i64), None }` renders a `pg_Maybe_tag` tag enum plus
  `typedef struct { pg_Maybe_tag tag; union { long long Some; } payload; }
  pg_Maybe;`. A `Maybe::Some(7)` constructor builds the tagged struct, and a
  `Maybe::Some(number)` arm binds `number` to `scrut.payload.Some`; the arm guard
  sees the binding too. Multi-field and aggregate (`String`/`Vec`/struct)
  payloads, non-identifier destructuring, and the enum crossing the FFI boundary
  remain refused.
- The `c99` backend also lowers built-in `Option<T>` over a scalar payload
  (`i64`/`f64`/`bool`) to a tagged struct: `Some(x)`/`None` and `Some(n)`/`None`
  match arms lower to a per-instance tag enum plus a `tag` + `union` struct, with
  the binding on the `some` member. Aggregate payloads (`String`/`Vec`/struct/
  `usize`), the `Option` crossing the FFI boundary, non-identifier destructuring,
  and an ambiguous bare `None` across multiple registered instances remain
  refused; annotate the `None` constructor with its `Option` type instead.
- The `c99` backend also lowers built-in `Result<T, E>` over scalar ok/err
  payloads (`i64`/`f64`/`bool`) to a tagged struct: `Ok(x)`/`Err(x)` and
  `Ok(n)`/`Err(e)` match arms lower to a per-instance tag enum plus a `tag` +
  `union` struct with `ok`/`err` members, binding to the matching member.
  Aggregate ok/err payloads, the `Result` crossing the FFI boundary,
  non-identifier destructuring, and a bare `Ok`/`Err` whose `Result<ok, err>`
  type cannot be resolved from a registered instance remain refused; annotate
  the binding with its `Result` type instead.
- The `c99` backend now accepts a `String` payload in enums, `Option<T>` and
  `Result<T, E>` alongside scalars, and generates a per-instance
  `__poly_drop_<struct>(struct *)` that switches on the tag and releases the
  active variant's member. The `String` drop primitive is a no-op (strings are
  borrowed static literals in this slice); scalar members need no call. Drop
  calls at scope exits are not yet inserted. Struct payloads remain refused.
- The vector literal memory model is corrected: a non-empty `vec![...]` now
  copies its elements into a malloc'd buffer via `pg_vec_i64_from(arr, n)`
  instead of handing the compound array's pointer to `data` (freeing that
  pointer was undefined behaviour). A local `Vec<i64>` payload is now accepted
  in enums, `Option<T>` and `Result<T, E>`, backed by a `__poly_drop_vec_i64`
  primitive that frees `data` and resets `len`/`cap`. Struct and non-`i64`-
  element vector payloads, and the vector crossing the FFI boundary, remain
  refused; exit-time drop calls are still not inserted.
- The `c99` backend now runs the shared move/borrow check (`E009`) before
  emitting, matching the Python and Rust backends. It also inserts drop calls
  on the straight-line and block-exit paths: owned locals (`Vec<i64>` and the
  tagged unions wrapping one) are released in reverse declaration order when
  their block ends — the function tail evaluates into a temp first, then drops
  before returning — and a binding moved into another `let` is skipped so the
  heap is released exactly once. A value moved out by `let y = x` marks the
  source slot non-owned. An owned value reaching an early `return`/`break`/
  `continue`, and reassignment of an owned local, are refused by name until
  those control-flow exit edges get their own drop pass.
- The `c99` backend now inserts drop calls on the control-flow exit edges that
  the previous slice left refused. An early `return` releases every owned local
  still in scope (the returned value is evaluated into a temp first, then the
  locals drop, then the temp returns); `break` and `continue` release only the
  locals declared in the current loop iteration, leaving outer-scope locals
  alive. Scopes are released inner-to-outer, newest-first, matching the
  straight-line and block-exit order. Reassignment of an owned local remains
  refused by name.
- The `c99` backend's RAII paths are now covered by a slow-lane memcheck gate
  (`tests/test_c99_valgrind.py`): the generated unit is compiled to a standalone
  executable whose `main` calls each emitted function and is run under valgrind,
  asserting zero blocks still in use at exit and zero memcheck errors. A
  standalone target avoids the interpreter allocation noise that stops LSan's
  exit-time scan from firing on a ctypes-loaded `.so`; the gate skips itself
  where no C compiler or valgrind is on PATH.
- The `c99` backend now analyses closures before refusing them: a free-variable
  walk collects the identifiers a closure references outside its own
  parameters, `let`/`for`/match-arm bindings and nested closures. Scalar locals
  (`i64`/`f64`/`bool`) are classified as captures and recorded for the
  capture-struct lowering; `String`, `Vec`, structs and tagged unions
  captured by a closure are refused by name.
- Analysed closures now lower to a capture struct plus a static callback: each
  closure gets a `pg_<fn>_closure<N>` function taking its captured scalars as
  leading parameters and then its explicit parameters, and a
  `pg_<fn>_closure<N>_s` struct holding a matching function pointer and the
  captured scalar fields. The callback body is lowered in an isolated scope,
  with captures bound to `cap<i>` and parameters to `a<i>`. Closure parameters
  and returns must be annotated scalar/`String` types; aggregates are refused
  by name.
- That pass now also emits the closure value and its call: a closure expression
  becomes a fat struct initialiser `(<struct>){ &<callback>, <captures> }` at
  its `let` site, and `c(args)` on such a local lowers to
  `c.fn(c.<cap0>, ..., args)`. A capture the closure assigns to — directly or
  through a compound assignment — is captured by reference instead, so the
  struct field and callback parameter are pointers, the outer local is passed
  as `&outer`, and writes inside the callback go through the dereference;
  read-only scalars stay by value. An argument count that disagrees with the
  closure's declared parameters, and an inline closure invocation
  `(|x| ...)(1)`, are refused by name.


- `json::parse(text)` answers `Result<Json, String>`: the decoded tree on
  success, the message on failure, never a thrown exception. The `Json` node
  answers one checked accessor per question — `is_null`/`is_bool`/`is_number`/
  `is_string`/`is_array`/`is_object`, `as_str`/`as_bool`/`as_i64`/`as_f64`,
  `get(key)`/`at(index)` (each an `Option<Json>`), `keys()`, `len()`,
  `to_string()` — so asking the wrong question answers `None` instead of the
  wrong shape. `json::stringify(value)` takes a `Json` node or a plain
  `HashMap`/`Vec`/scalar and answers `String`.

- `ArrayBuffer::new(n)` allocates bytes with indexed read and write,
  `ArrayBuffer::len()`/`byte_len()`, and `DataView::new(buffer)` reads and writes
  `u8`/`i8`/`u16`/`i16`/`u32`/`i32`/`u64`/`i64`/`f32`/`f64` at a byte offset,
  little-endian, keeping each width's signedness.

- `Error::new(msg)` and `TypeError`/`RangeError`/`SyntaxError`/
  `ReferenceError`/`EvalError`/`URIError::new(msg)` answer a value with
  `message()`, `name()` and `to_string()`: a name and a message, not a thrown
  exception, so the existing `exception`/`raise` path stays the throwing one.

- The JavaScript container spellings now name the same containers:
  `Map`/`Set`/`Array` denote `HashMap`/`HashSet`/`Vec`, resolved once in the
  parser, so `Map::new()` compiles on both lanes and the native lane emits
  `HashMap::new()`.

- Cross-backend matrix (`tools/matrix_runner.py`, `make matrix`): one source
  case, a JSON manifest of calls, the python lane as the golden set, and every
  lane this host can build compared against it. A lane that cannot express a
  case is *unsupported*, and `--strict` makes that a failure unless the case
  owns an `EX-nnn` id in `matrix/exclusions.json`.

- The numeric surface now reaches `c99` and `zig`: `f64`/`f32` constants
  (`PI`/`E`/`TAU`/`SQRT2`/`SQRT1_2`/`LN2`/`LN10`/`LOG2E`/`LOG10E`/`EPSILON`/
  `MAX`/`MIN`/`NAN`/`INFINITY`), `floor`/`ceil`/`round`/`trunc`/`sqrt`/`cbrt`/
  `exp`/`log`/`log2`/`log10`, the trig and hyperbolic families, `abs`, `clamp`,
  `pow`, `hypot`, `min`, `max`. `round` is `floor(x + 0.5)` on every lane, so
  the half-up rule matches instead of C's half-away-from-zero. Zig 0.17 removed
  `@asin`/`@acos`/`@atan`, so those go through `std.math`, and `@abs` widens to
  unsigned, so the integer case casts back.

- `String` parameters and returns now cross the zig C ABI: the shim takes a
  NUL-terminated pointer (`[*:0]const u8`), converts with `std.mem.span`, and
  hands back an owned sentinel copy. Before this, a function with a `String`
  parameter simply had no `__cabi_` shim and disappeared from the namespace
  without a word. `index_of`/`last_index_of`/`contains`/`starts_with`/
  `ends_with` land with it, all answering `-1` for an absent needle like the
  python lane. The matrix's `exclusions.json` is empty again: strings agree on
  both lanes, 12 calls each.

- `tools/matrix_runner.py` converts manifest strings to `bytes` for a lane
  whose declared argtype is `c_char_p`, so one manifest serves a `str`-taking
  golden lane and a `char *`-taking C lane.

- The c99 lane grows hash containers: `HashMap<String, i64>` and `HashSet<i64>`
  with open addressing and tombstones. `insert` answers the previous value as
  `Option<i64>` (a set answers `bool`), `get`/`remove` answer `Option<i64>`,
  `len`/`is_empty`/`contains`/`contains_key` follow the python lane, and the
  table owns one heap copy of each live key so a literal or an owned argument
  can both be inserted.

- Two bugs the new paths flushed out, both fixed: `remove` marked the slot a
  tombstone but did not free the key copy (5 bytes per removed key, caught by
  an ASan build of the standalone gate), and `Option::unwrap_or` was emitted
  as a ternary that repeated the receiver, so `m.remove(k).unwrap_or(d)`
  removed twice and answered the miss. `unwrap_or` is now a helper call on
  both `Option` and `Result`, which evaluates the receiver once.

- The valgrind gate links `-lm` now: the math prelude is part of every
  translation unit, so without it the gate binary failed to link before
  running a single case.

- The native lane joins the matrix and closes its numeric and text gaps:
  `pow`/`sign` ride a `__PolyNumeric` trait (`powf`/`signum` on floats, `pow`/
  `signum` on `i64`) so one spelling works at both widths; `log()` lowers to
  `ln()`; `round()` lowers to `(x + 0.5).floor()` because the python lane
  rounds halves towards +infinity and Rust rounds them away from zero;
  `f64::PI` and friends map onto `std::f64::consts`, with `MIN` going to
  `MIN_POSITIVE` because polyglot's `MIN` is the smallest positive normal;
  `index_of`/`last_index_of` answer `-1` through two new helpers.

- The matrix runner now finds a lane by the capability it actually uses: the
  wasm lane is probed through the `wasmtime` python package rather than a CLI
  on `PATH`, and the native lane compiles into `build/matrix-cache/native`
  instead of the `/cache` directory this host denies. `make matrix` reports
  eight agreeing lane/case pairs here.


## v0.4.0 — Python 3.10 floor, experimental C99 backend, accumulated batches

- The experimental `c99` backend turns the AST into one C translation unit,
  compiled with `cc -std=c99 -O2 -fPIC -shared` and bound through `ctypes`. Its
  first slice covers `i64`/`f64`/`bool` scalars, `if`/`while`/`loop`,
  `break`/`continue`/`return`, user calls and numeric casts; `String` then
  lands as a `const char *` ABI with literal, parameter, return, equality and
  byte-length (`strlen`). A local `Vec<i64>` backs onto a small
  `{data, len, cap}` struct with a doubling `realloc` push, literal
  construction, indexing and `len`; it stays inside one generated function and
  does not cross the FFI boundary. Local scalar-field structs lower to a C
  typedef with designated-initializer literals and member read/write; struct
  parameters and returns are likewise refused. A `for` over an exclusive
  integer range lowers to a C `for` loop, and an integer `match` with literal
  and wildcard arms lowers to a nested conditional; guards, inclusive ranges
  and non-exhaustive matches are refused. Anything outside the slice
  raises a named `C99UnsupportedError` with the source line.
- The host floor drops from Python 3.14.8 to 3.10 (SPEC 9.9). The source is
  rewritten to 3.10 grammar and linted at `py310`; `_compat.py` supplies
  `tomllib` (via `tomli` below 3.11) and `typing.Self`; every module carries
  `from __future__ import annotations`, which is the same deferral PEP 649
  gives 3.14. `core_only` measured 449 passed, 21 skipped on 3.10, 3.11, 3.12
  and 3.13, and the CI `compat` job is blocking.
- The native cache is keyed by interpreter ABI: a build made on one CPython
  failed to import on another, and the failure surfaced during collection
  rather than as a rebuild. `_is_built` rejects a manifest recorded for
  another interpreter, and builds pin `PYO3_PYTHON` to `sys.executable`.

- Paired Python/native support lands for `while let`, `let else`, struct update
  `rest`, type aliases, simple `use`, inline `mod`, and labelled `break`/
  `continue`. `PatConst` lowers to a constant path; `PatMacro` is rejected by one
  shared `E007` helper in both backends.
- Extended Vec, String, BTreeMap, HashSet, and `HashMap::entry` methods are
  paired in `tests/test_syntax_batch.py`, `tests/test_native_n3.py`,
  `tests/test_native_n4.py`, and `tests/test_native_n7_map.py`. Iterator results
  are materialized at the PyO3 boundary; native `extract_if` keeps the required
  two-argument form and `swap_with_slice` stays equal-length only.
- `E009` is a registered public diagnostic with help text and a mirrored ABI
  model. The language server publishes all recovered syntax errors and converts
  positions to and from UTF-16. A shared warning flags unreachable code after
  `return`, and the Python backend reports a located `E002` for an out-of-bounds
  index assignment; native assignment still uses Rust indexing.
- Native codegen emits `#[inline]`, `#[cold]`, `#[must_use]` for
  `Result`-returning functions, and validated `#[repr(transparent)]`. Top-level
  runtime helpers carry local dead-code allows, immutable `&String`/`&Vec<T>`
  lower to `&str`/`&[T]` with an owned-`Vec` PyO3 wrapper, and literal
  comparisons fold to `true`/`false`.
- SPEC 8.23, 9.22–9.23, 10.59, and 11.33 record the requirements and limits.
  Final verification: `pytest -q` reports 3596 passed, 5 skipped, 31 deselected;
  `pytest -q -m slow` reports 31 passed, 3601 deselected. README and SPEC
  baselines match those results.

### Contributor experience: a gate that runs without a toolchain

- `pytest -m core_only` (also `make core`) runs the lexer, parser, AST utilities,
  spans, parser recovery, type/enum checking, monomorph planning, the move and
  borrow passes, the diagnostics table, the inline language, the include
  expander, the CLI and the packaging contract — 486 tests in about twenty
  seconds, with no Rust or Zig installed. Measured with `PATH` cut to
  `/usr/bin:/bin`, the same selection reports 468 passed, 19 skipped. The
  selection is `CORE_ONLY_MODULES` in `conftest.py`, applied as a marker during
  collection, so it lives in one place.
- CONTRIBUTING opens with the seven steps that actually merge a change, and
  documents the labels (`good first issue`, `documentation`,
  `experimental-backend`, `refactor`, `enhancement`) plus the four tracked
  issues that use them.
- `docs/glossary.md` defines the project's own vocabulary — tier, parity,
  guarded failure, `E001`-`E009`, span, inline language, monomorphization, move
  checking, bounded NLL, normative versus roadmap, baseline, capability status.
- `docs/compatibility_plan.md` is a design note on the 3.14.8 floor: what the
  gate actually buys, four options for lowering it with their costs, and what a
  version matrix would have to prove first. It states plainly that the floor
  rests on *when* annotations are evaluated, and that nothing in the tree imports
  `annotationlib`.
- `.pre-commit-config.yaml` adds optional hooks: `ruff-pre-commit` pinned to
  v0.17.5 and two local doc-script hooks. `pre-commit>=3.0` joins the `dev`
  extra. The hooks were validated and run against real files, and they do not
  replace `make check`.
- `examples/community-contrib/` opens for contributed examples, with the rules
  written down and one entry (`times_table.poly`). It sits in a subdirectory so
  the curated top-level set and its `test_f1_cli` contract are unchanged.
- README's quick start now says the Python backend is a tree walker with no
  speed promise, and the limits box links the glossary and the compatibility
  note.

### `make check` passes on a clean clone, and the baseline stops moving

- `make check` could not pass on `main`: `ruff check .` reported 52 unsorted or
  redundant imports (49 `I001`, 3 `PLR0402`) and `ruff format --check .` wanted
  to reformat 24 files. Both are now clean, which is what CONTRIBUTING already
  claimed the gate would do. The sweep is mechanical — no logic changed — and the
  full suite is the evidence.
- `tests/test_f1_cli.py::test_console_script_entry_point` skipped whenever
  `shutil.which("polyglot")` returned `None`, so the recorded baseline depended
  on whether the virtualenv was activated: `make check` with an activated venv
  reported 3512 passed / 5 skipped, while `.venv/bin/python -m pytest` from a
  plain shell reported 3511 / 6. The test now resolves the script from
  `sysconfig.get_path("scripts")` and falls back to `PATH`, so the install either
  has the script or does not. The recorded baseline is 3512 passed, 5 skipped,
  31 deselected; the slow suite is unchanged at 31 passed, 3517 deselected.

### Repository root cleanup: compiler stages move into `compiler/`

- The five front-end stages (`lexer`, `parser`, `ast_nodes`, `include_expander`,
  `inline_lang`) moved from the repository root to `compiler/core/`, and the four
  analysis stages (`monomorph`, `termination`, `struct_order`,
  `match_diagnostics`) moved to `compiler/analysis/`. The root now holds entry
  points only: `main.py`, `conftest.py` and `_native_sources.py`.
- 308 import statements across 126 files were rewritten with an AST-guided codemod
  (only real `Import`/`ImportFrom` nodes, so string literals that look like imports
  are untouched). `py-modules` drops from twelve names to three; the stages ship
  inside the package through the existing `compiler*` finder entry.
- Two silent path breaks were caught before they could pass unnoticed:
  `include_expander`'s `STDLIB_DIR` resolved to `compiler/core/stdlib`, and
  `tools/lint_statement_leaks.py` read the three-line shim instead of the real
  `parser`, which would have made that guard permanently green.
- The AST codemod only sees real import nodes, so a second sweep was needed for
  imports hiding in strings: `compiler/evolution.py`'s three auditable-pass
  templates and its generated runner script (they emit Python source that is
  imported back, so they broke the moment the shims were deleted), the source
  strings in `tests/test_inline_lang*.py`, the dynamic `import_module()` calls in
  `regression/harness.py` and `tests/test_package_exports.py`, the capability
  probe module names in `runtime/capabilities.py` (which turned monomorphization
  and termination checks into `status: unavailable`), and the code samples in
  `docs/advanced.md`, `docs/zig.md` and `docs/experimental_pillars.md`. The
  evolution allowlist now accepts both `ast_nodes` and
  `compiler.core.ast_nodes`, so passes written before the move still validate.
- No behaviour change: the interpreter, CLI and diagnostics are identical, and the
  fast suite still reports 3511 passed, 6 skipped. Two suites run during the
  cleanup surfaced these string-embedded breaks (12 failures at first), and one
  run tripped the known `-n auto` native flake
  (`test_hashset_insert_contains_remove_len_iter_native`, passes serially).

### Host interpreter floor is enforced, not just declared

- `diagnostics/host.py` turns SPEC 9.9 from a sentence into a check:
  `MIN_VERSION = (3, 14, 8)`, `UnsupportedInterpreterError` carrying both versions
  and the reason, `require_supported_python()` and `is_supported()`. The floor is
  not arbitrary: the front end depends on PEP 649 deferred annotations, the 3.14
  default, and on 3.11–3.13 a `def add(a: i64)` fails with
  `NameError: name 'i64' is not defined` before the inline-language decorators run.
- `api/cli.py::main` checks the floor before it parses arguments and exits 2 with
  one `error:` line and one `help:` line, so an older interpreter never reaches the
  lexer, a backend, or a traceback. `--help` and `--error-format` do not get a chance
  to fail first.
- SPEC adds 9.9.1 (why the floor exists and that lowering it needs a compatibility
  layer plus a host-version matrix) and 9.9.4 (the CLI's refusal contract). 10.57
  records the honest side: the floor is a declared requirement, not a tested range,
  and no 3.11–3.13 run is claimed.
- README gains a `Host interpreter` section before Quick Start (the reason, the two
  printed lines, and the later-release goal); GUIDE's install paragraph says older
  interpreters are refused rather than partially supported.
- `tests/test_host_interpreter.py` (13 cases) pins the floor, the refusal message,
  agreement with `pyproject.toml`'s `requires-python`, the CLI's exit code and
  stderr shape, and the README/SPEC/GUIDE text.
- Fast baseline moves to 3511.

### Rust ergonomics plans: traits, borrow splitting, async boundaries

- `backends/rust/traits_ext` plans coherent extension (`rste_impl_plan`: orphan
  rule, duplicate impls, blanket-versus-concrete overlap with an explicit
  exclusion-list escape and a `requires_specialization` flag), blanket adapter
  composition (`rste_compose`: ordered chains, `E005` cycles, `E002` unreachable
  targets), disjoint fast-path dispatch (`rste_fast_path`: explicit `covers`,
  disjointness proof, honest stable-versus-nightly flag), and iterator/`Try`
  associated-type shapes. Adds SPEC 8.22.1-8.22.5.
- `backends/rust/borrow_ergo` plans field and slice-window splits
  (`rsbe_split_fields`, `rsbe_split_windows`: whole-struct borrow refusal,
  overlap and bounds errors), generational arena shapes and an executable
  epoch simulation (`rsbe_arena_plan`, `rsbe_arena_simulate`: a stale key is
  refused even after the slot is reused, an exhausted epoch is reported burned
  instead of wrapped), and reverse-order cleanup guards (`rsbe_scope_exit`).
  Adds SPEC 8.22.6-8.22.7.
- `backends/rust/async_interop` models structured error chains and
  non-short-circuiting aggregation, retry/deadline/cancel plans with explicit
  cancellation windows and an idempotence caveat, and typed PyO3 conversions
  plus a GIL-region check that refuses a Python-object operation inside
  `allow_threads`. Adds SPEC 8.22.8-8.22.10.
- All of it is plan-level: no Rust is generated and no Cargo is invoked, so
  `cargo check`/`cargo clippy` do not cover it; the coverage is
  `tests/test_traits_ext.py`, `tests/test_borrow_ergo.py`, and
  `tests/test_async_interop.py` (87 cases). No performance or soundness claim
  is made, and the limits are in SPEC 10.56. `docs/rust_ergonomics.md`
  documents each plan.
- Fast baseline moves to 3498.

### Explicit `drop`, borrow conflicts, and a loop fixpoint

- `drop(x)` is now a checked language operation rather than a name that did not
  exist. It releases an owned value early, is a no-op on `Copy` values, literals,
  and references, is rejected when the value was already moved
  (`kind = "moved"`), and is rejected when it releases the same value twice
  (`kind = "double-drop"`, with the earlier drop line in the message). A read
  after release reports `kind = "drop"`. Adds SPEC 8.16.6-8.16.7.
- A move, an `drop`, or an assignment to a value that is currently borrowed
  reports `E009` with `kind = "borrow"` and names the holder, which is the
  analogue of rustc's `E0505`/`E0506`. Because the borrow is the reason the
  operation is illegal, the borrow pass now runs before the move pass. Adds
  SPEC 8.16.8.
- Borrows die at their last use inside the function, so a `drop` or a move after
  that point is accepted (bounded NLL). Loop bodies are checked to a header
  fixpoint instead of a single pass, which stops rejecting a value that is
  reassigned before it is used inside the loop. Adds SPEC 8.16.9-8.16.10.
- Fixed: `check_moves` treated every call as an owning expression, so
  `stdlib/random.poly` was rejected with a false "use of moved value" on a `u64`
  accumulator. Owned-ness now follows the declared return type, and an unknown
  callee is treated as non-owning.
- Fixed: the host-seam arity check ran after ownership, so the fuzz template
  `__fs_read_text(p, p)` reported `use of moved value` instead of `E003`. The
  arity scan now runs first inside `check_moves`, which is the single ownership
  entry point that both backends and the native code generator call.
- The Python backend registers a no-op `drop` runtime hook, so a program that
  passes the checker stays runnable instead of raising `NameError`.
- `tests/test_ownership_drop.py` adds 21 cases; fast baseline moves to 3411.
  The model's limits are recorded in SPEC 10.55.

### Runtime failures carry a code, a position, and a fix hint

- Runtime guards now report `error[E002]: <message>` with `note: runtime failure`
  and `at: line N, column M` instead of leaking the host exception's name and
  printing `at: <unknown>`. The Python backend raises `RuntimeFailure` (exported
  from `backends.python`) from integer `/` and `%`, bounds-checked indexing,
  `panic!`, and the assert helpers; the CLI prints it in the five-line format.
  Adds SPEC 2.9.
- The Zig backend prints the same first line and the same location line through
  `_zig_fail`, `_zig_div`, `_zig_rem`, and `_zig_assert`, then exits non-zero.
  Same source, same `error[E002]` line, same `at: line N, column M`.
- Fixed: `1.0 / 0.0` raised `ZeroDivisionError` in the Python backend. Rust
  floats follow IEEE 754, so it now yields a signed infinity and `0.0 / 0.0`
  yields NaN.
- Adds `tests/test_runtime_failures.py` (16 cases) and SPEC 10.54 for what the
  guards deliberately do not cover. Fast baseline: 3390 passed.

### Zig overflow reports, rotations, conversions, byte buffers

- Added `add_with_overflow!` / `mul_with_overflow!` (yielding the `i64` flag) and
  `wrapping_add!` / `wrapping_mul!` (yielding the wrapped value at the operand
  width), all lowering to `@addWithOverflow` / `@mulWithOverflow`. The builtin's
  tuple is indexed directly because struct construction is outside the subset.
  Adds SPEC 8.12.19.
- Added `rotl!` / `rotr!` lowering to `std.math.rotl` / `std.math.rotr`, with the
  rotation bounded by the declared width. Adds SPEC 8.12.20.
- Added `int_from_float!` (→ `i64`, truncating toward zero) and
  `float_from_int!` (→ `f64`), each rejecting the other operand family. Adds
  SPEC 8.12.21.
- Added `alignof!` → `@alignOf`, which completes the layout trio with
  `bitsizeof!` and `sizeof!` (a 9-bit packed struct reports 2, matching
  `sizeof!`). Adds SPEC 8.12.22.
- Added `memcpy_bytes!` / `memset_bytes!` → `@memcpy` / `@memset` over
  `dst[0..count]` and `src[0..count]`, rejecting a non-pointer destination and
  stating that overlapping regions are not detected. Adds SPEC 8.12.23.
- Added `Simd::reduce_and` / `reduce_or` / `reduce_xor` → `@reduce(.And/.Or/.Xor, v)`
  to 8.12.8.
- `zig/intrinsics.py` gained `int_shape`, `require_arithmetic_operand`,
  `require_matching_operands`, `require_float_operand`, `mirror_overflow`
  (returns the wrapped value and the flag) and `mirror_rotate`.
- New tests: 15 more in `tests/test_zig_special.py` (34 total); the example
  `examples/zig_intrinsics.poly` now also checks `rotl!`, an overflow flag,
  `int_from_float!`, and `alignof!`.
- Boundary: SPEC 10.53 records that overflow is reported rather than prevented,
  rotate counts trap on `@intCast`, conversions are unchecked, `memcpy_bytes!`
  does not detect overlap, and `offsetof!` is deliberately absent.

### Zig-exclusive intrinsics, packed structs, unchecked bodies

- Added `zig/intrinsics.py`, the single authority table for the Zig-only
  surface: operand widths (`uN`/`iN` plus `usize`/`isize` as 64-bit), the five
  value intrinsics, the three type intrinsics, argument validation, and a
  Python mirror used to cross-check the emitted code.
- Added `popcount!`, `clz!`, `ctz!`, `bswap!`, and `bitreverse!` lowering to
  `@popCount`, `@clz`, `@ctz`, `@byteSwap`, and `@bitReverse`. Counting
  intrinsics yield `i64`; the rearrangement ones keep the operand width so a
  `u64` result is not truncated. Adds SPEC 8.12.15.
- Added `#[packed]` on struct declarations, lowering to a Zig `packed struct`
  with a computed bit total. Fields must have a known bit width; floats,
  pointers, slices, strings, tuples and generic packed structs are rejected.
  Adds SPEC 8.12.16.
- Added `bitcast!(value, T)` with equal-bit-count checking, plus
  `bitsizeof!(T)` and `sizeof!(T)` lowering to `@bitSizeOf` and `@sizeOf`
  through an emitted `_zig_bitcast` helper. Adds SPEC 8.12.17.
- Added `#[unchecked]` on free functions, emitting
  `@setRuntimeSafety(false);` as the first statement of that body only; the
  bounds-check `std.debug.assert` guards are unaffected. Adds SPEC 8.12.18.
- `ast_nodes.StructDecl` gained an `attributes` list and `parser.parse_struct`
  now receives the declaration's attributes, so `#[packed]` survives parsing.
- New tests: `tests/test_zig_special.py` (19). New example:
  `examples/zig_intrinsics.poly`. Every rejection reuses `E001`/`E003`; no new
  diagnostic codes. The width model and the rounded `sizeof!` result are
  recorded in SPEC 10.52, and 8.12.9 now lists the expanded subset.

### expansion frontier (cluster, DST, macros, IPC, bootstrap)

- Added `distributed/frontier.py`: `cluster_discover_and_heartbeat`,
  `cluster_route_session_typed_rpc`, and `cluster_handle_partition_and_split_brain`.
  Unknown senders are discovered, stale/backwards heartbeats are separated (the
  latter is `E001`), silent members are evicted by TTL, RPCs are routed by a
  deterministic hash through the existing `encode_frame`/`decode_frame` codec
  (`E007` for an unsupported version, `E006` for an empty cluster), and a
  partition either elects a writable quorum at a bumped epoch or freezes. Adds
  SPEC 8.17 and 10.47.
- Added `tools/dst/`: `dst_virtualize_clock_and_scheduler`,
  `dst_inject_byzantine_and_io_faults`, `dst_bisect_and_minimize_schedule`. Tie
  order is a SHA-256 key over `(seed, at_ms, seq, node, kind)`, six faults are
  drawn in a fixed order from `random.Random(seed)`, and delta debugging shrinks
  a failing schedule against a caller-supplied oracle under a hard probe budget.
  Adds SPEC 8.18 and 10.48.
- Added `compiler/macro_engine/`: `macro_resolve_hygienic_scopes`,
  `macro_expand_typed_ast_splice`, `macro_verify_backend_expansion_parity`.
  Binders become `name#scope`, template free names resolve to `name@scope` and
  are reported when a call-site name would have captured them, holes are filled
  once with `i64`/`str`/`bool` checking, and the three backends must agree on the
  lowered opcode stream (`E004` on the first divergence). Adds SPEC 8.19 and
  10.49.
- Added `runtime/ipc/`: `ipc_map_shared_ring_arena`, `ipc_enforce_epoch_borrow_lease`,
  `ipc_reclaim_abandoned_slots`. A file-backed `mmap` ring with a 56-byte header
  shares cursors across mappings, `pop` returns a zero-copy `memoryview` while a
  lease is outstanding (so a producer gets `-1` instead of overwriting), leases
  release in FIFO order, and reclaim zeroes abandoned slots and fences stale
  leases by advancing the epoch. Adds SPEC 8.20 and 10.50.
- Added `bootstrap/`: `bootstrap_stage1_compile_subset`,
  `bootstrap_verify_stage2_fixed_point`, `bootstrap_diff_stage_ir_hashes`. The
  subset front end type-checks and lowers to one-line canonical IR; `parse_ir`
  accepts only canonical shapes (`E008` otherwise) and stage 2 must reproduce the
  stage-1 digest. Adds SPEC 8.21 and 10.51.
- Added `docs/cluster.md`, `docs/dst.md`, `docs/macros.md`, `docs/ipc_arena.md`,
  and `docs/bootstrap.md`, each stating its bounded model, plus an "Expansion
  frontier" table in the README.
- Cleaned duplicate `[tool.setuptools.packages.find]` include entries
  (`tools.abi_contract*` and `tools.provenance*` appeared twice) and added
  `bootstrap*`/`tools.dst*` so the new packages install.
- New tests: `tests/test_cluster_frontier.py` (12), `tests/test_dst.py` (19),
  `tests/test_macro_engine.py` (19), `tests/test_ipc_arena.py` (18),
  `tests/test_bootstrap.py` (14).
- Fixed two lint findings left in `benchmarks/run_benchmarks.py` (missing
  `check=False` on `subprocess.run`, non-executable shebang).

### comprehension pass, CLI commands, native cache fix

- Split `GUIDE.md` into a beginner path and `docs/advanced.md`; the guide now
  stops at Option/Result and the native backend, while Zig, SIMD, `#[parallel]`,
  telemetry, release gates, fuzzing and the formal frames moved to the advanced
  reference.
- Added `polyglot new <dir>` (starter `main.poly` and README, refuses a
  non-empty directory) and `polyglot explain [E00n]` (meaning, wrong/right
  examples and a tip for `E001`–`E008`). `polyglot exec` and
  `polyglot compile` now expand `include!`, matching `run` and `build`.
- Hardened `stdlib`: `reverse_text`, `is_palindrome` and `pad_left`/`pad_right`
  operate on Unicode scalars instead of byte offsets, `read_lines` was added to
  `std:fs`, and `Counter::top_key` returns the most frequent key or `None`.
- Added `examples/csv_sum.poly`, `word_count.poly`, `cli_report.poly` and
  `examples/README.md`; the README now states the positioning, the three
  backend tiers (python + native parity baseline, best-effort WASM, research
  JIT/Zig) and two known limitations (move-checking parity and the call-heavy
  Python backend).
- Added `benchmarks/` with three workloads, a CPython comparison, and a
  generated `RESULTS.md` that reports `n/a` below 0.5 ms instead of a
  meaningless ratio.
- Fixed the native backend reusing artifacts it did not build: cache entries
  seeded with another build's `target/` looked complete, which turned 14
  pattern/spec-conformance tests into "DID NOT RAISE". `_is_built` now requires
  a matching `.polyglot-manifest.json`, validated by
  `tests/test_native_cache_manifest.py`.
- Added shared ownership checking: `backends/move_check.py` runs before both
  backends and raises `E009` for a moved `String`/`Vec`/struct used again, with
  the binding name and both lines. Index moves (`words[0]` into an owned
  parameter) get their own message. Adds SPEC 8.16 and 10.46. The model is
  bounded: struct-field partial moves and unmodelled method semantics stay with
  the native backend.
- Moved the native out-of-range cast literal diagnostic from `E009` to `E008`,
  restoring the documented E001-E008 pillar surface now that `E009` means
  ownership.
- Added `tests/test_move_parity.py`: 8 allowed and 12 rejected programs run
  through both backends and must agree on the outcome.
- Recorded all defects with Symptom/Cause/Fix/Lesson entries in `NOTES.md`.
- Verified baseline: 3258 passed, 6 skipped, 31 deselected (`pytest -q`);
  31 passed, 3264 deselected (`pytest -q -m slow`).

### Zig 0.17.1 codegen and language/runtime models

- Upgraded the Zig backend for Zig 0.17.1: signed `/` and `%` now lower to
  `@divTrunc` and `@rem` (truncate toward zero, C semantics) because Zig
  rejects signed division with the ordinary operators; slice indexing
  `items[i]` lowers to bounds-checked `_zig_at`/`_zig_at_mut` helpers with
  `std.debug.assert`; reading `.len` on a many-item pointer (`[*]T`) emits a
  `@compileError` instead of silently reading garbage; `Result<T, PillarError>`
  lowers to the typed error union `PillarError!T` (not `anyerror!T`) and
  `Err(E00n)`/`Err(n)`/`Err(error.E00n)` all resolve to the matching member;
  and labeled-block `break <value>` lowers to `break :blk_N <value>;` with an
  untyped label, suppressing the unreachable fallthrough that Zig rejects.
  Adds SPEC 8.12.11–8.12.14 and 11.25.
- Added `compiler/gleam_style/` (SPEC 8.13): total ADTs with Hindley-Milner-style
  validation, exhaustive-match checking with concrete missing-pattern witnesses
  (`E002`), bounded recursive cycle detection, structured bit-array pattern
  matching (`<<header:8, len:16, payload:binary>>`) with endianness and checked
  bounds (`E001` on short buffers, no raw pointer arithmetic), and cross-target
  capability contracts (`E007` on unsupported capabilities) across Python,
  Rust, Zig, BEAM, and JS descriptors. Adds 10.43 and
  `docs/gleam_style.md`.
- Added `runtime/actor_otp/` (SPEC 8.15): share-nothing isolated actors with
  deep-copied messages at the send boundary, structured mailboxes with
  selective receive, OTP supervision strategies (`one_for_one`, `one_for_all`,
  `rest_for_one`) with `RestartIntensity` budgets and `E004` escalation, and
  let-it-crash fault classification into structured `E001`–`E008` reports with
  a bounded telemetry ring buffer. Platform boundaries (`MAP_JIT`, PEP 667,
  raw-address TOCTOU, model-only paths) raise `E007`. Adds 10.44 and
  `docs/actor_otp.md`.
- Added `compiler/mojo_bridge/` (SPEC 8.14): value/origin semantics
  (`Copyable`/`Movable`/`BorrowOnly` × `Owned`/`Borrowed`/`UnsafeAnyOrigin`)
  with use-after-move (`E002`), origin-escape (`E001`), and non-silent unsafe
  widening (`E007`) diagnostics; contiguous buffer layouts with contiguity and
  SIMD lane analysis; backend-neutral vectorized-kernel lowering; an honest
  MLIR availability probe that reports `available: False` with the missing tool
  names; and cold-path CPython interop with a PEP 667 hot-loop `f_locals` guard.
  Adds 10.45 and `docs/mojo_bridge.md`.
- Added 128 focused tests: 11 Zig codegen tests, 37 Gleam-style tests, 34
  actor/OTP tests, and 46 Mojo-bridge tests. Updated the verified baseline to
  3146 passed, 6 skipped, 24 deselected (`pytest -q`) and 24 passed, 3152
  deselected (`pytest -q -m slow`).

### research frames H–K

- Added Frame H (`compiler.formal`): bounded symbolic execution, bounded
  relational refinement with injected backend runners, and minimized
  infeasible-path witnesses. Exhausted step/unroll/path/time budgets and solver
  timeouts are structured `E008`/`E004` diagnostics; `Unknown` feasibility is
  never reported as a proof.
- Added Frame I (`compiler.termination`): declared structural/lexicographic
  variants with per-call decrease checks, conservative counted/monotone
  loop-bound certificates with explicit `UnboundedOrUnknown`, and deterministic
  resource-fuel contracts charged through the sandbox meter.
- Added Frame J (`runtime.hard_state`): declared points-to/alias
  over-approximation with TOCTOU windows, total live-state schema migrations
  with rollback plans, and quarantined deterministic fault replay. `MAP_JIT`,
  raw-FFI, and PEP 667 dynamic frames remain explicit boundaries.
- Added Frame K (`tools.adversarial`): deterministic grammar-bounded case
  generation, isolated mutation-score gating, and a spec-oracle report that
  records exact commands/outputs and bounded caveats.
- Added the `research-frames` release-gate stage (14 stages total) between
  `hard-frames-parity` and `diff-fuzz`, with an injectable in-process oracle
  runner so verification never spawns native, JIT, or WASM code. Added
  `tools.adversarial*` to the wheel package list.
- Added 42 focused tests across the four research frames and release-gate
  coverage for stage ordering, oracle failures, and malformed reports.

### hard frames and three-way parity

- Added compile-time WASM aggregate specialization (`backends.wasm.aggregates`):
  generic programs are monomorphized, then struct literals, vectors, enum
  variants and bounded generic methods are lowered to scalar WAT expressions.
  Scalar locals remain real WASM locals so mutation and loops stay correct.
- Added shared WASM preflight validation (`backends.wasm.validation`) that reuses
  the Python/native error types, so normalized `E001`–`E008` codes and messages
  match exactly. Dynamic aggregate ABIs remain explicit `E003` boundary skips.
- Extended `tools/three_way_parity.py` with a CLI and full 12/12 parity across
  Python, Rust-PyO3, and WASM for seeds `1`, `42`, `9999`, and `2026`; no skips
  and divergence artifacts only on real mismatches.
- Added the `hard-frames-parity` release-gate stage after `pytest-core`, wiring
  the JIT/WASM/hard-frame suites plus the four parity seeds with an injectable
  per-seed runner.
- Fixed the experimental Zig SIMD/parallel C-ABI defects: vector `extern struct`
  wrappers, a single `std` import, and eviction of stale zero-byte dylibs.
- Documented the WASM aggregate boundary, the three-way CI parity stage, and the
  verified test baseline in README, SPECIFICATION, and the guides.

### expansion batch

- Expanded the differential fuzzer corpus with Option/Result, string/float,
  collection, async-shaped, stdlib-include, and hotpatch-state templates; closed
  the E003 native skip by exercising a shared host-call arity diagnostic; and
  added bounded mismatch shrinking so artifacts contain minimal reproducers.
- Expanded session telemetry with automatic hot-patch event capture from the RCU,
  rollback-journal, and frame-migrator subsystems, baseline save/compare support
  in the CLI and visualizer, and cache-pruning/codegen-fragment counters.
- Expanded the release gate with cargo format/doc, dependency/metadata audit,
  Markdown link checking, benchmark regression, and release-metadata stages,
  plus optional parallel fuzz seeds with a shared warm dependency cache.
- Added GitHub Actions workflows for the unified release gate and maturin-based
  native wheel builds (with SBOM and release-only signing/trusted publishing),
  and documented the distribution boundaries.
- Added a read-only third-party audit report for `dfmacro`, `PyFrameRestart`,
  and the external terminal UI, with explicit scope decisions.

### Zig backend feature expansion

- Expanded the experimental Zig backend into a documented opt-in execution
  mode, selected with `--backend zig` on `run`, `build`, `exec`, and `compile`
  or with `get_backend("zig")`. It generates Zig source, builds a dynamic
  library with `zig build-lib -dynamic -O ReleaseFast`, caches it under
  `~/.cache/polyglot-zig`, and loads `__cabi_*` wrappers with `ctypes`.
- Added Zig-style saturating arithmetic `+|`, `-|`, and `*|`, including
  `saturating_op`, `int_bounds`, and `wrap_arbitrary_int` helpers and a
  zero-intrusion `lower_zig_ast` fallback that rewrites the operators to
  `_zig_sat_add`, `_zig_sat_sub`, and `_zig_sat_mul`.
- Added arbitrary bit-width integer types `uN`/`iN` for `0 <= N <= 65535`,
  represented at their native Zig width. The Python C ABI exposes 64-bit
  integers, so wider values truncate at that boundary.
- Added `#[parallel]` lowering for direct range `for` loops, splitting work
  across up to 16 threads capped by the available CPU count. There are no
  ordering, reduction, locking, or synchronization guarantees; nested loops
  run serially.
- Added `SimdN<T>` lowering to `@Vector(N, T)` with `Simd::splat`,
  `Simd::load`, `Simd::store`, and `Simd::reduce_add`/`reduce_mul`/
  `reduce_min`/`reduce_max`.
- Added `examples/zig_parallel_simd.poly`, combining `#[parallel]`, SIMD
  load/store/reduction, and a saturating `u8` return, plus extended coverage
  in `tests/test_zig_backend.py` for arbitrary widths, parallel scaling, SIMD,
  the example program, and CLI `run`/`build`.
- Documented the mode in README, GUIDE, SPEC 8.12/10.42/11.22, NOTES,
  `docs/overview.md`, `docs/architecture.md`, `CONTRIBUTING.md`, and the new
  `docs/zig.md`. The Zig backend is explicitly outside the Python/native
  parity contract; it lowers a narrow AST subset, produces a C-ABI library
  rather than an importable extension, and truncates Python-boundary integers
  to 64 bits.

### verification, telemetry, and release readiness

- Added `tools/diff_fuzz.py`, a deterministic seed-reproducible differential
  fuzzer that compares Python and native backends under isolated cache scopes,
  covers recursive generics/traits/match guards/control flow/E001–E008 cases,
  and writes minimal mismatch artifacts only when a mismatch occurs.
- Added `tools/release_gate.py` with `--quick`/`--full`, fixed-order checks,
  isolated cargo target directories, bounded fuzz seeds, and one aggregated
  `ci_generate_release_gate_report` result.
- Added `api/telemetry.py` with a thread-safe collector/serializer, path
  redaction, compile timing/cache/monomorph/hot-patch aggregation, CLI commands
  (`telemetry`, `timings`, `cache`, `hotpatch`), and a visualizer `/api/telemetry`
  endpoint plus collapsed panel with graceful empty states.
- Fixed wheel/sdist packaging: `framework_functions`, `diagnostics`, `docs`,
  `tools.build_ci`, and the new installable `regression.harness` package are
  shipped so the 100-function registry resolves in fresh environments;
  `tests/regression_harness.py` is now a compatibility re-export. Added Cargo
  package metadata and isolated cache/build tests.

### 100 framework functions

- Added `framework_functions`, a stable registry for 100 numbered compiler,
  runtime, diagnostics, CI, docs, and regression-harness functions across ten
  frames, with `get_function`, `invoke`, `iter_functions`, and
  `validate_registry`.
- Added frame modules under `compiler/frontend`, `compiler/types`, `compiler/ir`,
  `backends/python`, `backends/rust`, `runtime/hotpatch`, `runtime/concurrency`,
  `diagnostics`, `tools/build_ci`, `docs`, and `tests/regression_harness.py`,
  each with dedicated tests.
- Documented the canonical list and naming notes in `docs/framework_functions.md`
  and added SPEC 9.12 for the registry contract.

### Priority language and tooling features (v0.4.0)

- Lowered `vec![...]` in the parser to the shared `ArrayExpr`/`RepeatArray`
  AST, covering `vec![a, b]`, `vec![value; count]`, and nested `vec!` in both
  backends.
- Lowered `String::from(...)` in both backends and fixed a double-wrapped
  `String::from(String::from(...))` in generated Rust.
- Added lazy `Option::unwrap_or_else` and `Result::unwrap_or_else`; the
  fallback closure runs only on `None`/`Err`.
- Added the pure `.poly` `std:fs` module (`read_text`, `write_text`,
  `append_text`, `exists`, `remove`, `read_text_or`, `write_text_if_missing`,
  `read_text_nonempty`) over a trusted-only host seam with a shared span-aware
  `E003` arity check in both backends. See SPEC 8.11.
- Broadened `if let` to expression positions and the builtin `Some`, `None`,
  `Ok`, and `Err` patterns in both backends.
- Added `HashMap::entry(k).or_default()` and fixed `or_insert_with_key` slot
  typing. `Entry::insert` remains deferred on the native backend.
- Extended `#[terminates]` proofs to multiple self-recursive calls with
  per-call-site lower-bound guards; `E002` now points at the offending call,
  and guards do not leak into closures or nested functions.
- Expanded `stdlib/algo` (`chunk_sum`, `running_max`, `find_index`,
  `all_equal`, `rotate_left`, `zip_sum`) and `stdlib/str_utils`
  (`trim_matches`, `replace_first`, `split_once`, `is_empty_text`,
  `capitalize`, `contains_any`, `count_lines`).
- Added deterministic `FixHint` payloads to `polyglot exec --error-format=json`
  and the diagnostic helper, plus `textDocument/publishDiagnostics` on open,
  change, and save in the language server.
- Added cross-backend parity and edge tests in
  `tests/test_priority_features_parity.py` and `tests/test_stdlib_fs.py`, and
  extended termination, CLI, LSP, diagnostics, stdlib, and visualizer tests.
- Synced SPEC v0.4.0 (Sections 5, 7, 8, 9, 10, 11, 12), README, GUIDE, NOTES,
  and the recorded test baseline.

### Quantum hot-patching subsystem

- Added the opt-in `runtime/hotpatch` package with five concrete mechanisms:
  atomic GOT/PLT cell swaps plus owned-page AArch64/x86-64 jump sleds, CPython
  3.13+ safe-point frame migration through PEP 667, selector and native
  `mio::Poll` registration migration, cooperative RCU epochs for AST roots,
  and before-image rollback journaling.
- Added `runtime/hotpatch/native`, a PyO3 crate with real `unsafe` primitives
  for Mach-O GOT-section scans, Linux writable-map pointer scans, `MAP_JIT`
  executable regions, instruction-cache flushes, native RCU, raw-range
  journals, and a live `mio::Poll` wrapper.
- Added `E008` diagnostics with character and UTF-8 byte spans for relocation,
  ABI, frame-layout, reactor, and journal failures; a mio bridge without a
  replacement reactor reports `E006`, and foreign executable text or an
  unsupported primitive reports `E007`. The PyO3 surface renders the matching
  `error[E007]` / `error[E008]` text in `PyRuntimeError` rather than raising the
  Python `HotpatchError` class.
- Added `tests/test_quantum_hotpatch.py` covering live local and generator
  migration, concurrency-safe pointer swaps, zero-loss UDP reactor migration,
  RCU timeouts, rollback, span formatting, and an optional crate build.
- Documented the mechanisms and honesty boundaries in
  `docs/quantum_hotpatch.md` and linked the pillar from
  `docs/experimental_pillars.md`.

## v0.3.8 — Apple Silicon JIT backend and edge-case audit

- Added a shared monomorphization pass (`monomorph.py`, later moved to
  `compiler/analysis/monomorph.py`) that resolves generic
  functions, structs, enums, and impl blocks into concrete mangled
  declarations such as `Box_i64`, `Box_String`, and `identity_i64`, with
  deduplication and a depth-32 recursion limit that rejects infinite generic
  expansion as `E003`.
- Added trait-bound parsing (`<T: Display + Clone>`), preserved generic
  arguments on paths and struct literals, and taught the Python, native Rust,
  and JIT backends to consume fully concrete generic output.
- Added `tests/test_generics.py` covering bounds, nested arguments, turbofish
  syntax, deduplication, recursion rejection, Python/native parity for
  `Box<T>` and `identity<T>`, and the JIT's aggregate-generic limitation.
- Added a zero-dependency AArch64 JIT backend (`backends/jit/`) that lowers
  typed SSA to machine words directly, manages `MAP_JIT` executable memory,
  performs linear-scan register allocation with spilling, resolves cyclic phi
  copies, and reports division/shift traps at the Python boundary. Wired into
  `get_backend("jit")` and `polyglot run/compile --backend jit`.
- Fixed parser precedence for bitwise operators, added `^` (XOR) to the lexer,
  parser, and Python backend, and prevented a block-form `if` from capturing
  the following parenthesised expression.
- Fixed the `#[terminates]` checker so unsigned counters cannot use wrapped
  subtraction (`i >= 0`, or steps larger than one) as a termination proof.
- Hardened `include!` targets: directories and unreadable files now report
  E006 instead of raising tracebacks.
- Fixed Python/JIT drift for narrow-integer wrapping, Rust-style constant
  division/modulo folding, and comparison/logical-result typing.
- Added `tests/test_jit_backend.py` and `tests/test_edge_cases.py`; see
  `BUGS_AND_EDGE_CASES.md` for the audit details and known limitations.
- Added a zero-dependency bundled standard library under `stdlib/` with eight
  pure-`.poly` modules: `math`, `algo`, `str_utils`, `collections`, `numpy`,
  `linalg`, `random`, and `prelude`.
- Added `include!("std:<name>")` resolution against the packaged `stdlib/`
  directory, including `.poly` suffix inference, traversal rejection with
  `E006`, cycle detection with `E005`, and resolved-path deduplication for
  `std:` includes only. Ordinary includes still splice duplicates.
- Shipped `stdlib/*.poly` in the wheel and added `tests/test_stdlib.py`, which
  exercises every module on both backends, checks the inverse identity within
  `1e-9`, exact `solve` roots, the reference Xoshiro256** sequence, packaging,
  `E006`, and `NdArray` deduplication.
- Fixed parser handling of block-form `if`/`while`/`for`/`match` conditions so
  `if a < b { a } else { b }` is not misread as a struct literal.
- Fixed Python method dispatch for struct-typed bindings and fields, switched
  `.clone()` lowering to `deepcopy` for nested vectors, and preferred user
  `impl` methods over built-in collection rewrites in both backends.
- Exposed receiver-less associated functions as static methods in native
  code, lowered method `Result<T, String>` returns to `PyResult<T>`, and
  improved Python/native expression type inference for field, call, and
  `match` expressions.
- Added a dependency-free interactive visualizer (`polyglot visualizer`,
  alias `gui`) that renders the color-coded AST, summarizes and diffs generic
  versus monomorphized source, overlays E001–E008 character spans in the
  editor, and runs Python and native backends side by side with compile/run
  timings, peak RSS, exit codes, and return values.
- Added `polyglot exec` and `api/visualizer.py` / `api/visualizer_server.py`
  to support the visualizer without new runtime dependencies; user programs
  execute only in isolated `api.cli exec` subprocesses with timeout and
  process-group cleanup.
- Added `tests/test_visualizer.py` and packaged `api/static/*.html` in the
  wheel; documented the UI and its local-trusted-code security model in
  `docs/visualizer.md`.
- Added five opt-in experimental pillar foundations, documented in
  `docs/experimental_pillars.md`: quiescent-point hot-patching with live
  struct migration and atomic native symbol slots (`backends/hotpatch.py`),
  sandboxed compiler-pass synthesis with versioned history
  (`compiler/evolution.py`), bounded interval/polynomial synthesis with
  independently checked certificates and dual-backend emission
  (`proofs/synthesis.py`), deterministic Python/native checkpoint replay with
  retroactive edits and object-graph snapshots (`debug/timetravel.py`), and
  guarded background specialization with a fallback deopt path
  (`runtime/transmute.py`). Shared diagnostics reuse `E001`–`E008`.
- Fixed Python lowering of `assert!(condition, "fmt {}", ...)`: it now lowers
  to the `_assert` runtime helper with the condition and format arguments
  instead of emitting an invalid `assert()` call. The native backend continues
  to emit Rust's `assert!`.
- Extended setuptools package discovery to `compiler*`, `debug*`, `proofs*`,
  and `runtime*`, and added `tests/test_hotpatch.py`,
  `tests/test_evolution.py`, `tests/test_synthesis.py`,
  `tests/test_timetravel.py`, and `tests/test_transmute.py`.
- Added an opt-in `distributed/` runtime for live actor migration across
  nodes: a versioned CRC-checked codec for Python graphs and native
  `NativeLayout`/`NativeValue` state, checkpointable await journals, anchored
  connections with cursor replay and idempotent writes, epoch/fencing leases
  for distributed borrow checking, an in-memory partitionable network plus a
  TCP transport, and checkpoint-based recovery with `E008` rollback and
  node-loss diagnostics. See `docs/distributed.md`. Migration is cooperative
  replay, not opaque CPython/Rust stack copying; raw descriptors and pointers
  are never transported.
- Added `tests/test_distributed.py` and extended setuptools package discovery
  to `distributed*`.
- Added a unified 10-pillar / 100-function capability registry
  (`runtime/capabilities.py`). It classifies every directive function as a
  foundation, a deterministic in-process model, or an explicit rejection, and
  gives both backends the same 100-name namespace and span-aware
  `E001`–`E008` diagnostics. Rejected mechanisms include foreign executable-text
  patching, mid-instruction `f_code` rewriting, privileged page/syscall hooks,
  real accelerator dispatch, and threshold signatures.
- Added `distributed/dsm.py`, `security/sandbox.py`,
  `compiler/heterogeneous.py`, and `swarm/agent.py` with dependency-free
  reference models for CRDT/consensus, sandbox policy/taint/fuel, MLIR-style
  accelerator lowering with CPU fallback, and gossip/self-healing.
- Added `runtime/native_bindings.py` and the generated opt-in `native_pillars/`
  crate: one `#[pyfunction]` per capability with honest `E006`/`E007`
  diagnostics. It is not built by `polyglot build` or CI.
- Documented the capability matrix in `docs/unified_pillars.md` and aligned the
  `#[gpu]`/`#[npu]` feature gate with the accelerator boundary.
- Added the initial Zig backend and lowering pass, including the saturating
  `+|`, `-|`, and `*|` operator family. The later Zig feature expansion above
  adds `#[parallel]`, SIMD, arbitrary bit-width integers, and the documented
  C-ABI boundaries.
- Fixed recursive generic struct and enum expansion by caching the in-progress
  instantiation before transforming variants, so `Node<T>` and `Tree<T>` reach
  a fixed point instead of exhausting the recursion limit.
- Added native async `&mut self` impl methods. Mutable fields are copied before
  the future runs, an atomic borrow guard rejects overlapping calls, and field
  writes are committed only when the future completes successfully.

## v0.3.7 — type-aware Option/Result map

- Lowered `Option::map` and `Result::map` in both backends through
  receiver-type dispatch instead of rejecting them with E003.
- Added free-function return-type tracking so calls returning `Option` or
  `Result` dispatch `map` correctly, including chained maps.
- Kept `Vec::map` collection lowering unchanged and covered the
  `Option::map` / `Result::map` / `Vec::map` split with Python and native
  parity tests.
- Retired SPEC 10.6 and added the `Result` `map` row to 7.2.4.

## v0.3.6 — real async event loop

- Fixed Python backend `match` lowering for built-in `Option` and `Result`
  patterns: `Some(x)`, `None`, `Ok(x)`, and `Err(e)` now match the runtime
  representation, including qualified paths, nested payloads, guards, and
  wildcard arms. Match scrutinees are evaluated once.
- Aligned `pyproject.toml` package version with the SPEC title and added a
  packaging test that prevents future version drift.
- Replaced the no-op waker with per-task wakers that enqueue work on a
  single-threaded native reactor backed by `mio`.
- Added timer wakeups and Unix file-descriptor readiness to the reactor,
  with internal `polyglot_sleep_ms` and `polyglot_readable` helpers for
  native tests.
- Bridged pending `PyFuture` iterations to Python `asyncio` futures and
  completed them thread-safely through the running loop.
- Reworked `await_with_timeout` to wait on a condition-variable waker with
  the GIL released instead of busy-polling.
- Documented Send-aware cross-thread awaits and updated the async
  platform-difference clauses. Async remains Experimental.

## v0.3.5 — M3/M4 completion and hardening

- Completed native `BTreeMap<K, V>` for `K` in `{i64, String}` and `V` in
  `{i64, String, bool, f64, Vec<i64>}`, with sorted iteration.
- Completed native `HashSet<T>` for `T` in `{i64, String}` and nested
  `HashMap` values at depth 1.
- Completed the extended `HashMap` entry API (`or_insert_with`,
  `and_modify`, `or_insert_with_key`) and collection `get_mut`
  copy-at-Python-boundary semantics.
- Completed the cross-backend fixed-width integer matrix and documented
  float, `char`, and `bool` cast differences.
- Hardened `include!` handling for duplicate, parent-directory, absolute,
  block-position, and non-string cases.
- Hardened span and JSON diagnostics, and recorded the unreachable native
  E003 path.
- Added the docs/CI tooling pass: `Makefile`, `docs/`, docs-sync checks,
  formatting checks, build benchmark, and `CHANGELOG.md`.

## v0.3.4 — M3 remainder

- Specified `BTreeMap` and `HashSet` as collections-layer types and
  extended the `HashMap` entry API targets (`or_insert_with`,
  `and_modify`, `or_insert_with_key`).
- Recorded the supported `BTreeMap`, `HashSet`, nested `HashMap` depth-1,
  and collection `get_mut` type sets.
- Marked native collection support as Partial pending completion; the
  implementation landed in v0.3.5.

## v0.3.3 — M4 remainder

- Added `i8`, `i16`, `i32`, `i128`, `u8`, `u16`, `u32`, `u64`, and `u128`
  to the type system alongside `i64`.
- Defined implicit-conversion boundary diagnostics across all integer
  types: `E001` with the six-line format when a span is available.
- Documented Python `as`-cast behavior: fixed-width targets wrap, while an
  out-of-range literal raises `OverflowError`; native literal casts follow
  Rust and reject out-of-range literals at compile time.
- Documented float-to-int, `char`, and `bool` cast differences between
  backends.

## v0.3.2 — M7 diagnostics

- Assigned stable codes `E001`–`E008` to boundary, termination,
  translation, Rust compile, include-cycle, include-not-found,
  unsupported-native-pattern, and invalid-literal errors.
- Added best-effort character spans to AST nodes and extended diagnostics
  to the six-line format when a span is available.
- Added `--error-format={text,json}` to the CLI; JSON payloads carry
  `code`, `message`, `line`, `col`, `span`, and `source`.

## v0.3.1 — M6 include directive

- Added the one-way `include!("path.poly");` directive.
- Includes resolve relative to the including file and may nest.
- Cyclic includes report the full chain (`E005`); missing targets report
  the resolved path and include site (`E006`).

## v0.3.0 — F1 delivery

- Added package metadata and the `polyglot` console script.
- Added `polyglot run`, `polyglot build`, and `polyglot check`.
- Added the Quick Start, the `examples/` directory, and delivery
  acceptance criteria.
- Recorded the pytest baseline in README and SPEC 12.1.
- `polyglot export --run` compiles the generated C99 library with a generated
  smoke `main` (or a supplied `--main FILE`) and executes it, so the C contract
  is verified end to end instead of only being written. The C99 export surface
  now carries `Vec<i64>`, `Option<i64>` and `Result<i64, i64>` in parameters and
  returns, with `poly_vec_i64`, `poly_option_i64` and `poly_result_i64_i64`
  aliases in the header.
