# Remaining work after the skip table

`docs/skipped-items.md` lists what is still missing from the 300-item plan. This file
groups those rows into tranches that can each land as one reviewed change: a tranche
shares one representation decision, so implementing it piecemeal would mean rewriting
the piece four times.

Every tranche ends the same way: `pytest -q` and `pytest -q -m slow` green, `ruff check .`,
`ruff format --check .` and `pylint -E .` green, the docs-sync and lint-docs gates green, a
SPEC clause and a test file per item, and the rows removed from the skip table.

| Tranche | Items | Why it is one unit of work |
| ------- | ----- | -------------------------- |
| Async | 23, 171, 172, 173, 174, 175, 242, 243, 244, 245 | Async functions run to completion on a thread; there is no future value to await, select, join, time out or spawn a handle from, so `async fn -> Result`, `await` in closures, `impl Trait` returns and `yield` generators all sit on the same missing suspended frame. |
| Derive codegen | 195 | `Clone`/`Debug`/`PartialEq` derive on both backends since 10.233, and `Hash`/`Ord` plus written-impl precedence since 10.261; what remains is `Deref`, which has no `*T` value to coerce from and would need the deref operator to carry a type. |
| Debugger | 147, 148, 227, 228, 229, 230, 237, 238 | The debugger runs in-process against Python frames: there is no pid to attach to, no generated source lines to break on, no instrumentation points to trace, and no killable worker for a timeout or a parallel run. |
| Visualizer | 177-180 | The frontend is one hand-written page with one program per request; raster and SVG export, diff and per-node explanation are frontend work on top of a page that does not carry the data. `--theme` has landed. |
| Project and CLI | 129, 130 | Lint and refactor findings are whole-program shapes that need scope-aware rewriting, not token fixes. |
| Verification and colour | 58 | The language has no colour literal or colour type, so `textDocument/documentColor` has nothing to report. |

26 item numbers are covered above, one per skip-table row. Iterator::map is lazy on Python and Rust and eager-only where the receiver is a direct vector (SPEC 10.250).
The FFI/layout tranche has landed in full: `#[repr(C)]`, `#[repr(packed)]`,
`#[repr(transparent)]` validation, unions, `#[no_mangle]` and `extern "C"` declarations, the lane
types with masks (SPEC 8.23.17) and the inline-assembly contract (SPEC 8.23.18). The table keeps the
rest in planned order; no other tranche is started work.

Suggested order, cheapest first while the representation work is still small:

1. Async — the suspended frame is the one representation the language still lacks;
   `Pin` landed with its place rule (SPEC 8.23.20, 10.263), which is what the frame
   needed.
2. `Deref` (the last derive-adjacent item), then the tooling tranches; the FFI and
   layout tranche has landed in full.

## Gaps left by the Tier 2 semantic pass

The pass closes the shapes it names (SPEC 8.23.21, 10.264); these neighbouring
shapes stay open and are recorded here so a later change does not rediscover
them as bugs.

- A borrow in value position, `let r = loop { break &v; };`, fails as
  `unsupported expression Loop`. The loop-as-value lowering has no result slot
  yet, so the borrow inside it is never seen; the borrow rule itself is not the
  blocker.
- The Rust lane keeps its own `panic!("already borrowed")` text for a `RefCell`
  conflict. Only the Python lane and the CLI map the guard to the `E009`
  five-line shape, because there is no `cargo` on this host to read what the
  native runtime prints. Aligning the native panic message is the remaining
  half, and it is unverifiable here.
- `thread::spawn` accepts the zero-argument `||` closure only; `move ||` is
  refused by name. The `Send` check reads captures from the same closure shape,
  so relaxing one means teaching the other.

## Tier 3 scope: what this tranche did and did not do

Landed (SPEC 8.23.22, 10.265): `count`, `flat_map`, `BTreeSet` and named rest
patterns, with `tests/test_tier3_collections_and_patterns.py`. Then the async
frame (SPEC 8.23.23, 10.266): `expr.await` parses, `await` lowers inside an
`async fn`, `block_on` drives one frame, `join!(a, b)` interleaves two, and
`yield_now().await` is a suspension point, with
`tests/test_tier3_async_frame.py`.

Not landed, and not "done" in any other sense:

- A scheduler on more than one lane. The python lane now has `spawn`, a handle
  that awaits, `select!` with cancellation and `sleep_ms` as a future (SPEC
  8.23.24), but it is still one loop on one thread: no work stealing, no
  multi-threaded executor, and the native lane's reactor is not wired to these
  names. A cancelled arm is cancelled, not asked to clean up — there is no
  `Drop`-on-cancel path.
- `try { ... }` blocks are lowered on the python lane only (SPEC 8.23.27). The
  native lane refuses them with `E007`, zig with a named refusal, and c99 and
  wasm refuse the `Result` they produce. A `return` inside the block is still
  refused: the block is a lambda, and a lambda cannot leave the frame.
- Compile-time evaluation is literal folding over `const fn` bodies, capped at
  a depth of 32. A `const` item initialised by a `const fn` call is folded on
  the python lane, but the fold does not run `loop`, `if let` or method calls,
  so an expression outside that slice stays a call.
- `VecDeque` landed (SPEC 8.23.27) on the python and native lanes and is
  refused by name on c99, zig and wasm. `LinkedList` followed it on the same two
  lanes (SPEC 8.23.29); `FrozenSet` and `BitSet` are python-lane only and are
  refused on native with `E007`, because Rust's std has no frozen set and no bit
  set.
- `#[derive(Ord)]` feeds `<`, `<=`, `>`, `>=` and a derived `Hash` makes a
  struct usable as a map key. A hand-written `impl Ord` or `impl Hash` does
  not: there is no operator synthesis from a user `cmp`/`hash`, so both are
  refused with a message naming the derive. That synthesis is the open item.

Landed after that tranche: the async drivers (SPEC 8.23.24), `*value` through
`impl Deref` (8.23.25), and `test --timeout` / `--parallel` on a killable worker
(8.23.26), then the Batch B surfaces (8.23.28-8.23.34): float predicates and
constants, the three containers, `..<`, format strings, a method call on an
integer literal, exceptions with `raise`/`catch`/`cause`, and `transpose()`.
Batch C then opened the advanced surface (8.23.35-8.23.38): `static` as
storage with a mutable `static mut` on the python, native and c99 lanes,
`move` closures that snapshot at creation, `BinaryHeap` beside the ordered
`BTreeMap`, and `OnceLock`. Native stores a `static mut` in a
`std::sync::Mutex<T>`; c99 emits a file-scope `static`. Zig still names it and
wasm still names the global it cannot resolve.
Open on purpose: a `move` closure does not make the moved binding unusable
afterwards (there is no `E009` for that yet), `OnceLock` has no lowering on
zig, wasm or c99, and a `static mut` written from two threads is not
modelled. Earlier items stay open too: a format specification inside a hole
(`{x:>5}`), a `Drop`-on-cancel path for a cancelled async arm, and exception
lowering on any lane but python. Still open in the tooling: the debugger tranche (attach, break on
panic, watch, trace, profile/record) has no source-line map, and the visualizer
export/diff/explain rows are frontend work on a single-program page.
