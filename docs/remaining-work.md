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
| Async | 23, 171, 172, 173, 174, 175, 242, 243, 244, 245 | Async functions run to completion on a thread; there is no future value to await, select, join, time out or spawn a handle from, so `async fn -> Result`, `await` in closures, `impl Trait` returns and native-lane `yield` generators all sit on the same missing suspended frame. `yield` itself is now real on the python lane (SPEC 8.23.40), and the shared suspend-frame planner now computes points, liveness and layouts (SPEC 8.23.43, 10.300); item 244 stays for native emission and the async runtime. |
| Derive codegen | 195 | `Clone`/`Debug`/`PartialEq` derive on both backends since 10.233, and `Hash`/`Ord` plus written-impl precedence since 10.261; what remains is `Deref`, which has no `*T` value to coerce from and would need the deref operator to carry a type. |
| Debugger | 147, 148, 227, 228, 229, 230, 237, 238 | The debugger runs in-process against Python frames: there is no pid to attach to, no generated source lines to break on, no instrumentation points to trace, and no killable worker for a timeout or a parallel run. |
| Visualizer | 177-180 | The frontend is one hand-written page with one program per request; raster and SVG export, diff and per-node explanation are frontend work on top of a page that does not carry the data. `--theme` has landed. |
| Project and CLI | 129, 130 | Lint and refactor findings are whole-program shapes that need scope-aware rewriting, not token fixes. |

25 item numbers are covered above, one per skip-table row. Iterator::map is lazy on Python and Rust and eager-only where the receiver is a direct vector (SPEC 10.250).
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

## The language-edge tranche (SPEC 8.24)

The section above is the **collections/async** tranche that used the name
"Tier 3" first. This section is the later **language-edge** tranche; the two
share a number and not a scope, so read the SPEC clause before assuming which
one a commit means.

Landed with `ca77be8` and pinned by `tests/test_tier3_language_edges.py`:

| Surface | Python | Native | C99 | Evidence |
| --- | --- | --- | --- | --- |
| Nested struct read and nested `Struct` pattern | yes | yes | yes | 8.24.1, 10.295 |
| Or-pattern in a field, `name @ subpattern`, nested guard | yes | yes | yes | 8.24.2 |
| Scalar `&T` / `&mut T` parameter writes back | `_MutCell` | Rust reference | `const T *` / `T *` | 8.24.3 |
| `fn(A) -> R` parameter and local | callable | Rust `fn` | C function pointer | 8.24.4 |
| `Option::map` / `and_then` over a closure | yes | yes | refused by name | 8.24.5 |
| `&dyn Trait` from a local borrow | method table | not claimed | refused; `Box<dyn>` only | 8.24.6 |
| `String::len()` is UTF-8 bytes | yes | yes | yes (WASM too) | 8.24.7 |
| `std::cmp::max` / `min` over two values | yes | yes | ternary | 8.24.8 |
| `static mut` without `unsafe` | module global | `Mutex<T>` | file-scope `static` | 8.23.35 |
| Split borrows of distinct fields/indices | `_MutRef` | Rust NLL | not claimed | 10.294 |

Open in this tranche, and deliberately not written as "done":

- **A v1 foreign callback.** Scalar borrows and `fn(A) -> R` are language
  features, not an FFI ABI. `FFI001` still refuses a reference in an exported
  signature and `FFI003` still refuses `fn(...)`, closures, arrays, tuples,
  `dyn` and enums. `tests/test_ffi_export.py` now pins the `fn(...)` refusal, so
  a future change cannot quietly promote callbacks without a header and an
  ownership rule.
- **`&dyn Trait` on native.** The Python lane dispatches through a method table;
  native trait-object lowering is not claimed by 8.24.6 (see 10.252). Adding it
  needs a decision about object safety and the ownership of the vtable, not
  another translation branch.
- **Closure-taking `Option`/`Result` combinators on C99.** The tagged values
  lower, the closure-taking combinators do not. A C99 implementation would need
  the capture-struct/callback plumbing already used for closures, applied to the
  tagged payload without boxing.
- **A struct-level drop helper in the C99 export.** The checker accepts nested
  `#[repr(C)]` structs whose leaves are exportable and `String`/`Vec` fields;
  the C99 exporter refuses them because it has no `<stem>_<Struct>_free`. The
  Python and Zig artifacts are still written. This is the most likely next FFI
  change, and it must add the helper before the field is carried.
- **A `POLYGLOT_FFI_VERSION` header macro and mismatch refusal.** The header has
  an include guard only. Versioning is a documentation claim today, not a
  machine-checkable one.
- **Fuzzing the foreign boundary itself.** The existing fuzzer drives the
  language, not the generated Python module or the C header. A boundary fuzzer
  should compare the wrapper's result with the lane's direct result and run the
  C header through the sanitizer lane.

## The scratch GUI tranche (SPEC 8.25)

`std:gui` landed as a from-scratch, opt-in module: a packed-ARGB `Image` raster,
a public-domain 8x8 font, a flat panel/label/button tree, pointer and keyboard
routing, and a PPM capture. The Python lane is covered by
`tests/test_stdlib_gui.py`; `examples/gui/hello.poly` is the visual proof. The
window boundary landed as 8.26: `polyglot window` drives a C presenter, with
X11 executed under Xvfb and Win32/Cocoa source shipped for those hosts.

Open, and deliberately not written as "done":

- **Windows and macOS were not run here.** `gui_platform/presenter_win32.c` and
  `presenter_cocoa.m` implement the same ABI as the tested X11 presenter, but
  this Linux VM cannot compile or execute either. A platform claim needs a
  build and a window on that OS; until then the docs say "source shipped, not
  executed here". The X11 presenter is built and tested under Xvfb by
  `tests/test_gui_presenter.py`.
- **A native measurement.** `std:gui` uses `Vec<Node>` and `fn(i64) -> ()`
  fields, which are native surfaces, but this VM has no `cargo`; the docs say
  "not measured", not "passed". A host with the toolchain should run the GUI
  test under the native lane and then update the table.
- **A C99 presenter or representable node.** C99 refuses `Vec<Node>` and `fn`
  fields. A presenter could take a flat `Vec<i64>` framebuffer, but the widget
  tree itself has no C99 representation yet.
- **Text beyond ASCII.** No shaping, kerning, fallback font or IME. A non-ASCII
  byte renders as `?`.
- **Clipping, wrapping and scrolling.** Clipping is surface-only, a label does
  not wrap to its rectangle, and there is no scroll view.
- **A real encoder and animation loop.** Only Netpbm P3 is written; PNG/JPEG,
  binary framebuffers, clocks and damage-driven repaint are open.
- **Accessibility, HiDPI and clipboard.** None of them exist in the model.
