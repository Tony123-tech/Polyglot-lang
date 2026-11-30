# 10-batch audit matrix

Status of the 100-item plan against the current local tree (baseline
`pytest -q`: 3375 passed, 93 skipped).

- **DONE** — implemented and exercised by the green suite.
- **PARTIAL** — a subset works; the gap is named below.
- **SKIP** — not implemented this pass; the reason follows rule 3 of the plan
  (massive architectural rewrite, or a prerequisite the frontend cannot yet
  record).

Batch commits are local only; nothing has been pushed pending developer audit.

## Batch 1

| # | Item | Status | Note |
|---|------|--------|------|
| 1 | `let` destructuring, tuple + struct patterns | DONE | Python backend handles both; C99 struct patterns landed this pass (`let Pt { x, y } = p;`). Tuple patterns are a documented C99 exemption (the backend lowers no tuple value). SPEC 10.100, 10.129. |
| 2 | `while let` iterator adapter | DONE | `StopIteration` → `None`; drains the iterator on both backends. SPEC 10.101. |
| 3 | `Result::and_then` / `or_else` context preservation | DONE | SPEC 10.102. |
| 4 | `fix --cross-backend` | DONE | SPEC 10.89. |
| 5 | Semantic snippets (`vpush` → `v.push($1)`) | DONE | SPEC 10.90. |
| 6 | LSP inline type/error preview on incremental `didChange` | DONE | Range-based incremental change application; diagnostics republished on hash change. SPEC 10.94. |
| 7 | `test --stub` | DONE | SPEC 10.91. |
| 8 | `graph` call dependency graph | DONE | SPEC 10.92. |
| 9 | `why --file` typed-binding report | DONE | SPEC 10.93. |
| 10 | `lint --cross-file` | DONE | SPEC 10.95. |

## Batch 2

| # | Item | Status | Note |
|---|------|--------|------|
| 11 | Mutual recursion termination checking | DONE | Common-measure cycle accepted; non-decreasing cycle rejected with witness chain. SPEC 10.99. |
| 12 | `PatBox` / `PatConst` both backends | DONE (exemption) | Constant patterns match both; `box` matches on Python. Native `box` is a documented exemption: no owning `Box<T>` type exists. SPEC 10.103. |
| 13 | Enum payload slices, native backend | DONE | Multi-field scalar payload variants lower to an anonymous struct member on the C99 backend; existing native tests cover the Rust lane. SPEC 10.123. |
| 14 | `refactor` automated suggestions | DONE | `for` rewrite and extract-function candidates; read-only, advisory. SPEC 10.96. |
| 15 | Interactive terminal learning levels | DONE | `polyglot game`, no window dependency. SPEC 10.97. |
| 16 | `profile --hotspots` self-time sorting | DONE | `api/profile.py` sorts entries by total time; program/runtime split. |
| 17 | `parity --report` HTML | DONE | Self-contained page, fields escaped, unavailable kept distinct. SPEC 10.98. |
| 18 | LSP hover with type and declaration location | DONE | `hover_markdown` carries the signature detail and line/column. SPEC 10.65. |
| 19 | LSP go-to-definition for functions and variables | DONE | Nearest-earlier-declaration rule; ambiguous resolves to null. SPEC 10.65, 10.111. |
| 20 | LSP semantic highlighting | DONE | Delta-encoded semantic tokens; comments scanned skipping strings. SPEC 10.66. |

## Batch 3

| # | Item | Status | Note |
|---|------|--------|------|
| 21 | Nested `Vec` slice patterns, native backend | SKIP | Slice destructuring is a native/pattern-layer limitation; no slice value model in the C99 backend. |
| 22 | Infinite iterator guard for `while let` | PARTIAL | The loop stops on `StopIteration`/`None`; there is no explicit cap that detects a never-exhausting iterator. |
| 23 | Generic type aliases (`type Pair<T> = ...`) | PARTIAL | Parsed; non-generic aliases resolve, but a generic alias is not substituted into a later type position. Needs alias substitution in the type resolver. |
| 24 | LSP code actions beyond quickfix | DONE | Quickfix plus `refactor.extract` extract-function action. |
| 25 | LSP document symbols | DONE | SPEC 10.65. |
| 26 | LSP rename | SKIP | A CLI `rename` exists, but the LSP `textDocument/rename` method is not wired. The index records declarations, not a cross-scope reference set the edit could trust. |
| 27 | LSP signature help | SKIP | The symbol index does not carry per-parameter type data the popup would render. |
| 28 | LSP formatting | SKIP | No source formatter pass exists; a brace/whitespace formatter is a standalone rewrite. |
| 29 | LSP folding ranges | DONE this pass | Brace blocks and consecutive comment runs, line scan. SPEC 10.130. |
| 30 | LSP inlay hints | SKIP | Needs inferred types for unannotated bindings; the index does not record inferred types. |

## Batch 4

| # | Item | Status | Note |
|---|------|--------|------|
| 31 | Module system: `mod foo;` and `use foo::bar as baz;` | PARTIAL | The existing `import` system resolves files, mangles names, and supports visibility (`pub`) checks (SPEC 10.104–10.111). The `mod`/`use` keyword surface and `as` aliases are not a separate module scope; namespacing stays flat. |
| 32 | Labelled loop values (`'outer: loop { break 'outer 42; }`) | SKIP | Labelled `break` with a value is refused by name; value-carrying breaks need a block/loop value model. |
| 33 | Async by-value receivers (`async fn consume(self)`) | SKIP | Async is Experimental and the runtime supports borrowed receivers; by-value self-move across the async boundary is not modelled. |
| 34 | VS Code extension: syntax highlighting + snippets | DONE | `editors/vscode` ships a textmate grammar, language configuration and snippet pack. |
| 35 | VS Code extension: LSP client integration | SKIP | The extension package has no `main`/activation that spawns `polyglot lsp`; it is a language pack only. Wiring a Node client is out of the Python core. |
| 36 | Neovim plugin: LSP configuration | SKIP | No `editors/neovim` directory; would be an external config shim over the stdio LSP. |
| 37 | Emacs package: LSP configuration | SKIP | No `editors/emacs` directory; same external-config gap as 36. |
| 38 | `docs/cheatsheet.md`, every snippet suite-tested | DONE | `test_dx_batch4` runs each code block or records what it needs. |
| 39 | `examples/` with comments, `polyglot run` compatible | DONE | Comment-self-documenting examples covered by `test_dx_batch4`. |
| 40 | `test --coverage` | SKIP | The `test` subcommand has stub/run modes only; a coverage report needs a harness and per-test accounting. |

## Batch 5

| # | Item | Status | Note |
|---|------|--------|------|
| 41 | Language-level async timer/IO primitives (native) | PARTIAL | The native runtime has a mio reactor, timers, Unix fd readiness and an asyncio bridge; the primitives remain Experimental (SPEC 11.16). Language-level timer/IO in user source is not exposed as stable async primitives. |
| 42 | Macro system, bounded `macro_rules!` subset | DONE | Hygienic macro engine shipped earlier; the bounded subset is the documented macro surface. |
| 43 | Lock-order proof `#[lock(rank = N)]`, `E010` | DONE | Static rank comparison with witness chain. SPEC 10.112. |
| 44 | `new --tutorial` guided exercises | DONE | Tutorial scaffold keeps `main.poly` runnable and confines the deliberate error to one exercise. SPEC 10.64. |
| 45 | `run --watch` incremental recompilation | DONE | mtime/size polling, survives failing runs, Ctrl-C exits 0. SPEC 10.64. |
| 46 | `doctor` toolchain probe | DONE | SPEC 10.62. |
| 47 | `bench` timed samples | DONE | Lex/parse/translate/compile+run medians, informational only. SPEC 10.63. |
| 48 | `docs --serve` | DONE | Serves `docs/`, refuses to leave the directory. |
| 49 | `upgrade` PyPI check | DONE | Offline report names the command but claims no version. |
| 50 | `explain --example` runnable examples | PARTIAL | `explain` already renders a wrong/right example per code inline; there is no separate `--example` flag that extracts or runs one. |

## Batch 6

| # | Item | Status | Note |
|---|------|--------|------|
| 51 | Distributed migration (`migrate(actor, node)`) | PARTIAL | The distributed/OTP arena and migration scaffolding exist; actor-to-node migration is a documented pillar, not a stable language-level primitive. |
| 52 | Shared-memory arena (`arena.push`, mmap ring) | PARTIAL | The zero-copy IPC arena exists as a pillar; the mmap ring-buffer allocation path is not the stable `arena.push` API. |
| 53 | Bootstrapped compiler to a fixed point | PARTIAL | `compiler/bootstrap` exists; extending it to a fixed-point self-host is a separate bootstrap project. |
| 54 | Field-level `pub` check, `E011` | DONE | StructLiteral/PatStruct on non-`pub` fields rejected by name. SPEC 10.110. |
| 55 | LSP cross-file go-to-definition | DONE | Imported definitions resolve through the mangled symbol table. SPEC 10.111. |
| 56 | `fix --check` verify-only | DONE | Reports occurrences without writing. |
| 57 | `migrate --dry-run` | DONE | Prints without writing. |
| 58 | `parity --report` HTML verify-only | DONE | See 17. |
| 59 | `graph --out deps.svg` | DONE | SPEC 10.92. |
| 60 | `refactor --suggest` | DONE (equivalent) | `polyglot refactor` already returns the read-only suggestion list; no separate `--suggest` flag. |

## Batch 7

| # | Item | Status | Note |
|---|------|--------|------|
| 61 | Bounded symbolic execution for `#[verify]` | PARTIAL | Research frames include bounded certificate-checked synthesis with Unknown/timeout boundaries; a full symbolic executor is not wired to `#[verify]`. |
| 62 | JIT hot-trace compilation (Apple Silicon) | SKIP | `runtime/jit` is a scaffold; `MAP_JIT` trace compilation targets a host arch and is outside this session's scope. |
| 63 | Compile-time literal arithmetic overflow checks | SKIP | Overflow is checked on dtype conversions; literal constant arithmetic has no constant evaluator that flags overflow. |
| 64 | LSP completion beyond snippets | DONE | Symbols plus type-aware snippets. SPEC 10.90. |
| 65 | Workspace symbols (`workspace/symbol`) | SKIP | The index is document-scoped; a workspace-wide symbol query needs cross-file indexing. |
| 66 | Call hierarchy | SKIP | Needs a caller/callee graph the LSP does not expose over the current index. |
| 67 | Type hierarchy | SKIP | No trait/type relationship graph to drive parents/children. |
| 68 | Selection ranges | SKIP | Needs nested syntactic range metadata per node; the index stores declarations, not node ranges. |
| 69 | Linked editing ranges | SKIP | Needs an identifier/definition equivalence graph; not recorded. |
| 70 | Moniker | SKIP | No external/imported identity map behind the symbol table. |

## Batch 8

| # | Item | Status | Note |
|---|------|--------|------|
| 71 | Const generics for array sizes (`[T; N]`) | SKIP | No fixed-size array type or const-param substitution in the monomorphizer. |
| 72 | Trait bounds on generics (`fn foo<T: Display>(x: T)`) | SKIP | Generic functions monomorphize without a constraint solver; trait bounds are not parsed into a checkable surface. |
| 73 | Associated types in traits (`trait Foo { type Bar; }`) | SKIP | Trait declarations exist as a registry; associated type members and resolution are not implemented. |
| 74 | LSP diagnostic tags (`Unnecessary`, `Deprecated`) | SKIP | Diagnostics carry severity and code only; unused/deprecated tagging needs a lint pass that emits those tags. |
| 75 | LSP code lens | DONE | `api/codelens.py`, resolve provider. |
| 76 | Document color provider | SKIP | No color literal model; out of the language's scalar/string surface. |
| 77 | On-type formatting | SKIP | No formatter; see 28. |
| 78 | Range formatting | SKIP | No formatter; see 28. |
| 79 | Prepare rename | SKIP | Depends on the rename reference model; see 26. |
| 80 | Workspace watched files | SKIP | The server rechecks documents it already holds; cross-file change watching over the file system is not wired. |

## Batch 9

| # | Item | Status | Note |
|---|------|--------|------|
| 81 | Default trait methods | SKIP | Trait bodies do not carry default method bodies; needs trait resolution before defaults can lower. |
| 82 | Trait objects (`Box<dyn Trait>`) | SKIP | The language has no owning `Box<T>` or vtable dispatch; trait objects are out of the current type model. |
| 83 | Lifetime annotations (`fn foo<'a>(x: &'a T)`) | SKIP | Borrow checking is region-based, not parameterised by named lifetimes; introducing lifetime parameters is an owner-model rewrite. |
| 84 | `explain --lang` i18n verification | DONE | Default `zh-Hant`, `--lang en` flips the catalog; tests cover alias, env and flag precedence. SPEC 10.120. |
| 85 | `debug` verify-only | DONE | `polyglot debug` wired and tested. |
| 86 | `docs --generate` verify-only | DONE | Regenerates generated docs; refuse non-generated mode by name. |
| 87 | `perf-regression` verify-only | PARTIAL | `tools/perf_regression.py` exists and is exercised by the release gate; there is no standalone `polyglot perf-regression` subcommand. |
| 88 | `error-wiki` verify-only | DONE | `api/error_wiki.py` writes the static HTML wiki; reached through `explain --wiki`. |
| 89 | `repl` verify-only | DONE | SPEC 10.61. |
| 90 | `visualizer` verify-only | DONE | AST/monomorphization visualizer served by the CLI. |

## Batch 10

| # | Item | Status | Note |
|---|------|--------|------|
| 91 | Borrow splitting for disjoint struct fields | SKIP | The borrow pass tracks whole-value borrows; field-level split borrows need per-field borrow state. |
| 92 | Higher-ranked trait bounds (`for<'a> Fn(&'a T)`) | SKIP | Depends on trait bounds and named lifetimes; both are skipped above. |
| 93 | Async trait methods | SKIP | Async remains Experimental and traits do not carry method bodies; combined prerequisite. |
| 94 | `bench --rounds` verify-only | DONE | Round count flags the median sample. SPEC 10.63. |
| 95 | `profile` self-time sorting verify-only | DONE | See 16. |
| 96 | `doctor` toolchain probing verify-only | DONE | See 46. |
| 97 | `upgrade` PyPI check verify-only | DONE | See 49. |
| 98 | `graph` recursion break verify-only | DONE | Cycles repeated once, terminates on a cycle. SPEC 10.92. |
| 99 | `parity` stdout/exit comparison verify-only | DONE | Compares stdout, exit status, error code and main value. |
| 100 | Final documentation consistency pass | DONE | `tools/check_docs_sync.py` and `tools/lint_docs.py` run in the gate; README/SPEC/NOTES/CHANGELOG baselines agree. |

## Skipped core items, grouped by prerequisite

The SKIP/PARTIAL cores share a small set of missing frontend foundations:

- **Trait/lifetime type model** — 72, 73, 81, 82, 83, 91, 92, 93. Generic
  functions monomorphize, but there is no trait-constraint solver, associated
  type resolution, named lifetimes, vtable dispatch, or field-level borrow
  state. Each is an owner-model rewrite rather than a contained slice.
- **Module/value model gaps** — 21 slice values, 23 generic alias
  substitution, 31 `mod`/`use` namespaces, 32 value-carrying labelled breaks,
  40 coverage, 63 constant evaluator.
- **Async native surface** — 33, 41, 93. Async is Experimental; by-value
  self and stable timer/IO primitives await the async model stabilisation.
- **Research/runtime pillars** — 51, 52, 53, 61, 62. Scaffolding and research
  frames exist; stable language-level exposure is a later pillar phase.
- **LSP protocol depth** — 26, 27, 28, 30, 35, 36, 37, 65–70, 74, 76–80. The
  server index covers declarations and diagnostics; reference sets, parameter
  types, inferred types, cross-file workspace data and a formatter are the
  prerequisites these handlers would consume.
