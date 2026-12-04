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
| FFI and layout | 94, 95 | `#[repr(C)]`, `#[repr(packed)]`, unions, `#[no_mangle]` exports and `extern "C"` declarations have landed (SPEC 8.23.12, 8.23.14, 8.23.15); what remains is a vector type with masks and a register-allocation contract, and both are type-system work rather than more codegen. Fixed-size arrays now reach Rust (10.258), which removes one blocker for lanes but not the lane count, the mask or the other three backends' `[T; N]` rejection. |
| Derive codegen | 195, 281, 282, 283, 284, 285 | `Clone`/`Debug`/`PartialEq` derive on both backends since 10.233, but custom variants and `Deref` remain: generating them means a per-backend emitter, and `Deref` has no `*T` value to coerce from. |
| Debugger | 147, 148, 227, 228, 229, 230, 237, 238 | The debugger runs in-process against Python frames: there is no pid to attach to, no generated source lines to break on, no instrumentation points to trace, and no killable worker for a timeout or a parallel run. |
| Visualizer | 177-180 | The frontend is one hand-written page with one program per request; raster and SVG export, diff and per-node explanation are frontend work on top of a page that does not carry the data. `--theme` has landed. |
| Project and CLI | 129, 130 | Lint and refactor findings are whole-program shapes that need scope-aware rewriting, not token fixes. |
| Verification and colour | 58 | The language has no colour literal or colour type, so `textDocument/documentColor` has nothing to report. |

34 item numbers are covered above; the skip table has 31 rows (34 item numbers, because the
`282-285` row names a range). Iterator::map is lazy on Python and Rust and eager-only where the receiver is a direct vector (SPEC 10.250).
The FFI/layout tranche is mostly landed: `#[repr(C)]`, `#[repr(packed)]`, `#[repr(transparent)]`
validation, unions, `#[no_mangle]` and `extern "C"` declarations are done, and only the vector and
register rows (94, 95) stay planned. The table keeps the rest in planned order; no other tranche is
started work.

Suggested order, cheapest first while the representation work is still small:

1. Memory model — allocation, drop and atomics across four backends.
2. Async — needs the memory model for suspended frames.
3. FFI and layout, then derive codegen, then the tooling tranches.
