# polyglot-lang

<!-- md-i18n-switcher: begin -->
[English](README.md) · [繁體中文](README.zh-Hant.md) · [简体中文](README.zh-Hans.md) · [日本語](README.ja.md)
<!-- md-i18n-switcher: end -->

![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Tests](https://img.shields.io/badge/tests-6534%20passing-brightgreen)
![Backends](https://img.shields.io/badge/backends-6-informational)
![License](https://img.shields.io/badge/license-MIT-green)

## Star History

[![Star History Chart](https://api.star-history.com/chart?repos=tony123-tech/polyglot-lang&type=date&legend=top-left)](https://www.star-history.com/?repos=tony123-tech%2Fpolyglot-lang&type=date&legend=top-left)

**Write one small, typed, memory-checked library — then call it from the
runtime you already ship. Python, C99 and Zig are doors out, not destinations
to migrate into; no Rust toolchain, no `Cargo.toml`, no build step.**

> **Before:** the logic lives in Python, then gets rewritten in Rust when C needs
> it. **After:** write `math.poly` once; `polyglot export --backends
> python,c99 --run` writes `math.py` and `math.c`/`math.h`, compiles the C, and
> runs the result. Both callers use the same library.

## Quick Start

```sh
pip install polyglot-lang
polyglot new myapp
cd myapp && polyglot run main.poly     # hello / 2 words / fib(20) = 6765
```

New here? Take the [five-minute tour](docs/tour.md) — print, `if let`, an iterator and a GUI, one file per step.

`polyglot run` needs Python 3.10 or later and nothing else. `polyglot build`
additionally needs `cargo` and `rustc`; skip it if you have neither.

**Who this is for:** developers who want one safe place for the logic they
share — explicit types, `Option`/`Result` instead of `None` and exceptions, and
predictable integer widths — without moving the rest of the application into a
new language.

**Who this is not for (yet):** teams shipping a large production service today.
The language is young, the standard library is small, and the native story is
still settling. Use CPython, Numba or Polars when you need production maturity
this month.

## A library you call from your stack

Write the shared logic once; keep the runtime, the tooling and the ecosystem
you already have:

```polyglot
// examples/ffi/math.poly
pub fn add(a: i64, b: i64) -> i64 {
    a + b
}
```

`pub fn` is the export surface. [docs/ffi.md](docs/ffi.md) writes down which
types may cross it, and `polyglot export examples/ffi/math.poly --out-dir
build/ffi` writes `math.py`, `math.c`/`math.h` and `math.zig`; `polyglot build
examples/ffi/math.poly --all` does the same in one command. The Python module
is imported and called in the test suite; the C source is compiled **and
executed** there, and `polyglot export ... --backends c99 --run` does the same
from the CLI. The C99 header carries scalars, `String`, `Vec<i64>`,
`Option<i64>`, `Option<usize>`, `Result<i64, i64>`, `Result<i64, String>` and
`#[repr(C)]` structs with scalar fields. The matrix — Python carries the full
contract, Zig is source without a toolchain here — is in `docs/ffi.md`, so this
page claims only what the exporter writes.

## What makes it different

- **Ownership that rejects, once.** `E009` catches use-after-move, double drop and
  borrow-vs-move conflicts. The decision is made in one shared pass before either
  backend runs, so the Python and native backends cannot disagree about it.
- **Six backends, one CLI.** Python runs anywhere with no toolchain; native
  compiles to a PyO3 extension; WASM, Zig and C99 are opt-in research modes whose
  limits are written down rather than glossed over.
- **Language edges that are tested, not implied.** Scalar `&mut` writes through
  to the caller, nested struct patterns and or-pattern guards, a `fn(A) -> R`
  value as a parameter or local, `std::cmp` over two values, and UTF-8 byte
  `len` all run on the lanes that claim them, and list/dictionary comprehensions
  lower to tested iterator chains on Python and native. The per-lane matrix and
  the refusals are in [docs/language-edges.md](docs/language-edges.md).
- **Printing that is part of the language.** `print(1, "hello", true)`,
  `print(1, 2, 3, sep = " | ", end = "!")`, `print("x = {x}")` and
  `print("sum = {a + b}")`, `eprint` for stderr and `print_debug` for
  structural output are builtin call forms, not helpers a backend guesses at.
  `Display` and `Debug` from `std:fmt` supply user renderings; `try_print` and
  `try_eprint` return `Result<(), IOError>` for a recoverable write failure.
  Arguments are borrowed, so printing a value twice is legal, and a write with
  no trailing newline is flushed before exit. Python, native, c99 and wasm agree
  on booleans, floats and the scalar subset they share. See
  [SPECIFICATION.md](SPECIFICATION.md) 8.27.
- **A GUI stack with no toolkit underneath.** `std:gui` is opt-in: a
  packed-ARGB software raster, an embedded 8x8 bitmap font plus `.fnt`,
  XBM and BDF external-font loaders, a
  panel/label/button/text-box tree with column/grid layout, drag gestures,
  tweened animation, gradients, hit testing, focus and key routing, and a PPM
  capture. `polyglot window` opens a real X11 window through a C presenter;
  Win32 and Cocoa presenters are shipped source for their own operating systems. See
  [docs/std-gui.md](docs/std-gui.md).
- **Layout attributes and a real C ABI where they mean something.** `#[repr(C)]` and
  `#[repr(packed)]` select declaration order on Rust, C99 and Zig; `union` gives one storage
  several views with scalar fields; `#[no_mangle]` and `extern "C"` export and import actual
  C symbols, and the tests hold that to `nm -D` plus a second translation unit. Python keeps
  its dict semantics, WASM refuses what it cannot model, and `#[repr(transparent)]` is
  validated before either native backend emits it.
- **Borrowed design, honestly labelled.** Gleam-style total ADTs, Elixir/OTP
  actors and Mojo-style value semantics are modelled and tested in pure Python.
  They do not invoke real Gleam, Mojo or MLIR toolchains, and the docs say so.
- **A spec that admits what it hasn't done.** Section 13 is marked roadmap, the
  WASM backend is called compute-only, and 10.58 states exactly where backend
  parity stops.
- **English by default, eight catalogs on request.** The diagnostic block and
  `explain` print English out of the box; `--lang zh-Hant` (or `zh-Hans`, `ja`,
  `es`, `ru`, `hi`, `yue`) switches them, keeping the compiler's own sentence
  verbatim underneath the translated frame.
- Types are checked at compile time; bindings are immutable unless you write
  `let mut`. Stable codes `E001`, `E002`, `E003`, `E004`, `E005`, `E006`,
  `E007`, `E008`, `E009`, `E010`, `E011`, `E012`, `E013`, `E014`, `E015`,
  `E016`, `E017`, `E018`, `E019` carry fix hints (`polyglot explain E001`), and
  the LSP publishes the same diagnostics. The FFI checks `FFI001`-`FFI005` are
  export-surface findings, not runtime errors.

> **Honest limits, up front**
> Python `3.10`+ only, because older interpreters predate the syntax ·
> the Python backend runs recursive `fib` about 15× slower than CPython ·
> WASM is `i64`/`bool` compute-only · Zig indexing is unchecked and an out-of-range
> read is undefined behaviour · research surfaces sit outside the Tier 1 parity
> contract. Why each limit exists, and what would lift the Python floor, is in
> [docs/compatibility_plan.md](docs/compatibility_plan.md); terms like *tier*,
> *parity* and *bounded NLL* are defined in
> [docs/glossary.md](docs/glossary.md).

## Where to read next

- [SECURITY.md](SECURITY.md) — read this before adopting anything: the threat
  model, the known incompleteness (bounded borrow checking, conservative
  termination, backend width), host-language leakage, and why the built-in
  sandbox is not an isolation boundary.
- [GUIDE.md](GUIDE.md) — step-by-step tutorial from the first file to ownership.
- [SPECIFICATION.md](SPECIFICATION.md) — the language specification.
- [docs/cli.md](docs/cli.md) — every command, its flags, and the verification commands.
- [docs/autofix-bot.md](docs/autofix-bot.md) — the strict-pylint audit and the
  conservative, AST-verified fixer, including every path it refuses to touch.
- [docs/backends.md](docs/backends.md) — backend tiers, parity table, Zig/C99
  subsets, platform boundaries, known limitations.
- [docs/generators.md](docs/generators.md) — `yield`/`resume`/`send`,
  `yield from`, the four lane runtimes, and the tuple element boundary.
- [docs/architecture-boundaries.md](docs/architecture-boundaries.md) — where
  core ends and the experimental frameworks begin, the order a real split
  would take, and the import rule `make boundaries` enforces.
- [docs/r2/](docs/r2/README.md) — the Round 2 proposals, written before code:
  computation expressions (shipped, SPEC 15), structural conformance, lazy
  streams and `#[tracing]`.
- [docs/round1/](docs/round1/README.md) — the five Round 1 ergonomic slices,
  their landed status, per-backend bounds and the one open zig gap.
- [docs/triage.md](docs/triage.md) — the label taxonomy, and the four rules that
  matter more than the labels.
- [docs/antibug/rules.md](docs/antibug/rules.md) — 100 anti-bug rules, each
  marked `auto` (enforced by `make antibug`) or `review` (a reviewer decides),
  and each tied to a mistake this project actually made.
- [docs/bug-records.md](docs/bug-records.md) — the `<!-- BUG: id -->` block
  that sits beside every `NOTES.md` defect, what `make bug-index` validates,
  and how `tools/corner_cases.py` turns each block into the cases that would
  have caught it (`make corner-cases`).
- [bench/README.md](bench/README.md) — the four benchmark workloads, what each
  measures, and why the checksum matters more than the timing.
- `tools/auto_audit_fix.py` — the static audit daemon. Run `make audit` for a
  dry run, `--list-rules` for rule names, `--only RULE,...` to filter, and
  `--summary`/`--json`/`--diff` for counts and comparisons.
- [docs/error-codes.md](docs/error-codes.md) — `E001`–`E019` with meanings and SPEC clauses.
- [docs/spec-16-region-gc.md](docs/spec-16-region-gc.md) — the experimental
  Region-GC model: two regions, one placement rule, the negative cases it must
  refuse, and the `E018` check that enforces them before a collector exists.
- [docs/cheatsheet.md](docs/cheatsheet.md) — one page to keep beside the editor.
- [examples/README.md](examples/README.md) — runnable examples next to the tests.
- [NOTES.md](NOTES.md) — design decisions, per-batch history, and bug lessons
  (including the Security section for isolation levels and `X-Trusted-Token`).

New here? Take the [five-minute tour](docs/tour.md), then read [GUIDE.md](GUIDE.md) for the longer path.

**Current test status:** 6534 passed, 5 skipped, 874 deselected
(`pytest -q`, 6534 of 6557 collected plus 3 `xfail`, one full run on 2026-12-30
at `5120e25` that took thirty-three minutes at `-n auto` on an 8-core VM with
`cargo` found on `PATH`; 15 of the 6557 fail on that tree and are named in
SPEC 12.1 — thirteen in the Zig lane and the native `std:path/time` lowering,
one in a fuzz gate, and one the `defer` ordering divergence tracked in
`docs/skipped-items.md` — so the badge states the passing count and this line
states the gate as it stands). The 63 cases generated from the bug records are
included: they ran as `xfail` while the bugs were open and pass now that they
are fixed, and the six records found by probing the R1/R2 surfaces run as
ordinary tests in `tests/test_probe_regressions.py` since the rules landed.
The slow lane selects 750 cases; the run at
`e8f7288` reported 742 passed, 5734 deselected, with 5 skipped and 3 failed — the
three are native (cargo + pyo3) gaps recorded open in NOTES: a `&mut i64`
parameter at the pyo3 boundary (`language_edges`), a generator's bare
`Iterator<i64>` return type (`yield_demo`), and an unannotated block whose two
`Result` arms never unify (`test_audit_bugs_8`).
Platform-only JIT (`-m jit`) and host-dependent (`-m integration`) suites are
deselected by default and run in their own jobs.

MIT License — see [LICENSE](LICENSE).
