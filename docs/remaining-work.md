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
| Compile-time evaluation | 43, 44 | Arithmetic is not folded, so `MAX + 1` only fails at run time, and a `const N` never reaches an array length. Both need a folder the checker consults; 82 landed on a literal-only folder that this tranche would widen. |
| Patterns and control flow | 55, 61, 64 | `while let` has no guard slot (63 landed), `if let` has no chain form, `&mut` borrows are keyed by map slot rather than struct field, and higher-ranked bounds have no lifetime representation. Each one changes an AST node and its lowering in four backends. |
| Iterator protocol | 131, 132, 133, 134, 135, 141, 142, 143, 144, 145 | `for` lowers straight to a backend loop over a vec. A trait with `next`, plus lazy `map`/`filter`/`enumerate`/`zip`/`chain`/`take_while`/`skip_while` and `collect`, needs a heap object per backend holding a closure, and a rewritten `for` in all four lowerings. |
| Async | 23, 171, 172, 173, 174, 175, 242, 243, 244, 245 | Async functions run to completion on a thread; there is no future value to await, select, join, time out or spawn a handle from, so `async fn -> Result`, `await` in closures, `impl Trait` returns and `yield` generators all sit on the same missing suspended frame. |
| Memory model | 84, 85, 192, 194, 211, 212, 213, 214, 215, 221, 222, 223, 224, 225, 226, 231, 232, 233, 234, 235 | No owning pointer, no reference count, no atomic scalar, no interior mutability, no deterministic drop outside the C99 lowering. Every type here needs an allocation and a drop story that Python, Zig, C99 and WASM can each honour. |
| FFI and layout | 83, 92, 93, 94, 95, 101, 102, 103, 104 | There is no linkage layer, no field-offset contract, no foreign declaration node, no vector type and no register contract. `#[repr(...)]` and `extern "C"` would promise guarantees the backend cannot keep. |
| Derive codegen | 105, 195, 281, 282, 283, 284, 285 | `Clone`/`Debug`/`PartialEq` exist as written impls (10.189), not as generated code; generating them means a per-backend emitter, and `Deref` has no `*T` value to coerce from. |
| Strings | 151, 153, 155, 254, 275 | A literal is one scalar in every backend. Interpolation needs a template node and a per-backend formatter; byte strings need a `Vec<u8>`; `include_bytes!` and `module_path!` need the byte type and a path value from the expander; multi-line literals already work (10.208). |
| Type system | 202, 205, 241 | `dyn` builds one vtable per trait, associated types resolve without parameters, and closures convert to functions without a callable type — so multiple bounds, GATs and `Fn`/`FnMut`/`FnOnce` each need a type-checker concept first. |
| Error model | 161-165 | `Result` is a tagged struct or scalar per backend with a single `help` line and no wrapper type; chains, combinators taking closures, mixed `?` conversion and `catch_unwind` all need that wrapper first. |
| Debugger | 147, 148, 227, 228, 229, 230, 237, 238 | The debugger runs in-process against Python frames: there is no pid to attach to, no generated source lines to break on, no instrumentation points to trace, and no killable worker for a timeout or a parallel run. |
| Visualizer | 176-180 | The frontend is one hand-written page with no style layer and one program per request; themes, raster and SVG export, diff and per-node explanation are frontend work on top of a page that does not carry the data. |
| Project and CLI | 97, 128, 129, 130, 158 | There is no manifest or member graph, so a workspace layout would be a convention nothing reads; lint and refactor findings are whole-program shapes that need scope-aware rewriting, not token fixes. |
| Verification and colour | 41, 58 | `#[verify]` has no pass to consume it, and there is no colour literal for the editor to report. |
| Bookkeeping | 219, 246, 247, 248, 249, 250, 257, 258, 259, 260, 266, 267, 268, 269, 270, 276, 277, 278, 279, 280 | These rows record a capability that already exists under another spelling (`telemetry --section hotpatch`, `docs --serve/--port/--host`, `bench --json/--rounds`, the `check` flag combinations, `visualizer --port/--host/--no-open/--verbose`). The requested spelling is still absent; the row is kept so the gap is not silently dropped. |

116 item numbers are covered above; the skip table has 101 rows because some rows name a range
(246-250, 266-270, 276-280 for example). Nothing in this file is started work: it is the order the
tranches would take, not a claim that any of them is done.

Suggested order, cheapest first while the representation work is still small:

1. Compile-time evaluation — widens the folder `static_assert!` already uses.
2. Strings — one template node, and byte strings unblock `include_bytes!`.
3. Iterator protocol — the largest payoff for language capability; `for` stays compatible
   for the vec case while a user `Iterator` impl opts in.
4. Type system — needed before `dyn A + B`, GATs and `Fn` traits make sense.
5. Error model — the wrapper type that combinators and `?` conversion build on.
6. Memory model — allocation, drop and atomics across four backends.
7. Async — needs the memory model for suspended frames.
8. FFI and layout, then derive codegen, then the tooling tranches.
