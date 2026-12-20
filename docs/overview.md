# polyglot-lang documentation

One-page orientation for the repository.

## What it is

`polyglot-lang` is a small Rust-like language with a shared lexer, parser,
and AST. A `.poly` file can run on a stdlib-only Python backend or compile
to a native PyO3 extension. An experimental compute-only backend emits
WebAssembly text format (`.wat`), and an experimental Zig backend compiles a
narrow subset to a C-ABI shared library. All backends are selected through the
same interface and CLI.

Python 3.10 or later is required.

## Where to start

| Document | Use it for |
| -------- | ---------- |
| [README](../README.md) | Install, Quick Start, positioning, test status |
| [tour.md](tour.md) | Five-minute tour: install, print, bindings, `Option`, iterators, GUI |
| [cli.md](cli.md) | Every command, flag, verification command |
| [backends.md](backends.md) | Backend tiers, parity table, Zig/C99 subsets, boundaries, limitations |
| [error-codes.md](error-codes.md) | E001-E012 table and fix hints |
| [GUIDE](../GUIDE.md) | Step-by-step tutorial for Python developers |
| [SPECIFICATION](../SPECIFICATION.md) | Normative language rules, platform differences, conformance status |
| [NOTES](../NOTES.md) | Design journal: symptoms, causes, fixes, lessons, test baselines |
| [CONTRIBUTING](../CONTRIBUTING.md) | Development setup, tests, Makefile, adding error codes/examples |
| [architecture.md](architecture.md) | ASCII pipeline diagram and layer responsibilities |
| [glossary.md](glossary.md) | The project's own vocabulary: tier, parity, guarded failure, bounded NLL, span, capability status |
| [compatibility_plan.md](compatibility_plan.md) | How the floor moved from 3.14.8 to 3.10: the measured matrix, the two shims, and the native cache defect it exposed |
| [zig.md](zig.md) | Experimental Zig backend: saturating ops, arbitrary-width integers, `#[parallel]`, SIMD, and boundaries |
| [gleam_style.md](gleam_style.md) | Gleam-inspired total ADTs, exhaustive matching with missing-pattern witnesses, bit-array patterns, and cross-target contracts |
| [actor_otp.md](actor_otp.md) | Elixir/OTP-inspired isolated actors, supervision strategies, restart budgets, crash reports, and telemetry |
| [mojo_bridge.md](mojo_bridge.md) | Mojo-inspired value/origin semantics, buffer layouts, SIMD lowering, MLIR probing, and CPython interop |
| [visualizer.md](visualizer.md) | Interactive AST, monomorphization, diagnostics, and dual-backend UI |
| [experimental_pillars.md](experimental_pillars.md) | Opt-in hot-patching, meta-compiler, synthesis, time-travel, and transmutation foundations |
| [quantum_hotpatch.md](quantum_hotpatch.md) | Opt-in `runtime/hotpatch/` primitives, native PyO3 crate, and honesty boundaries |
| [distributed.md](distributed.md) | Opt-in distributed actors, live migration, anchored connections, leases, and failure recovery |
| [unified_pillars.md](unified_pillars.md) | 10-pillar / 100-function capability registry, dual-backend parity rules, and the PyO3 binding scaffold |
| [CHANGELOG](../CHANGELOG.md) | Version history from v0.3.0 through v0.4.0 |

## The backends

- **Python** — `polyglot run file.poly` or `polyglot run file.poly --backend python`.
  No Rust toolchain. Translates the AST to Python and executes it in an
  isolated namespace.
- **Native** — `polyglot build file.poly` or `polyglot run file.poly --backend native`.
  Generates Rust with PyO3, builds with Cargo, and loads a `.so`/`.pyd`.
  Async futures are driven by a single-threaded reactor and integrate
  with Python `asyncio`. Builds are cached under
  `~/.cache/polyglot-native`.
- **WASM (experimental)** — `polyglot build file.poly --backend wasm`
  writes a `.wat` module for a compute-only `i64`/`bool` subset. It
  requires the optional `wasm` extra (`wasmtime`).
- **Zig (experimental)** — `polyglot run file.poly --backend zig` or
  `polyglot build file.poly --backend zig`. Requires `zig` on `PATH`.
  Generates Zig, builds a dynamic library with `zig build-lib`, and loads
  `__cabi_*` symbols through `ctypes`. Adds saturating `+`/`-`/`*` with a
  trailing pipe, arbitrary-width `uN`/`iN` integers, `#[parallel]` range
  loops, and `SimdN<T>` builtins for a narrow AST subset. Builds are cached
  under `~/.cache/polyglot-zig`. See [zig.md](zig.md).

## Key boundaries

- `usize`/`isize` are distinct from `i64`; every crossing needs `as`.
- Fixed-width integer casts follow Rust semantics; literal out-of-range
  casts raise `OverflowError` in the Python backend and fail native Rust
  compilation.
- Collections: `Vec`, `String`, `Option`, `Result` (core), `HashMap`,
  `BTreeMap`, `HashSet` (collections). Nested `HashMap` values are depth 1.
- `include!` is a one-way textual splice resolved relative to the
  including file; cycles are rejected with `E005`.
- Diagnostics use stable codes `E001`–`E008`, five lines by default and
  six when a source span is available. `--error-format=json` emits a
  machine-readable object. E003 is Python-only; the native backend uses
  E004 or E007 instead.
- Async is experimental. Native futures use a real waker/reactor,
  integrate with `asyncio`, and support timer wakeups. Async `&mut self`
  methods use an atomic borrow guard and commit copied fields on success.
- The Zig backend is experimental and outside the Python/native parity
  contract. It covers a narrow AST subset, produces a C-ABI library rather
  than an importable extension, truncates integers to 64 bits at the Python
  boundary, and provides no parallel-loop synchronization or ordering
  guarantees. See [zig.md](zig.md) and SPEC 8.12/10.42.
- The Gleam-inspired statics (`compiler/gleam_style/`), the OTP actor runtime
  (`runtime/actor_otp/`), and the Mojo-inspired bridge
  (`compiler/mojo_bridge/`) are pure-Python analysis and runtime models. They
  do not generate code, do not invoke native MLIR/GPU toolchains, and are not
  part of the Python/native parity contract. See
  [gleam_style.md](gleam_style.md), [actor_otp.md](actor_otp.md), and
  [mojo_bridge.md](mojo_bridge.md) and SPEC 8.13–8.15/10.43–10.45.

## Verifying the repository

```sh
make core           # front end, analysis, diagnostics: no Rust, no Zig
make check          # format, lint, docs, cross-backend parity, skip gate
make check-fast     # the static half of `check`: seconds, no suite run
make matrix         # cross-backend value parity on every buildable lane
make lowering-diff  # reference tree vs both lane seams, per R1 feature
make check-lowering # that report, its snapshots, and [coverage](lowering-coverage.md)
make test-slow      # native/slow suite
python3 tools/check_docs_sync.py
```

What a lane promises, and what the table refuses to do, is written down in
[the seam contract](lowering-ir-spec.md).

`make check-fast` is `make check` without `skip-check` (and without any
pytest run): every step is static or a handful of compiles, so it is the
between-edits gate, while `check` and `make finish` stay the pre-commit one.

`make check` runs its stages cheapest first. `cross-consistency` compiles the
same bad source on both backends and compares the code, line and column; it
needs no Rust toolchain because every case fails before cargo. `skip-check`
re-runs the default suite to record skips, and treats a skip whose reason is a
missing toolchain as an environment fact rather than a gate failure — on a
host with cargo it is as strict as before. See
[diagnostic-spec.md](diagnostic-spec.md).

`make matrix` is separate from `make check` because it needs four toolchains
(cargo, wasmtime, cc, zig) that most hosts do not all have. It compiles one
`matrix/cases/*.poly` per case on every lane it can build, calls the manifest's
functions, and compares against the python lane; a lane that cannot express a
case is *unsupported*, and `--strict` (the default) only tolerates it when the
case owns an `EX-nnn` id in `matrix/exclusions.json`. A lane with a missing
toolchain is reported `unavailable` and never counted as agreement.

CI runs the same checks, including `ruff format --check .` and a check
that the README and SPEC 12.1 pytest baselines agree.
