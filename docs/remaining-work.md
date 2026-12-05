# Remaining work after the skip table

`docs/skipped-items.md` lists what is still missing from the 300-item plan. This file
groups those rows into tranches that can each land as one reviewed change: a tranche
shares one representation decision, so implementing it piecemeal would mean rewriting
the piece four times.

Every tranche ends the same way: `pytest -q` and `pytest -q -m slow` green, `ruff check .`
and `ruff format --check .` green, the docs-sync and lint-docs gates green, a SPEC clause
and a test file per item, and the rows removed from the skip table.

| Tranche | Items | Why it is one unit of work |
| ------- | ----- | -------------------------- |
| Async | 23, 171, 172, 173, 174, 175, 242, 243, 244, 245 | Async functions run to completion on a thread; there is no future value to await, select, join, time out or spawn a handle from, so `async fn -> Result`, `await` in closures, `impl Trait` returns and `yield` generators all sit on the same missing suspended frame. |
| Memory model | 235 | `Condvar` now pairs with `Mutex` (SPEC 8.23.16, 10.257); what remains is move tracking for `Pin`. Every type here needs an allocation and a drop story that Python, Zig, C99 and WASM can each honour. |
| Derive codegen | 195 | `Clone`/`Debug`/`PartialEq` derive on both backends since 10.233, and `Hash`/`Ord` plus written-impl precedence since 10.261; what remains is `Deref`, which has no `*T` value to coerce from and would need the deref operator to carry a type. |
| Debugger | 147, 148, 227, 228, 229, 230, 237, 238 | The debugger runs in-process against Python frames: there is no pid to attach to, no generated source lines to break on, no instrumentation points to trace, and no killable worker for a timeout or a parallel run. |
| Visualizer | 177-180 | The frontend is one hand-written page with one program per request; raster and SVG export, diff and per-node explanation are frontend work on top of a page that does not carry the data. `--theme` has landed. |
| Project and CLI | 129, 130 | Lint and refactor findings are whole-program shapes that need scope-aware rewriting, not token fixes. |
| Verification and colour | 58 | The language has no colour literal or colour type, so `textDocument/documentColor` has nothing to report. |

32 item numbers are covered above; the skip table has 29 rows (32 item numbers, because the
`282-285` row names a range). Iterator::map is lazy on Python and Rust and eager-only where the receiver is a direct vector (SPEC 10.250).
The FFI/layout tranche has landed in full: `#[repr(C)]`, `#[repr(packed)]`,
`#[repr(transparent)]` validation, unions, `#[no_mangle]` and `extern "C"` declarations, the lane
types with masks (SPEC 8.23.17) and the inline-assembly contract (SPEC 8.23.18). The table keeps the
rest in planned order; no other tranche is started work.

Suggested order, cheapest first while the representation work is still small:

1. Memory model — allocation, drop and atomics across four backends.
2. Async — needs the memory model for suspended frames.
3. `Deref` (the last derive-adjacent item), then the tooling tranches; the FFI and
   layout tranche has landed in full.
