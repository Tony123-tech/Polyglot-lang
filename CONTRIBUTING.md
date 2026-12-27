# Contributing to polyglot-lang

<!-- md-i18n-switcher: begin -->
[English](CONTRIBUTING.md) · [繁體中文](CONTRIBUTING.zh-Hant.md)
<!-- md-i18n-switcher: end -->

Thanks for your interest. This document explains how to set up
the project, run tests, and submit changes.

## Your first PR in 10 minutes

1. Clone and create a branch: `git clone ... && cd polyglot-lang && git switch -c fix/my-change`.
2. Install: `python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"` (Python 3.10+).
3. Run one test to confirm setup: `make core` (about 20 seconds).
4. Edit one file, add a test if behaviour changed.
5. Run the quick gate: `make core` (front end, analysis, diagnostics, CLI).
6. Run lint: `make lint` (ruff).
7. Commit per [COMMIT_GUIDE.md](COMMIT_GUIDE.md), staging explicit paths.
8. Open a pull request naming the changed SPEC clause if any.

## Quick start (new contributors)

The short version, for someone who has ten minutes and has not read the rest of
this file. The long form of every step is below.

1. Fork the repository, then branch from `main`:
   `git switch -c fix/<short-name>`.
2. Install once:
   `python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"`
   (Python 3.10 or later — see below.)
3. Make the change. If behaviour changed, add a test in the same commit; a fix
   without a covering test has to say so in `NOTES.md`.
4. Run the quick gate: `make core` (front end, analysis, diagnostics, CLI, no
   toolchain, ~20s). First-time contributors may also run `make test-fast`
   (static half of the gate) or `make test-native` / `make test-slow` for the
   native lanes; see `make help`.
5. Run the full gate before pushing: `make check` — format, ruff, docs-sync,
   cross-backend diagnostic parity, `pylint -E` and the skip gate. A pull
   request is expected to pass it.
6. Commit using the shape in [COMMIT_GUIDE.md](COMMIT_GUIDE.md), staging files
   by explicit path (`git add compiler/core/lexer.py tests/test_frontend_lexing.py`)
   and never `git add .` or `git add -A`.
7. Open the pull request. Say what changed, why, and which gate you ran. If you
   touched a SPEC clause, name the clause.

Everything below is the long form of those seven steps.

## Project structure

See [docs/architecture.md](docs/architecture.md) for the pipeline diagram
and layer responsibilities. In short:

- `compiler/core/` — `lexer.py`, `parser.py`, `ast_nodes.py`, the shared
  front end.
- `compiler/core/include_expander.py` — `include!` expansion and include
  diagnostics; `compiler/analysis/` holds `monomorph.py`, `termination.py`,
  `struct_order.py`, `match_diagnostics.py`.
- `backends/python/` — AST-to-Python translator and runtime.
- `backends/rust/` — Rust/PyO3 codegen, async reactor runtime, and Cargo
  build driver.
- `backends/wasm/` — experimental compute-only WebAssembly text backend.
- `zig/` — experimental Zig backend (`backend.py` codegen/build/load,
  `features.py` saturating arithmetic and bit-width bounds, `lowering.py`
  Python fallback).
- `api/cli.py` — the `polyglot` command-line interface.
- `api/lsp.py` — the stdio language server.
- `tests/` — pytest suite, including native and slow tests.
- `docs/` — architecture notes and the documentation index.
- `tools/` — developer checks, completions, and helper scripts.

## Development setup

    git clone https://github.com/Tony123-tech/Polyglot-lang.git
    cd Polyglot-lang
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -e ".[dev]"

Python 3.10 or later is required. The native backend also requires a
Rust toolchain:

    rustc --version
    cargo --version

The version is pinned in `rust-toolchain.toml` (1.97.1) and rustup installs it
automatically inside this directory. Do not upgrade past it casually: two native
tests assert on rustc's own diagnostic wording, and a newer compiler reworded
them, which turns the suite red for a reason that has nothing to do with your
change.

The experimental WASM backend needs the optional `wasm` extra:

    pip install -e ".[dev,wasm]"

The experimental Zig backend needs `zig` on `PATH`:

    zig version

CI installs 0.17.1, which is the version this backend was validated against;
a different Zig release may reject the generated source. Zig tests are skipped
when the toolchain is absent. They are not required for the Python/native parity
suite.

## Running tests

    pytest -q
    pytest -q -n auto
    pytest -q -m "slow and not jit and not integration"
    python tools/check_skips.py       # full fast suite + skip allowlist
    pytest -q -m jit                  # macOS Apple Silicon only
    pytest -q -m integration          # needs sibling checkouts
    pytest -q tests/test_m3_collections.py
    pytest -q tests/test_zig_backend.py

The default run deselects the platform-only `jit` suite and the
external-checkout `integration` suite, so it ends with `0 skipped`. Run
`python tools/check_skips.py` before pushing: it executes the default suite and
fails if any test skips without a reviewed entry in
`tools/expected-skips.json` (use `--update` only after deciding that the skip is
intentional). A skip whose reason is a missing toolchain (or a test that
carries the `native` marker on a host without cargo) is reported as an
environment fact and does not fail the gate; on a host with cargo it is
strict again. `pytest -q -m jit` runs the 95 JIT cases on macOS Apple Silicon;
`pytest -q -m integration` needs the sibling checkouts named in
`tests/test_third_party_audit.py`.

Static checks are ruff plus `pylint -E`:

    ruff check .
    ruff format --check .
    pylint -E .

Ruff owns style; `pylint -E` owns the error and fatal classes ruff's pyflakes
half cannot reach in code that resolves symbols at run time (`sys.monitoring`,
`ctypes`, a package `__getattr__`). A full `pylint` run is not a gate and is not
expected to be clean — see `deferred-pylint.md`.

Or use the Makefile:

    make test          # pytest -q
    make test-slow     # slow tests without JIT/integration
    make lint          # ruff check .
    make lint-errors   # pylint -E .
    make format        # ruff format .
    make format-check  # ruff format --check .
    make docs-sync     # README/SPEC test-baseline agreement
    make cross-consistency  # both backends, same bad source, same code
    make check         # format + lint + docs-sync + parity + pylint + skips

### Running without a Rust or Zig toolchain

`make core` (`pytest -q -m core_only`) runs about 470 tests in about thirty
seconds
using nothing outside the Python standard library: the lexer, parser, AST
utilities, span tracking, parser recovery, type and enum checking, monomorph
planning, the move and borrow passes, the diagnostics code table, the inline
language, the include expander, the CLI entry point and the packaging contract.

The selection is the `CORE_ONLY_MODULES` set in `conftest.py`, applied as the
`core_only` marker during collection, so the list lives in one place instead of
in twenty-two files. Add a module there only if *every* test in it passes on a
machine with no `cargo` and no `zig`; a module that mixes both belongs in the
full suite.

This is a local development gate, not a replacement for CI: the full suite still
runs in CI with both toolchains installed, and `make check` is still the
pre-push requirement.

Native tests compile Rust; the first run is slow, subsequent runs hit the
cache. A `make` target puts that cache under `build/cache` (the Makefile
exports `POLYGLOT_CACHE_DIR`), so `make clean-all` removes it with everything
else. A bare `pytest` or `polyglot` outside this repo uses the user cache:
`~/.cache/polyglot-native` and `~/.cache/polyglot-zig`, keyed by a hash of the
generated source. To clear the user copies:

    rm -rf ~/.cache/polyglot-native ~/.cache/polyglot-zig

Slow tests are deselected by default via `addopts = "-m 'not slow'"`.
Run them explicitly with `make test-slow` or `pytest -q -m slow`. That lane is
authoritative only on a host with Rust, Zig and wasmtime installed, which is
what CI provides; on a machine missing one of them its red is the environment
talking, and the fast lane plus `make core` are the gates to trust locally.
The full-suite baseline recorded in `README.md` and SPEC 12.1 is the
authoritative count; update both together when tests change.

## Code style

Before every commit, run:

    ruff format .
    ruff check --fix .
    ruff format --check .
    ruff check .

- 4-space indentation
- Type annotations on public functions
- Docstrings on public API (see backends/__init__.py)
- Comments and identifiers in English

## Adding a new error code

Error codes are stable and documented. To add one:

1. Define the exception, set its `code` class attribute (for example
   `code = "E009"`), and implement `format()` in the relevant module:
   - generic translation errors: `backends/errors.py`
   - Cargo/boundary errors: `backends/rust/compiler.py`
   - termination errors: `termination.py`
   - include errors: `include_expander.py`
2. Add a row to the error-code table in `README.md`.
3. Add or update the normative clause and the Section 10 entry in
   `SPECIFICATION.md`, and bump the SPEC version per Section 11.
4. Add a matching entry to `CHANGELOG.md`.
5. Add a test that asserts the code appears exactly once and that the
   span is printed when available (see `tests/test_m7_diagnostics.py`).
6. If the code can reach the CLI, verify the default text format and
   `--error-format=json` both emit the new code.

Current code ownership: `E001` in `backends/rust/compiler.py`, `E002` in
`termination.py`, `E003`/`E007`/`E008` in `backends/errors.py`, `E004`
in `backends/rust/compiler.py`, and `E005`/`E006` in
`include_expander.py`.

## Adding an example

1. Add a runnable `examples/<name>.poly` with a `main()` function.
2. If it should be part of the documented set, update the examples list
   in `README.md` and `tests/test_f1_cli.py`.
3. Run `polyglot check examples/<name>.poly` and
   `polyglot run examples/<name>.poly` (or add a test) before opening a
   pull request.
4. Examples written by other people go under
   `examples/community-contrib/`, not into the curated top-level set. The
   rules are in [examples/community-contrib/README.md](examples/community-contrib/README.md):
   runnable on the Python backend with no toolchain, a `//` comment saying what
   it demonstrates, and a row in that directory's table.

## Commit conventions

Follow [COMMIT_GUIDE.md](COMMIT_GUIDE.md). One commit is one logical
change, and files are staged explicitly by path (never `git add -A` or
`git add .`).

    <type>(<scope>): <short description>

Types: feat, fix, refactor, test, docs, build, chore, perf, ci.
Scopes: frontend, python, rust, api, cli, tests, docs, build, ci.

### Optional pre-commit hooks

`pre-commit` is in the `dev` extra. Once per clone:

    pre-commit install

The hooks in `.pre-commit-config.yaml` are all `local`: they run `ruff format`
and `ruff check --fix` on staged Python files, plus `tools/lint_docs.py` and
`tools/check_docs_sync.py` when a document changes. Nothing is downloaded at
commit time. The hooks only catch what is cheap to catch; they do not run the
test suite, and they do not replace `make check`.

## Order of work for a language feature

A feature is not "done" when it compiles; it is done when the next four steps
have all happened. Skipping one is how a backend quietly starts disagreeing
with the others.

1. **Clause first.** Write or amend the SPEC clause, and state what the feature
   does on each backend: implement, refuse by name, or erase before lowering.
   If a backend refuses, the refusal code and message belong in the clause.
2. **Failing parity test first.** Add the test that proves the behaviour on the
   Python lane and the one that proves the native lane either matches or refuses
   by name. A capability that exists on one lane and is silently wrong on the
   other is a defect, not a gap.
3. **Shared analysis before lowering.** Anything that decides whether a program
   is legal (units, divergence, move checking, traits) runs in the shared front
   end so every backend sees the same verdict. Lowering owns spelling only.
4. **Gate, then matrix, then commit.** `make check` green, the row added to
   `docs/backend-matrix.md`, the diagnostic added to `docs/error-codes.md`, and
   the baseline updated. One commit per concern (front end, each backend,
   tests, docs), never one commit that mixes them.

Two habits worth naming because they bit this repository twice:

- A skip is not a pass. When cargo, zig, wasmtime or valgrind is missing the
  slow lane skips; a green gate then proves the Python lane and the analyses,
  and nothing about the missing backend. Say so in the PR.
- Optional tools must not be able to hide a core regression. If a test needs an
  external tool, it belongs in the slow lane with a marker, not in `make check`.

Read [SECURITY.md](SECURITY.md) before claiming a feature makes anything safe:
the checker is bounded, `#[terminates]` is conservative, and the sandbox is not
an isolation boundary.

## First contribution (10 minutes)

1. `make setup` installs the development environment.
2. Run `make test-fast` to see the fast suite pass.
3. Pick a `good first issue` and ask on the issue before starting.
4. Make a small change with one test, run `make check`, and open a PR.

## Writing tests

- Put tests under `tests/` and name them `test_<module>_<function>_<behavior>`.
- Prefer `tmp_path` and `monkeypatch`; do not touch the network outside
  integration tests.
- Every bug fix gets a regression test named for the issue.
- Skips need a reason and a link to `docs/skipped-items.md` or the toolchain
  explanation.

## Changing documentation

- Update the closest `docs/*.md` page and `docs/README.md` when adding a page.
- Keep code examples runnable; check them with `polyglot check`.
- Run `python3 tools/check_docs_sync.py` and `python3 tools/lint_docs.py`.

## Commit messages

Use a short imperative subject (under 72 characters), then a blank line and a
short explanation of why. Reference the issue or error code when relevant.

## Code review standards

- Behaviour changes need a test that fails before the fix.
- Diagnostics must keep the five-line shape and a stable E001-E019 code.
- Do not add a new dependency without a note in the PR description.
- Follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Pull request process

1. Fork and branch from main.
2. Add tests for any behaviour change: the positive case, and the refusal or
   diagnostic for the case that must fail.
3. Run `make check`, `pytest -q -m slow`, and `git diff --check`.
4. If you change a SPEC clause or Section 8, bump the version in
   SPECIFICATION.md and add the matching CHANGELOG.md entry.
5. Update README/GUIDE when the user-facing CLI, support matrix, or
   test baseline changes.
6. Open a PR. Describe what changed, why, and which backends the feature
   covers versus refuses by name.

## Updating documentation

- SPEC is normative. Any behaviour change MUST update the relevant
  clause and bump the version. Section 8 changes also require a
  Section 10 entry and a CHANGELOG.md entry.
- NOTES is a design journal. Add a Symptom/Cause/Fix/Lesson entry
  for each non-trivial bug or decision. Write the entry when the bug
  is found, not after the fix: the Symptom is the part that is easy to
  lose. Name the test that now covers it.
- Any bug fixed without a covering test must say so in the entry,
  otherwise the next refactor silently reintroduces it.
- README should reflect the SPEC support matrix, the CLI, and the
  current test baseline. `make docs-sync` and the CI docs-sync check
  enforce matching pytest baselines in README and SPEC 12.1.
- GUIDE examples must run with the real CLI. Spot-check changed examples
  with `polyglot check` and `polyglot run`.
- docs/overview.md and docs/architecture.md must stay in step with the
  shipped CLI and backend layout.

## Where to start

- Native collections parity (M3): backends/rust/codegen.py.
- Integer matrix parity (M4): tests/test_m4_integers.py.
- Diagnostics and spans (M7): parser.py, backends/errors.py.
- Async reactor and asyncio bridge (M5): the runtime in
  backends/rust/codegen.py.
- Language server: api/lsp.py.
- Experimental WASM subset: backends/wasm/codegen.py.
- Experimental Zig backend: zig/backend.py, zig/features.py, and
  zig/lowering.py (see docs/zig.md).
- Shell completions: tools/completions/.

Each of these is tracked on GitHub, so a visitor can find work without reading
this file first. The labels used on issues are:

| Label | What it marks |
| --- | --- |
| `good first issue` | Self-contained, explained in the issue, no design decision needed (GitHub's default label, with a space) |
| `documentation` | README, GUIDE, `docs/`, or a docstring that is wrong or missing |
| `experimental-backend` | WASM, Zig or JIT work — Tier 2/3, outside the parity contract |
| `refactor` | Internal cleanup with no behaviour change, like the `compiler/` move |
| `enhancement` | A change to behaviour that needs a SPEC clause and a test |

Open issues that use them right now:

- [#1](https://github.com/Tony123-tech/Polyglot-lang/issues/1) community
  examples (`good first issue`, `documentation`)
- [#2](https://github.com/Tony123-tech/Polyglot-lang/issues/2) `_Option`
  duplicate definition (`refactor`)
- [#3](https://github.com/Tony123-tech/Polyglot-lang/issues/3) first WASM slice
  beyond `i64`/`bool` (`experimental-backend`)
- [#4](https://github.com/Tony123-tech/Polyglot-lang/issues/4) `#[terminates]`
  across calls (`enhancement`)

Filter by `good first issue` and comment on the issue before starting, so two
people do not take the same task.

## Translating the entry documents

`README.md` and `CONTRIBUTING.md` are published in 繁體中文, 简体中文 and 日本語
as well (for CONTRIBUTING, 繁體中文 so far). A translation is a sibling file
named for its tag (`README.zh-Hant.md`), opens with a fingerprint line, and
carries a language switcher under its first heading. `make md-i18n-check`
refuses a translation whose fingerprint no longer matches the English, whose
heading skeleton or link set differs from the source's, or whose switcher lists
a page that does not exist — a translation that dropped a section still reads
naturally, which is exactly why the check exists. A missing translation is
coverage, not a defect. Read `docs/i18n/README.md` before adding a language;
after editing a translation, run `python tools/md_i18n.py --bless <file>`, which
records the new fingerprint in one line and touches nothing else.

## Vocabulary and compatibility

- New to the project's jargon (tier, parity, bounded NLL, guarded failure,
  span)? See [docs/glossary.md](docs/glossary.md).
- Wondering why the floor is 3.10 and how it got there? See
  [docs/compatibility_plan.md](docs/compatibility_plan.md) — the record of the
  change, with the interpreter matrix attached.

## First contributions

Start with `good first issue` labeled issues.

## Writing tests

Add regression tests for bug fixes. Use `test_<module>_<function>_<behavior>`.

## Commit messages

Use concise messages. No AI attribution.
