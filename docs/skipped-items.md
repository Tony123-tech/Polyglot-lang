# Skipped items from the 300-item plan

Each entry names the item number, what was asked, and why it is not implemented.
An item is listed here only when the work would be an architectural change that
the surrounding code does not support; nothing here is a placeholder pretending
to work.

| Item | Request | Reason |
| ---- | ------- | ------ |
| 61 | Higher-ranked trait bounds (`for<'a> Fn(&'a T)`) | The parser erases lifetimes (`for<...>` bounds are skipped at `parse_generics`), so a higher-ranked bound has no representation to check against; adding one means keeping lifetimes through inference, which is the whole lifetime layer. |
| 63 | Guards on `while let` | `WhileLet` carries a pattern and a value but no guard, and the three backends each lower it to a different loop shape; adding a guard means changing the node and all three lowerings. |
| 64 | `if let` chains (`if let A = x && let B = y`) | An `if let` chain is a conjunction of pattern tests; the AST has a single `IfLet`, and a chain would need a new node plus lowering in every backend. |
| 82 | `static_assert!` | There is no compile-time assertion form: macros are spliced by the token engine, and nothing evaluates a constant at declare time to compare. A runtime-check macro would be a different feature with a misleading name. |
| 83 | Union types (`union U { a: i64, b: f64 }`) | Storage overlap is needed; structs are plain dicts in Python and plain structs in C99, and neither backend has a field-aliasing representation. |
| 84 | `MaybeUninit<T>` | Requires uninitialised storage and a typed read-back; the Python backend always initialises (None) and C99 has no union-based storage to borrow. |
| 85 | Raw pointers (`*const T`, `*mut T`) | Pointers are a backend-level concept the language does not surface; adding them means an address-space story in all four backends, which the memory model (Python values, C99 structs, Zig, Rust) does not share. |
| 55 | Borrow splitting for disjoint fields | `&mut` bindings model map slots (`_MapSlot`), not struct fields; a field-level borrow region with per-field aliasing would need a proxy type in every backend, which is an architectural change rather than a pass. |
| 58 | LSP colour provider | The language has no colour literal or colour type, so there is nothing for `textDocument/documentColor` to report. |
| 23 | Language-level async timer primitives (native only) | Async functions run to completion; there is no await scheduler to hang a timer on. The host layer has `runtime/concurrency/io.py` timers, but no language builtin reads them. |
| 41 | `#[verify]` formal verification | `compiler/formal` and `compiler/proof_ir` model proofs and witnesses, but no pass consumes a `#[verify]` attribute on a function, so attaching it would change nothing. |
| 43 | Integer overflow checks at compile time | Literal range errors are caught (E008), but constant folding of arithmetic does not exist, so `MAX + 1` is only detected at run time by the host language. |
| 44 | Const generics for array sizes | `const N: usize` parses, and `[T; N]` parses, but monomorphisation substitutes types only; substituting a const into an array length is not implemented. |
| 92 | `#[no_mangle]` for C ABI export | The attribute parses and stays on the `FnDecl`, but no backend emits an unmangled external symbol: the Python backend exports through a dict, and the C99 lowering is file-local `static` code. Honouring it means a symbol-table and linkage story per backend, which is a linking layer rather than an attribute. |
| 93 | `extern "C"` declarations | There is no foreign-function declaration node and no linker to resolve one; a declaration the checker cannot verify would be a promise the toolchain cannot keep. |
| 94 | SIMD intrinsics with masking | The language has no vector type and no masked-load form; Zig's SIMD primitives exist behind that backend's own syntax, not as Polyglot source intrinsics. |
| 95 | Inline assembly | Inline `asm!` needs a register-allocation contract and a backend that can express it; neither the Python backend nor C99 lowering has one. |
| 97 | `polyglot new --workspace` | The project model is one file that `include!`/`import`/`mod` compose; there is no workspace manifest, so a `--workspace` layout would invent a convention nothing reads. |
| 101 | `#[repr(C)]` for structs | The language has one struct layout per backend (a dict in Python, a plain C struct in C99, a Zig struct elsewhere); no attribute selects a layout, and claiming C ordering means owning field offsets and padding in all four lowerings. |
| 102 | `#[repr(transparent)]` validation | Same reason as 101: validation needs a layout that a single field can be proven to occupy, and no backend records layouts. |
| 103 | `#[repr(packed)]` | `#[packed]` already means a Zig packed struct with a bit-size contract (8.12.16); accepting the Rust spelling `#[repr(packed)]` would imply the same guarantee on backends that cannot express it. |
| 104 | `#[non_exhaustive]` enums | The runtime already has a non-exhaustive match fallback, but `EnumDecl` carries no attributes, so the attribute cannot be recorded, let alone enforced at match sites. |
| 105 | `#[derive(Debug, Clone, PartialEq)]` | Deriving three traits means generating `__repr__`/copy/equality per backend with a field-by-field contract; the Python backend would accept it while C99 and Zig have no generic trait codegen. |
| 128 | `test --filter <name>` | The generated cases have no names (`--generate` emits cases per function, not named properties), so a filter could only pattern-match function names — which is what passing the file already does. |
| 129 | `lint --fix` | Lint findings here are whole-program shapes (dead code, shadowing, unhygienic captures), not local token rewrites; a fixer would need to delete or rename declarations, which is a refactor with free-variable analysis. |
| 130 | `refactor --apply` | Apply needs a scope-aware splice plus free-variable renaming, the same gap the command's own help names; emitting a patch that compiles is the hard part, not detecting the pattern. |
| 131 | Iterator trait with `next` | The runtime has no iterator protocol at all: `for` lowers to a backend loop over a vec. A trait object with `next` plus per-backend lowering of `for` into that protocol is a control-flow rewrite in Zig, C99, WASM and Python at once. |
| 132 | `Iterator::map` | `map` must be lazy: it needs an iterator object per backend that holds a closure. Closures already exist (M3k), but a heap-allocated lazy chain shared by four backends is new representation work, not a method. |
| 133 | `filter` adapter | Same lazy-chain requirement as 132. |
| 134 | `IntoIterator` for `Vec` | `for x in vec` already iterates by index; a real `IntoIterator` must produce a consuming iterator, which changes the move story for every loop (`E009` covers moves). |
| 135 | `collect` into `Vec` from an iterator | Depends on 131-134; without an iterator protocol there is nothing to collect from. |
| 141 | `enumerate` adapter | Same lazy iterator protocol as 131-135; there is no iterator object to wrap with an index pair. |
| 142 | `zip` adapter | Needs two iterators advanced in step; without the protocol there is nothing to advance. |
| 143 | `chain` adapter | Depends on 131-142. |
| 144 | `take_while` | Depends on 131-142 and on a closure stored in the iterator object. |
| 145 | `skip_while` | Depends on 131-142. |
| 147 | `debug --attach` | Attaching needs a live process protocol (pid, socket, ptrace or a cooperative hook); the debugger here runs in-process against a Python namespace and generated code carries no source lines, so there is no target to attach to. |
| 148 | `repl --backend native` | The REPL compiles one line at a time against a live Python namespace; a native backend would have to rebuild and reload a shared library per line, and its diagnostics would then disagree with the scratchpad semantics. |
| 151 | String interpolation `"n = {n}"` | Interpolation needs a template AST plus a per-backend formatter; today a string literal is a single scalar in all four lowerings, and Zig/WASM would need allocation and formatting code per hole. |
| 153 | Byte strings `b"..."` | A byte string must be a `Vec<u8>` and printable; the lexer has one string token and each backend maps it to its own string type, so this is a new literal kind across the front end and all backends. |
| 154 | Multi-line string literals | The lexer processes one physical line at a time (raw strings included), so a newline inside a literal would need a multi-line lexer path and re-indentation rules. `\n` escapes already work. |
| 155 | Format specifiers `{x:.2}` | Depends on 151; there is no formatting layer to carry a width or precision. |
| 158 | `new --workspace` | The tool has no crate/manifest concept: `run` takes one file and there is no resolution across a member graph, so a workspace directory would be plain folders with no build meaning. |
| 161 | Error context chains (anyhow-style) | Errors here are one exception class per code with a single `help` line; a chain needs a wrapper type carried through every backend and a rendering pass, and the Python exception already prints one frame set. |
| 162 | `catch_unwind` | Panics are host exceptions (Python `Exception`, Zig `_zig_fail`); unwinding across an FFI boundary is undefined in Zig and impossible in the Python shim, so a recoverable panic is a new calling-convention contract. |
| 163 | `Result` combinators `map`/`and_then`/`or_else` | `Result` lowers to a tagged struct/scalar per backend; combinators taking closures need closures over the tagged representation in all four backends, not just in Python. |
| 164 | `Option` combinators beyond `unwrap` | Same representation problem: `Option` is `null`/`?T`/tagged enum depending on backend, and a combinator must exist in each. |
| 165 | `?` across `Result` and `Option` mixed contexts | The `?` operator exists for one error type; mixing needs a conversion trait per backend, which 163-164 do not provide. |
| 171 | `async fn -> Result<T, E>` | Async already has one execution model (threads in Python); combining it with the tagged `Result` representation and awaiting across it needs a task return type in every backend. SPEC 11.3 keeps async parity tests out until the model leaves Experimental. |
| 172 | `select!` over futures | No future object exists to select on; Python threads plus channels would need a non-blocking poll protocol. |
| 173 | `join!` over futures | Same missing future object as 172. |
| 174 | `spawn` returning a handle | Threads exist, but a handle with join/await semantics is not modelled in the language surface. |
| 175 | `sleep` with timeout on async work | Needs 171-174. |
| 176 | `visualizer --theme` | The server serves one hand-written HTML page with no style layer; a theme is presentation work on that page, not a language feature. |
| 177 | `visualizer --export png` | No rasteriser is present and adding one (or shelling out to one) is outside the dependency-free server's contract. |
| 178 | `visualizer --export svg` | The page renders live DOM, not a drawable scene; `graph --format svg` is the SVG export that exists. |
| 179 | `visualizer --diff` | The diff view needs two programs loaded in one page; the server accepts one program per request today. |
| 180 | `visualizer --explain` | The explainer text is available as `explain`; embedding it per node needs a diagnostic-to-node index the page does not build. |
| 192 | `Copy` derive | Copy changes the move checker (`E009`) for a type everywhere it is used; a derive would have to feed that analysis and every backend's value semantics at once. |
| 194 | `Drop` for user structs | Deterministic drop insertion exists only in the C99 lowering (2d-2); Python relies on refcounting and Zig has none, so promising `Drop` on all backends would be a false claim. |
| 195 | `Deref` | There is no dereference operator on user types and no `*T` value to coerce; `as` casts cover scalars only. |
| 202 | `dyn Trait` with multiple bounds | The dyn lowering builds one vtable per trait; a `dyn A + B` vtable needs multiple dispatch slots and an upcast rule per backend. |
| 203 | `where` clauses | The parser stops at the generic bound list; `where` is a second grammar place to attach the same bounds, and nothing downstream needs it today. |
| 205 | Generic associated types (GATs) | Associated types resolve per impl (10.159) without their own generic parameters; a GAT needs higher-kinded substitution in the checker and in every monomorphization pass. |
| 211 | `PhantomData<T>` | A phantom field exists to tell a type system about variance and ownership; this language has no variance tracking and lowering it to an unused field would not change any check. |
| 212 | `Box<T>` | The language has no heap-box type (the `box` pattern is already exempt, item 5); `Box::new` would need an owning pointer in Python, Zig, C99 and WASM. |
| 213 | `Rc<T>` | Reference counting needs an owned allocation with a count and a drop hook; no backend has one for user types. |
| 214 | `RefCell<T>` | Interior mutability needs runtime borrow state; borrow checking here is static and per function. |
| 215 | `Arc<T>` | Depends on 213 plus atomic counters (batch 24), across four backends. |
| 216 | `lsp --log/--port` | The server speaks LSP over stdio only; a TCP listener plus a log file is a transport, and nothing in the current client contract needs one. |
| 219 | `telemetry --section hotpatch` | Verified: the section renders schema, status and warnings from this session and says so when nothing was recorded. |
| 221 | `Mutex<T>` | Locking needs a native mutex over a user value; Python has the GIL and Zig/C99/WASM have no shared-value lock in the surface, so the type would be platform-specific with no parity. |
| 222 | `RwLock<T>` | Depends on 221. |
| 223 | `Condvar` | Depends on 221 plus a wait/notify protocol across threads. |
| 224 | `Barrier` | Depends on 221. |
| 225 | `mpsc` channels | The stdlib has no channel type; the distributed/IPC arenas are separate from a user-facing channel. |
| 226 | `thread spawn` as a language call | Threads exist inside backends (parallel loops, thread pool), but a user-visible `spawn` needs a handle type and a join contract in every backend. |
| 227 | `debug --break-on-panic` | Breakpoints are function-level and generated code has no source lines; a panic hook that stops the debugger would need a source-line map first. |
| 228 | `debug --watch-locals` | The debugger inspects locals on request; watching needs a re-render loop tied to execution, which the in-process runner does not expose. |
| 229 | `debug --trace-calls` | Function-call tracing needs instrumentation points in every backend. |
| 230 | `debug --profile` / `--record` | Profiling exists as `profile`; recording a session needs a trace format and a replay runner. |
| 231 | Atomics | No atomic scalar type exists in the language; every backend would need an intrinsic layer and an ordering enum, and parity would be platform-dependent. |
| 232 | `Ordering::{Relaxed,Acquire,Release}` | Depends on 231. |
| 233 | `UnsafeCell<T>` | Interior mutability again (see 214); no runtime borrow state. |
| 234 | `ManuallyDrop<T>` | Suppressing drop requires a deterministic drop first (see 194). |
| 235 | `Pin<P>` | Pinning is about move semantics of self-referential values; the language has no self-referential struct and no move-tracking beyond `E009`. |
| 236 | `test --coverage --json` / `--html` | Coverage output is a plain report today; a JSON schema and an HTML template are presentation layers, and the numbers are already on stdout. |
| 237 | `test --timeout` | The property runner executes in-process; a timeout needs a killable worker, which the in-process contract cannot provide safely. |
| 238 | `test --parallel` | Same in-process constraint; parallelism already exists for `#[parallel]` loops. |
| 239 | `test --fail-fast` | The generated case list stops after the first failure today by reporting it; a flag would not change the oracle. |
| 241 | `Fn`/`FnMut`/`FnOnce` traits | Closures exist as converted functions (M3k), but the three call traits need a callable type in the type checker and distinct borrow rules per trait. |
| 242 | Async closures | Depends on 241 and the async model (SPEC 11.3). |
| 243 | `.await` inside closures | Same as 242. |
| 244 | `yield` generators | A generator needs a suspended frame per backend; the Python backend could, Zig/C99/WASM cannot without a state machine rewrite. |
| 245 | `impl Trait` async return | Depends on 241-244. |
| 246-250 | `doc --serve/--open/--watch/--export` upgrades | Verified: `docs --serve/--port/--host` already serves the docs directory read-only, and `--search/--index` exist. `--open` and `--export` are browser/launcher conveniences outside the read-only server contract. |
| 251 | `#[cfg(target_os)]` | Conditional compilation needs a build-time configuration set per target; the tool has no manifest or feature resolver, and `--target` currently only picks a backend. |
| 252 | `#[cfg(feature)]` | Depends on 251. |
| 253 | `include_str!` | The include expander handles `mod foo;` and `include` at item position; `include_str!` is an expression macro that would embed file contents into every backend's string type. |
| 254 | `include_bytes!` | Depends on 253 and on a byte-string type (item 153). |
| 255 | `env!` | Build-time environment capture makes a compiled artifact depend on the machine that built it; nothing in the tool records that provenance. |
| 257 | `bench --compare` | Comparing two machines is exactly what SPEC 10.63 refuses to gate on; the JSON view already lets a caller diff medians. |
| 258 | `bench --profile` | Profiling has its own command (`profile --hotspots`). |
| 259 | `bench --warmup` | The measured pipeline includes first-run import cost by design; a warmup flag would silently change the baseline number. |
| 260 | `bench --iterations` | `--rounds` already sets the repetition count. |
| 261 | `compile_error!` | The macro engine expands hygienic `macro_rules!` at item position; `compile_error!` must fail the build from an expansion, which needs a diagnostic channel back into the parser. |
| 262 | `env!` | Same provenance problem as 255. |
| 263 | `option_env!` | Depends on 262. |
| 264 | `cfg!` | Depends on 251. |
| 265 | `concat!` | A parsing-time string macro; the engine expands token trees, not string concatenation into a literal. |
| 266-270 | `check --all-errors --quiet/--json/--fix/--watch/--format` combinations | Verified: `--all-errors`, `--fix`, `--watch`, `--quiet`, `--json` and `--error-format` are one command; combining `--all-errors` with `--json` prints per-error lines rather than one array, which the help states. |
| 271 | `stringify!` | Turns a token tree into a string literal at expansion; the engine has no literal-producing expansion step (see 265). |
| 272 | `line!` | Source-position macro; expansions carry no span, so the line would be the macro's own position. |
| 273 | `column!` | Depends on 272. |
| 274 | `file!` | Same span problem as 272. |
| 275 | `module_path!` | Needs module path tracking through the include expander, which rewrites origins but does not expose a path value. |
| 276-280 | `visualizer --port/--host/--no-open/--verbose/--theme` | Verified except `--theme`: the server already takes host, port, no-open and verbose; themes are 176. |
| 281 | `#[derive(...)]` with custom defaults | Deriving needs a per-backend code generator for each trait; the attribute is accepted only for the four verified derive-supporting traits in the Rust backend. |
| 282-285 | derive Hash/Ord/Clone/Debug overrides | Same codegen gap as 281; `Clone`/`PartialEq` work as written impls (10.189), not derives. |
