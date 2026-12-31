# Backends, parity and limits

The README keeps the entry points; this page carries the backend tiers,
the parity table, the experimental subsets, the research surfaces, the
platform boundaries and the known limitations.

## Backends by tier

The tier says how much you can rely on a backend. Docs, examples and the
error-code guarantees only cover tier 1.

| Tier | Backend | Default flag | Artifact | Requirements | Promise |
|------|---------|--------------|----------|--------------|---------|
| 1 | Python | `python` | Runs in-process (Python AST) | None | Parity baseline |
| 1 | Native | `native` (`build` default) | PyO3 extension (`.so`/`.pyd`) | `cargo` + `rustc` | Parity baseline |
| 2 | WASM | `wasm` | `.wat` (`.wasm` with `--emit-wasm`) via wasmtime | `wasmtime` extra | Best effort; `i64`/`bool`/`String`, host printing |
| 3 | JIT | `jit` | AArch64 machine code | macOS, Apple Silicon | Research |
| 3 | Zig | `zig` | C-ABI dynamic library via `ctypes` | `zig` on `PATH` | Research |
| 3 | C99 | `c99` | C translation unit via `cc` + `ctypes` | a C compiler on `PATH` | Research; scalars, `String`, local `Vec<T>`/struct, range `for`, integer `match` |

Tier 1 backends share one front end and are parity-tested. Tier 2 and 3 are opt-in
experiments: they are not covered by the parity contract, they can lag behind
language changes, and problems in them are handled as research rather than
product bugs. No `Cargo.toml` or `pyproject.toml` scaffolding is needed for a
single-file program.

## Performance on the Python backend

On the Python backend `fib(20)` takes roughly 15× longer than CPython — the
translator is a tree walker, not an optimising compiler. Use this for explicit
types, `Option`/`Result` and an ownership check, not for speed; the native
backend exists for the cases where the Python overhead matters. Numbers are in
`benchmarks/`, and none of them are a promise about your workload.

## Host interpreter

**Python 3.10 or later, on every backend.**

Annotation timing is the reason this needed stating at all. On 3.14 PEP 649 defers
annotation evaluation; on 3.10–3.13 a module without
`from __future__ import annotations` evaluates `def add(a: i64) -> i64` at
definition time and raises `NameError` before the decorator that implements an
inline language can run. Every module here carries the future import, which is the
same deferral by another mechanism.

Two 3.11 conveniences are shimmed in `_compat.py`: `tomllib` falls back to `tomli`
(it is a declared dependency below 3.11), and `typing.Self` falls back to a
`TypeVar`, which is safe because the annotation is never evaluated.

So the CLI checks the floor before it parses arguments. On an older interpreter it
prints two lines and exits 2, without a traceback:

```
error: polyglot-lang requires Python 3.10.0 or later; this interpreter is Python 3.9.0
  help: the front end needs deferred annotation evaluation, ...
```

The floor is tested rather than declared: `core_only` gives 449 passed, 21 skipped
on each of 3.10, 3.11, 3.12 and 3.13, the full fast lane runs on 3.14, the CI
`compat` job repeats that selection across the four versions, and
`tests/test_host_interpreter.py` pins that the floor, `requires-python` and the
refusal agree.

## Support & parity

The Python and native backends share a front end and are parity-tested for the
documented subset:

| Feature | Python | Native |
|---------|--------|--------|
| Vec, String, Option, Result | ✅ | ✅ |
| HashMap / BTreeMap / HashSet | ✅ | ✅ |
| Nested HashMap (depth 1) | ✅ | ✅ |
| Integer types (i8…u128, isize, usize) | ✅ | ✅ |
| `include!` directive; bundled `std:` library | ✅ | ✅ |
| `vec![...]`, `String::from(...)`, lazy `unwrap_or_else` | ✅ | ✅ |
| `if let` (`Some`/`None`/`Ok`/`Err`), statement & expression position | ✅ | ✅ |
| `while let` with a guard, `while let` (including `Vec::iter()` drains), `let else`, struct update `rest`, type aliases | ✅ | ✅ |
| Unquoted `import name;` / `import name.poly;`, local-first resolution, shadow warning, typo suggestions | ✅ | ✅ |
| `let` tuple/struct destructuring, constant patterns | ✅ | ✅ |
| Simple `use`, inline `mod`, labelled `break`/`continue` | ✅ | ✅ |
| Scalar `&T`/`&mut T` parameter, written through to the caller | ✅ | ✅ |
| Nested struct pattern, nested or-pattern, `name @ subpattern`, guard | ✅ | ✅ |
| `fn(A) -> R` parameter and local (a real function value) | ✅ | ✅ |
| `std::cmp::max` / `std::cmp::min` over two values | ✅ | ✅ |
| `Option::map` / `and_then` over a closure | ✅ | ✅ |
| `&dyn Trait` from a local borrow | ✅ | ⬜ (SPEC 10.252) |
| `String::len()` as UTF-8 byte length | ✅ | ✅ |
| Extended Vec/String/BTreeMap/HashSet methods | ✅ | ✅ |
| Borrowed `&Vec<T>` / `&String` parameters | ✅ | ✅ (owned `Vec` boundary) |
| `HashMap::entry(...)` (`or_default`, `or_insert`, `insert`, …) | ✅ | ✅ |
| Error codes `E001`–`E009` + structured fix hints | ✅ | ✅ |
| LSP `publishDiagnostics` on open/change/save | ✅ | ✅ |
| `#[terminates]` checking, incl. multiple self-recursive calls and mutual cycles with a common measure | ✅ | ✅ |
| `std:fs` trusted host seam | ✅ (trusted) | ✅ (trusted) |
| `std:gui` software raster, embedded font and widget tree | ✅ | ⬜ not measured here; `Vec<Node>` and `fn` fields are native surfaces |
| Async free functions | ✅ (synchronous) | ✅ |
| Async `&self` / `&mut self` impl methods | ✅ | ✅ |
| Cross-thread Send awaits, drop-based cancellation, reactor timers | ⬜ | ✅ |
| Box patterns, payload enum slices | ✅ | ⬜ No `Box<T>` type (SPEC 10.103) |

A native `&Vec<T>` parameter is exported to Python as an owned `Vec<T>` that is
forwarded to an internal `&[T]` implementation, because PyO3 cannot extract a
generic slice; `&String` is exposed as `&str`. A `&mut i64` or `&i64`
parameter stays on a Rust-side function instead of being exported to Python,
because PyO3 cannot extract a scalar reference; a generator return type is
likewise Rust-side. Native source attributes are
emitted for `#[inline]`, `#[cold]`, `#[must_use]` on `Result`-returning
functions, and `#[repr(transparent)]` on a single-field struct without
compiler-inserted borrow state. Index reads and assignment targets are guarded
on the Python backend; native assignment still uses Rust indexing and panics on
an out-of-range index (SPEC 2.9.1, 8.23, 10.54).

`std:gui` is opt-in and not part of `std:prelude`. The Python lane executes the
raster, font, layout, event routing and PPM capture; C99 refuses the module
because it cannot store a `Vec<Node>` with `fn` fields. The native lane is not
measured in this checkout (no `cargo`), so the table says so instead of claiming
it. See [std-gui.md](std-gui.md) and SPEC 8.25.

The window itself is not a language lane. `gui_platform/presenter_x11.c`,
`presenter_win32.c` and `presenter_cocoa.m` implement one C ABI (`polygui_open`,
`polygui_present`, `polygui_poll`, `polygui_close`); the Python host bridge is
`runtime/gui_presenter.py` and `polyglot window` drives it. X11 is built and
tested under Xvfb here; Win32 and Cocoa are shipped source but this Linux VM has
no toolchain to execute them. See [std-gui.md](std-gui.md) and SPEC 8.26.

`BTreeMap` iteration is sorted by key in both backends; `HashSet` iteration order
is unspecified — sort before comparing. `get_mut` on `BTreeMap`/`HashSet`
returns an owned copy at the native Python boundary (SPEC 8.10.2, 10.20).

## Experimental Zig backend

Opt-in (`--backend zig` on `run`, `build`, `exec`, `compile`, or
`get_backend("zig")`); not part of the Python/native parity contract. The tested
subset covers top-level functions, `let`/assignment, `while`/`loop`/range `for`,
`return`, binary and cast expressions, signed `/`/`%` (`@divTrunc`/`@rem`),
unchecked slice indexing, labeled-block `break <value>`,
`Result<T, PillarError>` → `PillarError!T`, saturating arithmetic, arbitrary
bit-width `uN`/`iN` (`0..=65535`), `#[parallel]` range-loop splitting, and
`SimdN<T>` builtins, user-function calls, `if`/`else`, struct declarations and
field access. Struct construction, enums, `match`, strings, `Vec`, and `Option`
are not lowered. The artifact is a C-ABI shared library (`__cabi_*` symbols)
loaded with `ctypes`, not an importable Python extension. See
[docs/zig.md](zig.md) and SPEC 8.12.

Zig also carries a **Zig-exclusive surface** the other backends cannot model:
`popcount!`, `clz!`, `ctz!`, `bswap!`, `bitreverse!`, `rotl!`/`rotr!`,
`bitcast!(value, T)`, `bitsizeof!`/`sizeof!`/`alignof!`, overflow reports
(`add_with_overflow!`, `mul_with_overflow!`, `wrapping_add!`, `wrapping_mul!`),
float/integer conversions (`int_from_float!`, `float_from_int!`), byte buffers
(`memcpy_bytes!`, `memset_bytes!`), `Simd::reduce_and`/`or`/`xor`, a `#[packed]`
struct layout, and an `#[unchecked]` function that drops Zig's runtime safety
checks for that body (SPEC 8.12.15–8.12.23, boundaries in 10.52–10.53).

```polyglot
fn main() -> i64 { (250 as u8 +| 20 as u8) as i64 }
```

```sh
polyglot run sat.poly --backend zig   # prints 255
```

Zig caches generated Zig and its dynamic library under `~/.cache/polyglot-zig`,
keyed by a hash of the generated source. `polyglot build --backend zig` copies
the cached library next to the source (`.so` on macOS).

## Experimental C99 backend

Opt-in (`--backend c99` on `run`, `build`, `exec`, `compile`, or
`get_backend("c99")`); outside the Python/native parity contract. The tested
subset covers top-level functions, top-level `const` items (scalars and `String`
with compile-time initialisers), generic functions and structs through the shared
monomorphization pass (`max<T>` emits `max_i64` and `max_f64`), `let`/assignment,
`while`, scalar `i64`/`f64`/`bool`, `String` literals with `==`/`!=`/ordering/`len`,
local `Vec<T>` over scalar elements (`i64`/`bool`/`f64`, plus borrowed
`Vec<String>` element pointers) with `push`/index/`len`/`is_empty`/`contains`,
`pop`/`first`/`last`/`get` returning `Option<T>`, passed
by a borrowed `&Vec<T>` parameter, a mutable `&mut Vec<T>` parameter that may
`push` and assign elements, a scalar `&T`/`&mut T` parameter lowered to a C
pointer and written through on assignment, or returned as an owned value; structs with scalar
fields, a borrowed `String` field, or a `Vec` field — the last one gets a
generated `__poly_drop_<Name>` and may be returned by value; local enums — unit variants lower to a C `typedef enum`, single scalar, `String`,
or local `Vec<i64>` payload variants, and several scalar payload fields as
an anonymous struct member, to a tagged struct (`tag` + `union`),
matched by variant path or destructuring bind, built-in `Option<T>` over a
scalar, `String`, or local `Vec<i64>` payload to a tagged struct matched by
`Some`/`None`, built-in `Result<T, E>` over scalar, `String`, or local
`Vec<i64>` ok/err payloads to a tagged struct matched by `Ok`/`Err`; each tagged
union with a releasable member gets a generated `__poly_drop_*` function, and
owned locals are released in reverse declaration order when their scope exits —
the function tail, nested block ends, and early `return`/`break`/`continue`
edges — with a binding moved into another `let` skipped,
exclusive and inclusive range `for`, labelled `break`/`continue` lowered to
generated `goto` labels, fixed arrays of scalar elements (`base name[N]`,
array parameters and index assignment, no array return or struct field),
file-scope `static`/`static mut`, `#[repr(C)]` enums with unit variants, integer
`match` over literal/wildcard arms with optional guards, nested struct
patterns (including `name @ (a | b)` fields), `std::cmp::max`/`min`, a
`fn(A) -> R` parameter or local lowered to a C function pointer, and closures over scalar captures — a read-only
scalar is captured by value and a scalar the closure assigns to by reference
(pointer field plus pointer callback parameter), each closure lowering to a
capture struct plus a static callback, its fat struct instance built at the
`let` site and invoked through that local. Not lowered: `String` concatenation,
`Vec` iteration and `Vec` of non-scalar or generic element types, struct/
enum/`Option`/`Result` crossing a foreign boundary outside the exporter shapes
written down in [ffi.md](ffi.md), a struct field built by moving
an owned local, a `Vec` field inside a multi-field enum variant,
struct/non-`i64`-`Vec` enum/Option/Result payloads, reassignment of an owned
local,
closures capturing `String`/`Vec`/struct/enum values or taking/returning
aggregates, inline closure invocation `(|x| ...)(1)`, closures crossing the
FFI boundary, `Option::map`/`and_then` over a closure value, and `&dyn Trait`
(a boxed `Box<dyn Trait>` built from a struct literal is supported),
tuple/slice/enum patterns the lane has no representation for,
non-range iterators (including a user `IntoIterator`), and `const` of aggregate
types or with a run-time initialiser. The artifact is a C translation unit
compiled with `cc` and loaded over `ctypes`; sources cache under
`~/.cache/polyglot-c99`.

`python tools/bench_backends.py` runs an in-process Python-vs-C99 comparison on
the scalar workloads both backends emit (recursive `fib`, bounded accumulation).
On a 2-core x86_64 Linux VM (Python 3.14.8): `fib(20)` ≈ 11.5 ms/call on the
Python backend vs ≈ 0.014 ms/call on C99; `sum_to(2000)` ≈ 2.07 ms vs
≈ 0.002 ms. These are diagnostic relative numbers on this machine, not CPython
comparisons; the `benchmarks/` harness remains the CPython/parity reference.

## Experimental WASM backend

Opt-in (`--backend wasm` on `run` and `build`, or `get_backend("wasm")`);
outside the Python/native parity contract. It emits WebAssembly text, assembles
it with `wasmtime`, and exports every top-level function.

Supported: `i64`, `bool`, `String` (UTF-8, `len` is the byte length, `+`
concatenates, `==`/`!=` compare bytes), `print`/`println` for every supported
type, `if`/`while`/`match` on scalars, compile-time struct/vector/enum
specialization through the aggregate lowerer, and a zero-argument `main`.

Lane status: the WASM backend is experimental and outside the Python/native
parity contract. Match arm guards (`pattern if cond`) are not supported and are
reported as `WasmUnsupportedError` (E013-class), consistent with the other
unsupported aggregate constructs. Guarded matches must be rewritten as nested
`if` expressions or handled in a supported lane.

The module owns one linear memory and exports it as `memory`. The ABI is fixed:

| Region | Layout |
|--------|--------|
| `0..8` | reserved; no live pointer is ever below 8 |
| string literal | `[i32 len][utf-8 bytes]`, packed into the data segment |
| heap block | `[i32 block_size][i32 next_free]` header, 16 bytes, then the payload |
| point of view | a `String` value is an `i32` pointer to its length header |

`polyglot_alloc(size)` is a first-fit allocator with a free list: it reuses a
freed block whose size covers the request, otherwise bumps the heap and grows
memory a page at a time. `polyglot_free(ptr)` returns a block to the list.
`polyglot_reset()` drops the whole heap (and the free list) back to the base
after the data segment. Blocks and payloads are 8-byte aligned.

Exports: every top-level function by its Polyglot name, plus `memory`,
`polyglot_alloc`, `polyglot_free`, `polyglot_reset`, and `polyglot_run` when a
zero-argument `main` exists. Imports (all under `env`, all mandatory):
`__poly_print_i64(i64)`, `__poly_print_bool(i32)`,
`__poly_print_str(ptr i32, len i32)` and `__poly_print_newline()`. A host that
implements those four functions can run the module; the JS contract is covered
by `tests/test_wasm_browser_abi.py`, which instantiates the binary under
Node's `WebAssembly` API.

`polyglot build --backend wasm` writes the `.wat`; `--emit-wasm` also writes the
binary, and `--emit-source-map` writes `<stem>.map.json` mapping each Polyglot
function to its source line and column. `WasmBackend(optimization=...)` selects
`"speed"` (default), `"size"` or `"none"` for Cranelift.

Not available, and reported as `E013` rather than a Zig- or Rust-shaped error:
file, socket and process access (`fs::`, `io::`, `net::`, `env::`, `process::`,
`thread::`, `time::` paths and the `input`/`read`/`write`/`eprint`/`panic`/
`rand`/`now` builtins). Floating point, dynamic `Vec`/struct/enum payloads at a
function boundary, generators and async functions stay plain
`WasmUnsupportedError`. There is no WASI import and no WASI preview 2 or async
runtime: the module is a pure compute island whose only side effect is the four
printing imports. Instances are cheap; create one per task instead of trying to
share state.

## Experimental language & runtime models

Pure-Python modules that need no native toolchain: Gleam-style total ADTs with
exhaustive-match witnesses, Elixir/OTP-style supervised actors with restart
budgets, and Mojo-style origin tracking with lane analysis. They are analysis and
runtime helpers, not new compilers, and they sit outside the Python/native parity
contract.

These are research surfaces, not product features. Full reference, runnable
examples and their tests live in [docs/advanced.md](advanced.md).

## Expansion frontier

Six bounded engineering models, each with a documented limit rather than a
claim:

| Surface | What it proves | Docs |
|---------|----------------|------|
| Cluster membership, session routing, split brain | Discovery with TTL eviction, session-typed RPC through the versioned wire codec, quorum/fence decisions | [docs/cluster.md](cluster.md) |
| Deterministic simulation testing | Virtual clock, seeded tie-breaking, six seeded faults, chunk-based shrinking from one seed | [docs/dst.md](dst.md) |
| Hygienic macro engine | `name#scope` binders, definition-site free names, typed holes, cross-backend opcode parity | [docs/macros.md](macros.md) |
| Shared-memory ring arena | `mmap` ring with zero-copy `memoryview` reads, FIFO leases, epoch-fenced borrow leases, blunt reclaim | [docs/ipc_arena.md](ipc_arena.md) |
| Bootstrapped compiler core | Subset front end to canonical IR, IR re-read to a fixed-point digest, stage diff | [docs/bootstrap.md](bootstrap.md) |
| Rust ergonomics plans | Trait coherence/composition/dispatch, disjoint split and generational arena plans, async error/deadline/GIL boundaries — plans, not code | [docs/rust_ergonomics.md](rust_ergonomics.md) |

`tests/test_cluster_frontier.py`, `tests/test_dst.py`, `tests/test_macro_engine.py`,
`tests/test_ipc_arena.py`, `tests/test_bootstrap.py`,
`tests/test_traits_ext.py`, `tests/test_borrow_ergo.py`, and
`tests/test_async_interop.py` cover them; all are deterministic and run in the
fast suite.

## Architecture

```text
source → lexer → parser → AST →
  Python AST → compile/exec  |
  Rust + PyO3 → Cargo build → extension  |
  Zig → zig build-lib → ctypes           |
  WAT → wasmtime                          |
  → Python namespace
```

Select a backend with `get_backend("python")`, `get_backend("native")`,
`get_backend("wasm")`, `get_backend("jit")`, or `get_backend("zig")`; each
`backend.compile(program)` returns a namespace dictionary.

## Platform & runtime boundaries

### Build & test cache isolation

Native builds set an isolated `CARGO_TARGET_DIR` per build/check scope (Cargo's
`target` directory never escapes the build directory; `sccache` is used via
`RUSTC_WRAPPER` when available). The native backend caches under
`~/.cache/polyglot-native`; the Zig backend caches under
`~/.cache/polyglot-zig`. Test and fuzz tooling (`tools/diff_fuzz.py`,
`tools/three_way_parity.py`, `runtime/causal_replay/isolation.py`) runs each
case under a scoped temporary directory so parallel runs do not race.

Clear both caches:

```sh
rm -rf ~/.cache/polyglot-native ~/.cache/polyglot-zig
```

### Privileged / model-only mechanisms

The speculative JIT (`runtime.jit`) composes with the Apple Silicon `MAP_JIT`
backend to track hot traces, emit type/null/bounds guards, deoptimize without
losing live state, manage W^X code blocks, and report `E008` with spans.
`MAP_JIT`, PEP 667 frame locals, raw addresses, and TOCTOU windows are **model
only unless explicitly enabled on a supported host**. The experimental pillar
modules (`compiler/gleam_style/`, `runtime/actor_otp/`, `compiler/mojo_bridge/`)
and the research frames H–K (`compiler.formal`, `compiler.termination`,
`runtime.hard_state`, `tools.adversarial`) do not generate native code, do not
invoke MLIR/GPU toolchains, and do not touch `MAP_JIT`, PEP 667 frame locals, or
raw addresses; requests needing those mechanisms are rejected with `E007`.
Distributed shared memory, OS-enforced sandboxing, GPU/NPU offloading, and agent
swarms are modelled, not privileged hardware mechanisms. `#[gpu]` and `#[npu]`
are reserved but unsupported — both backends reject them with `E007` and an
attribute span before lowering.

### Sandbox

`PythonBackend(sandbox=True)` restricts `__builtins__` to a safe subset
(independent of the `trusted` flag), blocking `__import__`, `eval`, `open`,
`compile`, and `globals`. `trusted=False` is a speed bump, not a sandbox — there
is no process isolation. Treat untrusted input as needing OS-level isolation
(subprocess or Docker; see NOTES.md isolation levels B/C). The visualizer binds
to `127.0.0.1` and executes submitted code as trusted local code; it is a
developer tool, not a sandbox.

## Known limitations

- `#[gpu]` and `#[npu]` annotations are rejected with `E007` before lowering.
- Language-level async timer/I/O primitives are out of scope.
  `polyglot_sleep_ms`, `polyglot_readable`, and `await_with_timeout` are
  runtime/test helpers only (SPEC 8.2, 10.34).
- Box patterns are Python-only. Enum payload slices (including a payload that
  carries sibling fields) and nested `Vec<Vec<T>>` slice patterns lower on
  both backends, within the one-carrier-plus-wildcard seam in SPEC 10.146;
  `is_ok`/`is_err`/`map_err`/`ok_or`/`and_then`/`or_else` are Python-only
  inside let-bindings.
- The Python backend executes async functions synchronously; native futures
  work with `asyncio` but expose no language-level timer/I/O primitives.
- WASM covers `i64`/`bool`/`String`, static aggregates and host printing; it has
  no WASI, no async, and no dynamic aggregate ABI at a function boundary
  (`E013` for host I/O, `WasmUnsupportedError` otherwise).
- Generators run on all five lanes: Python uses native generators, native Rust
  a thread-backed `PolyglotGenerator<T>` carrier, C99 a stackful
  `ucontext`/fiber/pthread carrier, Zig and WASM a suspended frame with a pc
  dispatch loop (Zig has no architecture-specific code left, so its generators
  build for any target Zig can emit). Native covers
  `Send + Default` owned element types and refuses tuple elements, generic
  generators and generator methods by name; it does not export generator
  functions to Python. WASM keeps one element type per generator; scalar
  elements are `i64`, `f64`, `bool` or `String`, and a tuple of `i64` fields is
  a pointer to consecutive eight-byte fields in the data segment. C99, Zig and
  native refuse tuple generator elements, so `zip` is not in `std:iter`;
  `skip_while`, `enumerate_sum`, `chain` and `take_while` do run on the four
  non-native lanes. `fold` takes a `fn(i64, i64) -> i64`, which WASM has no  parameter type for, so it ships separately in `std:iter_fn`. See
  [generators.md](generators.md).
- Zig is experimental and opt-in; its narrow AST subset and C-ABI boundary are
  not covered by the Python/native parity contract. `#[parallel]` splits only a
  direct range `for` into up to 16 worker threads with no ordering/reduction
  guarantees; nested loops run serially.
- Match patterns: Python and native share the full pattern set (or, range,
  rest, binding `@`, nested tuple/slice/struct, guards). C99 supports integer,
  struct, enum, `Option`/`Result`, or, range, binding `@`, and guarded arms
  with a fallback arm; slice and tuple match patterns raise an explicit
  `C99UnsupportedError`. Zig supports integer, range, or, binding `@`, struct,
  tuple, slice, `Option`/`Result`, and guarded arms, with a trailing
  `@panic("no match")` for non-exhaustive matches.
- SIMD is limited to `SimdN<T>` and `splat`/`load`/`store`/`reduce_*` builtins
  (no masking, gather/scatter, or general vector type inference).
- The lock-order proof accepts an explicit finite set of acquisition edges;
  cycles are rejected with an `E002` witness path (does not prove
  deadlock-freedom for arbitrary code).
- Distributed migration is cooperative replay, not opaque stack copying
  (see docs/distributed.md).
- Ownership is checked by one shared pass (`backends/move_check.py`, SPEC 8.16),
  so a moved `String`/`Vec`/struct is rejected with `E009` on both backends
  before either one generates code. The model is bounded: struct-field partial
  moves, moves through references and unmodelled method semantics are still left
  to the native backend, so a program can occasionally pass `--backend python`
  and fail rustc. That gap is a backend capability gap, not an `E009` parity
  violation: the shared pass decides `E009` once for both backends, while
  `rustc` still makes its own decisions (SPEC 8.16.2, 10.58). `polyglot explain
  E009` shows the fix.
- The located runtime guard for an index assignment target (`v[i] = x`,
  including compound assignment) is Python-only. The native backend still emits
  Rust indexing, so an out-of-range assignment panics instead of raising
  `RuntimeFailure` (SPEC 2.9.1, 10.54).
- **The Python backend is slow on call-heavy code.** Transpiled functions wrap
  their arguments, so recursive `fib` runs about 15x slower than CPython, while a
  tight typed `for` loop can beat CPython. Numbers and method:
  [benchmarks/RESULTS.md](../benchmarks/RESULTS.md), reproduced with
  `python benchmarks/run_benchmarks.py`.
