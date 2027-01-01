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
| 23 | Language-level async timer primitives | The python lane has `sleep_ms`, `spawn`, `select!` and `timeout` (SPEC 8.23.24). The native lane now maps `sleep_ms` to `polyglot_sleep_ms`, so an exported async fn can await its own timer, but a native `async fn` returns `PyResult<PyFuture>` at the boundary, so `block_on` of a language async fn still has no value type to hand back. | SPEC 8.23.24; the timer name is landed; precondition for the drivers is an internal plain-Rust future for an `async fn`. |
| 129 | `lint --fix` | `lint --fix` landed for two provable findings: it deletes an unused `let` whose initialiser is literals only and inserts `#[inline]` for a hint, refusing an initialiser that names a value or calls a function. A fixer that renames a shadowed binding, deletes a declaration with a free-variable analysis, or repairs an unhygienic capture is still absent, because each is a declaration-level rewrite rather than a token edit. | Precondition: a declaration-level rewrite. The splice half exists now — `refactor --rename --at` applies a binding's edits, re-parses and re-walks the result before writing (SPEC 10.315) — so what is missing is deleting or moving a declaration and re-consuming its uses, not the edit machinery. |
| 130 | `refactor --apply` | `--apply` lands only the extract-function candidate (SPEC 10.311): a self-contained block that declares every name it uses, one statement per line, with identical text at every occurrence, is rewritten into one appended function and every occurrence becomes a call, after the edited file passes the language server's own document check. Loop-to-for and rename-based apply stay read-only: the loop rewrite needs the loop's entry value and proof that the counter is not read afterwards, and a rename apply would need a splice that rewrites text, re-parses and re-walks to prove one binding stayed one binding. Rename itself is a separate `--rename ... --at` command (SPEC 10.315). | Precondition: a loop rewrite that proves the increment is the loop's only exit condition and that `i` is not read after the loop (detection exists, `refactor_suggest` decides the shape); and a rename splice that rewrites, re-parses and re-walks. |
| 147 | `debug --attach` | The python backend now stamps each generated declaration with its `.poly` line and exposes `last_source_map`, so a stop names a real line. Attaching still needs a live-process protocol (pid, socket, ptrace or a cooperative hook); the debugger runs in-process against a Python namespace. | Precondition: a process protocol. The python line map is landed (SPEC 10.313). |
| 172 | `select!` over futures | The python lane runs the first arm to settle and cancels the rest. The native lane has no `select!` front end: its reactor polls futures but nothing parses an arm list, and its handlers would need the block form this reader refuses. | SPEC 8.23.24; precondition is a native `select!` reader, not a scheduler. |
| 174 | `spawn` returning a handle | Landed on the python lane: the handle is an asyncio task, awaits its value, and refuses to run with no loop. The native lane can enqueue a task on its reactor but has no language-level name for the handle. | SPEC 8.23.24; precondition is naming the reactor's task in the native front end. |
| 175 | `sleep` with timeout on async work | `timeout(ms, future)` landed on the python lane (SPEC 8.23.24): `Ok(value)` inside the budget, `Err` on expiry, the loser cancelled, a settled value refused. The native lane has no helper, because 172 is still open. | SPEC 8.23.24; the native half is gated by 172. |
| 177 | `visualizer --export png` | No rasteriser is present and adding one (or shelling out to one) is outside the dependency-free server's contract. SVG export now exists, which is the drawable form the project ships. | Precondition: a rasteriser the project is willing to ship. |
| 195 | `Deref` | Landed for the operator and for method lookup: `*value` calls the type's own `deref` after the owned runtime wrappers, and a name the receiver type does not declare is looked up on the `Target` (an index expression reads through the same step). Not modelled: deref coercion at a call site, where Rust would accept `&Wrapper` where `&Vec<i64>` is declared, and the refusal Rust makes for `*p` on a type with no `Deref` — that one returns the value and is recorded as a deliberate divergence. | SPEC 8.23.25 states both remaining limits. Coercion needs a site-by-site adjustment in the checker, not a codegen change. |
| 229 | `debug --trace-calls` | `--trace-calls` landed over the python lane's trace hook (SPEC 10.313). Tracing a c99, zig or native run still needs one instrumentation hook every lane honours. | Precondition: one hook the interpreter, c99 and zig lanes all honour. |
| 242 | Async closures | Depends on 241 and the async model (SPEC 11.3). | Precondition: 241's suspended frame. |
| 243 | `.await` inside closures | The closure body has no suspended frame, and async closures (242) would have to exist before an `.await` inside one means anything. | Precondition: 242. |
| 245 | `impl Trait` async return | The opaque type would have to name a future, and the language has no future type until the frame in 241 exists. | Precondition: a named future type (241). |
| defer-1 | `defer` as a release statement | `defer` now runs on the reference lane (`try`/`finally`, plus a `_ResultErrSentinel` handler for `errdefer`, and the explicit `return Err(..)` path) and on the Zig lane (Zig's own `defer`, whose block boundary is the block this lane emits). Both C lanes still refuse it: `backends/c99/codegen.py` and `compiler/lowering/codegen/c99_lane.py` have no exit-path list to append the deferred statement to — the AST lane's drop insertion covers named bindings only, and the IR lane emits no drop at all. `errdefer` on Zig is refused for the same reason `Result` is a value there, not a Zig error union. | Precondition: an exit-path list per scope in both C lanes that can hold an arbitrary statement, and a `Result`-shaped error path on Zig for `errdefer`. The IR Python lane runs `errdefer` for the function body only, which is what the reference does: a marker a nested block owns answers nothing there, and the marker runs on both error exits (`?` and a written-out `return Err(..)`), never on a clean return. Pinned for the landed halves by `tests/test_defer_lowering.py`; the landing also uncovered that `_raise` stamped `code = "E002"` onto the escaping exception and so overwrote a declared field named `code` before `handle e: T` could read it — the diagnostic code now rides on `runtime_code`, and a field the program declares is left alone (`tests/test_tier3_batch_b.py` pins both, with and without a deferred frame). |
| sel-4 | Safari | No Safari driver exists on any machine the project tests on, and `safaridriver` needs a per-user manual `--enable` step that a library cannot perform on the caller's behalf. | Precondition (host-gated, non-representation): a driver that starts without a per-user opt-in. |
| fuzz-1 | Integer overflow wraps at runtime | Landed. `types.Ty` carries `bits` and `signed` for every integer spelling (`i8`/`u8`/…/`u64`; `isize`/`usize` stay 64-bit and do not wrap, which is the reference rule), the type pass hands an arithmetic result the width of the operand that declares one (left first), and each lane reduces the value at that width on every path in — a binary result, a binding whose type declares it, an assignment to a name, a compound assignment to a name and a `return`, plus a unit's tail expression: the Python lanes call `_pl_wrap`, the C99 lanes cast through `int8_t`/`uint8_t`/…, the Zig lane truncates in `_pl_wrap_<spelling>`. A 64-bit result on Zig uses `+%`, because a plain `+` traps there in a safe build while C99 wraps. Left open: the Python lanes keep `i64`/`usize` at arbitrary precision (SPEC 8.1.1) while C99 and Zig wrap at 64 bits, so `i64::MAX + 1` still differs by lane; `value as i8` range-checks in the reference lane and truncates on the others; a field or vector element keeps whatever it was given (`c.level = 300` stays 300 on every lane, as the reference does); and the WASM and native lanes erase the width — they still store every integer as 64-bit and do not wrap. | Pinned by `tests/test_int_width_lowering.py` for the reference lane, both Python paths, both C paths and the Zig lane. |

## Lane- and backend-specific open items

These seven items are not shared-representation gaps; they are lane- or backend-specific
and are tracked here plus in `docs/backend_gaps.md` and `tools/abi_parity/suppressions.json`.
They are kept out of the main table above so its count (16) matches the audit notes,
and every ID stays accounted for.

| Item | Request | Why it is still open | SPEC / precondition |
| ---- | ------- | -------------------- | ------------------- |
| zig-1 | `String::chars()` in the Zig lane | The Zig string is `[]const u8`, and the backend emits `text.chars()` verbatim, so a unit that walks characters fails to compile there with "no field or member function named 'chars'". The reference lane lowers the same call. | Precondition: a char-view lowering in `zig/backend.py` — an indexable codepoint view over the byte slice, or a rewrite of the consuming loop into byte iteration. `stdlib/llm.poly` and `stdlib/http.poly` are the modules that need it. |
| wasm-1 | A runtime `Vec` index on the WASM lane | The WASM lane folds a vector literal into a compile-time tuple and only accepts a literal index into it, so `seen[j]` with a runtime `j` is `WasmUnsupportedError`. `stdlib/iter.poly` reached a hundred helpers in `0fc356d`, and some of them (`count_distinct`, `find_index_of`, …) scan a vector they built at run time; `include!("std:iter")` therefore fails to build on WASM before `main` runs, even when `main` calls none of them. The Python, C99 and Zig lanes run all of them. | Precondition: a runtime vector in WASM linear memory (base pointer plus length, a load at `base + index * elem_size`), which is the same representation `W1` gave strings but never gave vectors. Until then the three WASM cases in `tests/test_std_iter_stdlib.py` are `xfail` with this ID as the reason. |
| abi-1 | `#[repr(C)]` enum tag width on the Zig lane | Zig emits a plain `enum` whose default tag is `u8` (size 1), while C99 and Rust `#[repr(C)]` fieldless enums use C `int` (size 4). FFI export v1 refuses enums outright (docs/ffi.md), so enum layout parity is suppressed for Zig in `tools/abi_parity/suppressions.json` while variant order is still checked. | Precondition: an explicit `#[repr(C)]` enum tag mapping that emits `enum(c_int)` on Zig and one shared C-enum width rule. |
| abi-2 | Fixed C layout on the Python reference lane | The Python lane executes dynamic dataclass objects, so it has no fixed `sizeof`/`alignof`/field offset. `tools/abi_parity` checks field names, types, enum variant order and error tables on Python and suppresses only the fixed-layout checks. | Precondition: the Python lane would need a C-layout mirror object; it is a dynamic reference lane, so no C ABI exists until then. |
| http-1 | A socket a `std:http` request can be handed to, on every lane | The reference lane has two, and neither is shared. `stdlib/http_urllib.poly` borrows a client from the host (`__http_send`); `stdlib/http_socket.poly` writes HTTP/1.1 itself and asks the host only to open a connection, write bytes and read until EOF (`__tcp_exchange`). Both live in `backends/python/translator.py`. No other lane does. The native lane builds all three modules and its stubs fail honestly at the call, and the C99 backend refuses `stdlib/http.poly` itself (`Vec<Header>` is unsupported there) while the Zig lane cannot lower `String::chars()`, so neither can even build the module that would need the transport. The from-scratch transport decodes chunked bodies and refuses a reply that carries both `Content-Length` and chunked encoding; it adds its own stated gaps: TLS (so `https` is refused instead of downgraded), request bodies (`POST` refused by name) and redirects (returned, never followed). | Precondition: one host seam per remaining lane, with the same stated timeout and redirect policy; `HttpError::UnsupportedBackend` is what a lane returns until then. A TLS seam is a separate precondition for `https` on any lane. |
| json-1 | `json::parse` and `json::stringify` use `stdlib/json.poly` | On the reference lane, `backends/python/translator.py` rewrites `json::parse`/`json::stringify` (and the `JSON::` aliases) straight to host helpers `_json_parse`/`_json_encode`, which call Python's `json` module before any bundled module is consulted. `stdlib/json.poly` is only a two-function stub and `json::` calls never reach it. The strict in-language parser is `stdlib/json_text.poly`, reachable as `json_text::`. | Precondition: resolve a declared `std:` module before the host JSON bridge, or migrate `json::` callers to `json_text::`; not done here because Python `json` accepts `NaN` and collapses duplicate keys, while `json_text` refuses the former and keeps the first of the latter. |
| ret-1 | `return` inside a `match` arm in a nested value expression | Body blocks and arm expressions ending in `return` work when the `match` is a tail expression, a `let` initialiser, a `return` value, or a statement. When the `match` sits inside another value expression (for example a call argument or another arm's value), the reference lane compiles it as a Python lambda and `_translate_block_expr` refuses `return` with `E003: return cannot appear in a block expression`. | Precondition: hoist every value-position `match` to statements before translation, not only the `let`/tail/`return` forms; the Python lane cannot return out of an expression. |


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
  scope model.   `compiler/analysis/scope.py` builds scopes per declaration, per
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

Seven rows left the table because the work they described landed (148, 178,
179, 180, 227, 228, 230), and six were narrowed to the half that is still
open (23, 129, 130, 147, 175, 229). The rows moved by their own rule, not
by re-wording: a landed row does not belong in a table of skipped work.

- 129 (`lint --fix`) and 130 (`refactor --apply`) landed for the cases they
  can prove, and both rows stay for the rename-based half. Each refuses a
  candidate by name and writes only after the edited file passes the language
  server's own document check. 129 deletes an unused `let` whose initialiser is
  literals only and inserts `#[inline]`; 130 applies a self-contained extract
  candidate and leaves loop-to-for and rename-based apply read-only. Pinned by
  `tests/test_lint_fix.py` and `tests/test_refactor_apply.py`.
- 148 (`repl --backend native`) landed: the session rebuilds one translation
  unit per line and prints a bare expression's value; `echo 'let x = 1; x +
  1'` answers `2` under `--backend native` on this host.
- 178, 179 and 180 landed as static exports (`visualizer --export svg`,
  `--diff`, `--explain`). The scene graph is built before drawing, the diff
  page carries both programs, and the explain page indexes nodes by source
  line. A parse error writes no SVG and exits 1. Pinned by
  `tests/test_visualizer_export.py`. 177 (PNG) stays: the project ships no
  rasteriser.
- 227, 228 and 230 landed over the python lane's trace hook:
  `--break-on-panic`, `--watch-locals`, `--profile`, `--record` and `--replay`
  exist and the trace replays without running the program. 229 is narrowed to
  the cross-lane hook it still asks for.
- 175 is narrowed: `timeout(ms, future)` now answers `Result<T, String>` on the
  python lane and cancels the loser; the native half waits for 172.
- 23's reason was wrong rather than stale. A name table cannot fix it: a native
  `async fn` returns `PyResult<PyFuture>` at the boundary and the lane has no
  `block_on` mapping, so the row now names an internal future as the
  precondition.
- 147 is narrowed to attach itself: the python backend now stamps generated
  declarations with their `.poly` lines and exposes `last_source_map`, so a
  stop, a trace line and a runtime failure name the source line. Pinned by
  `tests/test_source_lines.py`. A live-process protocol is what is still
  missing.

## Audit, 2026-12-24

Added `tools/check_abi_parity.py` (with lane harnesses in `tools/abi_parity/`)
and the deterministic allocator/OOM fault harness in `tools/fault_injection/`.
The ABI checker compared struct size/align/field offsets/padding/tail bytes,
enum tags/discriminants and the `IoError` E001-E008 table across C99 (compiled
probe), Rust/PyO3, Zig and the Python reference schema. Two intentional
divergences are versioned in `tools/abi_parity/suppressions.json` (abi-1, abi-2).

The std:io gap (former abi-3) is closed: `stdlib/io.poly` now declares typed
`Cursor`, chunked `BufReader` and `BufWriter` types, and `copy` streams through
them. The Python lane's host seam provides chunked byte reads/writes
(`__fs_read_bytes`, `__fs_write_bytes`) and the fault harness injects I/O and
OOM faults into those real declarations instead of Python buffer models.

The fault harness found one real OOM recovery defect: `Counter::add_many` and
`MapI64::insert` pushed to their parallel `names`/`counts` and
`key_order`/`value_order` vectors one at a time, so a failed second allocation
left a torn pair and `get`/`top_key` could read out of bounds. Both now clone
the vectors, grow the copies, then publish both fields, so an injected OOM
leaves the object unchanged. Pinned by `tests/test_fault_injection.py`.

The remaining fifteen rows are the rows that need a representation the tree
does not have: 23, 129 (rename half), 130 (rename half), 147, 172, 174, 175
(native half), 177, 195, 229 (native half), 242, 243, 245, defer-1 and
sel-4. Each one names that representation in its last column.

Two rows left this list without a new representation: `re-1` and `re-3` names
what `stdlib/re.poly` v0.2 carries — a class instruction (`op 7`, membership
against a set of ranges, with a negation bit), start/end assertion instructions
(`op 8`/`op 9`), and a flag word on `Regex` that the character tests read. The
set lives in the tokenizer's three extra fields (`los`, `his`, `neg`) and the
flag word reached the instructions through the builder, which is the "instruction
that tests membership" and the "match-time flag word" both rows asked for.
`tests/test_stdlib_re.py` pins classes, ranges, negation, both anchors, the
multiline and case-insensitive flags, and the flag-word errors.

`re-2` left the list in v0.4, the way `re-1` and `re-3` left it in v0.2. Named
groups and the shorthand classes arrived in v0.3; v0.4 added the instruction the
row asked for — `op 10`, which reads a captured slot back into matching, so `\1`
and `(?P=name)` compare against the text captured earlier in the same attempt —
plus counted repetition `{n,m}`, which is unrolled at compile time instead of
needing a counter instruction. `tests/test_stdlib_re.py` pins both, and 1,497
randomly generated patterns agree with Python's `re` on match span and on every
group's bounds.

The seven lane- and backend-specific rows (zig-1, wasm-1, abi-1, abi-2, http-1,
json-1, ret-1) are tracked in the `Lane- and backend-specific open items` section above
and in `docs/backend_gaps.md` / `tools/abi_parity/suppressions.json`; they are
not counted in the sixteen.

## Audit, 2026-12-31 — basic builtin surface

The basic builtin audit found the surface already present as typed module
functions, methods, or syntax, so no Python builtin was added to the prelude.
Decisions are recorded in SPEC 7.2.9:

- `abs`, `min`, `max`, `clamp`, `sum`, `sort`, `reverse_values`, `is_sorted` and
  `to_string` are available through `std:prelude` from `std:math`, `std:algo`
  and `std:fmt`. `std::cmp::max` and `std::cmp::min` are the two-value comparison
  forms; the native backend now lowers them to comparisons like C99 instead of
  emitting unresolved `max`/`min` calls.
- `std:iter` and `std:num` stay module-only. Flat `include!` has no overload
  resolution, so adding `std:iter` would shadow `std:algo::sum` and duplicate
  `abs_i64`, `count_even` and `sum_squares`; `std:num` only forwards to
  `std:math`, already in the prelude. Precondition: typed overload resolution or
  namespace-qualified prelude exports.
- Free `any`, `all`, `sorted`, `reversed`, `enumerate`, `zip`, `map`, `filter`,
  `round`, `len`, `range`, `str`, `int`, `float` and `bool` are not added.
  Methods, typed module helpers, range syntax and the existing conversion rules
  cover these operations. `type_of` and `type_name` are intentionally
  unsupported because the language has no runtime type-reflection model; they
  remain `E003` unknown functions.
- The reference Python backend and shared Python lane still accept undeclared
  Python builtins when the front end does not type them. That is a pre-existing
  reference-lane divergence, not a new surface; C99, Zig and native refuse or do
  not lower those names. No new Python-only behaviour was added.
- `input()` and `open()` are excluded from this batch because they need separate
  host and I/O SPEC work.

Pinned by `tests/test_stdlib_builtins.py`.

## std:time on C99 remaining gaps

- **C99 `?` operator**: Implemented via GNU statement expressions (`({ ... })`), which require gcc/clang. This is a portability limitation: the C99 lane will not build with strict ISO C compilers or MSVC. Enabled: `elapsed`, `now_utc`, `elapsed_ms`, `elapsed_duration`, `parse_iso`, `checked_add_duration`. `parse_iso` now supported after String ref param and `as_bytes` indexing support.
- **C99 TypeTuple / civil parts**: Implemented (commit f997c30). Enabled: `year`, `month`, `day`, `hour`, `minute`, `second`, `millisecond`, `weekday_mon0`, `weekday_sun0`, `civil_parts`, `to_iso_string`, `format_ymd_hms`. `format!` macro now supported via snprintf into a malloc'd buffer.
- **C99 `format!` macro**: Implemented via snprintf into a correctly sized malloc'd buffer. Returned String is owned by the caller and freed at scope exit; reassignment frees the previous value, so to_iso_string does not leak on repeated calls.
- **C99 supported**: clock/seam (`now_ms`, `now_ns`, `monotonic_ms`, `monotonic_ns`, `sleep_blocking_ms`), Duration checked constructors/arithmetic, `from_ymd_hms` (timestamp_ms), `checked_add_duration`, invalid-date handling.
- **Zig**: full std:time support including civil helpers and ISO roundtrip.
