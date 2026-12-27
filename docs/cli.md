# CLI reference

Every command, its flags and what it does. Error format and backend
requirements sit at the end of the reference; verification commands
follow below.

## First run

`polyglot` with no arguments prints a short guide instead of an argparse
error. Commands are grouped into Core (`new`, `run`, `check`, `doctor`),
Tools, Backends/exports, and Experimental/maintenance; the same groups are in
`polyglot --help`. The first-run output ends with `polyglot doctor`, which
checks the interpreter and the optional toolchains.

The naming differences are stated in the help text: `doc` looks up a topic,
`docs` serves or generates the manual; `window` opens a GUI app while
`visualizer`/`gui` opens the AST web UI; `build` produces an artifact and
`compile` is the compatibility entry used by `api.executor`.

## First file, no project

```rust
```rust
fn fib(n: i64) -> i64 { if n < 2 { n } else { fib(n - 1) + fib(n - 2) } }

fn main() -> i64 {
    let mut words: Vec<String> = vec![String::from("hello"), String::from("polyglot")];
    println!("{} / {} words / fib(20) = {}", words[0].clone(), words.len(), fib(20));
    0
}
```

Prefer a single file with no directory? Create `hello.poly` by hand:

```polyglot
fn add(a: i64, b: i64) -> i64 { a + b }
fn main() -> i64 { add(2, 3) }
```

Run it with the Python backend (no build step):

```sh
polyglot run hello.poly
```

Output:

```text
5
```

Build a native extension (requires a Rust toolchain):

```sh
polyglot build hello.poly
python -c "import hello; print(hello.add(2, 3))"
```

The first native build takes about two minutes; warm cached builds take seconds.
The Python backend has no build step. If you lack a Rust toolchain, skip the
native build — `polyglot run` works without it.

New to Rust-like syntax? See [GUIDE.md](../GUIDE.md) for a step-by-step tutorial,
or [docs/cheatsheet.md](cheatsheet.md) for one page you can keep beside
the editor — every snippet in it is run by the test suite.

## Commands

```sh
polyglot new <dir>                    [--template starter|hello|counter|math] [--minimal] [--tutorial]
polyglot explain [E001]               explain an error code (omit to list all)
polyglot doc <topic>                  [--lang L] [--limit N] [--lines N] [--full] [--json]   (a code, a SPEC clause, or a word)
polyglot lowering <file>              [--summary] [--json] the canonical lowering tree (observer only)
polyglot lowering diff <file>         [--json] [--allowlist F] [--emit-record] [--lane L] [--strict]
                                       compare it with both lane seams
polyglot lowering emit <file>         --lane python|c99|zig [--out FILE]   emit code from the shared IR
polyglot lowering lanes               [--json] what each lane can emit, holes included
polyglot lowering gaps <file>         [--json] nodes the shared IR does not model yet
polyglot symbols <file>               [--json] list import symbols and their source names
polyglot run <file>        [--backend python|native|wasm|jit|zig|c99] [--target-width N] [--watch [--interval S]] [--error-format text|json] [--verbose]
polyglot build <file>      [--backend python|native|wasm|zig] [--out-dir <dir>] [--incremental] [--error-format text|json] [--verbose]
polyglot check <file>                  [--all-errors] [--beginner] [--json] [--quiet] [--watch] [--error-format text|json] [--verbose]
polyglot fix <file>                    [--check] [--verbose]
polyglot lint <file>                   [--no-inline] [--inline-only] [--fix]
polyglot fmt <files...>                [--check] [--config FILE]
polyglot hoist <file>                  [--apply] [--check]
polyglot refactor <file>               [--apply]
polyglot why <file|CODE>          [--file PATH]  # a code such as E017 explains itself
polyglot rename <old> <new>            [--root <dir>] [--check|--dry-run] [--force]
polyglot profile <file>                [--limit N]
polyglot diff <before> <after>
polyglot --cfg feature=x check <file>   # configuration predicates
polyglot test <file>                   --generate
polyglot migrate <file>                [--from V] [--to V] [--rule ID] [--list] [--dry-run] [--check]
polyglot parity <file>                 [--json] [--report] [--out FILE]
polyglot debug <file>                  [--break FN] [--commands FILE] [--watch] [--break-on-panic] [--watch-locals] [--trace-calls] [--profile] [--record FILE] [--replay FILE]
polyglot repl                          [--load FILE] [--history [FILE]] [--backend python|native]
polyglot tour                          run each step in docs/tour.md and compare output
polyglot doctor
polyglot bench                        [--rounds N] [--json]
polyglot docs                         [--serve [--port N] [--host ADDR]]
polyglot upgrade                      [--timeout SECONDS] [--offline] [--json]
polyglot lsp
polyglot compile --backend python|native|wasm|jit|zig|c99 (--file <path> | --stdin) [--trusted] [--error-format text|json] [--verbose]
polyglot exec (<file> | --stdin)       [--backend python|native|wasm|jit|zig|c99] [--target-width N] [--result-file <path>] [--error-format text|json] [--verbose]
polyglot visualizer [--host 127.0.0.1] [--port 8765] [--no-open] [--verbose] [--theme dark|light|auto] [FILE --export svg] [--diff BEFORE AFTER] [--explain] [--out FILE]   (alias: gui)
polyglot telemetry [--section all|telemetry|cache|hotpatch] [--json] [--color] [--save-as NAME] [--compare NAME] [--disable-telemetry]
polyglot timings [--json] [--color] [--save-as NAME] [--compare NAME]
polyglot cache   [--json] [--color] [--save-as NAME] [--compare NAME]
polyglot hotpatch[--json] [--color] [--save-as NAME] [--compare NAME]
```

| Command | What it does |
|---------|--------------|
| `new` | Creates a directory with a runnable `main.poly` and a short README; refuses to overwrite a non-empty directory. `--tutorial` also writes `TUTORIAL.md` and `exercises/cast.poly`, a file broken on purpose on line 5 so the walkthrough can show `check`, the source frame, and `fix` on a real error. |
| `explain` | Prints what an error code means plus a wrong and a fixed example; omit the code to list every code. Every code has both halves, and the `E001`, `E002` and `E009` examples are run through `check` by the test suite. `--lang <code>` serves translated prose from `i18n/*.yaml` (default `en`; `--lang zh-Hant` or `POLYGLOT_LANG=zh-Hant` switches) and states that the code samples stay English; `--wiki --out FILE` writes the static error-code page (`docs/error-codes.html`). `--example` prints only the recorded snippet and says whether it spans files or is a command line, rather than presenting a fragment as a runnable program. |
| `lowering diff` | Three-way report for the R1 surface: the reference tree's count per feature, then whether each lane still desugars through the same named seam (`match`, `drift`, `not-in-source`, `lane-error`, or `expected` for a drift listed in `lowering_allowlist.toml`). `--json` prints rows and a drift total; `--emit-record` prints the NOTES bug block a drift would be filed as; `--lane python|rust` (repeatable) reads one lane only and marks the other `skipped`; `--strict` also fails on a drift the allowlist calls `expected`; the exit code is 1 when anything drifted. It compares seams, not trees: the lanes are free to lower differently, and only the seam and the erased unit are contractual. |
| `lowering emit` | Lowers the file once through `compiler/lowering` and prints the named lane's text: `--lane python`, `c99` or `zig` (required in practice — it defaults to `python`), `--out FILE` writes it instead of stdout. A lane that cannot spell a node exits 1 with `error[E002]` naming the node and its location, plus a note listing the IR holes the program still has. The text is not compiled here; `cc -std=gnu11 -lc` and `zig build-exe -lc` are the caller's step. |
| `lowering lanes` | Prints each lane's capability table as prose — what it emits and which features are explicit holes — or the same tables as one JSON object with `--json`. It reads `CAPABILITIES` from the lane classes, so the table cannot claim a feature the lane dropped. |
| `lowering gaps` | Lists the AST classes the shared IR still reduces to `EUnsupported`/`SUnsupported`/`IUnsupported`, with counts; `--json` prints `{}` for a program the IR models completely, and prose "no gaps" otherwise. |
| `lowering` | Prints the canonical lowering tree of a program (the observer in `api/lowering.py`, not the emitting IR in `compiler/lowering`): the R1 surface appears as `OptionalChain`, `RecordUpdate`, `GuardBind`, `GuardCheck` and `UnitLiteral`, everything else keeps its AST name, `--summary` prints one count per kind and `--json` prints the tree. It is an observer: no backend reads this tree, and none is changed by it. `emit` reads the separate `compiler/lowering` IR. |
| `doc` | Answers where a topic is written down, from the files that own it. `E003` prints the explainer entry `explain` uses (so the two cannot drift) plus the page it documents; `14.6` quotes `SPECIFICATION.md` up to the next heading of the same level, `--lines N` shortens the quote and `--full` removes the cut; any other word searches the entry pages and `docs/*.md` with matching headings ranked first, `--limit N` caps the list and `--json` prints the matches as one object. It reads Markdown as text on purpose: the manual is prose, and a second index would be a second thing to keep in step. |
| `run` | Compiles and executes a file; prints `main()`'s return value when present. `--lang` selects the diagnostic language. `--target-width 32\|64` simulates that `usize`/`isize` width on the Python backend only. `--watch` re-runs on every save, printing the diagnostic of a broken edit and staying up; Ctrl-C exits 0. |
| `build` | Compiles only. Native emits an extension module, WASM writes a `.wat`, Zig copies a C-ABI dynamic library. All print the artifact path. `--lang` selects the diagnostic language. `--incremental` reuses per-function Rust fragments across native rebuilds. |
| `check` | Parses, translates (Python path only — no `--backend`), and runs `#[terminates]` checks without executing. `--all-errors` reports every top-level parse error; `--beginner` appends a plain-language paragraph after each diagnostic without removing the technical block. `--lang` selects the language of that paragraph and of the diagnostic block itself (default `en`, so the block is byte-for-byte what the compiler raised; `--lang zh-Hant` prints the Chinese frame). |
| `fix` | Applies the first diagnostic's fix hint in place (`--lang` selects the diagnostic language) — only the edits the compiler produced (the `E001` cast, the `E009` `.clone()`), never a guess. `--check` reports the edit without writing; a clean file is a no-op; a hint with no edit is printed and the file left alone. `--cross-backend` instead runs the file on both backends and, when Python accepts it and native rejects it, prints the native code and one verified next move; a missing toolchain exits 2 as unavailable. |
| `lint` | Reports dead code and inline suggestions: a `let` whose name is never read in its function, a function never called from another function (`main`, `pub`, `#[no_mangle]`, and `_`-prefixed bindings are exempt), and a function at or below 20 AST nodes that two other call sites use — the last one suggests `#[inline]`. Warnings go to stderr, exit code stays 0. `--cross-file ROOT` decides uncalled functions from the union of calls over every `.poly` file under the root and prints `path:line:col`. `--no-inline` and `--inline-only` select the halves. `--fix` deletes an unused `let` whose initialiser is literals only and inserts `#[inline]` for a hint, refuses any other finding by name, and writes only after the edited file checks. A use inside a macro token counts as unused, and a function passed as a value counts as uncalled; both are limits of a name-level scan, not a resolver. |
| `hoist` | Finds `let` declarations in a loop body's first level whose value cannot change across iterations and prints where they would move. `--apply` rewrites the file, `--check` exits 1 when there is work. Calls are never hoisted because they may have side effects, and neither is a value that reads the loop variable or a name assigned in the loop. |
| `why` | With a file, prints the normal diagnostic, then for `E001` a three-step explanation: what the annotation asks for, what shape the initialiser has, and why the two types do not unify. The output says the checker records no unification steps — it is reconstructed from the diagnostic and the AST, not a recorded trace. Other codes get the diagnostic alone. `--file PATH` instead walks every typed binding and reports declared vs inferred type with the rule that produced it; literals that adapt to the annotation are marked as such, not as conflicts, and the output states that the walk is reconstructed because the checker records no unification steps. |
| `rename` | Lexical cross-file rename over every `.poly` file under `--root`. Token positions from the lexer mean comments and strings are never rewritten. Refuses a keyword, an invalid new name, or a `new` that already occurs in the file (unless `--force`); `--check` reports the count and writes nothing. Same-named bindings in unrelated scopes move together. |
| `graph` | Extracts calls between declarations and prints the call graph. `--format dot` prints Graphviz source, `--format json` prints nodes/edges, and the default `text` or `svg --out` keeps the earlier output. Functions sit in columns by distance from a root; a recursive edge is drawn once rather than looped. External calls are listed separately. |
| `profile` | Compiles outside the measurement, then profiles `main()` and its callees with `cProfile`. Rows are labelled `program` (functions from the file) or `runtime` (the helpers the translator injects). Self time excludes callees; the output says instrumentation overhead is included and the numbers are not a benchmark. `--hotspots` drops the runtime rows and shows only the program's own functions, ordered by self time. |
| `diff` | Compares two files by declaration shape: parameter and return types, modifiers, attributes, struct fields, enum variants, constant values, impl trait, and body structure. Comments, whitespace and line numbers are never reported. A body change is a node-count delta or an equal count with a different structure — the tool does not claim to describe the new behaviour. `--animate --out FILE` writes a self-contained HTML page that marks changed and removed declarations and steps through them. |
| `test` | With `--generate`, derives boundary-value cases from each signature (zero, one, minus one, integer extremes, empty and one-character strings), varying one parameter at a time. It checks that the call returns, returns the declared type, and repeats; it does not check correctness, because the file has no oracle. Loops and self-recursion are skipped rather than timed. Exit 1 on a failing case. `--stub` instead emits one empty `#[test]` per modelled signature (skipping `main`, existing tests and generic functions); `--out FILE` writes it. `--coverage` runs the `#[test]` functions and reports function coverage — which declared functions ran, which did not — because generated Python lines are not mapped back to source; a file without tests exits 2 rather than claiming 0/0. `--json` prints the same numbers as one object, `--html` writes a standalone page (`--out FILE`, default `coverage.html`); `--fail-fast` stops the generated run after the first failing case and reports only the cases that ran. |
| `refactor` | Suggestions: a `while i < …` that increments `i` once at the end and indexes with it becomes a `for` over a range; two identical statement sequences in one block become an extract-function candidate. `--apply` rewrites only an extract candidate whose block declares every name it uses, does not jump out, is one statement per line and is the same text at each occurrence; every occurrence becomes a call and one function is appended. The edited file must check before it is written, and anything else is refused by name. The loop-to-for suggestion stays read-only. | `--rename OLD=NEW --at LINE:COLUMN` is the other applied edit: it renames **one** scope binding (a local, parameter, catch name or type parameter) from the scope walk's use list, so a same-spelling local in another function is untouched and a string literal is never a candidate; after splicing it re-parses and re-walks the file and writes only when the binding signature is the old one with exactly one name replaced. Without `--apply` it prints `line: old -> new`. An `item` is refused (its `Path` uses are outside the walk) and so is a name already bound in that scope. |
| `game` | One terminal learning level, plain text, no window and no new dependency. Level 1 shows an `E001` width mismatch, two candidate edits and asks for the compiler's suggested fix; the chosen edit is run through `check`, so the lesson and the compiler have to agree. |
| `migrate` | Applies versioned rewrite rules selected by `--from`/`--to`, re-checking each result with the translator and dropping a rewrite that does not compile. `--check` exits 1 when work is pending, `--dry-run` prints without writing, `--list` shows the set. The 0.4 to 0.5 set has one rule: `mut` on a binding the function never assigns. |
| `parity` | Runs the file on the Python and native backends and compares stdout, exit status, error code and `main()`'s value. A missing toolchain exits 2 as unavailable, not as a mismatch; a one-sided error code is explained as a coverage limit; equal codes with different output are called a parity bug. `--report --out FILE` writes the same comparison as a standalone HTML page. |
| `debug` | A REPL debugger with function-level breakpoints (`break`, `delete`), `step`, `continue`, `locals`, `print <name>`, `where`, `quit`. Breakpoints are function-level because generated code carries no source lines; inspection is by name, never by evaluating an expression in the live frame. `--break-on-panic` stops on the frame that raised a runtime failure, `--watch-locals` renders a local when a line changes it, `--trace-calls` logs entry and return with depth, `--profile` reports cProfile timings, `--record FILE` writes a JSONL trace and `--replay FILE` renders it without running the program. When a source map is present the banner says so; without one it says the namespace carries no source lines. |
| `repl` | A line-at-a-time session over the Python backend: one statement per line, bindings persist, a bare expression prints its value. Each line is checked as it is entered. Names that would reach the host interpreter (`eval`, `exec`, `open`, dunder attributes, …) are refused with a message rather than executed. Cross-line type inference is not attempted, so a value whose type the wrapper cannot see fails on a later line. `--load FILE` compiles a whole file into the namespace first, defining its functions and types without running its `main`; a load failure exits 2 before input is read. `--backend native` rebuilds one Rust translation unit after each line, keeps Cargo's target directory warm per session and prints a bare expression's value; a declaration is appended to the unit, a statement is evaluated, and a failed line names the line the user typed. |
| `doctor` | Probes the interpreter and the optional toolchains (`cargo`, `rustc`, `zig`, `wasmtime`, `cc`, `valgrind`) and prints the version it found, or `not found`. Exit 0 when the Python lane works; a missing tool disables that backend, not the language. |
| `bench` | Times lex, parse, translation, and compile+run over a 21-line sample and prints the median. Informational only: no threshold, no pass/fail, and the output says so. |
| `docs` | Lists `docs/*.md`; `--generate PATH --out FILE` builds a Markdown API reference from `///` blocks (a blank line ends a block, as in rustdoc) and lists undocumented public items; with `--serve`, serves that directory over loopback `http.server` (`--port 0` picks a free port and the chosen URL is printed). It never leaves the docs directory. With `--generate PATH`, five read-only views are available: `--json` prints the collected items as JSON, `--coverage` counts documented declarations, `--index` prints one line per documented item, `--search TERM` filters documented items by doc text (exit 1 when nothing matches), and `--test` runs the ` ```polyglot ` examples in `///` blocks, reporting which line failed and exiting 1 if any did. |
| `upgrade` | Reads the version from `pyproject.toml`, asks the package index once with a timeout, and prints the exact `pip install -U` line — or an offline message. `--offline` skips the request. It sends no project information and never installs anything. |
| `lsp` | Starts the stdio language server: diagnostics on open/change/save, completion, code actions — `quickfix` from the published fix hints and `refactor.extract` for a selection that is provably self-contained — hover, go-to-definition, document symbols, and semantic tokens. Completion lists the enclosing function's locals, parameters, catch names and type parameters first — each with `local: i64`-style detail, filtered to the same function and to declarations above the cursor — then module symbols, then type-aware snippets: `vpush` on a `Vec<i64>` receiver becomes `v.push($1)`, and a receiver whose type is not visible in the same function gets nothing; a path that names a declared enum expands to its variants (`Color::Re` → `Color::Red`), while an unknown path expands to nothing. Signature help answers for free and associated function calls with the argument under the cursor; a method is resolved by name across every `impl`, since the server has no type checker. Inlay hints mark an unannotated `let` with the type the narrow reconstruction walk derives, and show no hint when the walk cannot. Formatting covers whole documents and ranges with the same whitespace rules; rename rewrites the declaration and every identifier token in the document, and folding groups import runs. Document highlight lists every token with the identifier under the cursor, and selection ranges nest word, line and document. Workspace symbols, call hierarchy and type hierarchy search the open buffers. Hover, definition and symbols share one index over items, fields, variants, methods, parameters and `let` bindings; semantic tokens declare nine types and emit keyword, function, type, variable, property, string, number and comment — `operator` is declared but not emitted yet. Cross-function scope resolution is not attempted. `--port N` serves the same protocol over one loopback TCP connection (port 0 picks a free port, reported on stderr), and `--log FILE` appends one line per request and notification. |
| `compile` | Compatibility command used by the HTTP executor; prints exported top-level names. |
| `exec` | Compiles and executes like `run`, prints program output only, and — with `--result-file` — writes JSON with compile/run timings, peak RSS, return value, and structured `E001`–`E009` diagnostics. |
| `visualizer` (`gui`) | Local dependency-free web UI for the AST, monomorphization diff, error spans, and side-by-side Python/native output. Binds to `127.0.0.1` by default; runs submitted code as trusted local code. `--export svg FILE --out PATH` writes a static tree drawing (240-node cap, footer names a cut tree, parse errors exit 1 and write nothing), `--diff BEFORE AFTER --out PATH` writes the AST diff page for two programs in one page, and `--explain FILE --out PATH` pairs each diagnostic with the nodes on its line. The exports need no JavaScript, server or rasteriser. |
| `telemetry`/`timings`/`cache`/`hotpatch` | Print compile-phase timings, cache hit rates, monomorphization counts, and hot-patch status. `--save-as NAME` and `--compare NAME` persist and diff baselines outside the workspace. `--disable-telemetry` drops recorded events for the run. |

Errors use the toolchain five-line format (six lines when a span is available);
pass `--verbose` or global `--debug` for a full traceback. Diagnostics redact
absolute paths, environment variable values and credential-shaped text. After that block, `check` and `run`
print a source frame: the offending lines with a caret run under the span, and
for `E009` the whole ownership path — `moved here` at the move and
`used after move` at the use, or `released here` for a `drop`, in one excerpt
when the lines are close and two separated ones when they are not. A frame is
never drawn from offsets that do not address the text being compiled, so an
error that came from an included file still prints the five lines alone. `--error-format text|json` is supported
on `run`, `build`, `check`, `compile`, and `exec`; JSON emits one object with
`code`, `message`, `line`, `col`, `span`, and `source`.

Backend requirements: Python — none; native — Rust toolchain (`cargo`, `rustc`)
and PyO3-compatible build tooling; WASM — optional `wasm` extra (`wasmtime`);
JIT — Apple Silicon (`MAP_JIT`); Zig — `zig` on `PATH` (`zig version`).

## Verification & reporting

```sh
pytest -q
pytest -q -m slow
pytest -q tests/test_zig_backend.py     # requires zig on PATH
pytest -q tests/test_zig_special.py     # Zig-exclusive intrinsics
pytest -q tests/test_gleam_style.py
pytest -q tests/test_actor_otp.py
pytest -q tests/test_mojo_bridge.py
```

- `python tools/finish.py` (or `make finish`) runs the finishing gates in one
  command: ruff format check, ruff lint, the docs-sync and docs-lint checks, the
  fast suite and the slow suite. It prints one line per gate, the head commit and
  the worktree state, and ends with `VERDICT: GREEN` only when every gate exited
  0 *and* `git status --short` is empty; `--fast` skips the slow suite and
  `--json` prints one object. It never writes to the repository.
- `pytest -q` deselects slow tests by default. `make check` runs ruff, the
  docs-sync check, and the fast suite. The slow c99 leak gate
  (`pytest -q -m slow tests/test_c99_valgrind.py`) needs `valgrind`; CI runs it
  in the `c99-leak-gate` job on `ubuntu-latest`, while the fast job's macOS
  runner skips it.
- `python tools/diff_fuzz.py --seed 42 --case-count 8 --json` runs a
  deterministic differential fuzzer across the Python and native backends under
  isolated cache scopes, shrinking mismatches and writing artifacts only on a
  real mismatch.
- `python tools/three_way_parity.py --seed 2026 --json` runs a 12-case matrix
  on Python, Rust-PyO3, and WASM with per-case isolated caches. Seeds `1`, `42`,
  `9999`, `2026` are release-gate checks. Without `--json`, a failing run
  prints one line per mismatch with the case id, both backend names and both
  values or error codes; the same text is available as
  `tools.three_way_parity.describe_mismatches(report)`.
- `python tools/perf_regression.py --check` compares `fib(18) + sum_loop(20000)`
  against `tools/perf-baseline.json` (median of five runs) and fails past a 1.35
  ratio; `--record` rewrites the baseline, `--show` prints both numbers. It
  measures one machine — the tolerance is a tripwire for accidental slowdowns,
  not a speed claim.
- `python tools/extract_i18n.py` regenerates `i18n/en.yaml` from the explainer
  table and the plain-language text; `zh-Hant.yaml` is translated by hand and a
  test checks that every code has a title, meaning and tip in both catalogs.
- The diagnostic block is localised at the printing boundary, not at the raise
  site: the catalog supplies the head, `api/diag_lang` supplies the frame, and
  the compiler's sentence is reproduced verbatim under `原文`. The language is
  chosen in this order: `--lang`, then `POLYGLOT_LANG`, then `lang = "..."` in
  the project's `polyglot.toml`, then the system locale (`zh_TW`/`zh_HK` select
  `zh-Hant`), then English. A flag always overrides the project and locale.
  Any catalog without an envelope keeps the English block, and a diagnostic
  with no stable code stays English because no catalog entry can head it.
- A diagnostic printed as text ends with `next: polyglot explain <code>`. An
  `E009` ownership error also prints a suggested patch (for example
  `take(text.clone())`) without applying it; `polyglot fix` applies that edit
  only when the compiler produced a safe one.
- `python tools/release_gate.py --quick` (or `--full`, `--jobs N`) runs the
  unified 14-stage release gate (lint, drift, pytest, hard-frames-parity,
  research-frames, fuzz, cargo checks, docs, distribution, benchmarks) and emits
  one pass/fail report; the research runner is injectable so verification never
  spawns native or JIT code.

**Current test status:** 4135 passed, 0 skipped, 825 deselected (`pytest -q`,
350s on two cores with `cargo` on `PATH`); 717 passed, 4239 deselected
(`pytest -q -m "slow and not jit and not integration"`; four environment-gated
slow cases skip on this host).
Platform-only JIT and host-dependent suites are separate markers.

The fast lane is Python-only. Native (cargo), Zig and WASM tests carry `slow`
except one native canary module (`test_native_skeleton`) and one real
`subprocess` CLI call, so a broken lowering still fails the inner loop; the
toolchain itself is verified in the slow lane. CLI tests call `api.cli.main()`
in-process instead of spawning an interpreter per assertion.

The Zig backend was upgraded for Zig 0.17.1 (signed `/`/`%` to `@divTrunc`/`@rem`,
unchecked slice indexing, labeled-block `break <value>`, and
`Result<T, PillarError>` → `PillarError!T`), and three pure-Python language/
runtime models were added: `compiler/gleam_style/`, `runtime/actor_otp/`, and
`compiler/mojo_bridge/`.

## Newer flags and helpers

- `polyglot check --strict` treats lint warnings as errors. A project file can
  set the same default: `[warnings] level = "deny"`, `"warn"` or `"allow"`.
- `polyglot check FILE --baseline` saves or reads a baseline; add
  `.polyglotignore` rules to hide files and codes.
- `polyglot lint --fix` applies safe lint fixes; `polyglot check --fix` applies
  safe diagnostic fixes. Review the diff before you commit either one.
- `polyglot export FILE --backend python --explain-types` prints the type
  mapping and writes nothing.
- `polyglot parity --matrix --generate-docs` writes
  `docs/backends/parity.md`. `--fail-fast` and `--only TERM` filter the text
  report.
- `polyglot bench --compare OLD.json --regression-threshold 5` marks samples
  that slowed by more than the percent and exits 1 when any sample regresses.
- `polyglot docs --search TERM` searches `docs/*.md`.
- `polyglot version [--json]` and `polyglot self-update` print version and
  update hints.
- `polyglot doctor --json` includes proxy names, disk, memory and CA certificate
  presence under `environment`. Proxy values and certificate paths are masked.
- No telemetry is sent. Local session collection can be turned off with
  `--disable-telemetry` or `POLYGLOT_DISABLE_TELEMETRY=1`. See
  [telemetry.md](telemetry.md).
- `polyglot lsp --trace` writes the JSON-RPC transcript to stderr.
- `python3 tools/check_secrets.py` scans for common credential shapes.
- `polyglot build FILE --dump-ir hir|mir` prints lowered IR as JSON.
  Add `--opt-level 1` for constant folding or `--opt-level 2` for folding
  and dead-block removal. The dump does not write a backend artifact.
