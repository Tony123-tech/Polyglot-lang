# NOTES.md

## Quick index

- N1–N2d: Core language (functions, control flow, structs)
- N3–N4: Vec and String stdlib
- N5: Option/Result, async, sandbox
- N6: Remaining Vec/String methods
- N7: usize/isize distinct types
- N8: HashMap
- N9: Result/Option combinators
- N10: SPEC v0.2.7 conformance
- M10: Termination checking
- M5: Async extensions (Send-aware PyFuture, async impl methods, cancellation, timeout)
- F1: Deliverable CLI
- Zig (experimental): saturating ops, arbitrary-width integers, `#[parallel]`, SIMD, C-ABI boundaries, intrinsics, `#[packed]`, `#[unchecked]`, overflow reports/rotations/conversions/buffers
- Runtime failures: located `E002` guards on both backends, IEEE 754 float division
- Ownership: explicit `drop(x)`, borrow-vs-move conflicts, partial moves out of struct fields, reborrow rules, NLL last-use/branch/loop, borrow across calls, lifetime elision/mismatch, dangling-reference checks, E009 two-span diagnostics
- Rust ergonomics: trait coherence/composition/dispatch plans, arena handles, async boundaries
- Repository root cleanup: stage modules into `compiler/core/` and `compiler/analysis/`, shims removed, string-embedded imports swept
- Host interpreter: 3.10 floor checked at the CLI door, refusal as `error:`/`help:`, `from __future__ import annotations` as the deferral
- Parser/translator/codegen: `if let` as a tail expression (10 bugs)
- Priority features: `vec!`, `String::from`, lazy fallbacks, `std:fs`, expression-position `if let`, entry API, termination, diagnostics
- Bug log convention: every defect found gets its own `Symptom` / `Cause` / `Fix` / `Lesson` entry here before or alongside the fix commit, plus a `<!-- BUG: id -->` block (`docs/bug-records.md`, checked by `make bug-index`)
- Block-valued branches: `if`/`match` branches may hold statements and yield their tail or `()`, on both lowerings
- Iterator protocol: a user `Iterator` impl drives `for`, `for x in vec` consumes the vec
- `#[derive]` for Debug/Clone/PartialEq/Eq works on both backends, and `{:?}` prints the same shape
- `polyglot.toml` workspaces are read by `new --workspace` and `workspace list|check`
- `catch_unwind` recovers a language panic as an `Err` value on both backends
- `Result::context` chains messages on both lowerings; a match-expression Err arm now matches the statement form
- `docs --export/--watch/--open` complete the docs surface; export escapes markup and needs no renderer
- `visualizer --theme` appends a `:root` override (and wraps it in a media query for `auto`); `dark` is byte-identical to before
- `bench` flags: warm-up is discarded and reported, `--profile` reuses the profile renderer, `--compare` diffs a previous `--json`
- `#[verify]` runs the bounded symbolic executor before codegen; unprovable or unsupported functions stop compilation
- `test --filter` narrows generated cases to a function-name substring, skipped rows listed
- Combinators: `Option::filter` by-reference closure, `Err(e)` binds the message, mixed `?` rejected identically
- FFI layout: `#[repr(C)]` and `#[repr(packed)]` select layout on Rust, C99 and Zig; `#[repr(transparent)]` validation on Rust
- FFI export now carries `Option<usize>`, `Result<i64, String>` and `#[repr(C)]` scalar-field structs into C99, with a public header that mirrors each shape and a wrapper that converts field-by-field; `polyglot build --all` writes Python, C99 and Zig in one command
- `String::new()` lowered to a bare `new()`; the sibling of the `Vec::new()` branch, found by the benchmark set
- Latest fixes: `check_program` import order, UTF-8 string indexing in `stdlib`, native cache manifest validation

**Latest baseline:** 4135 passed, 0 skipped, 825 deselected (fast suite, after `Pin` landed); slow suite 717 passed, 4239 deselected (four environment-gated cases skip). The fast and slow figures are this two-core VM with a warm cargo target cache (`cargo` on `PATH`); the slow lane also depends on Zig/valgrind availability, see the caveat below.

**The CI host is not the development host.** Every green figure above was
measured on a Linux x86_64 box, while the `test` job and one leg of the release
gate run on `macos-latest` (arm64). Two constructs had quietly become
Linux-only and kept the runner red for a dozen commits: the C-linkage tests read
`nm` with GNU flags (`-D --defined-only`) and expected no leading underscore,
and a Mach-O artifact is looked up by its `install_name`, which had been stamped
with the temporary path the library was built under before the atomic rename.
Neither failure was visible from the development machine, because neither
exists there. Three checks now encode the rule: a Darwin build stamps
`@rpath/<name>`, the symbol table is read the way each host spells it, and
`asm!` — whose template is the caller's own AT&T text — is refused by name on a
host without AT&T rather than handed to an assembler that answers with `%rax`.
Before claiming a slice is green, run the six static gates plus both suites on
Darwin too; 181 s for the fast lane on an M-series laptop is cheaper than a red
run nobody reads.

**Baseline after the E009 hint slice.** Three tests were added to
`tests/test_m7_diagnostics.py`, so the fast lane is 3019 passed / 92 skipped /
648 deselected. The first full run said 2998 passed with five
`test_m3_collections` failures; they were `FileNotFoundError: cargo` because
`~/.cargo/bin` was not on `PATH` in that shell, not a regression. With the
rustup shims on `PATH` the suite is green and the three baseline sites were
updated together.

**DX parity and debug batch.** `parity` compares four things — stdout, exit
status, error code, `main()`'s value — and deliberately not the help text, which
differs by design between a Python translation and a Rust binary. The report
distinguishes three cases instead of collapsing them into "differs": a missing
toolchain is exit 2 and nothing was compared; a one-sided code is a documented
native coverage limit; equal codes with different output is a parity bug.

`codeLens` needed a decision about clickability. A lens with a title but no
command is a sign, so the server returns data-only lenses, declares
`resolveProvider`, and fills in the title on `codeLens/resolve`. There is no
`workspace/executeCommand` handler and the lens therefore carries an empty
command — clicking does nothing, which is honest for a lens that only reports a
count. Counting is name-level, like the index: self-recursion is not a caller,
and two same-named methods in different impls share a count.

`assert_type` is the only item in this batch that touches the translator. The
parser already produced `Path(segments=["assert_type"], generic_args=[T])` from
the turbofish, so the check is one branch in the call translator: infer the
argument with `_known_expr_type`, compare, raise a new `TypeAssertionError`
(code `E001`) or emit `None`. It needed its own error class because the existing
`TypeErrorForBoundary` says "write `as i64` here", which is the wrong advice for
a failed assertion. `assert_type(x)` without a type argument is caught rather
than lowered into a call to an undefined function.

`--beginner` keeps the technical block and appends a paragraph, because
simplifying by deletion teaches dependence on the simplification. The texts
describe the kind of mistake and list the plausible moves without asserting one:
the E001 text says the cast may be wrong, and the E002 text distinguishes a
failed termination proof from a runtime guard.

`debug` is the item where the platform won. The translator emits Python with no
source line information, so a line breakpoint would stop somewhere plausible but
wrong; the debugger therefore breaks on function entry and says so in its banner.
Inspection is `print <name>` and `locals`, not `eval` of an expression, because
evaluating arbitrary host Python inside a live frame is a sandbox escape dressed
up as convenience. `step` means "stop at the next Polyglot function call", which
is the smallest honest unit available.

**Group B, first five-item batch (cross-backend, snippets, stubs, graph,
`why --file`).** Cross-backend advice is a table of verified moves, not a
generator: `E007` suggests `if let` arms, `E004` says the fault is in the
lowering rather than the source, and an unrecognised code says there is no
verified rewrite. A missing `cargo` is exit 2 and nothing is compared, so an
absent toolchain cannot be mistaken for a difference. The probe takes its two
runners as arguments, which is why the classifier is tested without building
anything.

Snippet completion reads types from `let` annotations and `vec![...]`
initialisers in the same document. A receiver whose type is not visible gets no
snippet: `v.push($1)` on an unknown `v` would be an edit the checker rejects,
and that is worse than no completion.

Stubs return a literal that has the declared type and assert nothing; the
output says so. A return type with no literal stub is listed as skipped rather
than given a body that would not compile.

The call graph breaks cycles at the first repeated node. That is the smallest
layout that terminates; it is not a layered drawing.

`why --file` reconstructs the derivation for each typed binding and prints the
sentence "the checker records no unification steps". The first version called
`let x: f64 = 1` a conflict; the checker accepts an integer literal where `f64`
is annotated, so a literal adapting to the annotation is now marked as
adapting. That difference is the reason the mode exists: it must agree with the
checker, not with a stricter toy inference.

**C99 literal concatenation (10.113).** The C99 `String` is borrowed (`const char *`), and that decision predates M3l. `"foo" + "bar"` now folds into one literal at compile time, which needs no ownership and no `free`; `a + b` with variables is still refused by name, and the message says the case that needs allocation. The first owned case now exists: a `let`-bound concatenation allocates through
`pg_string_concat`, the binding is `char *`, and `__poly_drop_owned_String`
frees it at every scope exit. Everything else still treats a String as
borrowed, and a concatenation outside `let` is refused by name — `own`
parameters cover the transfer path (10.116); `Vec<T>` element instantiations
land in 10.117; borrowed `&Vec<T>` parameters and owned `Vec<T>` returns land
in 10.118. Other String sources (`String::from`, borrowed returns) are
the rest of M3l, together with the
valgrind CI gate that can prove 0-leak.

**Lock ranks (10.112).** `#[lock(rank = N)]` was already readable as a generic
attribute, so E010 needed no parser work: a pass reads ranks from functions and
from structs (methods inherit), builds the call graph, and rejects any call from
a lower rank to a higher one. The witness chain is walked backwards through
non-decreasing ranks, so a three-hop inversion prints `a (rank 1) -> b (rank 2)`
rather than only the last edge.

**Field-level `pub` (10.110) and cross-file LSP (10.111).** Struct fields were
already parsed with a `pub` flag but nothing read it. The checker now looks only
where the struct name is written: `StructLiteral` and `PatStruct` from another
module must name `pub` fields, while `value.field` is left alone because field
types need inference and a guess would produce false errors.

On the editor side, go-to-definition first tries the document's own index, then
the program symbol table: `utils::triple` and a unique bare `triple` both jump
into `utils.poly` at the name span. More than one candidate returns null — the
LSP keeps its rule of never guessing.

**Stdlib name spaces (10.109).** The last special case is gone: a stdlib file
is an ordinary origin, so `import math` mangles its 91 declarations with the
`math__` prefix and `math::abs_i64` resolves through the stem. The stdlib has
no duplicate declaration names, which is why unqualified resolution never trips
`E012`; stems are unique too. The prelude stays textual, so a spliced copy lives
in the includer's scope — that is the only reason programs that never import a
stdlib file still see the flat names.

**Symbol table (10.108).** Mangling is an implementation detail, so the
program carries `symbols` (`utils__parse` → `utils::parse`), `polyglot symbols`
prints it, and verbose tracebacks are demangled before they hit stderr. Only
the display layer changed: the emitted Python still defines `utils__parse`,
because a Python code object's name is fixed at definition time and rewriting
the generated def would reintroduce collisions.

**Name spaces for `import` (E012).** Visibility alone does not stop two files
inventing the same `parse`. `import` is now a real boundary: every declaration
of an imported file is mangled (`utils__parse`), and references resolve to that
name. An unqualified use that two files export is `E012` with both aliases and
`utils::parse` as the suggested fix; the qualified form resolves through the
stem and still obeys `pub`.

The mangling lives in one AST pass, so both backends see ordinary names and
neither needed a change. `include!` stays textual and keeps the includer's
origin, which is why the stdlib is spliced rather than imported. Its 91 top-level
declarations are now `pub`, so the visibility check no longer needs a stdlib
exemption, and the stdlib is namespaced like any other imported file while
`include!`-spliced copies stay in the includer's scope. Stack traces and `--file` output show the mangled name
after expansion, which is the honest cost of not having a symbol table yet.

**`pub` visibility (E011).** Names still live in one flat program, so a
visibility pass can only reject misuse, not hide a name. What it can do is the
part users notice: a helper declared `fn` in `utils.poly` and called from
`main.poly` now fails with `E011`, naming the declaring file. A private function
stays callable from its own file, which is why the check compares module origins
instead of filtering items at import time.

The pass is conservative: any local binding of the same name suppresses the
check for that declaration, because a false "private" error would be worse than
a missed one. Namespacing (`mylib::foo`) is still absent; SPEC 10.106 says so
rather than implying that `pub` alone isolates names.

**Unquoted imports (module resolution slice).** `import utils;` and
`import utils.poly;` parse without quotes. Everything else is resolution:
the importing file's directory first, then `~/.polyglot/lib`, then the bundled
stdlib, with `name.poly` and `name/index.poly` as the bare-name candidates.
The local-first order is the point — a library written in the project is
usable without publishing it — and the failure mode is explicit: a later root
that also holds the module produces a warning naming both paths instead of a
silent choice. A missing import lists near-miss names from the same roots, so a
typo suggests `utils` rather than only "not found".

The honest boundary is visibility. Imported items still expand into one flat
program; `pub`, `mylib::foo`, and per-module privacy need a module scope that
the current single-`Program` pipeline does not have, so SPEC 10.105 records the
limitation instead of implying a namespace that is not there.

**Group A, first five items (mutual termination, destructuring, iterator
while-let, Result chains, patterns).** The termination checker now accepts a
cycle when every call inside it keeps each integer parameter non-increasing and
decreases at least one; the sum of the parameters is then a ranking, so the
proof is a real measure rather than a promise. The rule is narrower than a
size-change analysis: a cycle that decreases different arguments on different
edges without a common measure is still rejected. The old test that asserted
"mutual recursion is outside the supported proof" was itself the counterexample
— both edges decreased — so it now uses a cycle that genuinely fails, and a
positive test pins the accepted shape.

`let (a, b) = pair` and `let Point { x, y } = p` were `E003` on the Python
backend only; native already emitted the Rust pattern. Python now reuses the
match machinery's binding extraction and drops the test, because `let` has no
failing branch. A destructuring let without a value stays `E003`.

`while let Some(x) = it.next()` needed three pieces: `.iter()` on a `Vec`
becomes the host iterator, `.next()` becomes `_iter_next`, and the helper turns
`StopIteration` into `None` because an expression cannot catch it. Iterator-ness
is tracked as a binding kind so `let it = xs.iter(); it.next()` resolves;
without it the receiver looked like an ordinary `Option`.

`Result::and_then`/`or_else` already worked on both backends, so item 4 is a
regression contract: the error message survives the chain and a later `match`
still reads it. `PatConst` runs on both backends. `box` patterns match in
Python; native has no `Box<T>` type to unwrap, so it reports `E007` and the
exemption is recorded in SPEC 10.103 instead of being papered over.

**Group B, second five-item batch (incremental plan, project lint,
refactor suggestions, terminal level, parity report).** Incremental checking is
the item where the architecture says no. The plan hashes each function's
normalised shape and expands the changed set through callers, and the server
uses it to skip re-publishing diagnostics when nothing changed. What it does not
do is re-typecheck only those functions: the translator and checker take a whole
`Program`, and splitting them into independently checkable units is the rewrite.
Every output line says the plan is advisory, so a reader cannot mistake it for a
speedup.

Project lint changes the question rather than repeating it: "uncalled" is
decided over the union of calls in every file, so a helper used only from
another module is no longer dead. A file that does not parse is listed as
skipped; the scan does not abort.

`refactor` is analysis only. Detecting the index loop is shape matching on
`while i < …` plus a trailing `i = i + 1` plus an index with `i`; extraction
candidates are repeated statement shapes in one block. Writing the extracted
function needs free variables and a splice that preserves indentation, so the
command prints locations and says nothing was rewritten.

`game` is plain text on purpose. The chosen edit is written to a temporary file
and run through `check`, so the lesson cannot drift from the compiler; when the
"expected" edit stops compiling, the level says so instead of declaring victory.

`parity --report` writes the same `ParityReport` the text mode prints. Escaping
is tested with stdout containing a tag, and an unavailable backend gets its own
status rather than being counted as a mismatch.

**Docs and i18n batch.** `docs --generate` pairs a `///` block with the
declaration directly below it and ends the block at a blank line, which is
rustdoc's rule and avoids attributing a license header to the first function.
The signature is rebuilt from the AST: repeating the doc text would produce a
reference that can silently disagree with the code. Undocumented public items
are listed under their own heading rather than dropped.

`tools/perf_regression.py` is a tripwire, not a benchmark. It measures a fixed
workload (`fib(18) + sum_loop(20000)`) five times, compares the median to a
stored baseline, and fails past a 1.35 ratio. The baseline records the host and
interpreter because a number without them invites cross-machine comparison it
cannot support; the help text says as much. The checked-in baseline was recorded
on this VM (16.6 ms) and the first `--check` read 1.01.

i18n covers what `explain` prints and what `--beginner` appends: 36 prose
messages per language. It does not cover the inline compiler messages, which are
formatted inside the diagnostic constructors and would need a second extraction
pipeline; every translated output ends by saying the prose is translated and the
code samples are not. The catalogs are a flat, quoted key/value YAML subset so
the loader needs no new dependency — the runtime has none, and adding PyYAML for
two files would be the tail wagging the dog. `en.yaml` is generated by
`tools/extract_i18n.py`; `zh-Hant.yaml` is written by hand, and a test asserts
that both cover every code with a title, meaning and tip.

The default language is `en`: `--lang` wins, then `POLYGLOT_LANG`, then the
built-in default (SPEC 10.120). English is the default because it is what most
readers of a young compiler arrive with, and because `en.yaml` is generated from
the source strings and doubles as the drift check; Chinese is one flag away and
`zh-Hant.yaml` is still hand-written. That default reaches the diagnostic block
too. The block is localised where it is printed, not where it is raised:
`api/diag_lang` composes `錯誤[E001]：型別不符` from the catalog plus a translated
frame, then reproduces the compiler's own sentence under `原文`. Reusing the
hand-written prose keeps the Chinese honest — it is the same text `explain`
serves, not a machine translation — and keeping the sentence verbatim means a
user can still paste it into a search, a test, or a bug report. With English as
the default the compiler's block is exactly what it always was, so nothing that
parsed the old output changed; `--lang` sits on `explain`, `check`, `run`,
`build` and `fix`, and `POLYGLOT_LANG` covers a whole shell. Machine surfaces
stay English on purpose: the LSP, `--json` and exception text are consumed by
editors and tests, and translating them would move the contract rather than the
message.

The diff animation is a separate self-contained page rather than a change to the
visualizer. It highlights one changed declaration per step and says in its
footer that it does not re-layout the tree, because a truthful re-layout is the
semantic editor that item 27 already declined to fake. The error wiki is
generated from `_ERROR_EXPLAINERS`, so `polyglot explain --wiki` and the
checked-in `docs/error-codes.html` cannot drift from the CLI's own text.

**DX analysis batch, and one item deliberately not built.** `profile` keeps
compilation outside the measurement because translation is a fixed per-file cost
that would otherwise dominate every row. The useful detail is that translated
functions run with the filename `<polyglot>`, which is how the table separates
the program's functions from the helpers the translator injects into every module;
filtering by name would have been guesswork.

`diff` compares declarations by shape, and its first version compared bodies by
node count, which reported `1` -> `2` as no change because both bodies hold one
literal. The fix is a position-free structural key (`_shape`) that ignores
`line`, `col`, `span` and `source_lines`; equal-size edits now compare unequal
and the message says "same count, different structure" instead of pretending a
count is a summary.

`test --generate` has no oracle, and that is the whole design constraint. It
checks what a signature can prove on its own: the call returns, the value has
the declared type, and the default call repeats. Looping and self-recursive
functions are skipped by name because a wall-clock timeout would be a hang
waiting to happen; the skip reason is printed rather than hidden. Boundary values
vary one parameter at a time so a two-parameter function does not explode into
dozens of cases.

`migrate` ships a framework and one rule. The rule set is small on purpose: v0.5
has not changed syntax in a way this repository can point at, and inventing a
rewrite to fill the list would be a bug with a version number. The one rule
removes `mut` from a binding the enclosing function never assigns; the rewrite is
token-driven, then re-parsed and re-checked, and dropped if it does not compile,
which is what makes it safe to run without a human reading the diff.

**Not built: the interactive drag editor (item 27).** The existing visualizer
serves static HTML with read-only spans; dragging nodes needs a node-to-source
range for every node, a mutation model that survives a drag, and a live
regeneration loop, which is a rewrite of the visualizer rather than a slice of
it. Moving a node in an AST also changes meaning in ways no drag gesture can
express — lifting a statement out of a branch, reordering arguments — so the feature
would need a semantic editor, not a canvas. Reported as skipped under the project
rule for rewrites. Item 39 (diff animation) is a smaller question and is still
open.

**DX code intelligence: lint, hoist, why, rename.** Four commands over one
shared walker (`api/ast_walk.py`), because every one of them needed to visit
every node without knowing each node's field names. `children()` reflects over
a dataclass's fields and skips strings and scalars; that is enough for the whole
AST and it means the walker cannot silently miss a new node type.

`lint` merges dead code and inline hints into one command, since both are
warnings and two commands for two warning classes would be noise. Unused binding
means the `PatIdent` name appears nowhere as an `Ident` in the same function;
uncalled function means no `Call` in *another* function names it — self-recursion
must not count as a caller, so the helper excludes the function itself. Cost is
node count, and the module says so, because a node count is not an instruction
count and nobody should read it as one.

`hoist` only accepts the loop body's first level, only a single-line `let`, and
only a value built from literals, names, field/index reads, and pure arithmetic.
A call is never hoisted: it may have a side effect or a cost per site. The
rewrite is textual (move the line, re-indent it), and the test runs the rewritten
file to confirm the result is the same. `_assigned_names` walks through `Field`
and `Index` to the base name because `acc.field = x` assigns `acc` too.

`why` does not pretend. The CLI path uses the translator's `E001`, which carries
`source_type` and `expected_type` but not the unification steps, so the trace is
reconstructed: the annotation on the enclosing `let`, the shape of the
initialiser, and the rule that integer types convert only through `as`. The
renderer prints that caveat above the steps rather than after them. Adding real
unification recording would mean changing the checker's error type, which the
CLI does not read; `compiler/types/framework.py` is a separate 100-function
model and adding a field there would not have reached this path.

`rename` is deliberately lexical, not scope-aware. Token positions from `lex()`
make comments and strings untouchable, which removes the worst false positives
without a resolver; the cost is that two unrelated `let x` in different
functions rename together. It refuses a keyword, a non-identifier, and a
collision inside the target file, and `--check` reports the count so a dry run
is one flag away. Two of the k.

**DX batch 4: documentation, examples, a local server, an upgrade check, and
an editor skeleton.** The cheatsheet is the interesting one, because writing it
found two wrong claims immediately. `#[terminates]` on
`if n == 0 { 0 } else { countdown(n - 1) }` is *not* provable — the checker wants
a positive lower-bound guard, so the sheet now says `n > 0`. And there is no
`String::parse_i64`, so the `Result` example was rewritten around a local
`checked_add` that returns `Err` and a `?` call that forwards it. Both were
found by running every block, which is what the test does and what the sheet
claims.

The `upgrade` command was first exercised on this VM with no route to PyPI: the
offline path printed the bare command and then nothing else, and the test
caught that it stopped short of saying "this command never installs anything".
That sentence is now in both branches.

`docs --serve` is `ThreadingHTTPServer` around a `SimpleHTTPRequestHandler`
bound to the docs directory. Traversal is refused by `http.server` itself
(`/../README.md` and `/%2e%2e/README.md` both 404); the tests assert rather than
assume it.

`editors/vscode` is declarative only. The README says plainly that the language
server is not wired: doing so needs a `vscode-languageclient` dependency, which
would end "no build step". The grammar covers keywords, builtin types,
attributes, macros, strings with `{}` placeholders, numbers and operators;
snippets have unique prefixes, which the test checks.

**DX batch 3: one symbol index behind hover, definition, and symbols.**
`api/symbols.py` walks the parsed program once and records every name it can
point at: items, struct fields, enum variants, `impl` methods, parameters, and
`let` bindings with the pattern's own line and column. Hover renders the
declared type and the declaration site; definition returns that declaration;
document symbols nest fields and variants under the type and methods under the
`impl`. The interesting part is the resolution rule, because there is no scope
engine behind it. `let x = x + 1` rebinds, and the `x` on the right-hand side is
the previous binding, so a declaration on the same line must lose to any
declaration on an earlier line. Getting that wrong made the definition land on
the `let` being written rather than the one being read — the shadowing test is
the one that caught it, and it is now the rule `_before` states in prose.

Two smaller corrections: hover originally returned the declaration's range
instead of the hovered word's range, which an editor draws as a jump; and the
definition handler passed a 0-based column into a table that stores 1-based
columns, so every exact self-match missed and the resolver fell through to a
guess. Both are fixed and both are asserted.

Semantic tokens are a second consumer of the same index: an identifier is
classified by what it resolves to, and the declaration modifier comes from a
position match against the index. Comments need their own scan because the lexer
discards them; the scan tracks string literals so a `//` inside `"..."` is not a
comment. Numbers, strings and keywords are emitted; `operator` is declared in
the legend but not emitted, and the README says that instead of leaving the
gap implicit.

**DX batch 2: a session, a probe, a stopwatch, and a watch loop.** Four
additions that share one property — none of them needs a toolchain the Python
lane already has.

`api/repl.py` wraps one line at a time in `fn __repl() -> i64 { <line> 0 }`,
translates it, strips the trailing `Return`, and executes it in a namespace
built once by `compile_rust`, so `_cast` and the runtime helpers exist. Two
things made it honest rather than merely working. First, positions: the
wrapper shifts every span down one line and right by 21 characters, so `_rebase`
subtracts the shift, recomputes line/column from the character span (the front
end's own column is usually the statement start), and rewrites the `at: L:C`
text embedded in the message with a regex. Second, escalation: the translator
passes unknown calls through, so `__import__("os")` and `eval("1+1")` really did
run Python. `_refused_name` now rejects a line that names a dunder identifier or
one of a closed list of host escapes. The limit is stated in the module and in
10.61: checking is per line, so a later line that indexes `v[7]` fails at run
time with `RuntimeFailure` because the wrapper never learned `v`'s type.

`api/doctor.py` is a table and `shutil.which`: seven tools, a 10-second timeout
per probe, the first line of `--version` as the value. Exit 0 is tied to the
Python lane alone, which is the same claim the README makes about `polyglot run`
working without Rust. On this VM it finds python 3.14.8, zig 0.17.1, cc 11.4.0,
and reports cargo/rustc/wasmtime/valgrind missing.

`api/bench.py` measures four stages over one 21-line program and prints
medians. It has no threshold on purpose. The first numbers it produced were
misleading: at `--rounds 2`, `compile+run` came out *below* `translate`, which
cannot be true because `compile_rust` calls `translate_program`. At
`--rounds 7` the order settles (0.48 / 1.20 / 1.59 ms) — the two-round result
was warm-up and scheduler noise, and the median over more runs is what makes
the output usable. Recorded here rather than tuned away.

`api/watch.py` polls `(st_mtime_ns, st_size)` with injected `sleep` and `stop`
so tests drive the loop without waiting. `run_once` exceptions do not stop the
loop: `watch_loop` catches them, prints, flushes, and continues, because the
normal case while editing is a file that does not compile.

`polyglot new --tutorial` keeps the guarantee that the scaffold runs. The
deliberate `E001` lives in `exercises/cast.poly`, and the tutorial text and the
file's own header both say "line 5" — the comment lines above the function
shifted the broken statement from line 2, and the first draft said the wrong
number until the test compared the claim with the diagnostic. `test_dx_tools.py`
checks that pairing: `main.poly` runs, the exercise reports `E001` at line 5,
`fix` repairs it, `check` is clean after.

**LSP code actions (DX items 3 and 14).** One handler answers
`textDocument/codeAction` for two kinds. `quickfix` re-uses `fix_hint`: the
edits are the same LSP `TextEdit` list the CLI puts in `--error-format json`,
and the action is offered only when the requested range overlaps the diagnostic
it fixes, which is what an editor asks for when the cursor is on the caret.
`refactor.extract` is deliberately conservative: whole lines inside a block,
self-contained (a name the block does not declare is a free variable and the
action is dropped), no `return`/`break`/`continue`, a last line that ends in
`;` or `}`, and — the check that closed the remaining hole — the edited
document must still validate with no diagnostics. Extracting a `let` that a
later line uses passed the self-containment test and broke the caller; the
revalidation catches that class outright. The appended function is named
`extracted`, then `extracted_1`, and so on.

**Source frames (DX item 1).** `api/frames.py` renders one excerpt with a
gutter and caret runs under a character span, and `api/cli.py` appends it to
the five-line block on stderr after the `at:` line. The frame never rewrites
the five lines: `tests/test_f1_cli.py::test_five_line_text_block_is_unchanged`
asserts the block byte-for-byte and treats the rest as a frame. Positions are
character offsets, not bytes, because the lexer already counts characters; a
span past the end of its line, or one whose slice is not the binding name it
claims to underline, draws nothing rather than a caret under the wrong
characters. `E009` uses both spans (`move_span` and `span`): they share an
excerpt when the lines are within `2 * context + 1`, and are printed with `...`
between them otherwise. The double-drop error points at the whole `drop(s)`
call, which is right for the `at:` column but wrong to underline, so the
caret is moved onto the binding inside the parentheses. `drop(s)` records the
argument's span rather than the call's, for the same reason.

**Slow-lane caveat, measured 2026-11-29.** This host has no `valgrind` on
`PATH` (and no root to install one), so `pytest -q -m slow` reports **651
passed, 4 skipped**: the extra skips are `tests/test_c99_valgrind.py`, which
skips without memcheck. The documented slow figure stays 646 passed / 2 skipped,
which is the run with the leak gate available; only the environment differs, not
the suite.

**Local toolchain (VM).** `gcc` 11.4.0; `valgrind` was 3.18.1 on the host where
the leak gate was measured (memcheck catches invalid free/double-free and definite leaks, and sees allocations in a ctypes-loaded `.so` when the Python harness runs under valgrind). ASan/LSan runtime (`libasan.so.6`, `liblsan.so.0`) is present and works on standalone instrumented binaries, but its exit-time leak scan does not fire for a `dlopen`'d `.so` loaded by an uninstrumented Python interpreter, so valgrind is the practical leak tool for the c99 shared-library scenario. Sanitizer probes need `-O0`/`-O1`; `-O1` first masked the double-free interception. A valgrind gate under Python will need suppressions for Python-internal allocations and should attribute definite loss to generated `pg_*` functions only. CI runs it in the `c99-leak-gate` job (`.github/workflows/ci.yml`, `ubuntu-latest` + `apt-get install valgrind`), because `macos-latest` carries no memcheck. The automated gate (`tests/test_c99_valgrind.py`, slow lane) avoids the Python-noise problem entirely: it compiles the generated unit to a standalone executable whose `main` calls each emitted function, then runs memcheck on that binary, asserting zero blocks in use at exit and zero errors; it skips itself where no cc or valgrind is present.

**Baseline ledger.** The counts quoted further down are the numbers printed by the
run that closed each batch, oldest first: 3258 (comprehension pass) → 3340
(priority features) → 3390 (runtime failure reporting, 11.30) → 3411 (explicit
`drop` and borrow conflicts, 11.31) → 3498 (Rust ergonomics, 11.32) → 3511
(host-interpreter floor, 12.1) → 3512 (console-script path fix, 12.2), 3513 (xdist parallelization and pinned `scalar-add` parity) → 3518 (demo smoke test, `RTLD_DEFAULT` platform value, gate failure logs) → 3519 (GOT scan restricted to readable
file-backed mappings) → 3520 (`backends.base` import-graph probe) → 3596
(bounded syntax/diagnostics/codegen batches, 8.23). Two sections
still quote 3258 because the later section copied the earlier figure instead of
re-running the suite; read each quoted count as the close of its own batch, not as
the current total.

The earlier 3511 / 6 figure was explained wrongly. The missing test was not a
toolchain skip: `tests/test_f1_cli.py::test_console_script_entry_point` skipped
whenever `shutil.which("polyglot")` returned `None`, which depends on whether the
virtualenv's `bin` directory happened to be on `PATH` — true for `make check` with
an activated venv (3512 / 5), false for `.venv/bin/python -m pytest` run from a
plain shell (3511 / 6). A baseline that changes with how you invoke pytest is not a
baseline. The test now resolves the script from `sysconfig.get_path("scripts")` and
falls back to `PATH`, so the install either has the script or does not, independent
of activation.

Rust-like syntax is embedded in Python through the shared lexer, parser, and AST provided by `polyglot-lang`. Programs can be translated from the Rust AST to Python AST and executed with `compile()` and `exec()`, or emitted as Rust source with PyO3, built with Cargo, and loaded as native Python extensions.

## Repository root cleanup — imports that are not import statements

**Symptom:** Moving the nine stage modules into `compiler/core/` and
`compiler/analysis/` and deleting the root shims looked mechanical: an AST codemod
rewrote 308 real `import` statements in 126 files with zero parse errors, and the
targeted tests passed. The first full suite after the shim removal reported 12
failures, and four of them were not import problems in the static sense at all:
`compiler/evolution.py` could no longer self-compile a candidate pass, the
regression harness reported `RuntimeError: lexer/parser are unavailable` and
`monomorph=unavailable` for every probe, and `test_package_exports` could not
import `lexer` at all.

**Cause:** Three classes of reference survive an AST rewrite. First, *source text
that is later imported*: `evolution.py` stores its auditable pass templates and its
runner script as string literals, writes them to disk, and imports them back, so
`from ast_nodes import Binary` sits inside a triple-quoted block the codemod never
sees. Second, *dynamic imports*: `regression/harness.py` resolves stages through
`importlib.import_module("lexer")` with a fallback that reports "unavailable", and
`runtime/capabilities.py` stores the stage module name as a string field, so a stale
name silently downgrades capability probes to `status: unavailable` instead of
failing loudly. Third, *documentation samples*, which are the first thing a reader
copy-pastes. A fourth class was pure path arithmetic: `include_expander` resolved
`Path(__file__).parent / "stdlib"`, and `tools/lint_statement_leaks.py` read
`ROOT / "parser.py"`, which after the move was the three-line shim — the guard
would have stayed green while inspecting nothing.

**Fix:** The string sites now name the packaged path (`compiler.core.ast_nodes`,
`compiler.analysis.monomorph`), the capability entries store
`compiler.analysis.*`, the harness imports `compiler.core.*`, and the doc samples in
`docs/advanced.md`, `docs/zig.md` and `docs/experimental_pillars.md` show the path a
reader can actually run. The evolution allowlist became
`_ALLOWED_IMPORT_MODULES` and accepts both `ast_nodes` and
`compiler.core.ast_nodes`, because a pass written before the move is still a valid
auditable transform; rejecting it would have been a behaviour change disguised as a
rename. `STDLIB_DIR` uses `parents[2]`, and the statement-leak guard reads the real
parser.

**Lesson:** "The codemod parsed everything and touched 308 statements" is a
statement about syntax, not about references. Anything that turns a name into an
import later — templates that get written to disk, `import_module`, a config field,
a doc sample — needs a separate sweep, and the sweep should be a full test run plus
a grep for the old names inside strings, not a review of the diff. The failures that
matter most here were the quiet ones: a guard reading a shim and a capability probe
reporting `unavailable` both look like success from the outside.

## Host interpreter — a requirement nothing actually checked

**Symptom:** SPEC 9.9 said "Python 3.14.8 or later", `pyproject.toml` said
`requires-python = ">=3.14.8"`, and README repeated it. None of that had any
effect on a running interpreter. On 3.12 the suite failed with
`NameError: name 'i64' is not defined` from three inline-language tests, with no
message pointing at the host version, and a user on 3.11 would have seen the same
thing and reasonably concluded the language was broken rather than the interpreter.

**Cause:** The front end depends on PEP 649 deferred annotation evaluation, which
became the default in 3.14. Before it, annotations are evaluated at definition time,
so `def add(a: i64) -> i64` raises before the `@inline_lang` decorator is reached —
the failure is in annotation evaluation, not in the interpreter's ability to run the
transpiler. Declaring a floor in metadata only refuses at `pip install` time; an
already-installed package, a source checkout, or a `python -m` run never hits it.

**Fix:** `diagnostics/host.py` holds the floor once (`MIN_VERSION`, plus
`require_supported_python` and `is_supported`), and `api/cli.py::main` calls it before
`build_parser()`, exiting 2 with one `error:` line naming both versions and one
`help:` line naming PEP 649 and the README section. SPEC 9.9.1 states the reason and
the condition for lowering it (a compatibility layer plus a recorded host-version
matrix); 9.9.4 states the refusal contract, including that it may not surface as a
traceback. README had a `Host interpreter` section above Quick Start; that
section now lives in `docs/backends.md` as "Host interpreter". 10.57 states
what is *not* claimed: no 3.11–3.13 run is recorded, and the refusal is the only part
that a test proves.

**Lesson:** A version floor that only exists in metadata is a comment. The useful
question is not "did we document the requirement" but "what does the first line of
output say when the requirement is violated". Two lines at the door cost less than
one `NameError` three layers deep — and the boundary stays honest, because the
refusal is tested while the wider range is not.

## Rust ergonomics — plans that answer a decision, not code that pretends

**Goal:** cover the three things Rust programmers ask for most — coherent trait
extension without orphan-rule walls, splitting a value into disjoint mutable
views instead of cloning it, and async/PyO3 boundaries that neither lose error
context nor leak work on cancellation — in a form that can be tested without
Cargo.

**The shape of the answer.** Each capability is a *plan*: a function that
validates its input, returns a deterministic description (emitted headers,
arm order, cleanup order, schedule), and raises `PolyglotError` with the
framework codes when the input is incoherent. That is a deliberate choice over
generating Rust source, because the value of each feature is a decision — do my
impls cohere, are my dispatch arms disjoint, is my cleanup order correct —
and a decision is cheaper to assert than a ninety-line `unsafe` block that no
test compiles. It also keeps `cargo check`/`cargo clippy` out of the loop,
which is why `backends/rust/` needed no new Cargo scaffolding: importing it
costs 0.09s and builds nothing.

**Where each rule comes from.** `rste_impl_plan` encodes the orphan rule
(`impl` is legal when the crate owns the trait *or* the type) and refuses a
blanket impl plus a concrete impl unless the concrete type is in the blanket's
explicit exclusion list — with the flag `requires_specialization=False` only
when the plan really is stable-Rust reachable. `rste_fast_path` refuses to
infer coverage: `covers` is explicit, two arms sharing a type is `E002`, and a
generic `Copy` arm reports `stable=False`. `rsbe_arena_simulate` runs the
protocol rather than describing it, so "a stale key is refused after the slot
is reused" is observed in a trace, not asserted in prose. `rsai_gil_plan`
refuses a Python-object operation in a released region, which is the PEP 667
hazard `allow_threads` creates, instead of documenting it in a comment.

**What is not claimed.** No generated code, no measured speedup, no soundness
guarantee for the emitted Rust, and no trait solving: associated-type equality,
lifetime bounds, and auto-trait leakage are outside the plan, so a plan it
accepts can still be rejected by rustc. All five limits are written down in
SPEC 10.56 rather than left to the reader.

### Bug 1 — the emitted split binding was not valid Rust

**Symptom:** the smoke run of `rsbe_split_fields(["a", "b"])` printed
`('let &mut a = &mut self.a;', 'let &mut b = &mut self.b;')`.

**Cause:** the pattern was copied from a slice-window split, where
`let &mut w = &mut xs[0..3];` is correct because the right-hand side is a
`&mut [T]` and the pattern destructures the reference. For a field access the
right-hand side is already a place of type `&mut T`, so the extra `&mut` in the
pattern makes the binding a `&mut &mut T` — the plan was emitting code that
does not compile, in a batch whose whole point is that the emitted strings are
trustworthy.

**Fix:** field views emit `let a = &mut self.a;`, and the window views keep
their destructuring pattern because that one is correct.

**Lesson:** an emitted string is a claim about Rust. A plan that prints
uncompilable code is worse than one that prints nothing, because the string is
what a reader copies.

## Explicit release and borrow conflicts — one ownership pass, five states

**Goal:** make `drop(x)` a real operation with Rust semantics instead of a name
that raised `NameError`, and make the ownership pass reject the four mistakes a
move checker alone cannot see: use after release, double release, use after
move, and a move or assignment while a value is borrowed — with the same code
and the same line pair on the Python and native backends.

**Where the code lives.** `backends/borrow_checker.py` holds the borrow/drop
pass, and `backends/move_check.py::check_moves` is the single entry point that
runs it. That placement was argued, not assumed: `backends/rust/__init__.py`'s
first line imports `NativeBackend`, so a checker under `backends/rust/` would be
unreachable from the Python backend, and the Python backend is the one that has
to produce the same diagnostic. The class names and messages keep Rust
vocabulary (`BorrowError`, `kind`, `moved_at`), which was the compromise.

**Five states, four `kind` values.** A binding is `alive`, `moved`, or
`dropped`, and the pass records the line where each transition happened so the
diagnostic can point at both ends. `kind` says which rule fired:
`"moved"` (use or drop after a move), `"drop"` (use after release),
`"double-drop"` (a second release), `"borrow"` (a move, drop, or assignment to a
borrowed value). `BorrowError` subclasses `MoveError` and keeps `code = "E009"`,
so `pytest.raises(MoveError)`, the CLI's error formatter, and SPEC 8.16 all agree
that ownership is one language rule rather than two.

**Why the borrow pass runs first.** Moving a borrowed value is rejected by both
passes; which one reports it decides the message. Reporting `use of moved value`
would describe the symptom, while the borrow is the cause, so the borrow pass
runs first and reports `cannot move `s` because it is borrowed by `r``
(the shape of rustc's `E0505`). A move that leaves nothing borrowed falls
through to the move pass unchanged.

**Bounded NLL.** A borrow is dead once its holder is never read again, so
`let r = &s; println!("{}", r); drop(s);` is legal. The model is one dictionary
of last-read lines per function, gathered by a generic AST walk, and a live
borrow is "last read after this line". Borrows that escape (into a returned
value, a field, a closure) are outside it, which is the honest direction:
the pass would rather miss a violation than reject a correct program.

**Loops are a fixpoint, not a single pass.** The earlier shape of the check -
run the body once, then compare the tail state against the entry state and
report every binding that went from `alive` to `moved`/`dropped` - is wrong for
the most common loop in the repository:

```polyglot
let mut mixer = seed;
while i < 4 {
    mixer = _wadd(mixer, 0x9E3779B97F4A7C15);   // reassigned first
    state.push(_splitmix(mixer));               // then read
    i = i + 1;
}
```

The body now runs from the entry state, the entry and tail states are joined
(`dropped` over `moved` over `alive`), and the body runs again from the joined
state. Only the second pass can prove a violation, because only it starts
every iteration where the first one ended.

### Bug 1 — every call looked like it produced an owned value

**Symptom:** the full suite failed during collection with
`error[E009]: use of moved value: `mixer`` at `stdlib/random.poly`, a file with
no moves in it. `_wadd` returns `u64`.

**Cause:** `_is_owned` answered `True` for any `Call` except `drop`. `mixer`
is declared without an annotation (`let mut mixer = seed`), so the pass learned
its owned-ness from the initializer, saw a call, and marked it owned. The next
read of `mixer` was then a use of a moved value — a false positive produced by
an over-approximation, not by the program.

**Fix:** owned-ness follows a declared return type. `check_program_borrows`
collects every `FnDecl`/method name with its return type and hands it to the
per-function checker; `_is_owned` marks a call owned only when that return type
is known and non-`Copy`. An unknown callee is treated as non-owning, and
reassignment clears owned-ness when the new value is `Copy`.

**Lesson:** an ownership pass reads types or it guesses. Guessing "this call
returns something owned" turns every numeric helper in the stdlib into a move.

### Bug 2 — the arity error lost to the ownership error

**Symptom:** `tests/test_diff_fuzz.py` failed on the seed-2026 E003 template
`__fs_read_text(p, p)`: the diagnostic was `use of moved value: `p`` instead of
`__fs_read_text expects 1 argument, got 2`, and the Python/wasm parity case
diverged because the Python backend reported `E009` while wasm reported `E003`.

**Cause:** two ordering mistakes. `check_moves` ran before the translator's
host-seam arity check, and `RustCodegen.generate` called the borrow pass
directly, so the native path skipped the shared entry point entirely. Passing
`p` twice is genuinely a use-after-move — the call is what is wrong, and
signature errors outrank ownership.

**Fix:** a program-wide arity scan runs first inside `check_moves`, using the
same `HOST_CALL_ARITIES` table and the same span, and `RustCodegen.generate`
calls `check_moves` instead of the borrow pass so no backend can take a
different order.

**Lesson:** "the check is shared" is only true if every entry point is the
`shared` one. The duplicate call site looked harmless because it was
idempotent, and it was - it was just in the wrong place.

### Bug 3 — the headline described the pass, not the mistake

**Symptom:** `polyglot check` printed
`error[E009]: borrow check failed in `main`` for a use-after-drop; the test
that pinned "the first line names the violation" failed.

**Cause:** `format()` put the function name in the headline and the specific
reason on the `reason:` line, which is the opposite of the five-line contract
in the rest of the project: the headline is the message, the `note:` carries
the context.

**Fix:** the headline is the reason (`error[E009]: use of dropped value: `s``),
and the context moved to `note: ownership rules enforced before lowering`.

**Note on the note.** It used to name the function
(`ownership and borrow rules enforced in `main``). The move pass cannot
produce that text -- `MoveError` never learns which function it is in -- so
the same program printed one note or the other depending on which of the two
ownership passes caught it first. The note is now the same string on both
sides; a differing `note:` line for the same violation is an implementation
detail leaking into the user's view.

**Lesson:** a shared error formatter is a contract. Reusing `E009` while
inventing a new headline shape extends the surface that every CLI test has to
pin.

**What is deliberately not pinned.** `tests/test_ownership_drop.py` does not
pin three adjacent behaviours, because the model does not claim them yet:
reassigning after a drop, dropping a projection such as `drop(payload.name)`,
and a `drop` inside a closure. They are
listed in the module docstring so a future change is a decision rather than an
accident.

## Runtime failures — a located guard instead of a host exception

**Goal:** make a failure that happens *while* a program runs look like every
other diagnostic: a code, a message, and the position of the expression that
failed. Before this batch, four different failures on the same program printed
`at: <unknown>` and a `note:` naming whatever Python class raised.

**What the probe found.** Running real programs through the CLI (not the
lowering functions) showed the actual shapes:

```text
% polyglot run /tmp/rz.poly
error: division by zero
  note: ZeroDivisionError
  at: <unknown>
```

`v[5]` on a three-element `Vec` printed `IndexError: list index out of range`,
and `panic!`/`assert!` printed the same generic help line. Two probes looked
like defects and were **not**: `panic("boom")` without the `!` is an ordinary
call to an undefined function, so `NameError` is correct there, and `u8 250 +
20` returning 14 is the wrapping behaviour of SPEC 2.4.9. Both were dropped
after checking the source rather than reporting them.

**Design choice: reuse `E002`.** The public code set stops at `E008` and there
is no runtime-specific code, so a guard failure reuses `E002` ("semantic proof
or termination obligation") — a guard that fails at run time means the
obligation the compiler assumed could not be discharged. No new code, no
parallel namespace.

**Position source: the AST node, not the exception.** `_translate_binary_raw`
and the `Index` branch already hold the node, so `/`, `%`, and indexing emit
`_div(left, right, line, col)`, `_mod(...)`, and `_at(container, index, line,
col)`; the macro branch appends `line=`/`col=` keywords to `panic!` and the
assert family. The CLI needed almost nothing: it already read `.line`/`.col`,
so giving the exception object those attributes fixed `at: <unknown>`. The only
CLI change is the head line (`error[E002]: …` when the object declares
`runtime_failure = True`) and `note: runtime failure`.

**Watch out: `assert!` used to raise `AssertionError`.** Three tests and one
framework test expected that, and `vec_sort([])` expected `IndexError` because
the *user* code indexed an empty vec. All four were updated to the new
contract rather than keeping a compatibility inheritance, because a guard that
ghosts its own position is the bug being fixed.

**Bug found while writing the float test — `1.0 / 0.0` raised.** Rust floats
follow IEEE 754 (`x/0` is a signed infinity, `0/0` is NaN); Python raises. The
helper now catches the zero case and returns the IEEE result, which also
removes a silent Python/parity divergence.

### Bug 1 — float division by zero raised instead of returning infinity

**Symptom:** `fn main() -> f64 { 1.0 / 0.0 }` exited 1 with
`error: division by zero` / `note: ZeroDivisionError`. A native Rust build
returns `inf`.
**Cause:** `_runtime_int_div` fell through to Python's `left / right` for any
non-integer operand, and Python raises for floats too.
**Fix:** catch `ZeroDivisionError` for the float path, return
`copysign(inf, left) * copysign(1.0, right)`, and NaN for `0/0`.
**Lesson:** "integer-only guard" was an assumption about the host, not a
checked fact. The parity suite had no float-division-by-zero case, so nothing
failed.

### Bug 3 — the documented bounds check never existed, and an out-of-range read segfaults

**Symptom:** `fn pick(items: &[i64]) -> i64 { items[5] }` on a three-element
buffer printed nothing and died with `Segmentation fault: 11` (exit 139).
SPEC 8.12.12 and `docs/zig.md` both claimed `_zig_at`/`_zig_at_mut` helpers that
`std.debug.assert(i < len)`.
**Cause:** two separate gaps. `&[i64]` lowers to the many-item pointer
`[*]const i64`, which has no `.len`, so the claimed helper could not have
compiled against a real parameter; and the library is built with
`-O ReleaseFast`, which turns Zig's own bounds check off. The claim had lived in
the docs since 11.25 without a failing test to contradict it, because the
existing "bounds-checked indexing" test only read in-range.
**Fix:** the claim is withdrawn rather than papered over. SPEC 8.12.12 now states
that indexing lowers to raw Zig access, that a `[*]T` parameter carries no
length, and that an out-of-range read is undefined behaviour; 10.54 records the
asymmetry, `docs/zig.md` documents the "pass the length and compare" pattern,
and the stale ✅ row is now ❌ with the release-mode reason. Guarding reads
through a helper was tried and reverted: it cannot compile for `[*]T`.
**Lesson:** a ✅ in a feature table needs a test that would fail if the feature
were absent. In-range reads never prove a bounds check.

### Bug 2 — the generated Zig print broke the build

**Symptom:** every `--backend zig` failure printed
`error: Zig build-lib failed:` with no detail.
**Cause:** the helper block is a Python triple-quoted string, so `\n` inside
the Zig format string became a real newline and produced an invalid Zig string
literal — a compile error, not a runtime failure, which is why the real cause
was swallowed.
**Fix:** escape the newline as `\\n` in the Python source; the failure path
then prints the two intended lines.
**Lesson:** generated-source helpers need a smoke build for the *failure* path
too, not just the happy path.

## Zig backend — an opt-in execution mode

**Goal:** Explore Zig as an alternative code generator without changing the
shared front end, the Python/native parity contract, or the stable CLI
behaviour. The backend is selected with `get_backend("zig")` or `--backend zig`
on `run`, `build`, `exec`, and `compile`.

### Mechanics

`ZigCodegen` walks the shared AST and emits Zig source. Each top-level function
gets a normal Zig `fn` plus an `export fn __cabi_<name>` wrapper. The wrapper
converts C-ABI integer parameters to the declared Zig type, calls the function,
and converts the result back. `ZigBackend` hashes the generated source, reuses
a cached dynamic library when the hash matches, and otherwise runs:

```text
zig build-lib <src> -dynamic -O ReleaseFast -femit-bin=<lib>
```

`ctypes.CDLL` loads the library, and `compile()` returns a namespace whose
callables are the `__cabi_*` symbols. The cache lives under
`~/.cache/polyglot-zig`; the directory is created with mode `0700`. The
artifact is a C-ABI library, not a PyO3 extension, so `polyglot build` cannot
produce something importable with `import <stem>`.

### Saturating arithmetic

Zig already has `+|`, `-|`, and `*|`, so the backend emits them directly.
`zig/features.py` provides the shared Python-side model:

- `saturating_op(left, right, op, type_name)` computes the raw result and
  clamps it to `int_bounds(type_name)`.
- `int_bounds` understands both standard widths and arbitrary `uN`/`iN`.
- `wrap_arbitrary_int` truncates a value to a declared width.

`zig/lowering.py` is a separate, zero-intrusion fallback. It deep-copies the
AST and rewrites saturating binary nodes into calls to `_zig_sat_add`,
`_zig_sat_sub`, and `_zig_sat_mul`, which the Python backend can inject with
`inject_zig_runtime`. That fallback clamps at `i64` bounds; it is deliberately
not bit-width aware.

### Arbitrary bit-width integers

`parse_arbitrary_int_type` accepts `uN`/`iN` for `0 <= N <= 65535`, and
`ZigCodegen` emits the same type name to Zig. Zig stores the value at that
width. The Python boundary is the limiting factor: every integer becomes a
64-bit `ctypes` value (`u64` for unsigned types, `i64` otherwise), so values
wider than 64 bits are truncated when they cross back into Python. The spec
records this as a platform boundary rather than pretending the ABI preserves
the full width.

### `#[parallel]` lowering

For a `#[parallel]` function, the backend copies the parameters and function
locals into a generated context struct, then splits each direct range `for`
loop into chunks. It spawns up to `min(16, CPU count)` workers, each running a
generated `worker_N` function over a half-open chunk, and joins every spawned
thread before the loop completes.

The important limits are structural:

- only a direct range loop in the annotated function is parallelized;
- nested loops and loops inside other statements run serially;
- a value copy means scalar writes do not escape, while pointer/slice
  arguments still alias the caller's memory;
- there are no locks, reductions, ordering guarantees, or race detection.

This is enough for the tested scaling pattern, not a general parallel runtime.

### SIMD lowering

`SimdN<T>` is recognized syntactically and maps to `@Vector(N, T)`. The builtin
calls lower as follows:

| Source | Zig |
| ------ | --- |
| `Simd::splat(x)` | `@splat(x)` |
| `Simd::load(ptr, i, n)` | `ptr[i..][0..n].*` |
| `Simd::store(ptr, i, n, v)` | `ptr[i..][0..n].* = v` |
| `Simd::reduce_add(v)` | `@reduce(.Add, v)` |
| `Simd::reduce_mul(v)` | `@reduce(.Mul, v)` |
| `Simd::reduce_min(v)` | `@reduce(.Min, v)` |
| `Simd::reduce_max(v)` | `@reduce(.Max, v)` |

The length must be a literal in the type name, and there is no masking,
gather/scatter, or general vector inference.

### Honest boundaries

The tested surface is intentionally narrow: free functions, scalar parameters
and returns, `let`, assignment, `while`, direct range `for`, `return`, integer
casts, indexing, binary operations, saturating operations, arbitrary-width
integers, `#[parallel]` range loops, and the SIMD builtins. Structs, enums,
`if`, `match`, strings, `Vec`, `Option`, `Result`, and ordinary user-function
calls are not lowered. In particular, the emitter has no general call lowering;
the tested programs either use the SIMD builtins or avoid calls. Unsupported
constructs are outside the contract and are not guaranteed to be rejected with
a diagnostic, so they must not be presented as working features.

### Tests and lesson

`tests/test_zig_backend.py` skips when `zig` is unavailable and covers
saturating arithmetic, arbitrary widths, the fallback lowering, parallel
scaling, SIMD arithmetic, horizontal reductions, the runnable example, and
the CLI run/build paths.

**Lesson:** An alternative backend is useful as an experiment only when its
boundaries are explicit. Reusing the AST keeps the front end honest, while a
C-ABI wrapper, a narrow lowering subset, and a separate cache make it clear
that the Zig mode is not a drop-in replacement for the parity-tested backends.

## Experimental pillars — drawing the honesty line

The five opt-in pillars (`backends/hotpatch.py`, `compiler/evolution.py`,
`proofs/synthesis.py`, `debug/timetravel.py`, `runtime/transmute.py`) were
built as architectural foundations, not as claims that the impossible
guarantees are reachable. These boundaries drove the design:

- **Mid-instruction frame/stack rewriting.** CPython does not expose a portable
  way to replace `f_code` while a frame is executing between instructions, and
  a suspended PyO3 stack cannot be rewritten through a stable ABI.
  First-generation hot-patching therefore applies at quiescent points and
  preserves object identity; time travel is deterministic checkpoint/replay,
  not live rewind. The second-generation subsystem adds future-entry `__code__`
  swaps and PEP 667 fast-local migration at safe points, but still refuses
  mid-instruction `f_code` replacement.
- **Foreign executable-text patching.** Loaded `.so`/`.dylib` text is not
  patched. First-generation native hot-swapping goes through an atomic
  `NativeSymbolTable` indirection, which is ABI-safe and testable; foreign text
  patching is rejected with `E007`. The second-generation subsystem permits
  only owned GOT/PLT cells and process-owned jump sleds.
- **Natural language to proofs.** A controlled invariant grammar is parsed
  into symbolic conditions and checked with an i64 interval domain plus a
  polynomial normalizer. Candidates are enumerated from a finite grammar and
  accepted only when the obligation is proved. Interval overlap alone never
  counts as equality — that unsound rule was caught while testing `a + b`
  against `2 * a`.
- **Nanosecond deoptimisation.** The guard is a tuple comparison followed by
  the Python fallback. `DEOPT_COST_MODEL` records the real model; compilation
  stays off the critical path and in-flight calls keep their resolved
  callable.

The shared `runtime/diagnostics.py` maps pillar failures onto the public
`E001`–`E008` codes instead of adding a second error namespace. The full API
and boundary list live in `docs/experimental_pillars.md`.

## Quantum hot-patching — second-generation boundaries

`runtime/hotpatch` is a new opt-in subsystem, not a replacement for
`backends/hotpatch.py`. It implements real primitives that the first
generation only exposed at quiescent points:

- GOT/PLT cells are swapped with one aligned atomic word after temporarily
  widening the page, and owned `MAP_JIT` pages accept AArch64/x86-64 jump
  sleds. Foreign `__TEXT` is still refused with `E007`.
- Future entries of a function get the new `__code__`; live frames keep their
  captured code and have fast locals migrated through PEP 667. A
  mid-instruction `f_code` rewrite remains impossible and is refused.
- A fresh selector or `mio::Poll` adopts the old interest registry while the
  sockets stay open, so queued datagrams and connections are not lost.
- RCU is cooperative user-space epoch reclamation, not a kernel RCU syscall;
  a reader that never leaves its guard produces an `E008` timeout.
- The journal captures attribute/buffer before-images and replays them in
  reverse order. It does not claim OS page-level copy-on-write without
  `fork`; `deep=True` is the explicit container-isolation mode.

The Rust/PyO3 crate in `runtime/hotpatch/native` mirrors these mechanisms with
`unsafe` Mach/Mach-O, `libc`, and `mio` code. Native failures render matching
`error[E007]` / `error[E008]` text with character and byte labels in
`PyRuntimeError`; they do not raise the Python `HotpatchError` class. Details and
build/test commands are in `docs/quantum_hotpatch.md`.

## Doc sync — `if let` expression-position limit

> **Note (superseded):** This entry records an earlier README wording
> fix. The subsequent "Parser/translator/codegen — `if let` as a tail
> expression" entry changed the behavior: `if let` is now supported as a
> tail expression in both backends, not just documented as such.

**Symptom:** README said "`if let` is supported as a statement, not as an
expression", but `if let` works as the tail expression of `main()` in both
backends. The GUIDE.md example uses exactly this form.

**Cause:** The parser supports `if let` only at the final expression
position of a block. It rejects `if let` as a sub-expression inside a
`let` binding or a function argument. README's wording conflated these two
"expression positions".

**Fix:** README now says "supported as a statement and as the final
expression of a block, but not as a sub-expression inside a `let` binding
or a function argument". GUIDE adds a three-line note after the example.

**Lesson:** "Expression position" is not a single concept. Parser support
must be described by concrete syntactic contexts (statement / tail
expression / sub-expression), not by a statement-vs-expression dichotomy.

## Priority features — one lowering path, honest boundaries

**Symptom:** The spec, README, and GUIDE still said `vec![...]` and
`String::from(...)` were parsed but not lowered, `if let` worked only at a
block tail, the entry API lacked `or_default()`, `#[terminates]` reported the
function header rather than the offending recursive call, and the CLI/LSP
had no fix hints or diagnostic publication.

**Cause:** The front end and the two backends had accumulated separate,
partially overlapping paths for the same syntax. `vec!` was left as a token
stream; `String::from` produced a doubled `String::from(String::from(...))`
in generated Rust; `if let` lowering only handled a `Some` pattern at a tail
position; the `std:fs` host seam had no shared arity table; and the
diagnostic payload was built independently by each tool.

**Fix:** `vec![...]` now lowers in the parser into the existing `ArrayExpr`
and `RepeatArray` nodes so both backends share one path. `String::from`
lowers to a single `String::from` in Rust and the equivalent Python call.
`Option`/`Result::unwrap_or_else` are lazy in both backends. `std:fs` is a
pure `.poly` wrapper over a trusted-only host seam with a shared `E003`
arity check and span. Expression-position `if let` uses the shared pattern
machinery for `Some`/`None`/`Ok`/`Err`. Entry `or_default()` and a slot
handling fix for `or_insert_with_key` were added. The termination checker
accumulates lower-bound guards per call site, resets them inside closures
and nested functions, and reports `E002` on the offending call. `FixHint`
and span/range helpers are shared by the CLI JSON and LSP
`publishDiagnostics`. SPEC 5.4, 7.2.x, 8.11, 9.2.3, 10.x, and 11.21 plus
README, GUIDE, and CHANGELOG were updated together.

**Lesson:** When a feature is implemented in a shared front-end node, the
docs should describe that one path rather than backend-specific workarounds.
Where a real difference remains — native `Err` payloads are `PyErr`, LSP
positions are character-based, only local fix edits are safe — record it as
an explicit limitation instead of implying parity.

## 100 framework functions — registry over scattered entry points

**Symptom:** The 100-function request numbered Frame 8 as 71–80 but listed
only 72–80, and spelled function 4 `parse_ Pratt_expr_with_precedence` with an
embedded space. There was also no single place to discover or invoke the
requested functions, and each subsystem had its own entry-point conventions.

**Cause:** The existing `runtime.capabilities` registry covers a different
100-function pillar directive, so it could not be reused for the compiler,
IR, backend, diagnostics, CI, and documentation functions in this request.
Without a canonical mapping, callers would depend on module paths instead of
stable numbers and names.

**Fix:** Added `framework_functions` with a 1–100 registry, frame titles,
`get_function`, `invoke`, `iter_functions`, and `validate_registry`. Each frame
lives in its own module (`compiler/frontend`, `compiler/types`, `compiler/ir`,
`backends/python`, `backends/rust`, `runtime/hotpatch`, `runtime/concurrency`,
`diagnostics`, `tools/build_ci`, `docs`, `tests/regression_harness`) with
dedicated tests. Function 4 was normalized to `parse_pratt_expr_with_precedence`;
slot 71 was filled with a real `diag_create_diagnostic_context` constructor so
all ten frames have ten functions without renaming any supplied entry.

**Lesson:** A numeric contract is only useful if it is validated. The registry
test asserts contiguous numbering, unique names, and importable callables, so
a missing or duplicated implementation fails as a normal test rather than as
an integration surprise. Platform-sensitive functions (GIL, MAP_JIT, PEP 667,
raw-address TOCTOU) return structured models and report their boundaries
instead of claiming privileged behaviour.

## Hard frames and three-way parity — specialization without silent drift

**Symptom:** WASM supported only scalar `i64`/`bool` programs, so nine of the
twelve deterministic parity cases were honest skips. Diagnostic wording also
risked drifting between backends, and scalar locals were briefly substituted
with their initializer constants during aggregate lowering, which broke loops.

**Cause:** The WAT emitter is a scalar stack machine, while the parity corpus
uses structs, recursive enums, nested vectors, bounded generics and shared
diagnostics. Lowering aggregates at runtime would have required a second linear
memory compiler; lowering every scalar binding as a constant would have erased
mutation. Diagnostics needed to reuse the existing typed error classes rather
than be reworded in the WASM backend.

**Fix:** `wasm_preflight_validate` runs the shared typed checks before lowering;
`lower_wasm_aggregates` monomorphizes generics and specializes only compile-time
aggregate shapes, keeping scalar bindings as real WASM locals. Genuine dynamic
aggregate ABIs raise structured `E003` and become explicit boundary skips. The
parity harness now runs all 12 cases on all three backends for seeds `1`, `42`,
`9999`, and `2026` with zero skips; a synthetic unsupported case still verifies
the skip path. The `hard-frames-parity` gate stage wires the frame suites and
per-seed checks with an injectable runner, so unit tests never compile native
code.

**Lesson:** Deterministic parity is strongest when boundary narrowing is
explicit and shared diagnostics are reused. Compile-time specialization can
widen a backend's surface without duplicating its runtime, but scalar mutation
must stay in the emitted program.

## Expansion batch — close the loop, then widen it

**Symptom:** The first verification layer proved the tools worked but left
honest gaps: one diagnostic template was skipped natively, mismatch artifacts
were full generated programs rather than minimal reproducers, hot-patch
telemetry depended on callers remembering to emit events, the gate did not cover
formatting/docs/metadata/links/benchmarks, and distribution and third-party
surfaces were only described in conversation.

**Cause:** Each gap sat at a different seam. Native E003 needed a diagnostic
both backends already share, so the unknown-macro template was replaced with a
host-call arity error. Shrinking needed a bounded compare function under the
existing artifact writer. Hot-patch events needed a dependency-free bus in
`runtime/hotpatch` so `api.telemetry` could subscribe without an import cycle.
Gate breadth needed the same injected-runner pattern as the original stages.
CI and native packaging needed configuration that stays honest about what is
executed locally versus on GitHub Actions.

**Fix:** Expanded the fuzzer corpus and added bounded shrinking; subscribed
telemetry to real RCU/journal/frame events; added baseline save/compare and two
new counters; appended five gate stages and optional parallel seeds; added
release-gate and maturin wheel workflows with SBOM and release-only signing;
and documented the third-party audit scope. All new state stays in temp/cache
roots or the gitignored `.artifacts/` directory.

**Lesson:** A verification system matures when it stops relying on manual
discipline: events are captured at the source, reproducers are minimized, gates
cover the whole release surface, and external scope decisions are written down
rather than implied.

## Verification, telemetry, and release readiness — isolated by construction

**Symptom:** Comparing the two backends by hand only found mismatches that a
developer happened to run, and "all checks pass" meant remembering eight
separate commands. Packaging looked healthy in the source tree but the built
wheel omitted several modules that the 100-function registry imports, and
telemetry data had no place to surface in the CLI or visualizer.

**Cause:** There was no deterministic program generator with a stable seed, no
single ordered gate that reused the FRAME 9 verifiers, and the setuptools
package list predated the new framework packages. `tests/` is intentionally
absent from wheels, but the registry pointed functions 94–100 at it, so a fresh
install could not resolve all 100 callables. Telemetry helpers produced data
only when a caller happened to ask for it.

**Fix:** Added a template-based fuzzer whose per-case RNG derives from
`(seed, index)`, a gate that runs checks in a documented order and aggregates
them with `ci_generate_release_gate_report`, and a session telemetry collector
wired into the CLI and visualizer. Moved FRAME 10 harness implementations to
the installable `regression.harness` package and kept the old test import as a
re-export. Added `diagnostics`, `docs`, `framework_functions`, and
`tools.build_ci` to the wheel/sdist package list, plus Cargo package metadata
and cache-isolation tests.

**Lesson:** A verification story is only as strong as its isolation. Fuzzer
artifacts live under the gitignored `.artifacts/` directory and are written
only on mismatch; cargo and Python caches get scope-derived directories outside
the workspace; telemetry payloads are redacted before serialization. Privileged
mechanisms remain labelled as models or refusals — MAP_JIT owns pages only,
PEP 667 covers future entries, and raw-address checks do not remove TOCTOU.

## N1 complete

Support for free functions, primitive types, vectors, structs with `impl`, and conditional expressions and statements was added in N1.

### Bug 1

**Symptom:** Native code generation failed for `format!` calls whose first argument was not emitted as a bare string literal, such as a `String::from(...)` expression.

**Cause:** The format-string handling path expected a literal and did not distinguish that required form from other expressions.

**Fix:** The `_format_str` helper was added to handle the supported literal format-string form explicitly.

**Lesson:** Special syntax should be validated and handled at the boundary where its constraints are known.

### Bug 2

**Symptom:** An expression such as `xs { total = ... }` could be parsed as a struct literal.

**Cause:** `_looks_like_struct_literal` inspected too few tokens after the path and treated a following block as a struct literal without confirming its contents.

**Fix:** Struct-literal recognition now requires the next token to be `:`, `,`, `}`, `..`, or empty.

**Lesson:** Ambiguous syntax should be disambiguated using the minimum structural evidence required by the grammar.

### Status after N1

- Free functions and `i64`, `f64`, `bool`, and `String` support completed.
- `Vec<T>`, structs with `impl`, and `if`/`else` support completed.
- **13 tests passed.**

## N2a complete

Native support for `while`, `loop`, and `match` was added.

### Bug 1

**Symptom:** Parameters intended to be mutable inside generated Rust functions were not mutable.

**Cause:** Rust parameters are immutable by default, while the generated function signature did not account for the parameter pattern's mutability.

**Fix:** `param_to_rust` now emits `mut` unless the pattern is already `mut`.

**Lesson:** Generated code must preserve the source language's mutability intent while also satisfying the target language's defaults.

### Bug 2

**Symptom:** Vector length and indexing expressions could use incompatible integer types in generated Rust.

**Cause:** `Vec::len()` returns `usize`, while the generated expression used `i64` for the length and index.

**Fix:** Generated length expressions use `(recv.len() as i64)`, and generated indexes use `recv[(idx) as usize]`.

**Lesson:** Target-language type differences should be handled explicitly at code-generation boundaries.

### Bug 3

**Symptom:** Block-bodied `match` arms without a trailing comma were rejected.

**Cause:** The parser required a comma after every arm, although Rust permits omitting it after a block body.

**Fix:** `parse_match` now accepts a missing comma when an arm has a block body.

**Lesson:** Parsers should model grammar variations according to syntactic context rather than applying one separator rule universally.

### Bug 4

**Symptom:** Parsing a `match` expression did not consume its opening brace.

**Cause:** The opening brace was not explicitly consumed by `parse_match`.

**Fix:** `self.expect(TokenType.LBRACE)` was added at the start of match-body parsing.

**Lesson:** Delimiters should be consumed and validated at the grammar production that owns them.

### Bug 5

**Symptom:** A block-bodied `match` arm could not be used where an expression was expected.

**Cause:** The generated arm body was not represented as a Rust block expression.

**Fix:** Block-bodied arms are now wrapped in `{ ... }`.

**Lesson:** Code generation should preserve the syntactic category required by the surrounding expression.

### Status after N2a

- Native `while`, `loop`, and `match` support completed.
- Mutability, integer casts, match separators, delimiters, and block-expression handling corrected.
- **22 tests passed.**

## N2b complete

Native vector methods `push`, `pop`, and `len`, along with indexing, were added.

### Bug 1

**Symptom:** Generated Rust bindings could trigger unused-mutability warnings for bindings that were not reassigned.

**Cause:** Mutability requirements were not inferred per binding, while mutable bindings were needed for supported assignment behavior.

**Fix:** `generate_stmt` emits `let mut` for every binding, and the generated crate includes `#![allow(unused_mut, ...)]`.

**Lesson:** When exact analysis is not available, a consistent conservative code-generation policy can be used if the resulting diagnostics are explicitly controlled.

### Bug 2

**Symptom:** Vector `pop` results and `Some(x)` / `None` patterns needed special handling in generated native code.

**Cause:** `Vec::pop()` returns `Option<T>`, and pattern emission could otherwise transform those variant patterns incorrectly.

**Fix:** PyO3's existing `Option<T>` support is used, and `pattern_to_rust` emits `Some(x)` and `None` verbatim.

**Lesson:** Existing target-language and binding-library support should be reused instead of duplicating representation logic.

### Status after N2b

- Native `Vec` methods `push`, `pop`, and `len`, plus indexing, completed.
- Mutable bindings and `Option<T>` pattern handling corrected.
- **30 tests passed.**

## N2d complete

Native test compilation was consolidated, build caching was improved, and Rust compiler errors were given a structured representation. All native test sources are collected from `SOURCES` dictionaries in `tests/test_native_*.py`, merged, and compiled once per pytest session. `conftest.py` invokes `compile_sources(sources)` from `pytest_collection_modifyitems`; `tools/compile_native.py` uses the same flow for CI pre-builds.

A SHA-256 digest of the merged source is used as the cache key. The shared cache path is `~/.cache/polyglot-native/<hash>/`. The existing `target/` directory is retained for incremental builds; only `Cargo.toml`, `.cargo/config.toml`, and `src/lib.rs` are rewritten. Native test build time was reduced from approximately 214 seconds to 0.15 seconds on a cache hit.

### Bug 1

**Symptom:** Loading the built macOS dynamic library under a filename-derived module name caused Python to look for `PyInit_libpolyglot_native` rather than the generated `PyInit_polyglot_native` symbol.

**Cause:** The dynamic-library filename prefix and the PyO3 module initialization name differ.

**Fix:** The library is loaded with `ExtensionFileLoader(mod_name="polyglot_native")`.

**Lesson:** Extension loaders and generated module symbols must agree on one canonical module name, independent of platform-specific filenames.

### Bug 2

**Symptom:** Classes created by the Python backend could fail during `@dataclass` processing because their module could not be resolved.

**Cause:** The generated namespace's module name had not been registered in `sys.modules` before dataclass processing.

**Fix:** `Translator.compile_rust` registers the namespace as `sys.modules["polyglot"]`.

**Lesson:** Dynamically generated objects may depend on normal module-registration conventions used by runtime libraries.

### Bug 3

**Symptom:** Native compiler failures were difficult to connect to structured diagnostics.

**Cause:** Cargo's standard error was exposed without parsing its available source location and error-code fields.

**Fix:** `RustCompileError` parses `error_line`, `error_col`, and `error_code`, and provides `pretty()`.

**Lesson:** Errors from external toolchains should be normalized at the integration boundary so callers can consume consistent diagnostics.

### Bug 4

**Symptom:** Native compilation could be invoked without an explicit trust decision.

**Cause:** Backend selection did not enforce the project's default-deny trust policy.

**Fix:** `UntrustedCompileError` and `Backend._check_trust()` enforce the trust gate. `get_backend(name)` reads `POLYGLOT_TRUSTED`, which defaults to `"0"`; `trusted=False` is the default, and tests opt in with `trusted=True`.

**Lesson:** Risky execution paths should require explicit opt-in, while keeping the scope of that gate clearly documented.

### Bug 5

**Symptom:** Methods without a `self` parameter, such as `fn new(...) -> Point`, could not be called as associated constructors through the generated Python class.

**Cause:** Methods without a receiver were not emitted as static methods, and `Path` expressions were not translated into attribute chains.

**Fix:** Methods without `self` are emitted as `@staticmethod`; `Point::new(x, y)` is translated to `Point.new(x, y)` through `ast.Attribute` chains in `translate_expr`.

**Lesson:** Cross-language APIs should preserve receiver and qualification semantics explicitly in both code generation and expression translation.

## N2c batch 1

The native code generator already emits `#[pyclass]` and a module registration call for every struct declaration. A native integration test now defines two independent structs with constructors and verifies that both classes can be instantiated from Python. No code-generation change was needed.

- Covered by `tests/test_native_features.py::test_native_register_multiple_pyclasses`.
- `pytest -q`: 134 passed, 8 skipped.

## N2c batch 2

A shared stable dependency ordering now emits a referenced inner struct before its containing struct in both backends. Native and Python tests declare `Outer` before `Inner` and verify that an `Outer` instance contains a usable `Inner` instance.

- Covered by `tests/test_native_features.py::test_native_struct_field_of_struct` and `tests/test_point.py::test_python_struct_field_of_later_struct`.
- `pytest -q`: 136 passed, 8 skipped.

## N2c batch 3

Simple enums containing only unit variants are now emitted as PyO3 classes and registered with the module. Python backend variants retain the standard `Enum` representation, accessed as `Choice.A` and `Choice.B`; native variants are class attributes on the PyO3 enum class. Payload enums remain unchanged.

- Covered by `tests/test_native_features.py::test_native_unit_enum_variants` and `tests/test_point.py::test_python_unit_enum_variant_representation`.
- `pytest -q`: 138 passed, 8 skipped.

## N2c batch 4

The Python backend now represents payload enum variants as callable class attributes that produce tagged tuples, allowing `Maybe::Some(value)` and payload-pattern matching while preserving unit-variant matching. PyO3 0.26 safely exposes only the unit-enum form used here; payload enums stay internal to generated Rust and are not exported. The native exposure test is explicitly skipped with that limitation.

- Covered by `tests/test_point.py::test_python_payload_enum_representation`.
- Native limitation: `tests/test_native_features.py::test_native_payload_enum_is_exposed`.
- `pytest -q`: 139 passed, 9 skipped.

## N2c batch 5

`impl` blocks on unit enums now contribute methods to the Python enum class and are emitted as `#[pymethods] impl` blocks for native PyO3 enums. The parity tests call the method through variants in both backends. Payload enum methods remain Python-only because payload enums are not exposed as native classes.

- Covered by `tests/test_native_features.py::test_native_unit_enum_variants` and `tests/test_point.py::test_python_unit_enum_variant_representation`.
- `pytest -q`: 139 passed, 9 skipped.

## N2c batch 6

Structs with `Vec<i64>` fields are constructible from Python in both backends. PyO3 converts Python lists at the constructor boundary, and the exposed field reads back as a Python list.

- Covered by `tests/test_native_features.py::test_native_struct_with_vec_field` and `tests/test_point.py::test_python_struct_with_vec_field`.
- `pytest -q`: 141 passed, 9 skipped.

## N2c batch 7

Struct methods returning `Self` are supported by returning a cloned pyclass instance in native Rust and the cloned dataclass value in Python. Both tests verify that the returned object has equivalent fields but is not the original instance.

- Covered by `tests/test_native_features.py::test_native_struct_method_returns_self` and `tests/test_point.py::test_point_method_returns_self`.
- Python translation uses shallow `copy.copy` for Rust's `.clone()` method.
- `pytest -q`: 143 passed, 9 skipped.

## N2c batch 8

Generic struct declarations are erased to a concrete native pyclass, with each declared type parameter mapped to `i64`; the Python backend maps the corresponding field and method annotations to `int`. This is a deliberate native limitation: generic arguments are not runtime-specialized and all type parameters default to `i64`.

- Covered by `tests/test_native_features.py::test_native_generic_struct_defaults_to_i64` and `tests/test_point.py::test_python_generic_struct_defaults_type_parameter_to_int`.
- `pytest -q`: 145 passed, 9 skipped.

## N2c batch 9

The native code generator groups `impl` blocks by target and emits one Rust `impl` and one `#[pymethods]` block per class, preventing duplicate PyO3 registration scaffolding. The Python translator already combines methods from all impl blocks into the class body. Both backends now test methods defined in separate blocks.

- Covered by `tests/test_native_features.py::test_native_multiple_impl_blocks` and `tests/test_point.py::test_point_methods_across_impl_blocks`.
- `pytest -q`: 147 passed, 9 skipped.

## N2c batch 10

A combined regression program declares a struct, unit enum, and `impl` blocks for both. The native backend registers both classes and their methods; the Python backend provides matching behavior.

- Covered by `tests/test_native_features.py::test_native_struct_enum_impl_regression` and `tests/test_point.py::test_python_struct_enum_impl_program_regression`.
- `pytest -q`: 149 passed, 9 skipped.

## N2d batch 11

`RustCompileError` is now a dataclass carrying message, Rust and source locations, raw stderr, generated source, and error code. Cargo output parsing extracts `error[...]` and `--> src/lib.rs:LINE:COL`, while compatibility properties preserve `error_line`, `error_col`, and `rust_message`.

- Added direct parser tests in `tests/test_rust_compile_error.py`.
- `pytest -q`: 151 passed, 9 skipped.

## N2d batch 12

`RustCodegen` now exposes a one-based `line_map` from generated Rust line numbers to original `(line, col)` positions. `set_origin` records the current AST node, and `emit` associates generated lines with that origin. Item, struct, enum, impl, function, and statement generation establish origins.

- Covered by `tests/test_rust_compile_error.py::test_rust_codegen_records_source_origin_for_emitted_lines`.
- `pytest -q`: 152 passed, 9 skipped.

## N2d batch 13

The `RustCodegen` instance is retained through compilation, and its line map is passed into the Cargo build error parser. Rust error locations now populate `source_line` and `source_col` when an origin is available; linker errors and unmapped generated lines retain `None`.

- Covered by `tests/test_rust_compile_error.py::test_cargo_error_maps_rust_line_to_source_origin`.
- `pytest -q`: 153 passed, 9 skipped.

## N2d batch 14

Source line text is now retained from lexer tokens through `Program` and code generation. The structured compiler error receives the original line text and `pretty()` prints both the original Polyglot line/location and the offending generated Rust context. Token and Program additions are optional, preserving existing construction call sites.

- Covered by `tests/test_rust_compile_error.py::test_pretty_includes_original_and_generated_lines`.
- `pytest -q`: 154 passed, 9 skipped.

## N2d batch 15

Four native compiler errors are now exercised end to end: a return-type mismatch, assignment to an immutable local, a non-exhaustive match, and an unresolved constant pattern. The code generator now preserves local binding mutability instead of marking every binding mutable. Existing Vec mutation fixtures were updated to use `let mut`. Cargo diagnostic location parsing now selects the location following the first error header rather than a preceding warning.

- Covered by the parametrized `tests/test_rust_compile_error.py::test_native_errors_map_back_to_polyglot_source`.
- Unresolved-constant diagnostics in inline match expressions currently map to the enclosing match line.
- `pytest -q`: 158 passed, 9 skipped.

## N2d batch 16

`RustCompileError` now has a warnings list populated from Cargo warning headers when an error is also present. The build path continues to raise only when Cargo exits unsuccessfully; a warning-only successful result is explicitly tested as non-exceptional.

- Covered by `tests/test_rust_compile_error.py::test_rust_compile_error_captures_warnings_without_replacing_error` and `test_warning_only_cargo_result_does_not_raise`.
- `pytest -q`: 160 passed, 9 skipped.

## N2d batch 17

Only the first Cargo error is promoted into the structured `RustCompileError` fields. The complete stderr remains in `raw_stderr`, retaining additional distinct diagnostics for callers and reports.

- Covered by `tests/test_rust_compile_error.py::test_rust_compile_error_keeps_later_errors_in_raw_stderr`.
- `pytest -q`: 161 passed, 9 skipped.

## N2d batch 18

Linker-style errors without a `src/lib.rs` location remain valid structured errors with message and raw stderr; source and Rust line/column fields stay unset rather than fabricating a location.

- Covered by `tests/test_rust_compile_error.py::test_rust_compile_error_without_source_location`.
- `pytest -q`: 161 passed, 9 skipped.

## N2d batch 19

Identical Cargo error blocks are removed from retained raw stderr while distinct later errors remain available. The first error continues to populate the primary structured fields.

- Covered by `tests/test_rust_compile_error.py::test_rust_compile_error_deduplicates_identical_diagnostics`.
- `pytest -q`: 162 passed, 9 skipped.

## N2d batch 20

The full existing suite was rerun against the structured error type. `RustCompileError` remains a `RuntimeError` subclass, and compatibility aliases for `error_line`, `error_col`, and `rust_message` are verified.

- Covered by `tests/test_rust_compile_error.py::test_rust_compile_error_preserves_runtime_error_compatibility`.
- `pytest -q`: 163 passed, 9 skipped.

### Status after N2d

- Native test sources are merged and compiled once per pytest session, with the same build flow available for CI pre-builds.
- Content-addressed caching retains Cargo's `target/` artifacts for incremental builds.
- Structured Rust compiler errors and readable formatting are available.
- Dynamic-library loading, dataclass module registration, trust checking, and associated-method translation corrected.
- **30 tests passed; cache-hit build time was approximately 0.15 seconds, down from approximately 214 seconds.**

## N3 batch 21

Iteration over `Vec<String>` and `Vec<(i64, i64)>` is verified in both backends. Python `for` translation now supports tuple destructuring patterns in addition to identifier targets, matching Rust's loop binding behavior for pair elements.

- Covered by `tests/test_native_n3.py::test_native_iter_vec_string`, `test_native_iter_vec_tuple`, and `test_python_iter_vec_parity`.
- `pytest -q`: 167 passed, 9 skipped.

## N3 batch 22

`Vec::contains` now emits Rust's reference-taking `contains(&value)` call. The Python backend lowers the same method to a membership test, with native and Python cases covering present and absent values.

- Covered by `tests/test_native_n3.py::test_native_vec_contains` and `test_python_vec_contains_parity`.
- `pytest -q`: 169 passed, 9 skipped.

## N3 batch 23

`Vec::sort` now works through the existing method path. `sort_by` supports both native Rust Ordering closures and the requested numeric-subtraction shorthand, which is lowered to `.cmp()` for Rust and `functools.cmp_to_key` for Python.

- Covered by `tests/test_native_n3.py::test_native_vec_sort_and_sort_by` and `test_python_vec_sort_parity`.
- Closure parsing now treats unparenthesized closure parameters as pattern atoms so the closing pipe is not consumed as an or-pattern operator.
- `pytest -q`: 172 passed, 9 skipped.

## N3 batch 24

The `Vec.map` shorthand is supported in both backends. Native code generation consumes the vector, maps the closure, and collects a `Vec`; Python translation emits a list comprehension. The supported closure shape is one identifier parameter.

- Covered by `tests/test_native_n3.py::test_native_vec_map` and `test_python_vec_map_parity`.
- `pytest -q`: 174 passed, 9 skipped.

## N3 batch 25

The `Vec.filter` shorthand is supported in both backends. Native code uses `into_iter().filter(...).collect::<Vec<_>>()`; Python emits a filtering list comprehension. One-parameter identifier closures are supported.

- Covered by `tests/test_native_n3.py::test_native_vec_filter` and `test_python_vec_filter_parity`.
- `pytest -q`: 176 passed, 9 skipped.

## N3 batch 26

The `Vec.fold(initial, closure)` shorthand is supported in both backends. Native code lowers it to `into_iter().fold(...)`, and Python calls `functools.reduce` with the same initial value and accumulator argument order.

- Covered by `tests/test_native_n3.py::test_native_vec_fold` and `test_python_vec_fold_parity`.
- `pytest -q`: 178 passed, 9 skipped.

## N3 batch 27

Vector range indexing is supported as `&values[start..end]`. Native code returns an owned vector copy to cross the Python extension boundary; Python uses a list slice. The returned values match the requested half-open slice.

- Covered by `tests/test_native_n3.py::test_native_vec_slice` and `test_python_vec_slice_parity`.
- `pytest -q`: 180 passed, 9 skipped.

## N3 batch 28

Vector concatenation is supported through `extend` in both backends. Native code uses `Vec::extend`, and Python calls `list.extend`; direct `Vec + Vec` remains unsupported because Rust does not define that operator for vectors.

- Covered by `tests/test_native_n3.py::test_native_vec_extend` and `test_python_vec_extend_parity`.
- `pytest -q`: 182 passed, 9 skipped.

## N3 batch 29

`Vec.insert`, `remove`, `retain`, and `dedup` are supported in both backends. Native index arguments are cast to `usize`; Python `remove` is translated to `pop(index)`, and runtime helpers preserve in-place `retain` and adjacent-only `dedup` semantics.

- Covered by `tests/test_native_n3.py::test_native_vec_insert_remove_retain_dedup` and `test_python_vec_mutation_parity`.
- `pytest -q`: 187 passed, 9 skipped.

## N3 batch 30

`Vec.windows(size)` and `chunks(size)` now return `Vec<Vec<i64>>` natively and lists of lists in Python. Native slices are copied into owned vectors for PyO3 conversion. Python raises `ValueError` for nonpositive sizes, matching the native operation's invalid-size failure rather than returning misleading empty output.

- Covered by `tests/test_native_n3.py::test_native_vec_windows_and_chunks` and `test_python_vec_windows_and_chunks_parity`.
- `pytest -q`: 190 passed, 9 skipped.

## N4 batch 31

String byte length, Unicode character iteration, and UTF-8 byte iteration are supported. Python's `.len()` lowering now counts UTF-8 bytes for strings while preserving normal `len()` behavior for vectors and other containers.

- Covered by `tests/test_native_n4.py::test_native_string_len_chars_bytes` and `test_python_string_len_chars_bytes_parity`.
- Python `.bytes()` matches PyO3's `Vec<u8>` conversion by returning a `bytes` object.
- `pytest -q`: 194 passed, 9 skipped.

## N4 batch 32

String splitting returns `Vec<String>`/Python lists, and vector joining uses a string separator and returns a string in both backends.

- Covered by `tests/test_native_n4.py::test_native_string_split_join` and `test_python_string_split_join_parity`.
- `pytest -q`: 197 passed, 9 skipped.

## N4 batch 33

String replacement, trimming, prefix checks, and suffix checks are available across both backends. Native string references are passed to Rust's `&str` APIs, and Rust's borrowed trim result is converted to an owned `String` for the Python boundary.

- Covered by `tests/test_native_n4.py::test_native_string_replace_trim_prefix_suffix` and `test_python_string_replace_trim_prefix_suffix_parity`.
- `pytest -q`: 202 passed, 9 skipped.

## N4 batch 34

Unicode-aware uppercase and lowercase conversions are supported. Native `to_uppercase`/`to_lowercase` and Python `upper`/`lower` are tested with a sharp-s case whose uppercase expands to two characters.

- Covered by `tests/test_native_n4.py::test_native_string_case_conversion` and `test_python_string_case_conversion_parity`.
- `pytest -q`: 205 passed, 9 skipped.

## N4 batch 35

The parser now accepts turbofish type arguments on method calls without changing existing `MethodCall` construction. `.parse::<i64>()` lowers to Rust's typed parse with `unwrap()` and Python's `int()`. Invalid-input error behavior is backend-specific; successful parsing is verified.

- Covered by `tests/test_native_n4.py::test_native_string_parse_i64` and `test_python_string_parse_i64_parity`.
- `pytest -q`: 207 passed, 9 skipped.

## N4 batch 36

`format!` with multiple positional arguments is verified in both backends. Named format arguments are not added in this batch because the current macro parser represents them as assignment expressions rather than format-specific arguments.

- Covered by `tests/test_native_n4.py::test_native_format_multiple_arguments` and `test_python_format_multiple_arguments_parity`.
- `pytest -q`: 209 passed, 9 skipped.

## N4 batch 37

`write!` into a mutable `String` is supported for identifier targets and positional formatting arguments. Native generation brings `std::fmt::Write` into scope and unwraps the infallible String write result; Python translates the macro statement into string concatenation.

- Covered by `tests/test_native_n4.py::test_native_write_macro_into_string` and `test_python_write_macro_into_string_parity`.
- A generated `&mut` reference originally lacked required spacing; native write tests now cover the corrected syntax.
- `pytest -q`: 211 passed, 9 skipped.

## N4 batch 38

String `+` concatenation is recognized by native code generation for expressions with known string parameters, string literals, or string-returning methods, and is emitted with `format!` to avoid Rust's `String + &str` ownership requirements. Python retains native string `+`.

- Covered by `tests/test_native_n4.py::test_native_string_concatenation` and `test_python_string_concatenation_parity`.
- `pytest -q`: 213 passed, 9 skipped.

## N4 batch 39

String range slicing uses UTF-8 byte offsets in both backends. Native code returns an owned `String`; Python slices encoded bytes and decodes the result, so invalid UTF-8 boundaries raise instead of silently changing indexing semantics.

- Covered by `tests/test_native_n4.py::test_native_string_slice_uses_utf8_byte_offsets` and `test_python_string_slice_uses_utf8_byte_offsets`.
- `pytest -q`: 215 passed, 9 skipped.

## N4 batch 40

String equality and ordering use Rust's native `String` comparison and Python's lexicographic string comparison. Both backends verify less-than behavior for ASCII strings.

- Covered by `tests/test_native_n4.py::test_native_string_comparison_and_ordering` and `test_python_string_comparison_and_ordering_parity`.
- Validation is recorded after the batch test run.

## Security

`trusted=False` is not a sandbox; it is a speed bump. Operating-system-level isolation, such as a container, seccomp, and disabled network access, is required for untrusted input. The native cache directory is created with mode `0o700`. `pyo3 = "0.26"` is pinned in `Cargo.toml`.

Three isolation levels are provided through `api/`:

- **A:** In-process queue.
- **B:** Subprocess.
- **C:** Docker with `--network=none --read-only`.

HTTP requests are handled with isolation level B by default. An `X-Trusted-Token` must be provided when `trusted=true` is set.

## N2a pattern expansion — batch 1

The existing pattern AST nodes were wired through parsing, native Rust code generation, and Python match translation. Batch 1 covers twenty direct match-pattern forms:

1. Or-patterns.
2. Exclusive literal ranges.
3. Inclusive literal ranges.
4. Tuple patterns.
5. Nested tuple patterns.
6. Unit tuple patterns.
7. Single-element tuple patterns.
8. Struct patterns with explicit fields.
9. Struct patterns with shorthand fields.
10. Struct patterns with a rest pattern.
11. `@` binding patterns.
12. Ranges without a lower bound.
13. Ranges without an upper bound.
14. Negative literal ranges.
15. Or-patterns containing ranges.
16. Tuple patterns with identifier bindings.
17. Nested tuple binding patterns.
18. Struct field patterns with nested bindings.
19. Reference patterns with literal subpatterns.
20. Reference patterns with identifier bindings.

Single-element tuple types now accept a trailing comma and are emitted with the required Rust tuple comma. Negative literal bounds are emitted without parentheses, as required by Rust range-pattern syntax. Python match translation now handles tuple and struct tests, range and or-pattern tests, references, bindings, and bound-variable assignments.

The native test cases are stored in `tests/test_native_n2a_patterns.py` under `SOURCES` and compiled together with the existing native test sources.

### Tests in batch 1

- Feature 1: `test_pattern_or`
- Feature 2: `test_pattern_range_exclusive`
- Feature 3: `test_pattern_range_inclusive`
- Feature 4: `test_pattern_tuple`
- Feature 5: `test_pattern_nested_tuple`
- Feature 6: `test_pattern_unit_tuple`
- Feature 7: `test_pattern_single_tuple`
- Feature 8: `test_pattern_struct_explicit`
- Feature 9: `test_pattern_struct_shorthand`
- Feature 10: `test_pattern_struct_rest`
- Feature 11: `test_pattern_binding`
- Feature 12: `test_pattern_range_open_start`
- Feature 13: `test_pattern_range_open_end`
- Feature 14: `test_pattern_range_negative`
- Feature 15: `test_pattern_or_range`
- Feature 16: `test_pattern_tuple_binding`
- Feature 17: `test_pattern_nested_binding`
- Feature 18: `test_pattern_struct_nested`
- Feature 19: `test_pattern_ref_literal`
- Feature 20: `test_pattern_ref_binding`
- Cross-backend parity: `test_python_backend_pattern_parity`

## N2a pattern batch 2

`PatSlice` and `PatRest` were added to the AST and wired through the parser, Rust code generator, and Python match translator. Slice patterns support fixed-length matching, a single rest marker in any position, and `name @ ..` bindings. Native matching converts a vector scrutinee to a slice, while Python matching validates the sequence type and length before testing elements. A single-element parenthesized pattern is now treated as grouping unless a trailing comma makes it a tuple.

Native support is validated for direct vector slices, slices nested in tuples, range/ref/or patterns within slices, guards, and rest bindings. Struct-field and nested-slice combinations are covered by Python-backend tests but remain unsupported by native codegen where they would require matching a `Vec` as a slice within a Rust pattern. A tuple-style enum payload slice is skipped until payload-carrying enum values are represented by the Python runtime.

### Tests in batch 2

- Feature 21: `test_pattern_slice_fixed`
- Feature 22: `test_pattern_slice_rest_middle`
- Feature 23: `test_pattern_slice_rest_end`
- Feature 24: `test_pattern_slice_rest_start`
- Feature 25: `test_pattern_slice_all_rest`
- Feature 26: `test_pattern_slice_empty`
- Feature 27: `test_pattern_slice_literals`
- Feature 28: `test_pattern_slice_bindings`
- Feature 29: `test_pattern_slice_tuple`
- Feature 30: `test_pattern_slice_or`
- Feature 31: `test_pattern_slice_range`
- Feature 32: `test_pattern_slice_ref`
- Feature 33: `test_pattern_slice_at`
- Feature 34: `test_pattern_slice_guard`
- Feature 35: `test_pattern_slice_tuple_context`
- Feature 36: `test_pattern_slice_struct_context`
- Feature 37: `test_pattern_slice_enum_context` (skipped)
- Feature 38: `test_pattern_slice_rest_binding`
- Feature 39: `test_pattern_slice_only_rest_binding`
- Feature 40: `test_pattern_slice_nested`
- Cross-backend parity: `test_python_backend_pattern_parity`

Batch 2 validation: `pytest -v` completed with 70 passed and 1 skipped in 11.63 seconds; `ruff check --fix .` passed.

## N2a pattern batch 3

`PatBox`, `PatConst`, `PatMacro`, and `PatPath` were added to the pattern AST and connected to parser, native code generation, and Python translation. Box patterns are treated as transparent patterns by Python; native box-pattern tests are skipped because stable Rust does not support this syntax. Explicit `const NAME` patterns lower to the corresponding Rust constant path. Qualified paths are distinguished from identifier bindings, and Python path patterns compare against the resolved attribute chain. Macro patterns retain their delimiter and raw token body for code generation; Python raises `TranslateError` for unsupported pattern macros, while unresolved native macros are rejected by Cargo. Standalone `..` patterns are rejected by the parser with a source location.

### Tests in batch 3

- Feature 41: `test_pattern_box_native` (skipped for native; exercised by `test_python_box_pattern_parity`)
- Feature 42: `test_pattern_box_literal_native` (skipped for native; exercised by `test_python_box_pattern_parity`)
- Feature 43: `test_pattern_box_tuple_native` (skipped for native; exercised by `test_python_box_pattern_parity`)
- Feature 44: `test_pattern_box_nested_native` (skipped for native; exercised by `test_python_box_pattern_parity`)
- Feature 45: `test_pattern_box_binding_native` (skipped for native; exercised by `test_python_box_pattern_parity`)
- Feature 46: `test_pattern_const_bare`
- Feature 47: `test_pattern_const_path`
- Feature 48: `test_pattern_const_qualified`
- Feature 49: `test_pattern_const_binding`
- Feature 50: `test_pattern_const_tuple`
- Feature 51: `test_pattern_macro_parses[m!()]`
- Feature 52: `test_pattern_macro_parses[m!(1, 2)]`
- Feature 53: `test_pattern_macro_parses[m! { 1 }]`
- Feature 54: `test_pattern_macro_parses[m!(x @ 1..=5)]`
- Feature 55: `test_pattern_macro_nested_in_tuple`
- Feature 56: `test_pattern_path_constant`
- Feature 57: `test_pattern_path_binding_rejected`
- Feature 58: `test_pattern_path_or`
- Feature 59: `test_pattern_standalone_rest_rejected`
- Feature 60: `test_pattern_struct_rest_batch3`
- Python macro diagnostic: `test_python_pattern_macro_raises_translate_error`

Batch 3 validation: `pytest -v` completed with 87 passed and 6 skipped; `ruff check --fix .` passed.

## N2a pattern batch 4

Nested or-patterns and guards were exercised in tuple, slice, struct, and binding patterns. Rust code generation now parenthesizes an or-pattern nested under an `@` binding. The Pratt precedence for bitwise `|` was corrected relative to comparison operators so boolean guard expressions retain their intended grouping. Python translation now rejects or-pattern alternatives that bind different names, supports payload-like tuple representations for enum variant patterns, and validates struct patterns against declared fields. Wrong-arity tuple patterns remain non-matching in Python; Cargo rejects structurally incompatible tuple patterns in native code.

### Tests in batch 4

- Feature 61: `test_pattern_or_tuple`
- Feature 62: `test_pattern_tuple_or`
- Feature 63: `test_pattern_slice_or_inner`
- Feature 64: `test_pattern_struct_or_inner`
- Feature 65: `test_pattern_binding_or`
- Feature 66: `test_pattern_guard_or`
- Feature 67: `test_pattern_guard_tuple`
- Feature 68: `test_pattern_guard_slice`
- Feature 69: `test_pattern_guard_struct`
- Feature 70: `test_pattern_guard_binding`
- Feature 71: `test_pattern_guard_or_expr`
- Feature 72: `test_pattern_many_arms`
- Feature 73: `test_pattern_arm_bindings`
- Feature 74: `test_pattern_or_disjoint_bindings_rejected`
- Feature 75: `test_pattern_or_binding_consistency`
- Feature 76: `test_pattern_struct_missing_rest_rejected`
- Feature 77: `test_pattern_struct_extra_field_rejected`
- Feature 78: `test_pattern_tuple_wrong_arity_rejected` and `test_python_tuple_pattern_wrong_arity_does_not_match`
- Feature 79: `test_pattern_slice_wrong_length`
- Feature 80: `test_pattern_nested_or_tuple`
- Cross-backend parity: `test_python_nested_or_guard_parity`

Batch 4 validation: `pytest -v` completed with 112 passed and 6 skipped in 14.69 seconds; `ruff check --fix .` passed.

## N2a pattern batch 5

Parser diagnostics now reject empty or-patterns, missing `@` and box subpatterns, standalone rest patterns, and multiple slice or struct rests with source positions. Python translation checks duplicate bindings and or-pattern binding consistency, validates const paths and struct shapes, and raises `TranslateError` with the offending pattern where available. Explicit `const NAME` patterns are emitted as `self::NAME` in Rust so unresolved constants cannot silently become identifier bindings. Rust remains responsible for type checking, duplicate bindings, exhaustiveness, and other invalid native patterns; these failures are surfaced through `RustCompileError.pretty()`.

Shared match diagnostics report the first unreachable arm and first duplicate literal per match, and report a guard binding that shadows the scrutinee name. The batch tests verify diagnostics are emitted once per match expression.

### Tests in batch 5

- Feature 81: `test_error_duplicate_binding_native`
- Feature 82: `test_error_duplicate_binding_or_different_types`
- Feature 83: `test_error_rest_outside_slice`
- Feature 84: `test_error_empty_or_pattern`
- Feature 85: `test_error_at_binding_without_inner_pattern`
- Feature 86: `test_error_box_without_inner_pattern`
- Feature 87: `test_error_unresolved_const`
- Feature 88: `test_error_unsupported_macro`
- Feature 89: `test_error_two_slice_rests`
- Feature 90: `test_error_two_struct_rests`
- Feature 91: `test_warning_unreachable_arm`
- Feature 92: `test_warning_duplicate_literal_arm`
- Feature 93: `test_warning_guard_shadows_binding`
- Feature 94: `test_error_non_exhaustive_native_match`
- Feature 95: `test_error_source_location`
- Feature 96: `test_error_duplicate_binding_contains_pattern`
- Feature 97: `test_python_unsupported_pattern_has_translate_error`
- Feature 98: `test_native_compile_error_pretty_has_pattern`
- Feature 99: `test_error_type_and_message_contract`
- Feature 100: `test_match_warnings_emitted_once_per_expression`

## N5 test harness restoration

Replaced the malformed `tests/test_native_n5.py` implementation copy with a `SOURCES` module consumed by the session-scoped `native_ns` fixture. All native sources are merged during collection and compiled as one generated extension for the session; every source function is prefixed `n5_`. Added parity coverage for the existing Option predicates/unwrapping and Python-only Result predicates.

- Covered by `tests/test_native_n5.py::test_native_option_methods`, `test_python_option_methods_parity`, and `test_python_result_predicates`.
- `pytest -q`: 227 passed, 9 skipped.

## N5 batch 5

Added Option `and_then`, `or_else`, and `filter` in the Python runtime; native Option combinator calls use Rust's standard Option methods. Native `filter` codegen now applies the Vec iterator/collect lowering only when the receiver is known to be a Vec, avoiding the Option collision. Python filter dispatch preserves existing Vec behavior while handling Option values. Option `map` remains intentionally unsupported because the code generator's `map` lowering is reserved for Vec; both backends now raise a clear error suggesting `match` or `if let` instead of failing with a confusing runtime `TypeError`.

- Covered by `tests/test_native_n5.py::test_native_option_methods` and `test_python_option_methods_parity`.
- Existing Vec filter behavior remains covered by `tests/test_native_n3.py::test_native_vec_filter` and `test_python_vec_filter_parity`.
- `pytest -q tests/test_native_n3.py tests/test_native_n5.py`: 43 passed.

## N5 batch 6

Added Python Result `and_then`/`or_else` and Result-to-Option `ok()`/`err()`, plus Option-to-Result `ok_or()`/`ok_or_else()`. The Result `and_then`/`or_else` operations remain Python-only: native Result values in local bindings cannot safely encode Rust `Err` as a Python exception. Native `ok()`/`err()` and Option `ok_or()` are verified through expressions returning ordinary Python-compatible values. Native Result constructors now annotate their inferred error type as `PyErr` where needed, preventing inference failures in conversion expressions.

- Covered by `tests/test_native_n5.py::test_native_option_methods`, `test_python_option_methods_parity`, and `test_python_result_conversions_and_combinators`.
- `test_native_result_and_then_or_else_requires_typed_err` is explicitly skipped because native Result `Err` cannot be represented in the existing local-binding model.
- `pytest -q tests/test_native_n5.py`: 19 passed, 1 skipped.

## N5 batch 7

Implemented `?` for Result values. Native generation emits Rust's `?` operator, preserving parse errors through the PyO3 `PyResult` return. Python `_Result.__try__()` returns Ok values and raises a private sentinel for Err; functions declared to return Result catch only that sentinel and return its Result value. Python string parsing under `?` returns an internal Result while existing non-`?` parse behavior remains unchanged.

- Covered by `tests/test_native_n5.py::test_native_result_try_operator` and `test_python_result_try_operator`, including Python Err propagation.
- `pytest -q tests/test_native_n5.py`: 21 passed, 1 skipped.

## N5 batch 8

Added parser and AST support for `if let Some(binding) = expression`. Native generation emits Rust `if let`. Python binds the expression once to a temporary, checks `_Option` and `is_some()`, then binds the payload before translating the branches. Other if-let pattern forms remain unsupported and raise `TranslateError`.

- Covered by `tests/test_native_n5.py::test_native_if_let_some_and_none` and `test_python_if_let_some_and_none_parity`.
- `pytest -q tests/test_native_n5.py`: 23 passed, 1 skipped.

## N5 batch 9 — out of scope

`while let Some(x) = iter.next()` is out of scope. Native Rust iterators already produce `Option` from `next()`, but the Python backend has no corresponding iterator adapter with Rust-style Option-returning `next()`; Python's built-in iterator protocol instead raises `StopIteration`. Adding an adapter, lifetime/consumption behavior, and parity tests would be a significant feature rather than a safe lowering. The batch is explicitly skipped rather than simulating mismatched behavior.

- `tests/test_native_n5.py::test_n5_while_let_option_iterator_not_supported` records the reason.

## N5 batch 10

Extended shared match diagnostics to warn on known Option/Result scrutinees with a Some/Ok arm but no None/Err arm, respectively. Both backends pass scrutinee type information from function parameters and typed/local constructor bindings, so unrelated user enums with variants named Some do not trigger false warnings. Complete matches remain warning-free, and diagnostics do not reject the program.

- Covered by `tests/test_native_n5.py::test_option_result_match_warn_once_per_match`, which checks exactly one warning per incomplete match through both translators and confirms complete/custom-enum matches do not warn.
- `pytest -q tests/test_native_n5.py tests/test_native_n2a_patterns.py`: 127 passed, 10 skipped.
- Final `pytest -q`: 243 passed, 11 skipped.
- `pytest -q tests/test_native_n5.py`: 24 passed, 2 skipped.

Batch 5 validation: `pytest -v` completed with 133 passed and 8 skipped in 13.35 seconds; `ruff check --fix .` passed.

## Async runtime

The native backend uses hand-written `PyFuture` and `PyFutureIterator` classes in `_RUNTIME_PREFIX` in `backends/rust/codegen.py`; it does not use `pyo3-asyncio` or PyO3 experimental async support. Both are regular `#[pyclass]` types. The boxed future is `Pin<Box<dyn Future<Output = PyResult<PyObject>> + Send + 'static>>`, stored in a `Mutex<Option<...>>` so the pyclass is both `Send` and `Sync`, and `py_future` requires `Send`. Async free functions are emitted as `#[pyfunction] fn name(params) -> PyResult<PyFuture> { Ok(py_future(async move { ... })) }`, and await expressions emit `.await`. The tail value is converted to Python with `into_py_any(py)` inside `Python::with_gil`, fixing conversion for PyO3 0.26.

A single-threaded reactor thread backed by `mio` drives the futures. Each task has a waker that enqueues it for polling; timer deadlines use a binary heap; Unix file-descriptor readiness is registered with the reactor. When Python awaits a pending future, `PyFutureIterator` returns an `asyncio` future created on the running loop and the reactor completes it thread-safely with `loop.call_soon_threadsafe`. The internal `await_with_timeout` helper waits on a condition-variable waker with the GIL released and raises `PyTimeoutError` on expiry; it no longer busy-polls. `polyglot_sleep_ms` and Unix-only `polyglot_readable` are runtime/test helpers, not language-level APIs.

Async `&self` impl methods use the same lowering. Before `async move`, referenced fields are cloned into owned locals and `self.<field>` is aliased to those locals, because `&self` is not `Send`. Async `&mut self` methods are also supported: `PolyglotBorrowGuard::acquire_mut` is an atomic guard that rejects overlapping calls, mutable fields are cloned before the future runs, and writes are committed only when the future completes successfully. By-value receivers, bare `self` uses, and non-`Clone` payload-enum fields are not supported. Cancellation is drop-based: dropping a `PyFuture` or its iterator drops the boxed future without another poll.

Tests: `tests/test_native_n5.py::test_native_async_add`, `::test_native_async_identity`, `::test_native_async_send_add_across_threads`, `::test_native_async_impl_method`, `::test_native_async_timer_wakes_without_busy_waiting`, `::test_native_async_timers_run_concurrently`, `::test_native_await_with_timeout_value`, `::test_native_await_with_timeout_times_out`, `::test_native_dropping_future_iterator_cancels_before_poll`.

## Sandbox

Sandboxing is independent of the trust gate. `trusted=False` raises `UntrustedCompileError` before compilation; `sandbox=True` on `PythonBackend` replaces `__builtins__` with the restricted dictionary returned by `_sandbox_builtins()`. Compilation alone does not execute function bodies, so sandbox tests must call the compiled function to trigger blocked-name errors.

Tests: `tests/test_native_n5.py::test_sandbox_blocks_import`, `tests/test_native_n5.py::test_sandbox_blocks_eval`, `tests/test_native_n5.py::test_sandbox_blocks_open`, `tests/test_native_n5.py::test_sandbox_blocks_compile`, `tests/test_native_n5.py::test_sandbox_blocks_globals`, `tests/test_native_n5.py::test_sandbox_allows_safe_builtins`, `tests/test_native_n5.py::test_sandbox_allows_isinstance`, `tests/test_native_n5.py::test_sandbox_allows_len`, `tests/test_native_n5.py::test_sandbox_allows_exceptions`.

## Build performance

When available, `sccache` is configured through `RUSTC_WRAPPER` in `_build_env`. Cargo's `target` directory remains per-build under each build directory rather than being shared. After clearing the cache, a cold build takes about two minutes; a warm cached build takes seconds. `test_native_errors_map_back_to_polyglot_source` is marked `slow`; `pyproject.toml` sets `addopts = "-m 'not slow'"`, deselecting 22 slow tests by default.

## N5 complete

N5 delivers Option and Result construction and combinators, the `?` operator, `if let`, nested Option support, async functions through the custom PyFuture runtime, match exhaustiveness warnings, and Python built-ins sandboxing. The features that remain Python-only are Result `is_ok`, `is_err`, `map_err`, and `ok_or` in let-bindings (native `Err` emits `PyErr`, which does not match the declared error type), Box patterns, enum payload slices, and nested Vec slice patterns. Option `map` remains intentionally unsupported because it collides with Vec `map`; both backends reject it with a clear error.

Out of scope: `while let Some(x) = iter.next()` because Python has no Rust-style Option-returning `next()`. The M5 async work is documented below; async `&mut self` methods are now supported natively with the borrow guard and commit-on-success lowering.

> **Superseded by v0.3.6:** The original N5 note said the timeout helper was polling-based and that external wakeups/event-loop integration were unsupported. The v0.3.6 reactor replaced the no-op waker with real task wakers, a `mio` reactor, timer and Unix fd wakeups, and an `asyncio` bridge. See "M5: real async event loop".

Tests: `tests/test_native_n5.py` covers native and Python Option/Result, async, sandbox, `?`, `if let`, and match diagnostics.

`pytest -q`: 252 passed, 9 skipped, 4 deselected.

## N6 batch 1

Added Vec `is_empty`, `clear`, and `reverse`, plus String `repeat`, with equivalent Python and native lowerings. Native repeat counts are cast to `usize`; the Python backend uses string multiplication.

- Covered by `tests/test_native_n5.py::test_native_vec_clear_empty_reverse_and_string_repeat` and `tests/test_native_n5.py::test_python_vec_clear_empty_reverse_and_string_repeat`.
- `pytest -q`: 258 passed, 9 skipped, 4 failed, 7 deselected. The four failures were in unrelated inline annotation resolution and native extension loading (`_Py_IsFinalizing`); the affected Vec/String/N5 tests passed (95 passed).

## N6 batch 2

Added Vec `first`, `last`, and bounds-checked `get`, plus String `find`, with matching native and Python behavior. String search returns an Option containing the UTF-8 byte offset, and an absent match returns None.

- Covered by `tests/test_native_n5.py::test_native_vec_first_last_get_and_string_search` and `tests/test_native_n5.py::test_python_vec_first_last_get_and_string_search`.
- `pytest -q`: 260 passed, 9 skipped, 4 failed, 7 deselected. The same three inline annotation `NameError`s and native `_Py_IsFinalizing` extension-loading error remained.

## N6 batch 3

Added Vec `truncate` and String `is_empty`, `starts_with`, and `ends_with` to both backends. Native truncation casts the signed source index to `usize`, matching Rust's behavior for negative values (no truncation).

- Covered by `tests/test_native_n5.py::test_native_vec_truncate_and_string_predicates` and `tests/test_native_n5.py::test_python_vec_truncate_and_string_predicates`.
- `pytest -q`: 262 passed, 9 skipped, 4 failed, 7 deselected. The same three inline annotation `NameError`s and native `_Py_IsFinalizing` extension-loading error remained.

## N6 batch 4

Added String `trim_start`, `trim_end`, and `is_ascii` on both backends.

- Covered by `tests/test_native_n5.py::test_native_string_trim_start_end_and_is_ascii` and `tests/test_native_n5.py::test_python_string_trim_start_end_and_is_ascii`.
- `pytest -q`: 264 passed, 9 skipped, 4 failed, 7 deselected. The same three inline annotation `NameError`s and native `_Py_IsFinalizing` extension-loading error remained.

## N6 batch 5

Added String `lines` and `split_whitespace`, plus Vec `sort_unstable`, on both backends. Python `lines` follows Rust's newline and CRLF terminator behavior.

- Covered by `tests/test_native_n5.py::test_native_string_lines_whitespace_and_vec_sort_unstable` and `tests/test_native_n5.py::test_python_string_lines_whitespace_and_vec_sort_unstable`.
- `pytest -q`: 266 passed, 9 skipped, 4 failed, 7 deselected. The same three inline annotation `NameError`s and native `_Py_IsFinalizing` extension-loading error remained.

## N6 batch 6

Added String `as_bytes`, `is_char_boundary`, `to_ascii_lowercase`, and `to_ascii_uppercase` to both backends. `as_bytes` returns Python `bytes` from either backend, and the ASCII case methods leave non-ASCII characters unchanged.

- Covered by `tests/test_native_n5.py::test_native_string_bytes_boundaries_and_ascii_case` and `tests/test_native_n5.py::test_python_string_bytes_boundaries_and_ascii_case`.
- `pytest -q`: 268 passed, 9 skipped, 4 failed, 7 deselected. The same three inline annotation `NameError`s and native `_Py_IsFinalizing` extension-loading error remained.

## N6 batch 7

Added Vec `rotate_left`, `rotate_right`, `fill`, and `swap` to both backends. Python lowering checks rotation and swap bounds rather than silently accepting indices or counts that Rust would reject.

- Covered by `tests/test_native_n5.py::test_native_vec_rotate_fill_and_swap` and `tests/test_native_n5.py::test_python_vec_rotate_fill_and_swap`.
- `pytest -q`: 270 passed, 9 skipped, 4 failed, 7 deselected in the available Python 3.12 environment. The failures were the recurring inline annotation `NameError`s and native `_Py_IsFinalizing` extension-loading error; the targeted N5 tests passed (51 passed).

## N6 batch 8

Added Vec `extend_from_slice`, `resize`, and `split_off` on both backends. The Python lowering preserves the receiver's retained prefix for `split_off` and does not mutate the source slice supplied to `extend_from_slice`.

- Covered by `tests/test_native_n5.py::test_native_vec_extend_from_slice_resize_and_split_off` and `tests/test_native_n5.py::test_python_vec_extend_from_slice_resize_and_split_off`.
- `pytest -q`: 272 passed, 9 skipped, 4 failed, 7 deselected in the available Python 3.12 environment. The failures were the recurring inline annotation `NameError`s and native `_Py_IsFinalizing` extension-loading error; the targeted N5 tests passed (53 passed).

## N6 batch 9

Added String `rfind`, `strip_prefix`, `strip_suffix`, `split_once`, and `rsplit_once` on both backends. Search positions are UTF-8 byte offsets, and split methods return an Option containing the two owned strings.

- Covered by `tests/test_native_n5.py::test_native_string_rfind_strip_and_split_once` and `tests/test_native_n5.py::test_python_string_rfind_strip_and_split_once`.
- `pytest -q`: 274 passed, 9 skipped, 4 failed, 7 deselected in the available Python 3.12 environment. The failures were the recurring inline annotation `NameError`s and native `_Py_IsFinalizing` extension-loading error; the targeted N5 tests passed (55 passed).

## N6 batch 10

Added Vec `partition`, `sort_by_key`, and `is_sorted` on both backends. Python lowering accepts the Rust-style `into_iter()` before `partition` and returns a pair of stable-order lists.

- Covered by `tests/test_native_n5.py::test_native_vec_partition_sort_by_key_and_is_sorted` and `tests/test_native_n5.py::test_python_vec_partition_sort_by_key_and_is_sorted`.
- `pytest -q`: 276 passed, 9 skipped, 4 failed, 7 deselected in the available Python 3.12 environment. The failures were the recurring inline annotation `NameError`s and native `_Py_IsFinalizing` extension-loading error; the targeted N5 tests passed (57 passed).

## N6 complete

N6 added the remaining `Vec` and `String` standard-library methods in batches 1–10. `Vec` gained `is_empty`, `clear`, `reverse`, `first`, `last`, `get`, `truncate`, `sort_unstable`, `rotate_left`, `rotate_right`, `fill`, `swap`, `extend_from_slice`, `resize`, `split_off`, `partition`, `sort_by_key`, and `is_sorted`. `String` gained `repeat`, `contains`, `find`, `rfind`, `is_empty`, `starts_with`, `ends_with`, `trim_start`, `trim_end`, `is_ascii`, `lines`, `split_whitespace`, `as_bytes`, `is_char_boundary`, `to_ascii_lowercase`, `to_ascii_uppercase`, `strip_prefix`, `strip_suffix`, `split_once`, and `rsplit_once`.

### Bug 1

**Symptom:** The Python backend returned `""` for `value.strip_suffix("")`, while native Rust returned the original string.

**Cause:** The suffix path contained a special case, `value[:len(value) - len(part)] if part else ""`, that assumed an empty suffix should strip the whole string. Rust treats both empty prefixes and empty suffixes as successful matches that remove nothing.

**Fix:** The suffix path now slices with `len(part)` unconditionally, so an empty suffix returns the original string.

**Lesson:** Empty-string edge cases in search and strip operations should follow the target operation's identity behavior rather than being special-cased.

### Review: UTF-8 byte offsets

Rust `find` and `rfind` return UTF-8 byte offsets. The Python backend obtains a character index from `str.find`/`str.rfind` and converts it through the UTF-8 length of the preceding prefix, which is correct both when the match itself is multibyte and when earlier characters are multibyte. The parity tests now cover a multibyte match (`"café"` finding `"é"` at byte 3), a later ASCII match (`"café x"` finding `"x"` at byte 6), an empty needle, and the corresponding `rfind` cases.

### Bug 2 (environment)

**Symptom:** Three inline-language tests failed with `NameError: name 'i64' is not defined`, and native extension loading failed with `_Py_IsFinalizing`.

**Cause:** The suite was run under Python 3.12 while the project declares `requires-python >= 3.14`. Before PEP 649, annotations are evaluated eagerly at definition time, so `def add(a: i64, ...)` fails before the `@inline_lang` decorator can run. The native extension-load failure was specific to that interpreter and toolchain combination.

**Fix:** The environment now matches the declared requirement (Python 3.14.8).

**Lesson:** Test on the interpreter range the project declares; annotation-evaluation changes can determine whether decorator-based tooling is reachable at all.

### Status after N6

- All four previously failing tests pass: the three inline annotation cases and the native extension-load case.
- `pytest -q`: 280 passed, 9 skipped, 7 deselected (`pytest -q -m slow`: 7 passed, 289 deselected).

## N7: HashMap

N7 adds `HashMap` support on both backends with byte-for-byte parity for the implemented surface:

- Construction: `HashMap::new()` and `HashMap<K, V>`-annotated bindings.
- Core operations: `insert`, `get`, `get_mut`, `remove`, `contains_key`, `len`, and `is_empty`.
- Views: `keys`, `values`, and `iter`, each returning an owned `Vec` so iteration can cross the Python boundary.
- Mutable iterators: `iter_mut` and `values_mut` yield mutable views, so `*value = ...` and `*value += ...` write back to the map.
- Entry subset: `or_insert`, `or_insert_with`, and `and_modify`.
- Mutable slots: `*slot = value` and `*slot += value` (plus `-=`, `*=`, `/=`) for values obtained from `get_mut` or the entry API.
- Struct fields: a `HashMap` field accessed as `self.field` inside an `impl` method is recognized as a map.

The Python backend represents a Rust `&mut V` with `_MapSlot`, which records the mapping and key and writes back on mutation, and the `Entry` API with `_MapEntry`. Dispatch on both backends is driven by the existing binding-type tables (`binding_types` / `_binding_types`) plus a per-impl field-type map, so it does not depend on global inference.

### Bug 1

**Symptom:** `*x += 1` compiled even when `x` was an ordinary integer, silently ignoring the dereference.

**Cause:** The `*` unary operator lowered to its operand in the Python backend, and only map-slot expressions were expected to reach the mutation path. Nothing checked that a dereference-assignment target was actually a mutable map slot, so invalid programs produced valid-looking Python.

**Fix:** Added `_is_map_slot_expr`, which accepts only tracked slot identifiers, `get_mut(...).unwrap()`/`.expect()`, and entry `or_insert`/`or_insert_with` chains. `_translate_assign_stmt`, `_translate_compound_assign_stmt`, and closure mutation lowering now reject any other dereference target with a `TranslateError`. Slot bindings are tracked in `translate_let`, scoped per function, and extended for closure parameters during body lowering.

**Lesson:** When a source operator is erased during lowering, validate the erased operand at the lowering site. Otherwise a type error in the source becomes a silently different operation at runtime.

### Ownership and parity review

- `get` returns an owned `Option<V>` on the native side by appending `.cloned()`; `keys`, `values`, and `iter` likewise return owned vectors. Generated structs and enums already derive `Clone`, so cloned views are available for every supported value type.
- Python `get`/views return the stored Python object rather than a deep copy, matching the existing `Vec::get` behavior. Mutating a value obtained from `get` therefore aliases on the Python side instead of being rejected by the borrow checker.
- `insert` and `entry` strip an explicit `&`/`&mut` from the key argument on the native side; `get`, `get_mut`, `remove`, and `contains_key` add one. This keeps Rust's `Borrow`-based signatures working for both `&key` and bare literals.
- Iteration order is unspecified in both backends because both use hash maps. Tests sort view results whenever order would otherwise be observable.
- Map-field detection resolves the receiver through parameter types and nested struct fields, so `self.field`, `param.field`, and `param.inner.field` all dispatch as maps when their declared types are known. Unknown or unannotated receivers still fall through to generic method dispatch.

### Follow-ups

- Added `HashMap` receiver resolution for parameters and nested struct fields on both backends, sharing the same `_expr_struct_type` helper used for map detection.
- Added `iter_mut` and `values_mut`: the Python backend returns `_MapSlot` views, while the native backend iterates with `.iter_mut()`/`.values_mut()`; loop variables are tracked as mutable slots so deref assignments write through.
- Added entry `key()` and `or_insert_with_key()`.
- Added `%=` for map-slot mutation and switched `/=`/`%=` to the Rust-compatible integer helpers.
- New coverage lives in `tests/test_native_n7_map.py` (`map_receivers`, `map_entry_key`, `map_iter_mut`, `map_values_mut`).

### Status after N7

- `pytest -q`: 326 passed, 9 skipped, 7 deselected (`pytest -q -m slow`: 7 passed, 335 deselected).
- New parity coverage lives in `tests/test_native_n7_map.py` and includes two rejection tests for invalid dereference assignments.

## N8: Primitive type semantics

N8 closes the gap between Rust numeric semantics and Python's unbounded integers:

- `as` casts lower to `_runtime_cast`, which reproduces Rust truncation and sign reinterpretation for integer widths, `isize`/`usize` (64-bit), `f32` rounding, `char` code points, and `bool`.
- `/` and `%` lower to `_runtime_int_div`/`_runtime_int_rem`: integer division truncates toward zero and the remainder keeps the dividend's sign; float `%` uses `fmod`.
- Explicitly annotated numeric bindings, assignments, compound assignments, and returns coerce through their declared type, so overflow wraps at the same boundary as native release builds.
- Overflow parity is scoped to typed numeric bindings. Unannotated inference can still differ because Python has no fixed-width integer type.
- Tests: `tests/test_native_n8_types.py`.

## M2: Python module isolation

Each Python compilation now uses a unique generated module name (`_polyglot_generated_<n>`) and registers itself under that name in `sys.modules`. Previously every program replaced `sys.modules["polyglot"]`, so a second compilation could detach dataclasses created by the first. `RustCodegen` also records `line_map_nodes` alongside the existing line/column map so diagnostics can retain the originating AST node.

Tests: `tests/test_python_module_isolation.py` and the `line_map_nodes` case in `tests/test_rust_compile_error.py`.

## Limitations audit

Each README limitation is pinned by a test or has an explicit out-of-scope rationale:

| Limitation                                                                                     | Coverage                                                                                                                                                            |
| ---------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Result `is_ok`/`is_err`/`map_err`/`ok_or`/`and_then`/`or_else` are Python-only in let-bindings | `tests/test_native_n5.py` predicate/conversion tests; `tests/test_known_limitations.py::test_result_combinators_and_conversions_are_python_only`                    |
| `while let Some(x) = iter.next()`                                                              | `tests/test_known_limitations.py::test_while_let_next_is_a_parse_error`                                                                                             |
| Box patterns, enum payload slices, nested Vec slice patterns                                   | Python behavior in `tests/test_known_limitations.py`; native lowering remains out of scope because Rust slice patterns do not apply directly to `Vec`/enum payloads |
| Async `&mut self` methods use an atomic borrow guard, copied fields, and commit-on-success | `tests/test_known_limitations.py::test_async_mut_self_method_native_codegen_uses_borrow_guard`; `tests/test_native_n5.py::test_native_async_impl_method` covers the supported `&self` path |
| Async timer/I/O helpers are runtime-only; no language-level async timer or I/O primitives           | `tests/test_native_n5.py::test_native_async_timer_wakes_without_busy_waiting`, `::test_native_async_timers_run_concurrently`, `::test_native_await_with_timeout_value`, `::test_native_await_with_timeout_times_out` |
| WASM backend is experimental and compute-only                                                 | `tests/test_wasm_backend.py` covers the `i64`/`bool` subset and unsupported-node rejection                                                                          |
| Option `map` collides with Vec `map`                                                           | `tests/test_known_limitations.py` rejection tests for both backends plus `test_vec_map_still_lowers`                                                                |
| HashMap entry subset                                                                           | `tests/test_native_n7_map.py` entry tests                                                                                                                           |
| HashMap views allocate and have unspecified order                                              | `tests/test_native_n7_map.py` sorts view results where order is observable                                                                                          |
| HashMap dispatch requires a known type                                                         | `tests/test_native_n7_map.py` receiver tests; unknown receivers remain generic by design                                                                            |
| `get_mut`/entry mutation requires an explicit dereference                                      | `tests/test_native_n7_map.py` rejection tests                                                                                                                       |

## Milestone status

See the README Status table for the authoritative milestone status.

## N7 batch 1 — usize/isize as distinct types

**Symptom:** `Vec::len()` and index codegen silently crossed the `usize`/`i64` boundary, while Python casts ignored the selected target width.
**Cause:** Pointer-sized integers were treated as ordinary `i64` values in generated code and did not have explicit-cast runtime checks.
**Fix:** Added shared type helpers, Python/Rust boundary diagnostics, explicit cast lowering, target-width-aware Python casts, and removed implicit length/index conversions. Updated existing native test sources to use explicit `as` conversions where required.
**Lesson:** A backend must preserve source type boundaries before lowering; host integer behavior cannot stand in for the compilation target's pointer width.

- Covered by: `tests/test_n7_usize.py::test_python_explicit_len_cast_and_usize_return`, `test_native_explicit_len_cast_and_usize_return`, `test_python_implicit_len_return_reports_boundary_error`, `test_native_implicit_len_return_reports_boundary_error`, `test_python_implicit_len_let_reports_boundary_error`, `test_python_i64_index_requires_explicit_cast`, `test_native_i64_index_requires_explicit_cast`, `test_python_usize_cast_overflow_raises`, `test_python_usize_cast_uses_selectable_target_width`
- `pytest -q`: 360 passed, 4 skipped, 7 deselected

## N7.1 — Function-argument boundary checks

**Symptom:** A `usize`/`i64` value could be passed to a known function parameter of the other type without an explicit cast.
**Cause:** Boundary inference checked assignments and returns but did not compare call arguments with declared function parameter types.
**Fix:** Both backends collect function signatures before lowering calls and reject mismatched known argument types with the uniform SPEC 2.4.7 diagnostic; unknown and external signatures remain unchecked.
**Lesson:** Validate type boundaries at every statically known transfer point, not just assignments and returns.

- Covered by: `tests/test_n7_usize.py::test_python_call_argument_requires_explicit_cast`, `test_native_call_argument_requires_explicit_cast`, `test_python_explicit_len_cast_and_usize_return`, `test_native_explicit_len_cast_and_usize_return`
- `pytest -q`: 367 passed, 4 skipped, 7 deselected

## N7.2 — Range loop variable types

**Symptom:** Range loop variables did not retain the range endpoint's integer type, allowing implicit `usize`/`i64` mixing in the loop body.
**Cause:** Loop bindings were not included in the backend boundary type state.
**Fix:** Both backends infer the range type from its endpoint and bind the loop variable to that type; `0..Vec::len()` is `usize`, while an `i64` endpoint produces an `i64` loop variable.
**Lesson:** A loop binding inherits the type of the range, and explicit casts are required when crossing integer boundaries.

- Covered by: `tests/test_n7_usize.py::test_python_range_variable_inherits_usize_type`, `test_native_range_variable_inherits_usize_type`, `test_python_explicit_len_cast_and_usize_return`, `test_native_explicit_len_cast_and_usize_return`
- `pytest -q`: 367 passed, 4 skipped, 7 deselected

## N7.3 — Receiver-aware `len()` inference

**Symptom:** Every `.len()` call was inferred as `usize`, including user-defined methods returning `i64`.
**Cause:** Type inference recognized the method name but did not inspect the receiver or known impl signatures.
**Fix:** Vec and String lengths infer as `usize`; known user methods use their declared return type; other receivers remain unknown. Python lowering also preserves a user-defined `len` method while using the runtime length helper for other receivers.
**Lesson:** Method return types depend on the receiver; a method name alone is not sufficient type evidence.

- Covered by: `tests/test_n7_usize.py::test_python_explicit_len_cast_and_usize_return`, `test_native_explicit_len_cast_and_usize_return`, `test_python_user_len_method_uses_declared_return_type`, `test_native_user_len_method_uses_declared_return_type`
- `pytest -q`: 367 passed, 4 skipped, 7 deselected

## N7.4 — Selectable Python target width

**Symptom:** Python `usize`/`isize` cast checks used the host width even when simulating a different compilation target.
**Cause:** Runtime width configuration was not connected to a backend instance.
**Fix:** The Python backend defaults to host pointer width and accepts an explicit `target_width` of 32 or 64 through its constructor or `get_backend("python", target_width=...)`; the selected width is scoped to compiled casts and does not mutate global runtime configuration. This option is Python-backend-only and does not alter native compilation behavior.
**Lesson:** Cross-target simulation must be explicit and isolated per backend instance so it cannot change default or native behavior.

- Covered by: `tests/test_n7_usize.py::test_python_backend_target_width_is_instance_scoped`, `test_python_usize_cast_uses_selectable_target_width`, `test_python_usize_cast_overflow_raises`
- `pytest -q`: 367 passed, 4 skipped, 7 deselected

## N8 — HashMap (collections layer)

**Symptom:** HashMap behavior existed in backend code but lacked a complete, traceable collections-layer contract; its `len()` result was not checked at the `usize`/`i64` boundary.
**Cause:** HashMap had not yet been included in the normative collection type set or N7's receiver-aware length inference, and native `get_mut` references cannot outlive the by-value map argument at the PyO3 boundary.
**Fix:** Specified and tested supported key/value types and operations, added HashMap `len()` inference and boundary checks, verified Python/native dictionary conversion, and made native `get_mut` return an owned copy at the Python boundary while retaining mutable internal use.
**Lesson:** Collection semantics include both language-level operations and explicit ownership/conversion rules at the host boundary.

- Covered by: `tests/test_n8_hashmap.py::test_python_hashmap_operations_and_option_results`, `test_native_hashmap_operations_and_option_results`, `test_python_hashmap_len_and_boundary_error`, `test_native_hashmap_len_and_boundary_error`, `test_python_hashmap_views_and_iteration`, `test_native_hashmap_views_and_iteration`, `test_python_hashmap_mutable_access_and_entry`, `test_native_hashmap_mutable_access_and_entry`, `test_python_hashmap_supported_key_value_types`, `test_native_hashmap_supported_key_value_types`, `test_hashmap_operations_match_across_backends`
- `pytest -q`: 396 passed, 4 skipped, 7 deselected

## N9 — Error-handling boundary completion

**Symptom:** The Platform-defined Result and Option combinators lacked dedicated backend-specific acceptance tests, and native Result continuations were still marked Deferred.
**Cause:** Native errors are represented as `PyErr`, while Option-to-Result conversions needed to adapt their error values to the native exception representation.
**Fix:** Added separate Python/native tests for `is_ok`, `is_err`, `map_err`, `ok_or`, and `ok_or_else`; lowered native `ok_or*` errors to `PyErr`; verified native `and_then`/`or_else` with `PyErr` continuations and made them normative.
**Lesson:** Backend-specific error representations can remain explicit while combinators preserve their documented branch behavior.

- Covered by: `tests/test_n9_result.py::test_python_result_is_ok`, `test_native_result_is_ok`, `test_python_result_is_err`, `test_native_result_is_err`, `test_python_result_map_err`, `test_native_result_map_err`, `test_python_option_ok_or`, `test_native_option_ok_or`, `test_python_option_ok_or_else`, `test_native_option_ok_or_else`, `test_python_result_and_then_and_or_else`, `test_native_result_and_then_and_or_else`
- `pytest -q`: 396 passed, 4 skipped, 7 deselected

## N10 — SPEC v0.2.7 and conformance status

**Symptom:** SPEC v0.2.4 still described the retired N7 transitional casts, Deferred HashMap and native Result continuations, and stale acceptance-test statuses.
**Cause:** The versioned specification had not recorded the completed N7–N9 behavior or the native HashMap `get_mut` boundary limitation.
**Fix:** Applied the N7 changes in v0.2.5, un-deferred HashMap and documented its native copy limitation in v0.2.6, and recorded the N9 combinator tests and native continuations in v0.2.7; updated 12.2 to 45 Pass and 6 Partial rows and synchronized the README test baseline.
**Lesson:** Conformance status must track tested behavior and versioned platform boundaries, including accepted limitations.

- Covered by: `tests/test_n7_usize.py`, `tests/test_n8_hashmap.py`, `tests/test_n9_result.py`, `tests/test_spec_conformance.py`
- `pytest -q`: 396 passed, 4 skipped, 7 deselected
- `pytest -q -m slow`: 7 passed, 400 deselected
- `ruff check --fix . && ruff check .`: passed

## M10 batch 1 — termination checking for `#[terminates]`

**Symptom:** Annotated functions had no static check for obvious unbounded loops or recursive calls that do not decrease.
**Cause:** The parser discarded attributes and neither backend performed a termination proof before lowering.
**Fix:** Preserved the `terminates` attribute in `FnDecl`, added a shared conservative checker, and invoke it before either backend lowers the function. The checker accepts explicit finite ranges, direct lower-bounded decreasing `while` variants, and guarded integer or structural slice recursion; unsupported calls, async suspension, parameter mutation/shadowing, and unbounded loops are rejected with one identical five-line `TerminationError`.
**Lesson:** A termination measure must remain well-founded through every recursive step; conservative rejection is safer than accepting based only on a syntactic subtraction.

- Covered by: `tests/test_m10_termination.py::test_terminates_attribute_is_parsed_on_and_off`, `test_fn_decl_terminates_flag_is_preserved_in_ast`, `test_checker_ignores_unannotated_functions`, `test_python_terminating_patterns_execute`, `test_native_terminating_patterns_execute`, `test_python_unannotated_recursion_compiles_without_running`, `test_native_unannotated_recursion_compiles_without_running`, `test_python_non_terminating_patterns_rejected`, `test_native_non_terminating_patterns_rejected`, `test_termination_error_message_is_backend_identical`
- `pytest -q`: 416 passed, 4 skipped, 7 deselected
- Deferred: mutual recursion, loop with break, complex arithmetic, non-recursive calls, async suspension

The checker also conservatively rejects non-recursive calls and async functions because their termination cannot be established by the batch-1 proof subset; both remain within SPEC 10.22.

## F1 — Deliverable single-file toolchain

- Symptom: The language could be developed and tested from a source checkout, but it was not packaged as an installable tool with a stable CLI, a short Quick Start, or runnable example files for a new user.
- Cause: The repository focused on language semantics and backend milestones; `pyproject.toml`, `api/cli.py`, README onboarding, and example delivery artifacts were incomplete or oriented around internal compile workflows.
- Fix: Added package metadata and a `polyglot` console script, expanded the CLI with `run`, `build`, and `check` (while preserving the compatibility `compile` command), rewrote the Quick Start, added seven runnable examples, documented F1 in SPEC v0.3.0, and added CLI delivery tests.
- Lesson: Delivery milestones need product-facing contracts (install, entrypoint, examples, and error format) to be specified and tested like language behavior; otherwise a working compiler core remains hard to adopt.

## M6 — Module system (one-way include)

- Symptom: Programs could not compose source from multiple files; each file had to be self-contained.
- Cause: The module mechanism was deferred and there was no parser/loader support for file inclusion.
- Fix: Added `IncludeDecl` parsing for `include!("path/to/file.poly");` at item position, implemented recursive include expansion with cycle detection and path resolution relative to the including file, and wired file-based CLI commands (`run`, `build`, `check`) through `load_program`.
- Lesson: A one-way include directive is a small, explicit composition mechanism that fits the single-file/native-acceleration model without introducing visibility or module semantics.

- Covered by: `tests/test_m6_include.py::test_include_add_both_backends`, `test_include_add_native_backend` (native), `test_nested_include`, `test_cyclic_include_rejected`, `test_missing_include_file`, `test_include_path_relative_to_including_file`
- `pytest -q`: 453 passed, 11 skipped, 7 deselected
- `pytest -q -m slow`: 7 passed, 464 deselected

## M7 — Diagnostics upgrade

- Symptom: Diagnostics lacked stable error codes and character spans, making tooling and regression tracking harder.
- Cause: Error classes used ad hoc formatting and AST nodes only carried line/column locations.
- Fix: Added `span` to AST nodes (best-effort), assigned stable codes (E001–E008) to boundary, termination, translation, Rust compile, include, unsupported-pattern, and invalid-literal errors, and extended diagnostics to the six-line format when a span is available.
- Lesson: Error codes and spans should be added as structured metadata early so format changes do not require heuristic parsing later.

- Covered by: `tests/test_m7_diagnostics.py::test_e001_boundary_error_has_code_and_span`, `test_e002_termination_error_has_code_and_span`, `test_e005_include_cycle_has_code_and_chain`, `test_every_error_class_emits_code_exactly_once`, `test_span_present_for_multi_token_expression`
- `pytest -q`: 453 passed, 11 skipped, 7 deselected
- `pytest -q -m slow`: 7 passed, 464 deselected

## M4-remaining — Additional integer types

- Symptom: Only the N7 integer subset was available, limiting parity with Rust numeric types and explicit casts.
- Cause: Additional fixed-width integer types and their boundary/cast semantics were deferred after usize/isize work.
- Fix: Added integer literal suffix parsing, extended Python runtime cast helpers for i8/i16/i32/u8/u16/u32/u64/i128/u128, generalized implicit integer-boundary checks (E001), and implemented Python `as`-cast behavior with Rust-like wrapping except for literal out-of-range values which raise `OverflowError` at the cast boundary. Native support is partially leveraged through existing type handling.
- Lesson: Cross-backend integer semantics must distinguish compile-time literal diagnostics from runtime cast behavior, and that rule must be documented explicitly.

- Covered by: `tests/test_m4_integers.py::test_casts_i8_i64_succeed_python`, `test_casts_i8_i64_succeed_native` (native), `test_literal_out_of_range_raises_overflow_python`, `test_literal_wraps_native` (native), `test_implicit_conversion_boundary_error_e001`, `test_cross_backend_matrix_python`
- `pytest -q`: 453 passed, 11 skipped, 7 deselected
- `pytest -q -m slow`: 7 passed, 464 deselected
- Deferred/partial: full native boundary/cast parity validation for the entire integer matrix in this pass; see SPEC 10.26.

## M3-remaining — HashMap API completion

- Symptom: Collections support stopped at the N8 core HashMap subset and lacked BTreeMap/HashSet and extended entry/nesting semantics required by M3.
- Cause: Entry combinators, additional collection types, and nested value support were deferred pending follow-on implementation.
- Fix: Added initial Python-backend support for `HashSet` and `BTreeMap` construction/basic operations and wired runtime helpers; added test scaffolding for the required M3 scenarios. Full Python/native parity for extended entry methods, nested HashMap depth-1 round trips, and BTreeMap/HashSet `get_mut` boundary semantics remains incomplete.
- Lesson: Collection APIs with backend-specific mutation/boundary models need incremental vertical slices (type + ops + boundary tests) per backend to avoid broad partial implementations.

- Covered by (partial): `tests/test_m3_collections.py::test_hashset_insert_contains_remove_len_iter_python`, `test_btreemap_sorted_iteration_python`; other required M3 cases are recorded as skipped/partial pending implementation
- `pytest -q`: 453 passed, 11 skipped, 7 deselected
- `pytest -q -m slow`: 7 passed, 464 deselected
- Blocker: native BTreeMap/HashSet/extended entry and nested collection value support, and full Python parity for all specified M3 cases, were not completed in one pass; recorded as Partial in SPEC 10.27 and 12.2.

## Parser/translator/codegen — `if let` as a tail expression

**Symptom:** A function whose tail expression is `if let Some(x) = v { x }
else { -1 }` returned `None` in the Python backend and failed with
`mismatched types` in the native backend. Ten related bugs surfaced:

1. `parse_block` put `For`/`While`/`Loop` into `block.tail`.
2. `parse_expr` allowed those nodes as binary operands, producing
   `Binary(For, -, 1)` when `-1` followed a `for` loop.
3. `parse_block` put `IfExpr` with statements in its body into `tail`.
4. `translate_expr`'s `IfExpr` branch read only `then_block.tail`,
   silently dropping `return` statements in `then_block.stmts`.
5. `translate_expr` had no `IfLet` branch.
6. `parse_block` put every `IfLet` into `stmts`, so it never reached
   `translate_expr`.
7. `opt { x }` in `if let Some(x) = opt { ... }` was misparsed as a
   struct literal, so `parse_block` saw `else` instead of `{`.
8. `_iflet_match` was not injected into the compiled namespace.
9. `_iflet_match` used `runtime._Option` for `isinstance`, but compiled
   code uses `translator._Option`. Two distinct classes.
10. `RustCodegen.expr_to_rust` had no `IfLet` branch and fell back to
    `/* expr IfLet */`, producing an empty `main` body.

**Cause:** Statement-only AST nodes leaked into expression positions at
multiple points. Runtime helpers were injected into the namespace by
hand and one was missed. `_Option` exists in both `translator.py` and
`runtime.py` as separate classes. `RustCodegen` treated `if let` as a
statement-only node.

**Fix:** Guards at every expression-entry point in `parser.py`
(`parse_block`, `parse_expr`, `_looks_like_struct_literal`); a
`_parsing_iflet_value` flag; `_ifexpr_has_stmts` and `_iflet_has_tail`
helpers; `_translate_iflet_expr` and `_iflet_match`;
`ns["_iflet_match"]`; duck typing in `_iflet_match`; and
`generate_block_body` dispatch for `IfLet` tail directly to
`_emit_if_let`.

**Lesson:** Every statement-only node needs an explicit guard at every
expression-entry point, in _both_ backends. Rust `if let` is an
expression, so the Rust codegen can emit it directly as a tail — but
it needs an explicit branch to do so. The cross-backend parity test
caught bug 10, which the Python-only tests would have missed.

**Test baseline:** 469 passed, 9 skipped, 15 deselected; slow
15 passed, 478 deselected.

**Technical debt:** `_Option` is defined twice (`translator.py:856`,
`runtime.py:330`). Long-term this should be unified. The current duck
typing in `_iflet_match` is a workaround, not a fix.

## polyglot build — module name vs filename mismatch

**Symptom:** `polyglot build hello.poly` produces `hello.dylib`, but the
exported init symbol is `PyInit_polyglot_native`. `import hello` fails;
the module must be loaded as `polyglot_native`.

**Cause:** The native backend emits a single `#[pymodule]` named
`polyglot_native` regardless of the source filename. The output filename
is derived from the source file, so filename and module name diverge.

**Fix (test):** `test_built_extension_loads_and_runs` loads via
`ExtensionFileLoader("polyglot_native", path)` + `exec_module()`. This
makes the test pass and removes the deprecated `load_module()` call.

**Open issue (resolved):** README Quick Start said `import hello`, which
did not work. Either the native backend should emit `PyInit_<filename>` per
source file, or README should document the `polyglot_native` loading
pattern. Tracked for a follow-up.

**Resolution (2026-11-14):** `polyglot build X.poly` now names the PyO3
module after the source stem, so the artifact is `X.<suffix>` and its init
symbol is `PyInit_X`. On macOS the copy step maps the Cargo `.dylib`
suffix to `.so` (the suffix Python imports), while the cache keeps the
original `.dylib`. `import X` therefore works after `polyglot build`, and
`NativeBackend.compile(program)` without a module name still defaults to
`polyglot_native` for programmatic callers. Regression coverage:
`test_build_output_importable_by_stem`.

**Test baseline:** 469 passed, 9 skipped, 17 deselected; slow
17 passed, 478 deselected.

**Lesson:** The filename and the exported module symbol are separate
identities. Tests that load the artifact must use the symbol name, not
the filename. Documentation must state which one is user-visible.

## M3-remaining completion — native BTreeMap, HashSet, entry methods

**Symptom:** SPEC 7.2.6-7.2.8 marked `BTreeMap`, `HashSet`, and the
`HashMap` entry extensions as Partial, and the native backend emitted
`HashMap` only. `tests/test_m3_collections.py` contained skip
placeholders for the deferred cases.

**Cause:** The initial collections milestone implemented the minimal
`HashMap` API and left the remaining surface for a later pass. Native
map dispatch was keyed on a single `_is_hashmap_expr` predicate, so there
was no place to encode `BTreeMap` or `HashSet` method lowering.

**Fix:** Replaced the predicate with `_map_kind`, which returns
`HashMap`, `BTreeMap`, or `HashSet` from bindings, struct fields,
`HashMap::new`-style constructors, and depth-1 nested lookups. The
native backend now emits:
`BTreeMap` construction/insert/get/remove/contains_key/len/is_empty/
keys/values/iter/entry with sorted iteration;
`HashSet` construction/insert/contains/remove/len/is_empty/iter; and
`entry().or_insert_with`, `and_modify`, `or_insert_with_key`.
Added `polyglot_hashset_get_mut` because `HashSet` has no std `get_mut`;
the Python boundary returns an owned copy, matching the documented
`Option<V>` semantics. On the Python side, `btreemap_insert` and
`btreemap_remove` now return runtime `Option` objects to match Rust's
`Option<V>` return type, and `hashset_get_mut` was added.
Tests cover both backends, shuffled `BTreeMap` insertion order, sorted
`BTreeMap` iteration, order-insensitive `HashSet` iteration (sort before
comparing), nested `HashMap` depth 1, and `get_mut` copy semantics.

**Lesson:** A single boolean predicate is too weak to dispatch a family
of collection types. Encoding the collection kind as a small enum-like
string made the Rust lowering table explicit and kept the Python and
native method sets easy to compare.

## M4-remaining completion — integer matrix and documented cast rules

**Symptom:** The additional fixed-width integer types existed, but the
cross-backend matrix was incomplete. Native literal casts out of range
failed with Rust errors such as `literal out of range for i8`, while the
M4 tests expected wrapping. Python `-1 as u8` was parsed as
`-(1 as u8)` and therefore did not trigger the literal-range check.

**Cause:** Rust infers an unsuffixed integer literal from the cast
target, so an out-of-range literal is a compile error rather than a
run-time wrap. The parser gives unary minus lower precedence than `as`,
so a negative literal needs parentheses before `as`. `cast_i64` also
lacked the `literal_out_of_range` keyword used by the other fixed-width
cast helpers.

**Fix:** `cast_i64` now delegates to `cast_int` like the other helpers.
The M4 tests parenthesise negative literals, expect `OverflowError` for
Python literal out-of-range casts, and expect `RustCompileError` for
native literal out-of-range casts. A native variable-cast matrix asserts
that run-time casts wrap. SPEC 8.1.5-8.1.7 records the exact
float-to-int, `char`, and `bool` rules: float casts truncate toward zero
(native saturates, Python wraps after truncation); `char as i64` yields
the scalar value, native integer-to-`char` accepts only `u8`, and Python
rejects surrogates and code points above `0x10FFFF`; `bool as i64` is
0/1 in both backends, while `i64 as bool` is Python truthiness and a
native compile error. `i128`/`u128` values above `2^64` are covered.

**Lesson:** Literal casts and variable casts are different operations:
literals are typed by their context and can be rejected at compile time,
while variables perform a run-time conversion. Tests must state which
one they exercise.

## M6 include hardening — duplicate, `..`, block, and non-string cases

**Symptom:** Include support covered the happy path, cycles, and missing
files, but not duplicate includes, `..`/absolute paths, include-only
files, block position, or non-string arguments. `include!` inside a
block leaked through to a generic `unknown macro include!` translation
error (E003) instead of a clear parse error.

**Cause:** The parser only recognised `include!` in `parse_item`; in
expression position it fell through to the generic macro parser.

**Fix:** The macro parser now rejects `include` with
`include! is only allowed at item position, not inside a block`.
Tests document that:
- duplicate includes are allowed and splice items twice (intended
  textual-inclusion behaviour, no de-duplication);
- relative `..` paths and absolute paths outside the repository are
  allowed (no containment policy is proposed, because the language has
  no sandbox model for source files);
- a file containing only includes produces an empty program and exits 0;
- `include!` inside a block and `include!(123)` are parse errors.
README and GUIDE document the directive.

**Lesson:** A textual include is not a module system. Defining duplicate
and path behaviour through tests avoids accidental de-duplication or
path-containment changes later.

## M7 diagnostics hardening — spans, JSON, and unreachable E003

**Symptom:** Some node types had no span, several error classes had no
test proving the span appears, and there was no machine-readable
diagnostic format.

**Cause:** Spans were assigned ad hoc by individual parser branches.
Boundary checks did not consistently pass a span. The CLI printed only
the text format.

**Fix:** Added `_fill_node_spans`, which walks the AST bottom-up and
derives a span from child spans when a node lacks one; keyword
statements (`return`, `break`, `continue`) get explicit spans.
Boundary checks in the Python translator and native codegen now pass
node spans, and include errors carry the include-site span. The CLI
gained `--error-format={text,json}` with `code`, `message`, `line`,
`col`, `span`, and `source`. `RustCompileError` from an invalid integer
parse literal now preserves code `E008` and the literal's span.
Tests cover span presence for E001-E008, E008 literal text, E006
resolved path and include site, a three-file E005 chain in both the
message and note lines, and JSON output for E001/E002/E005.

**E003 reachability:** `TranslateError` (E003) is raised only by the
Python translator. The native backend reports unsupported constructs as
`UnsupportedNativePatternError` (E007) or `RustCompileError` (E004).
There is no native E003 path to test; this is recorded in SPEC 10.31
and the M7 test asserts the native Box-pattern rejection is E007.

**Span coverage:** Before this pass, spans were already present for
literals, identifiers, paths, binary/unary/cast expressions, calls,
method calls, fields, indexes, array/tuple/struct literals, blocks,
`if`, `if let`, and `match` expressions. `_fill_node_spans` now derives
spans bottom-up for the remaining container nodes (`MatchArm`, `For`,
`While`, `Loop`, `Closure`, and statement wrappers with spanned
children), and `return`/`break`/`continue` receive explicit keyword
spans. Type and pattern nodes intentionally remain span-less; they are
not diagnostic boundaries.

**Lesson:** Spans must be derived for every node, not just the node
types that happened to need them. A JSON diagnostic contract is only
useful if every error path carries the same five fields.

## Repository tooling — docs sync, formatting, docs/, benchmark, CI contract

**Symptom:** README and SPEC 12.1 could drift, formatting was not
enforced in CI, there was no local task runner, and the architecture
was only described in prose.

**Fix:** Added `tools/check_docs_sync.py` (wired into CI and
`make check`), `ruff format --check .` in CI, a `Makefile`, a `docs/`
directory with an ASCII architecture pipeline and a one-page overview,
`CHANGELOG.md` for v0.3.0-v0.3.4, `tools/bench_native_build.py`
(cold/warm build timing, no timing assertions), and
`tests/test_ci_contract.py` to guard required CI step names. Packaging
tests assert `requires-python >= 3.14.8` and the
`polyglot = "api.cli:main"` console script.

**Test changes:** No existing test was deleted or skipped. M4 tests were
updated only where the documented semantics changed: negative literals
are parenthesised, Python literal out-of-range casts expect
`OverflowError`, and native literal out-of-range casts expect
`RustCompileError` (matching Rust's literal typing). Include errors now
carry spans, but still occupy five printed lines because the span is
appended to the location line.

## M5: Async extensions

### PyFuture was not Send

**Symptom:** A future created on one thread could not be awaited on another, and the limitation audit pinned `#[pyclass(unsendable)]` for both runtime types.

**Cause:** The boxed future type and the `py_future` bound had no `Send` requirement. Removing `unsendable` from a `#[pyclass]` also requires the type to be `Sync`, which the bare `Option` field was not.

**Fix:** Changed the boxed future to `Pin<Box<dyn Future<Output = PyResult<PyObject>> + Send + 'static>>`, stored it in `Mutex<Option<...>>` so the pyclass is `Send + Sync`, removed `unsendable`, and added main-thread and cross-thread await tests. The stale limitation test was updated in a separate `test(rust)` commit because amending was not allowed.

**Lesson:** A `#[pyclass]` that is not `unsendable` must be both `Send` and `Sync`; interior mutability is the minimal way to keep a consumed `Option<BoxFuture>` while satisfying both. Limitation audits must move with the limitation.

### Async impl methods were silently synchronous

**Symptom:** An `async fn` inside an `impl` block was emitted as a plain synchronous Rust method, so native code returned the value directly instead of a `PyFuture`.

**Cause:** `generate_fn` applied the async lowering only when `not as_method`; the method path dropped the `async` keyword without an error.

**Fix:** Async `&self` methods now return `PyResult<PyFuture>` and wrap the body in `py_future(async move { ... })`. Referenced fields are cloned into owned locals and `self.<field>` is aliased to them before the move. Async `&mut self` methods are also supported: `PolyglotBorrowGuard::acquire_mut` rejects overlapping calls, all fields are cloned before `async move`, and writes are committed only when `__async_res.is_ok()`. By-value receivers, bare `self` uses, and non-`Clone` payload-enum fields remain unsupported. The known-limitations test now pins the borrow-guard lowering, and a native async-method test covers the supported paths.

**Lesson:** A silent synchronous fallback hides the absence of async semantics. Unsupported receivers should fail at translation time with a clear message rather than producing code with different behavior.

### Real async event loop (v0.3.6)

**Symptom:** Native futures were polled with a no-op waker, so a future that returned `Pending` could only make progress when Python called `PyFutureIterator.__next__` again. Timers busy-waited, and Python `asyncio` could not await a pending native future without blocking.

**Cause:** The runtime had no source of external wakeups. `PyFutureIterator` had no bridge to the running `asyncio` loop, and `await_with_timeout` polled in a loop with `std::thread::sleep`.

**Fix:** Added a single-threaded reactor in `backends/rust/codegen.py` built on `mio`. Each task has a per-task waker that enqueues it for polling. The reactor owns a deadline heap for timers and registers Unix file descriptors for readiness. `PyFutureIterator` now creates an `asyncio` future on the running loop when a poll returns `Pending`, and the reactor completes it with `loop.call_soon_threadsafe`. `await_with_timeout` waits on a condition-variable waker with the GIL released. The generated `Cargo.toml` adds `mio` with `os-poll` and `os-ext`.

**Lesson:** A no-op waker is only sufficient for futures that are always ready. Real async needs a wake source, a task queue, and an explicit bridge to the host event loop; otherwise "async" is just polling.

### Status

M5 is complete. Commit 1 also removed the thread-affinity limitation; commit 3 added drop-based cancellation. v0.3.6 replaced the no-op waker with the real reactor, timers, fd readiness, and the `asyncio` bridge described above.

- `pytest -q`: 907 passed, 5 skipped, 19 deselected.
- `pytest -q -m slow`: 19 passed, 912 deselected.
- `pytest -q tests/test_native_n5.py`: 62 passed, 2 deselected.
- `pytest -q tests/test_known_limitations.py`: 16 passed.

## M-T0a: Python match on Option and Result

**Symptom:** In the Python backend, `match Some(1) { Some(x) => x, None => 0 }` took the `None` arm, a bare `None` pattern raised `NameError: name 'None_' is not defined`, and `Ok`/`Err` patterns produced `int(None)` errors. Native matching already worked because the code generator emits real Rust patterns.

**Cause:** The Python pattern lowerer treated every `PatEnum` payload as a tagged tuple (`(variant, payload)`) and lowered `PatPath` through the user-path helper. Built-in Option/Result values are instances of the internal `_Option`/`_Result` runtime classes, so neither representation applied.

**Fix:** `_pattern_test_bindings` now recognises the built-in variants `Some`, `None`, `Ok`, and `Err`, including qualified forms such as `Option::Some` and `Result::Err`. It emits `isinstance(..., _Option)`/`_Result` plus `is_some`/`is_none`/`is_ok`/`is_err`, binds payloads through `unwrap`/`unwrap_err`, and applies nested payload patterns recursively. Wrong arity is rejected with a translation error. Bare variant names are treated as the prelude variants unless the scrutinee type is a known user enum; user enums can always qualify their patterns. Match scrutinees are now evaluated once, in both expression and statement position, instead of once per test.

**Tests:** `tests/test_native_n5.py::test_python_option_result_match_patterns`, `::test_native_option_result_match_patterns`, and `::test_python_option_result_match_arity_errors` cover direct construction, typed `None`, wildcards, qualified patterns, nested payloads, function-call scrutinees, guards, and arity rejection. The GUIDE Option/Result `match` examples were restored.

**Lesson:** Built-in generic types and user enums need different runtime representations. Pattern lowering must branch on the built-in constructors before falling back to the user-enum tuple encoding.

## M-T0b: package version drift

**Symptom:** `pyproject.toml` declared version `0.3.0` while `SPECIFICATION.md` was already at v0.3.6.

**Fix:** Set the package version to `0.3.6` and add `tests/test_packaging_config.py::test_version_matches_specification_title`, which compares the package version with the SPEC title. The test fails on future drift in either direction.

**Lesson:** Generated or manually recorded version numbers need an executable check; prose alone cannot keep two files aligned.

## M-T1–M-T3: bundled standard library

**Goal:** Ship a zero-dependency standard library as pure `.poly` modules and make it reachable from any source file without a package manager.

**Resolution:** `include_expander.py` treats the `std:` prefix as a reserved namespace. `resolve_std_include` resolves names against `Path(__file__).resolve().parent / "stdlib"`, appends `.poly` when the name has no suffix, rejects absolute names and paths that escape the stdlib root with `E006`, and reports missing modules with `E006`. Bare `include("std:...")` is accepted at item position for compatibility with the directive's call syntax; it remains a parse error inside a block.

**Deduplication:** Only resolved `std:` paths enter the standard-library dedup set, and only after a successful expansion. That keeps genuine cycles as `E005` while allowing `std:numpy` to be included by the program, `std:linalg`, and `std:prelude` without duplicating `NdArray` or its impl blocks. Ordinary include paths are not deduplicated; the existing duplicate-splice contract is unchanged.

**Modules:** `math` (integer helpers plus pure-`.poly` Newton/Taylor `sqrt_f64`/`exp_f64`), `algo` (sorts, searches, reductions, `unique`), `str_utils`, `collections` (`Stack`, `Queue`, `SetI64`, `Counter`), `numpy` (dense `NdArray`), `linalg` (Gauss-Jordan inverse and Gaussian-elimination solve), `random` (Xoshiro256** seeded by SplitMix64), and `prelude`. All use only language constructs that both backends support: `[...].to_vec()`, `"...".to_string()`, `match` instead of `Option::map`, explicit `as` casts, and `format!` instead of native `String + String`.

**Backend fixes found by the stdlib:** The parser now applies Rust's rule that a `{` in an `if`/`while`/`for`/`if let`/`match` scrutinee starts the body, not a struct literal, so `if a < b { a } else { b }` parses correctly. The Python translator infers struct types for unannotated `let` bindings and struct fields, dispatches user `impl` methods before built-in `Vec`/`String` rewrites, and uses `deepcopy` for `.clone()` so nested vectors do not alias. The native codegen prefers user methods, emits `#[staticmethod]` for receiver-less associated functions, lowers method `Result<T, String>` returns to `PyResult<T>`, and infers types through field, call, and `match` expressions.

**Packaging and tests:** `stdlib` is included in `[tool.setuptools.packages.find]`, and `stdlib/*.poly` is declared as package data. `tests/test_std_include.py` covers resolution, traversal, cycles, and deduplication. `tests/test_stdlib.py` compiles every module on the Python and native backends, checks the math invariants (`A.matmul(&A.inv()?) ≈ I` within `1e-9` and exact `solve` roots), verifies the reference RNG sequence, and covers `E006` and wheel metadata.

**Lesson:** A textual include mechanism needs an explicit namespace and an explicit dedup policy once it starts shipping shared definitions. Keeping dedup limited to `std:` preserves the documented behaviour of ordinary includes while making a prelude safe to include anywhere.

## Frames H–K: sound bounded approximations, never universal proofs

**Symptom:** Termination, aliasing, schema migration, and refinement are undecidable or environment-dependent in general. A naive "verifier" either overclaims or silently drops the hard cases, which is worse than refusing them.

**Cause:** The interesting facts are not in the program alone. A structural variant must be declared and checked at each recursive call; a points-to set is only sound as a declared over-approximation; a total field map and a rollback plan are properties of the caller's schema pair; a mutation score measures test sensitivity, not correctness.

**Fix:** Each frame exposes an explicit finite model and reports its boundary instead of hiding it. Frame H uses a bounded symbolic IR with an interval solver: exhaustive step/unroll/path/timeout limits produce `E008`/`E004`, `Unknown` feasibility is never reported as proved, and infeasible-path witnesses preserve symbolic atoms so the conflict is genuinely minimized. Frame I accepts caller-declared variants, infers only counted/monotone loop bounds, and labels everything else `UnboundedOrUnknown`; fuel is charged through the sandbox's replayable meter. Frame J computes points-to sets with range-overlap and TOCTOU windows, rejects lossy or ambiguous migrations with `E008`, and writes capsules only under a caller-supplied temp root; `MAP_JIT`, raw FFI, and PEP 667 frames are recorded as hazards or explicit boundaries. Frame K generates deterministic parsed cases, isolates mutations in symlink workspaces, and records exact commands and outputs while stating that passing is bounded.

Several defects were caught by the focused suites during construction: the parser wraps `return`, loops, and assignments in `ExprStmt`, so Frame H had to lower those wrappers; negating a guard needs the complement operator, not the swapped-operand form; nested branch/loop states had to propagate through a mutable child list or dead guards disappeared; rendered strings could not be re-minimized, so symbolic atoms are retained off the wire; `digest()` recursed through `as_dict()` in Frames I/J until it hashed a payload without the digest; and hazard detection needs two aliasing pointers to be meaningful.

**Gate wiring:** The `research-frames` stage runs the four focused suites and an injectable in-process spec oracle between `hard-frames-parity` and `diff-fuzz`. The default oracle evaluates real frame functions without spawning native, JIT, or WASM code, and all caches stay under caller-supplied roots so `git status --short` remains clean.

**Lesson:** A verifier earns trust by naming exactly what it did not prove. Bounded results with explicit `Unknown`, bound, and timeout diagnostics compose into a release gate; unconditional claims about undecidable properties do not.

## Build performance — APFS zero-copy target seeding for isolated native builds

**Symptom:** Default single-threaded `pytest -q` took over 21 minutes and exhausted temporary disk space because every isolated test `cache_dir` cold-compiled `pyo3` and `mio` from scratch.

**Cause:** `_seed_incremental_target` only ran for `incremental=True` builds and only searched inside `self.cache_dir`, missing prebuilt dependencies in `~/.cache/polyglot-native`.

**Fix:** Extended `_seed_incremental_target` to include `~/.cache/polyglot-native` as a fallback seed root and invoked it during standard `NativeBackend._build()` when `build_dir/target` is absent, cloning prebuilt dependencies via APFS `cp -Rc` (or `--reflink=auto`).

**Lesson:** Content-addressed isolation still benefits from read-only dependency seeding; copy-on-write cloning cuts full test suite runtime from ~21m 53s to ~3m 06s without duplicating disk footprint.

## Zig backend expansion — user calls, `if / else`, and struct field inference

**Symptom:** Zig backend programs could not call user functions with narrow integer parameters (`u8`/`usize`), failed when `if` appeared without `else` in statement position, and mis-inferred `f64` struct fields as `i64` (emitting `@intCast` instead of `@intFromFloat`).

**Cause:** `ZigCodegen` did not record function parameter types or struct field types during `_scan`, emitted expression-position `if` blocks without an `else` arm in statement position, and lacked `Binary` float propagation into `_emit_cast`.

**Fix:** Recorded `_fn_params` and `_struct_fields` in `_scan`, added `_coerce_call_arg` for narrow integer arguments, lowered `else`-less `IfExpr` as Zig statement blocks, and propagated `f32`/`f64` through `Field` and `Binary` inference.

**Lesson:** Even when structs stay internal to Zig (non-C-ABI), accurate field and parameter type tables are essential so casts and calls emit valid Zig builtins.

- Covered by `tests/test_zig_backend.py::test_zig_user_fn_calls_if_else_and_struct_fields`.

## Comprehension pass — bugs found while making the project teachable

Scope: while splitting `GUIDE.md` into a beginner path plus `docs/advanced.md`,
adding `polyglot new` / `polyglot explain`, hardening `stdlib`, and writing
task-oriented examples, four defects surfaced that no existing test caught.
They are recorded here with the same layout used by the N-series entries.

### Bug 1 — `check_program` used before it was imported

**Symptom:** Every `polyglot run` failed immediately with
`error: name 'check_program' is not defined`, including
`polyglot run examples/vec_ops.poly`.

**Cause:** Three files (`backends/python/translator.py`,
`backends/rust/codegen.py`, `backends/wasm/validation.py`) carried duplicated
blocks left by a repeated scripted edit: `self._proven_terminating =
check_program(program)` appeared above the local import that defines
`check_program`, the import line itself was written
`check_function, check_program, check_program`, and the WASM validator
referenced a `program` name that only existed in a different scope.

**Fix:** One local import at the first use site, duplicated statements removed,
and the WASM preflight now computes `proven = check_program(program)` once and
passes it into `_validate_item` instead of relying on an enclosing name.

**Lesson:** A scripted edit across several files needs an import-time smoke test
(`polyglot run` on a known example), not just a syntax check per file.

### Bug 2 — `reverse_text` indexed UTF-8 strings by byte

**Symptom:** `reverse_text("café")` raised
`'utf-8' codec can't decode byte 0x80` on the Python backend and returned
garbage on the native backend; `reverse_text("a😀b")` was worse.

**Cause:** `stdlib/str_utils.poly` built the result with `&text[i..i+1]`,
which slices at byte offsets. Any code point outside ASCII straddles several
bytes, so the slice is not a `char` and the conversion fails.

**Fix:** The function now indexes `text.chars()` and appends with
`format!("{}{}", out, chars[i])`. `is_palindrome` compares characters instead
of bytes, and `pad_left` / `pad_right` treat the requested width as a count of
Unicode scalars with a comment stating that choice.

**Lesson:** In a `String` type backed by UTF-8, byte offsets are never a
substitute for character positions. `tests/test_stdlib_unicode.py` now guards
this with a bit-mask probe so each behaviour can be checked in isolation on
both backends.

### Bug 3 — the native cache reused artifacts it did not build

**Symptom:** 14 cases in `tests/test_native_n2a_patterns.py` and
`tests/test_spec_conformance.py` reported "DID NOT RAISE" where a
`RustCompileError` was required — for example a `match` arm binding the same
name twice, which `rustc` rejects with `E0416`. The same compile reported
`reused: True` and exposed a namespace containing only `n8_valid_len`, a
function from a different program.

**Cause:** `_seed_incremental_target` clones another build's `target/`
directory into a fresh cache entry to keep `pyo3` and `mio` warm (see the
APFS seeding section above). That directory can already contain
`libpolyglot_native.dylib`, and `_is_built` treated the presence of any
extension file as "this source is compiled". A program that had never been
built was therefore loaded from someone else's module, so no compile error
could ever occur.

**Fix:** `_is_built` now requires `<build_dir>/.polyglot-manifest.json` with a
`module` equal to the requested module name, a `source_hash` equal to the
cache entry name, and an `extension` that actually exists in the entry.
`_build` writes that manifest after a successful cargo run;
`_build_incremental` already wrote an equivalent one.
`tests/test_native_cache_manifest.py` pins the four rejection cases and the
one acceptance case.

**Lesson:** A content-addressed cache must verify its own identity from
metadata it wrote; inferring "done" from the shape of files on disk is exactly
the assumption that seeding breaks.

### Bug 4 — the fix for Bug 3 broke a caller that tolerates a missing artifact

**Symptom:** `tests/test_rust_compile_error.py::test_warning_only_cargo_result_does_not_raise`
failed with `RuntimeError: No extension module found`.

**Cause:** The manifest was written by calling `_find_extension`, which raises
when cargo exits successfully without emitting a library — a state the
existing warning-only test intentionally produces.

**Fix:** The manifest step uses the quiet lookup and writes nothing when no
extension exists; such an entry simply rebuilds next time.

**Lesson:** A verification step added after an existing success path must not
tighten that path's contract for callers that already relied on it.

### Status after this pass

- Full fast suite: **3258 passed, 6 skipped, 31 deselected.**
- Native pattern and spec-conformance failures: 14 → 0.
- All three bugs are covered by tests that fail if the behaviour returns.

## Expansion frontier — five bounded models, no overclaiming

The challenge asked for five surfaces: cluster/location-transparent actors,
deterministic simulation testing, a hygienic cross-backend macro engine, a
zero-copy shared-memory arena, and a self-hosted compiler core. Each landed as a
model with a written limit (SPEC 10.47–10.51) instead of a claim, because each
full version needs infrastructure this repository does not have (sockets and
persistence, a real preemption model, a surface macro syntax, a second compiler
generation).

**Why models still earn their place:** they make the *decision logic* testable.
Quorum election, epoch fencing, seeded tie-breaking, capture avoidance, FIFO
release and digest fixed points are all properties you can break with a small
change, and now each has a named test file. When the heavier version arrives, the
tests describe the behaviour it must keep.

**Deliberate choices:**

- The cluster module reuses `Cluster`, `LeaseManager` (`bump_epoch`/`fencing`),
  `wire.encode_frame`/`decode_frame` and `DistributedError` rather than building
  a second transport. Heartbeat state is kept on the cluster so two calls form
  one timeline.
- Freezing on a split is the default. A minority that keeps accepting writes is
  the failure mode split-brain names, so no quorum means no writable group and
  no epoch change.
- DST ties break on a hash of the seed rather than `random.shuffle`, so the same
  seed reproduces the same trace across processes and Python versions.
- Reclaim is whole-arena and requires an epoch that advances. Being blunt and
  explicit is better than a per-slot free list that can be wrong silently.
- Stage 2 re-reads only canonical IR shapes. If it accepted anything, the
  fixed-point check could pass by re-printing garbage that proves nothing.

### Bug 1 — `Sorted` comparisons on dataclass payloads

**Symptom:** the first scheduler draft used `sorted(key=(at_ms, tie_key))` with
the operation object as the last tuple element. Python compares tuples
element-wise, so equal keys reached the `SimOp` dataclass and raised
`TypeError`.

**Cause:** the sort key carried the object itself instead of a total order over
keys.

**Fix:** include the original index before the operation, making the tuple
totally ordered without ever comparing payloads.

**Lesson:** a deterministic scheduler needs a *total* key, not a mostly-unique
one.

### Bug 2 — `PillarError` has no `context` keyword

**Symptom:** five DST tests failed with
`PillarError.__init__() got an unexpected keyword argument 'context'`.

**Cause:** the signature in `runtime/diagnostics.py` is
`(code, message, *, reason, help_text, note, line, col, span)`; the DST module
invented a `context=` argument from memory of a different codebase.

**Fix:** dropped the keyword and moved the extra detail into the message.

**Lesson:** read the diagnostic constructor before writing new call sites; the
five-line format is the contract, not a suggestion.

### Bug 3 — the ring holds `N-1`, and the test assumed `N`

**Symptom:** `test_full_ring_refuses_the_push` expected the second push into a
three-slot ring to fail; it succeeded.

**Cause:** the classic ring-buffer invariant: with `head == tail` meaning empty,
one slot must stay unused to distinguish empty from full.

**Fix:** the test now pushes `N-1` payloads before expecting `-1`, and the
docstring in `arena.push` states the invariant.

**Lesson:** document capacity as `slots - 1` at the API, or every caller will
assume `slots`.

### Bug 4 — exported memoryviews block `mmap.close()`

**Symptom:** `BufferError: cannot close exported pointers exist` when a test
closed an arena with an outstanding `RingLease`.

**Cause:** `pop` returned a `memoryview` over the mapping and nothing tracked it;
`mmap.close()` refuses while any view is exported.

**Fix:** the arena keeps a list of live views, drops each on `release`, and
`close` releases them all first.

**Lesson:** zero-copy hands out a lifetime; whoever hands it out must own the
release bookkeeping.

### Bug 5 — the IR reader assumed one top-level form

**Symptom:** a two-function program failed stage 2 with
`IR has trailing tokens after the program`.

**Cause:** `parse_ir` read a single root and then demanded end-of-input, but
`emit_ir` writes one line per function.

**Fix:** read top-level forms until the token stream is exhausted.

**Lesson:** a canonical printer and its reader must share the same notion of
"program"; one-form and many-form are different grammars.

### Bug 6 — the subset tokenizer had no `=`

**Symptom:** `let sum = x + y;` failed with `unexpected character at offset 34: ' '`.

**Cause:** the token regex listed `==` but not the single `=` used by `let`, so
`re.match` failed at the space before it and reported the whitespace.

**Fix:** add `=` to the token alternation; the parser already required it.

**Lesson:** a tokenizer error pointing at whitespace usually means the *next*
character is unrecognised.

**Baseline after this batch:** 3340 passed, 6 skipped, 31 deselected (fast
suite); the five new test files add 82 tests and no new error codes.

## Ownership checking (E009) — parity by construction

The README listed "move checking is a parity gap" as a known limitation: the
same `.poly` file could pass on the Python backend and fail on the native
backend with rustc's "use of moved value". Closing that gap needs the rule in
one place, not in two backends.

**Design:** `backends/move_check.py` walks the shared AST between parsing and
code generation. `TranslateError`-style formatting is reused: one `E009` with
the binding name, the line it moved on, and the line that reused it, plus a
span when the node has one. `PythonBackend.translate_program` and
`NativeBackend.build` both call it, so `run`, `check`, `exec`, `compile` and
`build` all agree. The pass is bounded: it models locals with a statically
known type and reports only what it can prove; unknown types and unmodelled
method semantics are left to backend, as SPEC 8.16.5 requires.

### Bug 1 — branching on a diverging branch produced false positives

**Symptom:** Four shipped `stdlib` modules were rejected by the new pass:
`algo` (`bubble_sort`), `random` (`shuffle`), `str_utils` (`pad_left`), and
`prelude` (which includes them). Every message pointed at a `return` inside a
guard followed by a later use of the same binding.

**Cause:** the pass merged the state of both `if` branches unconditionally, so
`if n < 2 { return out; }` marked `out` moved on the fall-through path even
though that branch never reaches the code after the `if`. Rust does not work
that way: a diverging path contributes nothing to the join.

**Fix:** `terminates_block` / `terminates_expr` recognise `return`, `break`,
`continue`, `panic!` and `if`/`match` where every arm diverges. A diverging
branch merges as the entry state, a diverging loop body leaves the exit state
untouched, and statements after a diverging statement are treated as
unreachable. All four modules then passed, which matches rustc.

### Bug 2 — array-literal `vec![...]` hid the element type

**Symptom:** `let words = vec![String::from("a")]; take(words[0]);` was
accepted by the pass even though the native backend rejects it with
"cannot move out of index".

**Cause:** the parser lowers `vec![a, b]` to an `ArrayExpr`, and the checker's
element-type helper only understood `Vec<T>` generics, so `[String]` produced
no element type and `is_copy(None)` stayed quiet.

**Fix:** `_element_type` understands the `[T]` form as well. The parity table
now pins the index case to `cannot move out of index of 'words'`.

### Bug 3 — the pass could not be imported by the installed CLI

**Symptom:** `polyglot run` failed with `No module named 'move_check'` while
`pytest` passed, because the editable install ships only the modules listed in
`pyproject.toml`.

**Cause:** the module lived at the repository root, which is neither a
`py-modules` entry nor a package.

**Fix:** it moved to `backends/move_check.py` and is imported as
`backends.move_check`. `pyproject.toml` stays untouched.

### Status after this pass

- `tests/test_move_parity.py`: 8 allowed programs (run on both backends) and
  12 rejected ones that must raise the same `E009` headline and line pair.
- Full fast suite: **3258 passed, 6 skipped, 31 deselected**; slow suite
  **31 passed**.

## Zig-exclusive surface — intrinsics, packed layout, unchecked bodies

The Zig backend is explicitly not one of the two parity backends (SPEC 8.12.1),
which makes it the right place to carry capabilities the Python and native
backends have no way to model: hardware bit operations, an exact bit layout, and
a per-body safety switch. Eight named intrinsics and two attributes landed
against real `zig 0.17.1` compilation rather than a mock.

**Why a table instead of inline checks:** every intrinsic has four facts that
must stay consistent — the Zig builtin it maps to, the operand widths it
accepts, the result type it produces, and the diagnostic to raise when the
operand is wrong. `zig/intrinsics.py` holds them once, and the backend, the
tests and the Python mirror all read from it. The mirror (`mirror()`) computes
the same answer in Python, so the tests compare Zig's result against an
independent implementation instead of against a constant someone typed.

**Deliberate choices:**

- Counting intrinsics widen to `i64`; `bswap!`/`bitreverse!` keep the operand
  type. Widening a `u64` byte swap would truncate the top half, and narrowing a
  count would lose the meaning.
- Widths come from the inferred polyglot type, with `usize`/`isize` modelled at
  64 bits. An unannotated identifier is `i64` rather than "whatever the machine
  is". Guessing would produce answers that change with the platform.
- `#[packed]` refuses floats outright instead of inventing a layout. A packed
  struct is a claim about bits; a byte-order-independent bit count for `f64`
  would be a claim this backend cannot back up.
- `#[unchecked]` sets `@setRuntimeSafety(false)` as the first statement of its
  own body, so the blast radius is one function. The emitted `std.debug.assert`
  bounds guards stay, because `#[unchecked]` is about arithmetic overflow, not
  about removing checks the caller was promised.

### Bug 1 — the `bswap` mirror reversed the wrong way

**Symptom:** `mirror("bswap", 0x12345678, "u32")` returned `0x12345678`, i.e.
its own input, so the cross-check agreed with any Zig result at all for
palindromic-looking cases and silently passed.

**Cause:** the mirror reversed the integer's *bits* over the declared width
instead of reversing the byte order. For a 4-byte value that reverse-twice
sequence is the identity, which is exactly why it looked plausible.

**Fix:** split the value into `width // 8` bytes big-endian, reverse the byte
sequence, and re-assemble big-endian. `0x12345678` now yields `0x78563412`, and
the Zig test asserts that value rather than the input.

**Lesson:** a mirror that can only return its input is not a check. The test had
to be rewritten so the expected value differs from the argument.

### Bug 2 — `sizeof!` returned 4 for a 24-bit struct

**Symptom:** `sizeof!(Two)` for `struct Two { a: u12, b: u12 }` returned 4,
while `bitsizeof!` said 24. The first test expected 3.

**Cause:** `@sizeOf` reports the size of the *backing integer* after alignment,
and Zig rounds a 24-bit integer up to its ABI alignment of 4 bytes. Nothing was
wrong with the lowering; the expectation was.

**Fix:** the test now expects 4 and states why, and the docs and SPEC 10.52
split the two semantics: exact layout claims use `bitsizeof!`, byte-size claims
use `sizeof!` and accept the rounding. Without that split, a caller comparing
`sizeof!` against a hand-summed bit count would see a contradiction the
backend never promised to resolve.

**Lesson:** when a query wraps a platform rule, assert the platform rule in the
test and name it in the docs, rather than adjusting the implementation until it
matches an assumption.

## Zig-exclusive surface, second batch — overflow, rotation, conversion, buffers

The first batch gave the Zig backend a bit-level and layout surface. The second
batch fills the gaps that first batch left in the *arithmetic* story, and adds
the two things the subset table had admitted were missing: float/integer
conversion and byte-buffer memory operations.

**What landed:** `add_with_overflow!`/`mul_with_overflow!` (flag as `i64`),
`wrapping_add!`/`wrapping_mul!` (wrapped value at the operand width), `rotl!`/
`rotr!`, `int_from_float!`/`float_from_int!`, `alignof!`, `memcpy_bytes!`/
`memset_bytes!`, and `Simd::reduce_and`/`or`/`xor`. All of them were probed with
`zig test` on 0.17.1 before any lowering was written, so the emitted shapes
(`@addWithOverflow(...)[1]`, `std.math.rotl(u32, x, @as(u32, @intCast(n)))`,
`@memcpy(dst[0..n], src[0..n])`) are the ones the compiler actually accepts.

**Deliberate choices:**

- The overflow report splits into two names instead of returning a struct.
  `@addWithOverflow` produces a `.{ value, flag }` tuple, and struct
  construction is not lowered (8.12.9), so a two-field return type would have
  forced a half-finished struct feature into an intrinsics batch. Two entry
  points that index the tuple keep the batch honest and small.
- Three arithmetic modes now exist side by side: checked `+` (traps), wrapping
  (`wrapping_add!` or `#[unchecked]`), and saturating (`+|`). Naming the middle
  one explicitly is the point: before this batch, "wrap instead of trap" was
  only reachable by dropping safety for a whole function body.
- `rotl!` casts the count with `@intCast`, so an out-of-range count traps. The
  alternative — masking the count modulo width — hides a caller bug behind a
  plausible answer.
- `alignof!` was added instead of `offsetof!`. That is not an arbitrary
  preference: probing showed `@offsetOf` on a `packed struct` reports `0` for
  every field (the fields share one backing integer) and on a plain struct the
  fields may be reordered. An `offsetof!` would therefore answer `0` or a
  non-declaration order, and both are wrong for the question "where is this
  field". `offsetof!` is skipped and the reason is written into SPEC 10.53.
- `memcpy_bytes!` takes one `count` and builds both views from it, so the two
  lengths cannot disagree; overlap is documented instead of detected.

### Bug 1 — the examples runner and the parity suite each had their own marker list

**Symptom:** the first batch's new example was picked up by the slow
cross-backend parity suite as a Python/native case, because that suite's list of
"Zig-only" markers still named only `+|`/`SimdN<`/`#[parallel]`.

**Cause:** two tests kept two copies of the same list. The fast-suite failure
(`zig_intrinsics.poly is not listed in examples/README.md`) was the visible half;
the slow-suite misclassification was the half that would only appear in a slow
run.

**Fix:** `zig/features.py` now owns `ZIG_ONLY_SOURCE_MARKERS` and
`is_zig_only_source()`, and both `tests/test_f1_cli.py` and
`tests/test_cross_backend_parity.py` call it.

**Lesson:** when two test files need the same "which programs does this backend
own" answer, the list belongs next to the backend, not next to one test.

### Bug 2 — a rotate expectation was wrong, not the lowering

**Symptom:** the first `zig test` probe failed on `rotl(0x12345678, 5)`, and the
value the test expected was `0x91A2B3C0`.

**Cause:** the expectation was arithmetic I had done in my head; the real answer
is `0x468ACF02` (the low five bits `0x18` land at the top). The lowering was
already correct.

**Fix:** recompute against the mirror formula, then assert the mirror value in
the test instead of a hand-computed constant. `mirror_rotate` exists so the test
and the emitted code cannot both be wrong in the same way.

**Lesson:** a failing probe is evidence about *someone's* arithmetic, not
necessarily the compiler's. Cross-check before editing the lowering.

## The Linux CI segfault — `RTLD_DEFAULT` is not -2 everywhere

**Symptom:** the ubuntu release gate failed at `pytest-full ... [exit -11]` while
the macOS job on the same commit passed, and the rest of the gate was green. The
fault handler (added hours earlier) named the frame:

```
Fatal Python error: Segmentation fault
  File "runtime/hotpatch/trampoline.py", line 577 in resolve_symbol
  File "tests/test_quantum_hotpatch.py", line 972 in test_got_discovery_finds_a_bound_symbol
```

**Cause:** `RTLD_DEFAULT` was written as `ctypes.c_void_p(-2)`, which is what dyld
uses for "search every loaded image". glibc spells it `NULL` and treats *any*
other handle as a `link_map *`, so `dlsym(0xfffffffffffffffe, "getpid")` reads
that address and dies. It is not an error the caller can observe: there is no
return value to test, no `errno`, no exception — the interpreter is gone. Verified
directly on x86_64 Linux: `c_void_p(0)` returns the address, `c_void_p(-2)`
segfaults. macOS never runs the branch that fails, which is why a one-line
constant could pass 3,513 tests locally and still kill the Linux job.

**Fix:** the handle is now chosen per platform (`-2 if _DARWIN else 0`), with the
reason written next to it, and `test_rtld_default_carries_the_platform_value`
asserts the value on either platform so the constant cannot silently drift back.

**Symptom, second round:** the gate ran again with that fix and `pytest-full`
still ended at `exit -11` — but one frame further along, inside the scan that was
only reachable now that `dlsym` returned:

```
Fatal Python error: Segmentation fault
  File "runtime/hotpatch/trampoline.py", line 657 in _elf_got_slots
  File "runtime/hotpatch/trampoline.py", line 627 in find_got_slots
  File "runtime/hotpatch/trampoline.py", line 813 in discover
```

**Cause:** the Linux fallback scanned *every* writable mapping from
`/proc/self/maps` and read 8 bytes at each address with
`ctypes.c_void_p.from_address`. Heap, stack, `[vvar]` and anonymous regions have
no PLT cells in them, and a writable mapping that is not readable (or one a
native library has already released) faults on the first read. Two things were
wrong at once: the scan read memory it had no business reading, and it filtered on
`w` without checking `r`.

**Fix:** the scan now requires a readable, writable, file-backed mapping whose
path is not a bracketed pseudo-file, and skips anything above a 96 MiB budget, so
it touches the data segments of loaded objects only — which is the only place a
bound GOT cell can live. On the Linux clone that is 800 KiB across 9 mappings,
14 ms, versus every writable page in the process before. `_read_proc_maps` now
carries the readable bit, `_page_protection` uses it instead of assuming
`PROT_READ`, and `test_elf_scan_touches_only_readable_file_backed_mappings` stubs
the mapping table against a real heap buffer so the rule is tested on macOS too.

**Lesson:** two of these three failures were invisible from the platform the tests
normally run on, and the only reason either was found is that the gate was changed
to keep the failing check's full output and print the fault handler's own block.
An `exit -11` with a 25-line tail of addresses would still be an open bug. The
deeper lesson is about the diagnostic itself: "scan all writable memory" is a
sentence that sounds bounded and is not — the bounds were never written down, so
nothing could check them.

## pylint 9.19: one artifact, and nine import cycles that were real

**Symptom:** `pylint . -j 4` rates the tree 9.19/10 and prints a hundred-plus
`R0801` (duplicate-code) blocks plus ten `R0401` (cyclic-import) blocks, every
last one headed `debug/timetravel.py:1:0`. That file is a small debug helper and
duplicates none of it.

**Cause:** both checks are graph-level. `duplicate-code` compares the modules it
has seen against each other and `cyclic-import` walks the aggregated import graph;
both finalise after the per-file pass, so the message is attached to whichever
module happens to be current when they fire — the last one processed. Verified by
running `pylint --disable=all --enable=R0801 diagnostics/format.py
diagnostics/telemetry.py`: the two blocks come back under
`diagnostics/telemetry.py:1:0`, and the actual pair only appears inside the body
of the message (`==diagnostics.format:[81:95]` /
`==diagnostics.telemetry:[112:126]`). The header file is not the duplicate and
`debug/timetravel.py` is not the culprit.

**Fix:** no duplicate block was touched. Seven of the ten cycles came from one
place: `backends/base.py` held `get_backend()`, whose body imports each concrete
backend, while every backend imports `BackendBase` from `base`. The imports were
already lazy, so nothing failed at runtime, but the module graph carried a cycle
per backend. `get_backend()` now lives in `backends/registry.py`, `base` imports
nothing from the backends at any level, and `backends/__init__.py` still exports
the factory, so `from backends import get_backend` is unchanged. The only in-tree
caller of `from backends.base import get_backend` was `tests/test_n7_usize.py`.
R0401: 10 → 3.

**Lesson:** pylint counts a function-local import as a module edge, which is why
"the import is lazy, so there is no cycle" — true for the importer — still reports
as `R0401`. The three that remain have that same shape inside a single backend
family (`move_check ↔ borrow_checker`, `rust.compiler ↔ rust.codegen`,
`wasm.codegen ↔ wasm.aggregates`): one side owns an exception class, the other
imports it late. Clearing them means relocating those classes to standalone
modules — churn with no runtime benefit, so they stay, documented rather than
silenced with a disable.

**Duplicate code, deferred.** The `R0801` pairs are 5–15 line per-module helpers
(`_text`/`_integer`/`_fail`, the `"i8"…"u128"` width tables, `__all__` re-export
lists) plus the HIR/MIR twins. They exist because each module keeps its own
validators; merging them is a cross-module refactor with a wide blast radius and
is not something a lint pass can do. Recorded here so the rating is not read as an
unfinished cleanup.

First batch merged: the four literal scanners (`raw_string_prefix`,
`string_literal_end`, `char_literal_end`, `token_end`) now live in
`compiler/frontend/lexeme.py` and are imported by both `frontend/lexing.py` and
`frontend/framework.py`. The two copies had already drifted — the framework one
returned `(start, False)` for a call not starting at a quote, the lexing one
scanned to end of file — and both are on the stricter contract now. The same
round made `api.visualizer.line_col_to_offset` public and deleted the
byte-identical `_offset_for_line_col` from `api/visualizer_server.py`.

Second batch merged: the recovery machinery (`RecoveringLexer`,
`RecoveryLexError`, `dispatch_one`, `recovery_stop`) moved to
`compiler/frontend/lexer_recovery.py`. The two copies differed only in the
exception class they raised, so the class is shared and both modules catch it.
That leaves one block between `lexing.py` and `framework.py` — the eight-line
recovery loop, whose per-error payload differs (`_byte_offset` records vs
`_make_record`) — and it is left alone deliberately.

## The incremental-rebuild test was timing a warm scope

**Symptom:** `pytest -q` failed
`tests/test_native_skeleton.py::test_incremental_rebuild_only_recompiles_changed_function`
with "incremental rebuild burned 6.69s of CPU vs 6.01s for the initial build" —
the rebuild cost more than the build it was meant to beat — while the same test
passed on its own.

**Cause:** the test pinned `cache_scope="incremental-test"`, so every run reused
one cargo `target` directory. A per-run `module_name` kept the *artifact*
distinct, but not the compile cache: once the scope was warm, the initial build
was already as cheap as an incremental one and the 0.75× budget stopped
separating them. Under xdist load the two costs landed within noise of each
other.

**Fix:** the scope is per-run (`incremental-<module_name>`), so the first build is
a cold crate build and the second reuses the `target` it just populated. Still a
child-CPU ratio, not wall clock.

**Lesson:** a timing assertion is only meaningful when the state it measures is
fresh. `cache_scope` reads like test isolation, but it isolates artifacts, not
the compiler's cache.

## Bounded expansion batches — syntax, diagnostics, and native lowering

The earlier note that `while let Some(x) = iter.next()` was out of scope is now
historical: `while let PATTERN = EXPR` is paired in both backends. Python uses a
loop over an `Option`-returning helper, so it no longer depends on Python's
`StopIteration` protocol; native emits Rust's own `while let`.

The same batch adds `let else`, struct update `rest`, structural type aliases, a
single simple `use`, inline `mod`, and labelled `break`/`continue`. Python
lowers non-innermost labels through flags so the control transfer reaches the
named loop; native emits Rust labels. External module files, aliases, globs,
alias generics, and tuple-pattern rewrites stay out of scope.

Standard-library coverage grows in paired steps: Vec gains drain/extract-if,
resize/fill-from-closure, comparator searches and partition point, and
equal-length `swap_with_slice`; String gains in-place-style mutators through
Python rebinding plus iterator materializers; BTreeMap gains first/pop/range and
HashSet gains `is_subset`; `HashMap::entry(k).insert(v)` is emulated natively
with `Occupied`/`Vacant` rather than calling Rust's unstable entry insertion.
Native `extract_if` needs the two-argument `(range, predicate)` form, and
`rsplit_inclusive` is emitted as reversed `split_inclusive` output.

Diagnostics move too. `E009` joins the registered public code table with errno
22 and the ownership-fix hint, mirrored in `zig/abi.py` and the ABI contract.
`PatMacro` is rejected by one shared `E007` helper in both backends, while
`PatConst` lowers to a constant path. The language server validates with
recovering parsing so it publishes every syntax error from one document, and it
converts UTF-16 positions only at the LSP boundary; internal spans stay Python
character offsets. A shared flow pass warns once per block for unreachable code
after `return`.

The located runtime guard now covers an out-of-bounds assignment target on the
Python backend, including compound assignment. That guard is deliberately not
added to native codegen: doing it honestly would require widening fallible
functions to `PyResult` throughout the generated crate, so native assignment
still relies on Rust's bounds panic. That asymmetry is recorded in SPEC 10.54
rather than hidden behind a claimed parity test.

The native codegen batch emits a small, explicit attribute set (`inline`,
`cold`, `must_use` on `Result` functions, and validated `repr(transparent)`),
adds local dead-code allows to generated helpers, lowers immutable `&String` to
`&str` and immutable `&Vec<T>` to `&[T]`, and keeps an owned-`Vec` PyO3 wrapper
because generic slices cannot be extracted from Python. Literal comparisons are
folded to `true`/`false`; no general constant propagation is implied.

## The fast lane: toolchain tests out of the inner loop

**Symptom:** `pytest -q` took 28 minutes on the development machine and 4:40 on a
two-core cloud box, for a suite whose non-native half finishes in under a minute.
Every run paid for the merged native crate (the session fixture compiles all
`SOURCES` into one crate), the Zig and WASM toolchain suites, and one fresh
interpreter per CLI assertion.

**Cause:** two costs were hidden behind the default selection. `addopts` deselects
only `slow` and `generated_heavy`, so `native`, zig and wasm tests run in the inner
loop even though the first of them rebuilds a Rust crate and the others shell out
to `zig`/`wasmtime`. `tests/test_f1_cli.py` also spawned `python -m api.cli` for
roughly every assertion, paying lexer, parser and backend import each time.

**Fix:** `conftest.py` demotes every `native` item to `slow` at collection time
(`tryfirst`, so the `-m` filter sees the marker) with two exemptions that keep the
surface honest: the `test_native_skeleton` module, which exercises
`compile_sources` → emit → load end to end, and a single real `subprocess` CLI
call. Zig and WASM modules are tagged the same way. `_run_cli` now calls
`api.cli.main()` in-process and captures stdout/stderr, with
`POLYGLOT_CLI_SUBPROCESS=1` to restore the old behaviour. `addopts` moves to
`--dist worksteal` and a fixed `--basetemp`. CI gains a non-blocking
`compat` job that runs `-m core_only` on 3.10–3.13, as the ratchet for the
interpreter floor.

**Lesson:** the expensive part of a test suite is usually not the assertions but
the process and toolchain startup each assertion drags in. A test that needs a
compiler is a different category from a test that needs a compiler's output, and
the two belong in different lanes — but each lane needs one canary of the other,
or the split quietly stops testing what it claims to test.

## Reading the source on Python 3.10

**Symptom:** `python3.10 -m compileall compiler backends api runtime diagnostics
tools tests` refused 25 modules. The syntax was not merely old-fashioned, it was
3.14-only: `except ValueError, TypeError:` (PEP 758), `type Span = ...` and
`def f[T](...)` (PEP 695), and an f-string nested inside an f-string with the
same quote character (PEP 701).

**Cause:** the project has run on 3.14 from the start, so the newer grammar was
free. Nothing in the toolchain noticed: ruff's `target-version` defaulted to the
interpreter running it, `requires-python` said `>=3.14.8`, and CI only ever
installed 3.14.

**Fix:** every `except A, B:` is parenthesised (40 sites, 28 files), the three
`type X = ...` aliases became plain assignments (`X = A | B` is a runtime union
from 3.10 on), the nine PEP 695 type parameters became `TypeVar` declarations
(`Generic[T]` bases for the three generic classes, `typing.Self` behind an
`ImportError` fallback because 3.11 owns it), and two nested f-strings compute
their columns before formatting. `[tool.ruff] target-version = "py310"` makes a
3.11+ construct a lint error rather than a runtime one.

**Lesson:** "it runs on the interpreter I use" is not a compatibility claim, and
grammar is the cheapest part of one to check — `compileall` under the old
interpreter answers in seconds what a test matrix answers in hours. The expensive
part is behaviour, not syntax, so the syntax pass is worth doing first precisely
because it is the part that cannot fail silently.

## Lowering the Python floor to 3.10

**Symptom:** `polyglot` refused every interpreter below 3.14.8, with a reason that
named PEP 649. That was true of the grammar too, but only the annotations were
written down: it read as one unavoidable host dependency when it was three
replaceable ones.

**Cause:** three 3.11+/3.14-only constructs had accumulated, each cheap to avoid:

- `tomllib` (3.11) in nine modules, all reading `pyproject.toml`;
- `typing.Self` (3.11) in nine modules, always as an unevaluated annotation;
- eager annotation evaluation, which PEP 649 removes in 3.14 and
  `from __future__ import annotations` removes everywhere.

Nothing caught the last one because the suite only ever ran on 3.14, and the two
`inline_lang` test modules were the only modules in the tree without the future
import — they are the ones that raised `NameError: name 'i64' is not defined` on
3.10.

**Fix:** `_compat.py` serves `toml` (falling back to `tomli`, a conditional
dependency below 3.11) and `Self` (a `TypeVar`), so each has one import site
instead of a version check per module. The two test modules gained the future
import. `requires-python`, `diagnostics/host.py`'s `MIN_VERSION` and its reason
moved to 3.10, the refusal message follows the constant, and the CI `compat` job
lost `continue-on-error` because the four versions it names were measured here:
449 passed, 21 skipped on each.

**Second defect, found by this work:** the native cache keyed builds by source
alone, so a 3.14 `libpolyglot_native.so` was handed to a 3.10 process and died with
`undefined symbol: PyErr_SetRaisedException` — as an `INTERNALERROR` during
collection, not as a rebuild. The key now carries an ABI tag
(`cp310-linux-x86_64`), the manifest records it, `_is_built` rejects a foreign
entry, and a `target/` directory is only warmed from an entry built for the same
interpreter. A build also pins `PYO3_PYTHON` to `sys.executable`, because PyO3
otherwise picks whichever `python3` is first on `PATH` — here, a 3.12 that
produced extensions this process could not import either.

**Lesson:** a floor is a claim about behaviour, and the honest way to find out
what a floor costs is to run under it. The syntax half is mechanical
(`compileall` under the target interpreter, plus a lint target that keeps it
there); the behaviour half is three shims and one import. The expensive part
turned out to be neither — it was the cache, which silently turned a
version-independent artifact into a version-specific one.

## A C99 backend, and what it refuses

**Symptom:** every backend that ran Polyglot natively needed a toolchain the
project already trusted end to end — Rust/PyO3 for `native`, Zig for `zig`,
wasmtime for `wasm`. There was no way to ask "does this front end produce
something a plain C compiler accepts, and does it compute the same answers?"

**Cause:** nothing, in the sense that no bug forced this. The useful finding was
structural: the AST already carries everything a scalar C emitter needs, but the
pieces that make a backend *honest* — a type map, a refusal list, a cache key,
a parity check against the Python backend — were missing.

**Fix:** `backends/c99` emits one translation unit per program and compiles it
with `cc -std=c99 -O2 -fPIC -shared`, then binds the exports through `ctypes`.
The supported slice is `i64`/`f64`/`bool`, `let` (annotated or inferable),
assignment, `if`/`while`/`loop`, `break`/`continue`/`return`, user calls and
numeric casts. Everything else raises `C99UnsupportedError` naming the construct
and the line — ``type `Vec<i64>` ``, `` `for` loop ``, ``labelled loop`` — because
the message is read by whoever holds the source file.

Three parts carry the weight:

- **locals are renamed per scope** (`v1_x`, `v2_x`): Rust allows shadowing in one
  block, C does not, and renaming is cheaper to reason about than emitting
  nested blocks everywhere;
- **`let` without an annotation** needs inference, and the inferencer refuses
  when the type is undecidable rather than defaulting to `i64`;
- **the cache key covers source, compiler path and flags**, so a different `cc`
  never reuses another compiler's artifact — the same lesson the native cache
  taught when a PyO3 build leaked across interpreters.

**Lesson:** the interesting part of a new backend is its refusal list. A backend
that emits plausible C for constructs it does not understand produces wrong
numbers with no traceback; one that refuses by name produces a work item. Nine
parity cases against the Python backend keep the supported slice honest, and they
were written before the emitter was finished precisely so that "it compiles" could
not be mistaken for "it agrees".

## Closure conversion in C99 — capture struct, static callback, call site

**Symptom:** the c99 backend refused every `Closure` node by the single word
"closure", so a form the front end parses, checks and the Python backend lowers
to a lambda had no native lowering at all.

**Cause:** closure conversion is four separate pieces — deciding what the closure
captures, capturing it, producing a callable value, and calling that value — and
each piece needs the one before it. Doing them in one commit would have made a
compile failure unattributable to any of the four.

**Fix:** four slices, each committed green. First a free-variable walk that
tracks parameters, `let`/`for`/match-arm/`if let`/`while let` bindings and skips
nested closures. Then a per-closure `pg_<fn>_closure<N>` static callback taking
the capture scalars as leading parameters, plus a `pg_<fn>_closure<N>_s` capture
struct holding a matching function pointer and the fields. Then the value: at its
`let` site a closure becomes `(<struct>){ &<callback>, <captures> }`, and `c(args)`
on such a local becomes `c.fn(c.<cap0>, ..., args)`, with the argument count
checked against the spec. Finally by-reference capture: a capture the closure
assigns to (plain or compound) stores a pointer, the outer local is passed as
`&outer`, and the callback binds the name to `(*cap<i>)` so reads and writes go
through the dereference.

Two honest limits, both recorded in the README surface: closures still cannot
cross the FFI boundary (a closure is neither a parameter nor a return value of a
top-level function), and inline invocation `(|x| ...)(1)` is refused. By-ref
cases are asserted against the c99 build alone rather than against the Python
backend: its translator lowers a block-bodied lambda to the tail expression,
dropping the statements, so a closure that assigns to a capture computes 0 there.
That divergence is in the Python backend's slice, not in this one.

### Bug 1 — the static callback was used before it was declared

**Symptom:** `cc` rejected a body that instantiates a capture struct with
`'pg_f_closure1' undeclared (first use in this function)`.

**Cause:** the capture struct typedef went into the header, so taking the address
of the callback inside a function body was a use of an identifier declared
nowhere — the callback *definition* is emitted after every body, which is fine
for a call but not for an address taken earlier.

**Fix:** emit `static <ret> pg_<fn>_closure<N>(...)` prototypes next to the user
prototypes, before any body. `static` matches the definition's internal linkage.

**Lesson:** "define the helper after the bodies" is only safe for helpers that are
*called* there; one whose address is taken needs a declaration that travels with
the rest of the prototypes.

### Bug 2 — a closure capture struct fell into the user-struct field path

**Symptom:** `let c = |x| x * k; c.k` leaked `KeyError: 'f_closure1_s'` from
`_infer` — a traceback, not a refusal.

**Cause:** `_struct_name` and the `Field` branch of `_infer` treat "type starts
with `pg_` and is not `pg_vec_i64`" as "user struct", strip the prefix and look
the name up in `_structs`. Capture structs share the prefix but were never
registered there, so the lookup missed.

**Fix:** both paths consult `_closure_by_struct` first and raise ``field access
on a closure value``.

**Lesson:** three struct families now share the `pg_` prefix — user structs,
tagged unions and capture structs — so a prefix test is no longer a
classification. Any lookup keyed by the prefix needs an explicit check per
family, and the check belongs where the lookup happens rather than at each
caller.

## Concrete fix hints for E009 — what the compiler now knows

The five-line format was already honest: it named the value, the line that moved
it and the line that used it again. It was not *actionable* — a beginner could
read it and still not know what to type. The slice that added the guidance
changed no analysis; it moved facts the passes already had into the sentence the
user reads, and gave the JSON payload one safe edit.

**Fields that had to be added.** `_Local.moved_span` (move pass) and
`state_span` (borrow pass) record the character span of the identifier that did
the move. Without them the message could describe the rewrite but no mechanical
edit could be produced, because the fix payload only had the *use* span. `_merge`
keeps the span of whichever branch moved first, and an assignment that clears
`moved_at` clears the span too — a stale span would point at a `let` that has
since been re-initialised.

**One edit, not a rewrite.** `_e009_fix_hint` only inserts `.clone()` after the
moved identifier, which is exactly the first rewrite the message offers. The
borrow alternative (`&x`) replaces a token and depends on the callee's
signature, so it stays prose. An empty edit list is the correct output when the
span came from an included file: applying it would edit the wrong file.

**Two under-reports found while wiring this.** Macro arguments were never read
by the borrow pass (`println!("{}", s)` did not count as a use of `s`), and an
unannotated `let s = String::from("hi")` was never owned: `not _is_copy(None)`
is `True`, so the guard `not _is_copy(s.ty) and (s.ty is not None or ...)` was
false for every unannotated binding and the `or` branch was dead. Both are
diagnostic losses, not false positives, and both now report. The second one is
why "use of dropped value" previously fired only for annotated bindings.

**Loop re-entry is not a duplicate diagnostic.** The borrow pass runs a loop
body twice to reach a header fixpoint. When the second pass re-enters at the
statement that did the move, the join at the loop header already carries the
move to the later use, and the move pass reports that pair; raising there would
report the same violation with a worse line pair and break
`test_move_parity.py`'s identical-five-lines contract. The second-pass report is
therefore suppressed only for `kind == "moved"` at the same line. A `drop`
inside a loop body keeps its second-pass diagnosis: the second release really is
the illegal one, and `test_ownership_drop.py` pins it.

## C99 boundary round 2 — the Vec method tail

Three slices closed the read side of `Vec` after the borrow/return work: `pop`,
`first`, `last` (SPEC 10.125), wildcard payload patterns (10.126) and `get`
(10.127). All four helpers share one `Option` struct per element type, which is
why the emission order matters: `_emit_options()` has to run before
`_emit_vec_methods()`, and a helper is registered lazily from `_method_call`
because the function bodies are emitted before the header is assembled.

**Empty versus out of range.** `pop` checks `len == 0`; `first`/`last` reuse the
same empty test; `get` has to reject both ends, so the test is
`i < 0 || (unsigned long long)i >= (unsigned long long)v->len` — the casts are
there to avoid the signed/unsigned comparison warning and to keep a negative
index from wrapping into a valid one.

**Wildcards are not bindings.** `Some(_)` used to be refused even though the
tag test was already correct. Allowing `_` only skips pushing a name into the
branch scope; the ownership of the payload slot is unchanged, so a
`Vec<String>::pop` result can be consumed without inventing a binding the
backend cannot move.

**Standalone exit codes are 8-bit.** A native assertion comparing
`va * 100 + vb * 10 + vc` to 3210 saw 138: `main`'s return value wraps modulo
256. Every standalone expectation now stays under 255, or asserts the wrapped
value on purpose.

## Batch 2 re-verification (10-batch audit pass)

The batch-2 surface was already implemented and is covered by the existing
suite: mutual-recursion termination with a common measure (`test_m10_termination`),
box/const patterns (`test_native_n2a_patterns`), enum payload fields, the
`refactor` suggestions, the terminal learning levels, profile hotspot sorting,
the parity HTML report, and hover/definition/semantic tokens. No code change was
needed in this pass; the cluster runs 225 passed, 4 skipped.

## Batch 3 audit pass

`textDocument/foldingRange` landed (SPEC 10.130). The other batch-3 LSP
methods are deferred rather than half-wired: rename needs a cross-scope
reference model the index does not record yet, signature help needs parameter
type data the symbol index does not carry, and inlay hints need inferred types
for unannotated bindings; formatting needs a real formatter pass, which this
backend does not have.

Core audit: non-generic `type Alias = T` resolves in the Python backend, but
generic `type Pair<T> = ...` is parsed and not substituted into a later type
position, so generic aliases are a partial slice. Nested Vec slice patterns
and an explicit infinite-iteration cap on `while let` stay on the documented
native/Python limitations list; the while-let loop still stops on
`StopIteration`/`None`, it does not detect a never-exhausting iterator.

## C99 tagged-value predicates — Option/Result methods

The next parity slice after the Vec read tail added the tag-only Option/Result
methods (SPEC 10.131): `is_some`, `is_none`, `is_ok`, `is_err`, plus
`unwrap_or`. None of these needs a generated helper: the struct already carries
`tag` and a payload union, so a predicate is a C comparison against the variant
constant and `unwrap_or` is a ternary over the tag. The `_infer` split mirrors
the same method so the payload C type is known where the value flows on.

**`swap` is a statement, not a value.** `Vec::swap` returns `()`, so the C99
emitter only accepts it where `push` is accepted. The helper carries a bounds
test on both indices and aborts when one is outside `len`; aborting is the
closest honest analogue of the native panic, since the C99 backend has no
located runtime-failure channel to print through. A shared receiver
(`&Vec<i64>`) is refused because the helper rewrites slots in place.

**Shifting is one `memmove`.** `insert` grows by the same doubling rule as
`push`, then moves `len - i` slots up one place; `remove` moves `len - i - 1`
slots down and returns the old slot. The helpers take element pointers, so a
`Vec<String>` insert moves the `const char *` values and never duplicates a
buffer. `reverse` needs no helper of its own: it is the swap body in a loop.

**Sort is pointer-only and O(n^2).** A per-element insertion sort avoids
`qsort`, whose comparator would need a generated function per element type and
a C11 `_Generic` shim for the closure-free case; the loop is small enough that
the quadratic cost is the only honesty note. Strings compare with `strcmp`, so
the order matches Rust's `Ord` for `String` without copying a buffer.

**Helper names cannot shadow tag constants.** The first `Result::ok()` helper
was emitted as `pg_result_i64_String_ok`, which is exactly the name the tag
enum already uses; C accepted the typedef and then rejected the function.
Renaming to `_as_ok`/`_as_err` is the whole fix, and the per-side tag test has
to name the side it projects (`_ok` for `ok`, `_err` for `err`) or the wrong
side reads as `None`.

**What was left out.** `map` and `unwrap_or_else` call a closure over the
payload; the C99 closure path only captures scalars and was not exercised for a
tagged payload, so they remain refusals. Payloads stay inside the
scalar/`String` set 10.107 already accepts; a `Vec` payload is not marshalled
through these methods.

## A slice pattern needs a slice at its own position

`Vec<i64>` is not a slice, so `[x, y]` cannot match it directly. The native
backend already handled the simple case by matching on `.as_slice()`, but only
when the slice pattern was the whole pattern. The moment the slice sat under a
struct field, an enum payload or another `Vec`, rustc refused with `E0529` and
three tests were skipped for it.

The fix is one seam rather than three special cases: `_nested_slice_match` reads
the arm set, finds where the slice actually lives, and builds the view for that
position alone — `field.as_slice()`, `payload.as_slice()` inside a nested match,
or a `Vec<&[i64]>` view for `Vec<Vec<i64>>`. The pattern is rewritten only at
that position; everything else is emitted as before. A nested match cannot fall
back to an outer arm, so the shape is kept deliberate: one slice arm, a wildcard
fallback, no guard, one nesting level. A wider shape is refused by name instead
of being guessed at.

## A vtable is derived, not hand-written

The C99 backend refused `ImplBlock` outright, so it had no method dispatch at
all and a trait object had nothing to hook into. Adding a second emitter for
methods would have been the wrong fix: the Python side had just been collapsed
into one seam for exactly that reason.

So a trait impl is read once and lowered twice from the same `FnDecl`: an
ordinary receiver-first function (`Sq__area(self: Sq)`) that reuses the existing
function emitter unchanged, and a vtable entry whose thunk calls it. The thunk
is three lines, and both sides come from one body, which is why `b.area()` cannot
drift from the direct call. `Box<dyn T>` itself is a malloc'd copy plus a
`const pg_vt_*`, and it joins the existing owning-local list, so the scope-exit
drop frees it without a new lifetime concept.

The slice is narrow and refuses the rest by name rather than guessing: `&mut
self` (a boxed copy has no pointer back to the caller), method parameters,
non-scalar results, and structs with owning fields (a boxed shallow copy would
alias a buffer into two drops).

## One seam instead of six

The trait-object work landed as six separate call sites: `let`, `return`, call
argument, struct field, indexed assignment, `push`. Each was correct alone, and
together they were a design smell — a new storing position (an enum payload)
needed a seventh edit, and nothing forced the sites to agree.

The fix is structural: `_lower_to_type(node, expected)` is the only function
that erases a value to a declared type, and every site that has one calls it.
The mapper is small on purpose:

- expected `Box<dyn T>` + `Box::new(x)` → `_dyn(x, T)`;
- expected `Vec<Box<dyn T>>` + `vec![...]` / `[x; n]` → an element-wise erasure;
- anything else → the ordinary translation.

What it refuses to do is guess. A bare expression has no declared type, so it
is not erased; a value whose type is only known inside a closure body is not
erased either. That keeps the rule checkable: erase where a type is written
down, not where one could be inferred.

Two positions then became free rather than new subsystems. An enum payload is
just another declared type at construction. `downcast::<T>()` is a runtime
`isinstance` over the boxed instance, returning `Option` and raising when the
receiver is not a trait object — because a silent `None` would turn a design
error into a business result.

`&mut dyn T` needed no code: the table entry is called with the boxed instance,
so a `&mut self` method mutates the object the box points at, and the next call
through the same table sees the change. That was only untested before, not
missing.

## Three seams, one lesson: look for the field that does not exist

The three batches after the trait object shared a shape: a declared feature was
not missing, it was dropped by a pass that read a field the node does not have,
or by a rule that assumed a narrower shape than the AST allows.

Arrays: `move_check.py` rendered `[T; N]` from `ty.elem`, but `TypeArray` carries
`inner` and `size`. One wrong attribute name made every array annotation die
before translation, so `[i64; 3]` looked unimplemented; fixing the render exposed
that the rest of the lowering already worked.

Tuples: the parser required an identifier after `.`, so `pair.0` was a
`ParseError`. Making the field name digits (and splitting `0.1` back into two
components, because the lexer sees a float) was enough, but assignment needed
one more decision: a Python tuple cannot be written through, so a `mut` tuple
becomes a list while an immutable one stays a tuple.

Generic aliases: `_resolve_alias_type` walked `type Name = Target` without ever
instantiating `Target`, so `Pair<i64>` expanded to `(T, T)`. Substitution now
runs over the type tree at each use site. It is textual in the honest sense: it
replaces parameters, it does not type-check the initialiser against them.

Trait objects in containers followed the same method: find the seam where the
annotation still exists (`ArrayExpr` in a `let`, `push` on a named receiver, a
`Field` inside a `StructLiteral`), wrap `Box::new` there, and record the
container's element trait per binding so a borrowed `&mut Vec<Box<dyn T>>`
parameter keeps it. What is not wrapped is stated instead of promised:
element assignment and enum payloads.

## Trait objects are a table, not a type

`Box<dyn Trait>` looked like it needed a new type-system subsystem. It did not
need one: an object is only as dynamic as its method lookup, and lookup is a
runtime table.

The seam was the same one the default-method slice found: the annotation reaches
`translate_type` and the constructor reaches `translate_expr`, and neither knew
about dyn. `Box<dyn T>` was emitted as `Box[object]`, a subscription of a name
that does not exist, and `Box::new(x)` collapsed to `new(x)` because the callee
path `Box::new` lost its first segment. Both were silent shape bugs, not
missing features.

Three insertion points carry the whole contract: a `let` whose annotation is
`Box<dyn T>`, a `return` from a function whose result is `Box<dyn T>`, and an
argument of a direct call whose parameter is `Box<dyn T>`. At each of them
`Box::new(v)` becomes `_dyn(v, T)`; everywhere else it is `v`, which is what a
box is in a pointer model. `_dyn` walks `dir(Trait)`, binds the concrete class'
method for every declared name, and records a named failure for the rest. Calls
then go through the table, so a parameter typed `Box<dyn T>` never needs an
impl list and two impls stay distinguishable at run time.

What it honestly does not do: the table is per value and immutable once built,
so there is no `dyn` mutation through a `&mut dyn T` receiver beyond whatever
the concrete method does; `dyn` is not accepted inside `Vec<Box<dyn T>>` or a
struct field, because those sites have no annotation seam yet; and downcast is
not offered. The abstract failure now names the trait item
(`Shape::area is not implemented`) rather than raising a bare
`NotImplementedError`, because under late binding the message is the only
diagnostic left.

C99 needs no work here: it rejects `trait` items by name before codegen, so a
dyn program fails there with `C99UnsupportedError` instead of compiling into
something wrong.

## Trait defaults are a binding problem, not a new subsystem

Trait declarations and impl blocks were already parsed and classified; the
translator simply threw the relationship away. `translate_impl` ignored
`impl.trait`, and `translate_trait` replaced every body with
`raise NotImplementedError`, so `impl Greet for P { fn hi }` produced a `P`
with only `hi` even when the trait supplied `twice`.

**The fix is two dictionaries and one ordering rule.** `trait_defaults` keeps
bodies, `trait_abstract` keeps bodyless declarations, and both are filled in
the *pre-scan* pass, because struct classes are emitted before the trait item
is translated; recording them during `translate_trait` alone left the first
impl empty. `_inherited_defaults` then re-binds the defaults the impl did not
provide, skipping names the impl defined, so an explicit body still wins.

**Abstract methods get a stub, not a copy.** Re-emitting a bodyless
declaration would invent a body; leaving it out made the call fail with
`AttributeError: 'P' object has no attribute 'go'`, which names the struct
instead of the missing override. A stub that raises `NotImplementedError`
keeps the diagnostic on the trait contract.

**What this says about the "architecture" items.** Traits did not need a new
type system: the obligations, the impl records and the diagnostics already
live in `compiler/types/traits.py`. What was missing was the join between the
AST carry and the backend emit. That is the pattern for the rest of the
list — wire the existing pass, do not rebuild it.

## Native slice pattern on a Vec-valued struct field

**Symptom:** `match grid { SliceGrid { coords: [x, y] } => ... }` was skipped with
"Native matching cannot apply slice patterns to Vec-valued struct fields yet";
rustc answers `E0529` because `coords` is a `Vec<i64>`, not a slice.

**Cause:** the native lowering emitted the pattern at the struct position
unchanged, so the field pattern was tested against a `Vec` type. A slice pattern
only type-checks against a slice, and the field is the place that owns the view.

**Fix:** the seam builds the view at the field position only —
`(grid).coords.as_slice()` — and rewrites that one position to a nested `match`;
the rest of the arm is emitted as before. A rest segment (`[first, .., last]`)
rides on the same length test, so `slice_struct_head_tail` passes without another
branch.

**Lesson:** a pattern is checked against the type at its own position. When a
container value sits under a pattern, the fix belongs at that position, not at
the match as a whole.

## Nested enum payload slices

**Symptom:** `Rows::Values([[a], [b]])` was skipped in the Python lane with
"Nested enum payload slices are not represented by the Python enum runtime yet",
and the native lane refused `E::Tuple([a, b], c)` with `E004: expected an array
or slice, found Vec<i64>`.

**Cause:** two different causes behind one skipped test. The Python enum runtime
only represented a single flat field, so a payload containing a list of lists
had nowhere to live. The native seam handled a payload only when the payload
was exactly one argument, so a payload with a sibling binding fell back to
`payload.as_slice()` on the whole tuple.

**Fix:** the Python enum runtime gained nested payload values, so the existing
`compile_rust` path runs the nested test unchanged. The native seam now binds
the sliced argument to a temporary (`E::Tuple(__poly_payload_0, c)`), matches
`__poly_payload_0.as_slice()` inside the arm, and leaves the sibling bindings
visible to the body. `slice_payload_with_sibling` and its ragged variant cover
both outcomes.

**Lesson:** "one slice arm" describes the arm count, not the payload width. A
payload with several fields is still one carrier; treating the arity as the
shape refused a case the seam could already express.

## Nested Vec slice patterns

**Symptom:** `match values { [[x], [y]] => ... }` was skipped with "Nested Vec
slice patterns require native nested slice lowering".

**Cause:** each element of `Vec<Vec<i64>>` is itself a `Vec`, so a nested slice
pattern needs a `&[&[i64]]` view. Building that view per arm would allocate and
borrow inside the match, which the emitter did not model.

**Fix:** the seam emits one view before the match —
`iter().map(|row| row.as_slice()).collect::<Vec<_>>().as_slice()` — and matches
the rewritten pattern against it. The temporary lives for the arm, so no second
borrow escapes; a ragged row fails the length test and falls to the wildcard, as
`slice_nested_ragged` and `slice_nested_pairs_ragged` assert.

**Lesson:** a nested pattern needs a view, and a view needs an owner that
outlives the match. Building the view once before the match is cheaper and
safer than rebuilding it per arm.

## What the three skips had in common

**Symptom:** three skipped tests, three different skip reasons, two different
backends named.

**Cause:** one seam. All three needed the same thing: a slice at the position
where the pattern sits. The differences were only where that position is and how
many siblings share it.

**Fix:** one seam, extended rather than duplicated. The tests are unskipped and
carry the wider shapes (`[first, .., last]`, `E::Tuple([a, b], c)`, `[[x, y],
[z, w]]`), so the seam is exercised instead of the narrow case alone.

**Lesson:** when several skips name several backends, check whether they share
one missing abstraction before writing one branch per skip.

## WASM strings — memory that overlapped its own data segment

### Bug 1 — every string print read heap metadata

**Symptom.** After the WASM backend learned `String`, `println("hello " + x)`
printed four NUL bytes, a fragment of the left operand and a block size, and
`len()` returned a heap field instead of the string length. The first literal
was 8 bytes into memory, exactly where the heap started.

**Cause.** `generate()` placed the heap with `align(self._string_end)` *before*
emitting the functions. The string offsets are discovered during emission, so
`_string_end` was still 8: the data segment and the first heap blocks claimed
the same addresses. `__poly_print_str` then read length bytes from a block
header that the allocator had just overwritten.

**Fix.** Emit the functions first, collect their literals, then place the heap
and render the data segment last; the heap base is now the aligned end of the
data segment. `tests/test_wasm_memory.py` asserts the data segment exists and
that a `String` survives `alloc`/`free`/`alloc` reuse.

**Lesson.** Two passes that write into one address space must agree on the same
ordering: emit everything that allocates offsets before computing the base.

### Bug 2 — `memory.copy` has no immediate offset

**Symptom.** Instantiation failed with `unknown operator or unexpected token`
at `(memory.copy offset=4 ...)`.

**Cause.** The bulk-memory instructions take operands on the stack only; the
offset immediate belongs to `i32.store`/`i32.load`, not to `memory.copy`.

**Fix.** Compute the destination with `i32.add` instead of an `offset=`.

**Lesson.** WAT looks like a uniform instruction set but each instruction has
its own immediate grammar; write the parser's error into the test loop.

### Boundary note — `len` counts bytes, not characters

`String` is `[i32 len][utf-8 bytes]`, so `len("héllo")` is 6, matching Rust's
`str::len`, not Python's `len`. This is documented in `docs/backends.md` and
SPEC 13.2.8 so a parity test does not silently compare the two units.

## Block-valued branches — one rule instead of two

### Symptom

`MatchExpr` arms and `IfExpr` branches that contained a statement were refused
before code generation with `error[E003]: if-expression body must be a single
expression; use an if-statement instead`. The native lowering accepted the same
program, so `polyglot run --backend native` printed values while the Python
lowering refused to compile. Where the Python lowering did run — a statement
`match` whose arms carried statements — every arm body became `return
print(...)`, so the function left early and every later statement was skipped.

### Cause

The front end carried two rules for one construct: a branch was allowed to be a
single expression, and the "statement list plus tail" form was treated as an
if-statement even when it sat in value position. The parser also files a
trailing `if` whose branches hold statements under `Block.stmts` rather than
`Block.tail`, so the lowering never saw it as the function's value.

### Fix

2.10 and 10.219 replace both rules with one: a branch is block-valued, may hold
statements, yields its tail, and yields `()` when there is no tail. The Python
translator materialises a block-valued `if`/`match` into a temporary (statements
then an assignment, or one body per arm) for `let`, `return`, arguments and
function tails, and `_translate_match_body` no longer wraps every arm in a
`return`. The Rust lowering already emitted `{ stmt; tail }`; it now writes `()`
explicitly for a tailless branch.

### Lesson

A front-end check that only one backend obeys is not a rule, it is a drift. The
two spellings had one semantic difference the tests never covered — whether the
branch value survives — and the native backend's tolerance kept it invisible
until an `Iterator` implementation returned `None` forever.

## Iterator protocol — `for` over a user type

### Symptom

`for value in counter` over a struct whose `impl Iterator for Counter` defines
`next(&mut self) -> Option<i64>` failed on both lowerings: Python raised
`'Counter' object is not iterable`, and rustc rejected the loop with `E0277`
because the generated Rust had no `IntoIterator` for the type.

### Cause

The language had a `trait` keyword and `impl Trait for Type`, but the trait
declaration is dropped from the Rust output and the Python class only gained the
methods the `impl` wrote. Nothing connected `next()` to either backend's loop.

### Fix

10.220 makes `Iterator` a real protocol: the Python struct gains
`__iter__`/`__next__` that call `next()`, raise `StopIteration` on `None`, and
return the unwrapped value; the Rust lowering recognises `impl Iterator for T`
and drains the receiver with `let mut temp = it; while let Some(x) = temp.next()`.
Both consume the receiver, so a later use is `E009`. 10.221 records the same
consuming rule for `for x in vec`, which the ownership pass already enforced.

### Lesson

A trait that only exists in the front end is a name, not a protocol. The loop had
been wired to the host's iterator for years; the missing link was two generated
methods on one side and a `while let` on the other.

## Combinators and `?` — the same result on both lowerings

### Symptom

`positive(5).filter(|v| v > 3)` compiled on the Python backend and failed on
native with `E0308` (the closure received `&i64`, the body used `i64`). A
`match ... Err(e) => println!("{}", e)` printed `negative` on Python and
`RuntimeError: negative` on native. `?` on an `Option` inside a `Result`
function raised `AttributeError: '_Option' object has no attribute '__try__'`
on Python while rustc rejected the same program with `E0277`.

### Cause

Three separate leaks of the host into the language surface: `Option::filter`
was only wired for `Vec` receivers, so it fell through to a plain Rust method
call with no deref-bind; `Err` bound the `PyErr` object that native `Result`
carries internally instead of the language-level `String`; and nothing checked
the carriers around `?`, so Python discovered the mismatch at run time and the
native backend discovered it inside rustc.

### Fix

10.222 binds the `Option::filter` closure parameter by value and adds
`__polyglot_err_text`, which reads the exception's message at the binding site.
10.223 adds `compiler/analysis/question_marks.py`, called from the shared
`validate_program_features` gate, which rejects a `Try` whose operand carrier
differs from the function's return carrier with one `E003` text and one span on
both backends.

### Lesson

A combinator matrix in the spec is a promise about every row. Three rows had
only ever been exercised on one backend, and the Python backend's flexibility
(`_Option` is just an object) hid two of them until the same program was run
with `--backend native`.

## `#[verify]` — an attribute that finally gates something

### Symptom

`compiler/formal` could symbolically execute a function over bounded paths and
`compiler/proof_ir` could carry certificates, but no pass looked at `#[verify]`.
Marking a function changed nothing, and the attribute was a comment that read
like a guarantee.

### Cause

The formal frame was written as a library with a CLI-free interface, and the
front end never called it. Two smaller problems surfaced while wiring it up:
the frame imports `tools.diff_fuzz` at module scope, which a console-script
`sys.path` (the venv's `bin`) cannot resolve, and Frame H's parameter intervals
assume `i64`, so a `f64` or `String` signature could reach the executor and
still return "proved" if the body ignored the parameter.

### Fix

`compiler/analysis/verify_attributes.py` runs the frame on every `#[verify]`
function before codegen, in the same shared gate as the other whole-program
checks. The pass rejects non-scalar signatures up front, maps an unsupported
construct to one `E003` with the frame's own reason, and maps an incomplete or
undecided exploration to `E002`. `api/cli.py` anchors the source root on
`sys.path` so the frame is importable from any working directory.

### Lesson

A formal analysis that nothing calls is a library, not a language feature. The
attribute is what turns "we could prove this" into "this must be proved",
and that sentence only means something if the compiler also says what it
cannot prove.



## `bench` flags — keeping the number honest

The bench rows were skipped because a `--warmup`, `--compare` or `--profile`
flag could quietly turn a measurement into a claim. The flags are fine; the
claim is what 10.63 refuses. So `--warmup` discards its runs and says how many
it discarded, `--compare` prints a ratio with the sentence that a ratio is a
hint, and `--profile` is the existing `profile --hotspots` renderer applied to
the sample. `--iterations` is the same action as `--rounds`, spelled the way
several benchmark tools spell it.


## Verified rows — moving a claim into a test

Three skip rows said "Verified" and stayed in the table anyway. A skipped item
that is true is not a schedule, it is a stale label: the table is what the
work order reads, so a stale row is indistinguishable from a missing feature.
Each surface now has an assertion — the telemetry section prints its schema and
its empty state, `check --all-errors` accepts each companion flag, and the
theme switch is checked against the bytes the server actually sends. The one
row that was genuinely open, `--theme`, is implemented rather than relabelled.


## `docs` completes its flag set

`--serve` already existed; the three conveniences the skip row named were open.
`--export` renders each markdown file as a escaped preformatted page plus an
index, because a static bundle that depends on a renderer is not static.
`--watch` prints the listing once and again on any change, so it is a
continuous `ls` rather than a server. `--open` is deliberately tied to
`--serve`: opening a browser at a URL nobody is serving is a broken command,
so the pair reports exit 2 instead of launching a tab that cannot load.


## Error context — and a parity bug it exposed

### Symptom

There was no way to say what an error was about: an `Err("bad digit")` reached
the top with one line naming the leaf, and no call site could add its own
layer. While adding `Result::context`, the same error printed as
`reading config: bad digit` after a `match` *statement* and as
`RuntimeError: reading config: bad digit` after a `match` *expression*.

### Cause

`Result::context` did not exist on either lowering. The parity difference was
older: the statement emitter had learned to bind the message
(`__polyglot_err_text`), the expression emitter had not, and the expression
emitter is the one a `main` body usually reaches because a tail `match` is a
value.

### Fix

`context` maps the error through the message on both backends. The native side
must keep the `PyErr` carrier because a function returning `Result` compiles to
`PyResult`, so the wrapper builds a `PyRuntimeError` whose text is the chain —
using the existing helper, not `Display`, which would have carried the
exception type prefix into the message. The expression emitter now mirrors the
statement emitter's `Err(name)` binding, including the `String` binding type
inside the arm.

### Lesson

Two code paths that produce the same syntax can drift silently, and the drift
only shows in the output text. The chain made it visible; pinning both shapes
in one test keeps it visible.


## catch_unwind — and the two holes that made it lie

### Symptom

There was no way to survive a panic: a `panic` inside a function ended the
program on every backend. Adding `catch_unwind` surfaced two older failures
before the feature itself worked.

`panic("boom")` as an ordinary call raised `NameError: name 'panic' is not
defined` on Python, because the name map only applied to the macro form. And a
closure written as `|| { panic("boom"); 0 }` lowered to `lambda: 0` on Python:
statements were dropped and only the tail expression survived.

### Cause

`panic` is registered in the macro map and translated as `_panic`, but a plain
call goes through the ordinary call path, which did not consult that map. The
closure body path took `Block.tail` when a tail existed, and never looked at
`Block.stmts`.

### Fix

Plain calls to `panic` now lower to `_panic` on Python and to `panic!("{}", ...)`
on Rust — the macro needs a literal format string. `catch_unwind` is lowered at
the call site on both backends: Python wraps the recovered body in
`_catch_unwind`, which turns a `RuntimeFailure` into `Err`; native inlines the
body into `std::panic::recover`, which silences the hook for the duration of the
catch, reads the payload as text, and returns it as a `PyRuntimeError` so the
existing `Result` match and `?` machinery keeps working. A closure body with
statements is now a translation error on Python rather than a silent rewrite.

### Lesson

A feature can be blocked by a defect nowhere near it. Both holes were one line
of dispatch, and both were invisible while no test exercised the shape. The
panic that made `catch_unwind` necessary also proved that a recovered error and
an uncaught one must be told apart in the docs, not just in the code.


## A workspace the tool actually reads

### Symptom

`polyglot new --workspace` had been skipped because a workspace folder would
have been an empty convention: `run` and `check` took one file, and nothing
anywhere opened a manifest, so members would have been plain directories with
no build meaning.

### Cause

The project model was one file composed with `include!`/`import`/`mod`. A
manifest without a reader is worse than none: it promises structure the tool
does not honour.

### Fix

`polyglot.toml` now has a reader. `api/workspace.py` loads `[workspace]
members`, resolves each member's `[package]` table (`name`, `entry`), and
refuses missing directories, missing entries, duplicate members and shared
package names with the manifest path in the message. Two commands consume it:
`workspace list` and `workspace check`, the latter translating every entry and
reporting per member. `new --workspace` writes the layout the reader expects,
so the scaffold and the parser cannot drift apart silently.

### Lesson

A convention becomes a feature at the moment something reads it. Writing the
reader first also fixed the design: the scaffold is small because the reader
only accepts what it can resolve.


## Derive was a comment, and `{:?}` was Python's repr

### Symptom

`#[derive(PartialEq)]` compiled on the native backend and then failed with
`E0308`-adjacent `E0369`: `binary operation == cannot be applied to type P`.
The attribute existed, the checker accepted it, and the code generator emitted
the same fixed `#[derive(Clone, Debug)]` for every struct. On the Python side
`==` worked because dataclasses compare fields, so the two backends disagreed
without either one reporting an error.

`println!("{:?}", point)` failed on Python with
`unsupported format string passed to P.__format__`.

### Cause

`generate_struct` wrote a constant derive list and never read
`s.attributes`. The macro lowering passed `{:?}` through to Python's
`str.format`, whose `?` spec does not exist outside the language.

### Fix

The struct emitter now collects `derive(...)` arguments, rejects anything
outside `Debug, Clone, PartialEq, Eq` with a translation error naming the
trait (the Python backend rejects the same set, so the failure is not
backend-specific), and adds `PartialEq` when `Eq` is requested. `{:?}`
arguments are wrapped in a helper that produces Rust's shape — quoted strings,
nested structs, `true`/`false` — and the `?` is removed from the template
before `format` sees it. The same pass found that `{}` printed `True`/`False`
on Python: the display wrapper now normalises bools.

### Lesson

An attribute that only the checker reads is a promise the code generator
breaks. Two backends can disagree for years when one of them gets the
behaviour for free from its host language; the fix is to make the field-by-
field contract explicit in the generator, then compare the printed text.

## Copy is a fact about two passes, not one

`derive(Copy)` was skipped because it "feeds the move checker and every
backend's value semantics at once". That is true, and the two passes turned
out to be independent: the borrow checker and the move checker each kept their
own copy table, and either one rejecting `let b = a;` was enough to hide the
backend work behind an `E009`.

### Fix

Both passes now resolve a Copy table from the struct's `derive(...)` and its
field types, to a fixed point so a Copy struct may hold another one. A struct
literal that names a Copy type never becomes an "owned" value, so binding it
does not create a move obligation.

On the language side, `Copy` needs no `Clone` request (the Rust-side derive
adds it) and every field must be a Copy scalar — a `String` field is a
translation error that names the field. On the Python side a dataclass is a
reference, so a binding and a by-value parameter entry take a shallow copy;
Rust gets the same behaviour from `#[derive(Copy)]`. The tests pin aliasing
(`1 7` after mutating `b`), survival of a move and a `drop` (`1 1 1`), and
the by-value parameter (`9 1`).

### Lesson

A "we cannot do X because it touches four things" note is worth re-reading as
four separate questions. Here two of them (the checkers) had singleton
registries and one (Python) needed a copy the Rust backend already had for
free; only the C99 by-value struct parameter remained a separate, pre-existing
gap.


## A marker that carries nothing still has to survive two backends

`PhantomData<T>` looked like the cheapest row in the memory group: Rust gets it
for free and Python could hold `None`. The first lowering showed the seams: a
pyo3 struct field cannot expose `PhantomData<T>` at all, and Rust's `Debug`
prints `PhantomData<alloc::vec::Vec<i64>>`, which Python can never reproduce
without copying rustc's path mangling.

### Fix

Native now wraps the marker in a tiny `PolyglotPhantom<T>` with a manual
`Clone`/`Copy` (the derives would add a `T: Copy` bound that `Vec<i64>` does
not satisfy) and a `Debug` that prints one word. The field is emitted without
`#[pyo3(get, set)]`, so pyo3 never tries to convert it. `PhantomData<T>` is
treated as `Copy` by both checkers whatever its argument is, which lets a
struct that derives `Copy` carry a marker for a non-Copy type.

### Lesson

A type that carries no value still carries a contract: what `{:?}` prints,
whether it can cross the pyo3 boundary, and whether the checker's copy table
looks at the argument. Handling the first one exposed the other two.


## A destructor is an ownership question, not a hook

`fn drop(&mut self)` looked like a method with a lifecycle name. Native needed
`impl Drop` and Python needed `__del__`, but the interesting failures were
ordering ones: scope exit happens in reverse on both sides, an explicit
`drop(x)` must not run the destructor twice, and a by-value argument runs it
inside the callee on Rust while a shared Python object only runs it when the
last reference dies.

### Fix

Native calls the user method from `impl Drop`. Python's `__del__` checks a
`_polyglot_dropped` flag so an explicit `drop(x)` is the only run; when an
argument goes to a by-value parameter whose type has a destructor, the call
site hands the callee a copy and marks the caller's binding, which reproduces
the move. A drop type and `derive(Copy)` are mutually exclusive and rejected by
both backends.

### Lesson

The compiler already knew where every move happens; the destructor only had to
obey the same table. The part that needed a new distinction was "reference that
outlives a move", and that is exactly what the caller-side copy encodes.


## Owning pointers are a deref question before an allocation question

`Box<T>` already worked as a local value on both backends — the deref was
erased and Python just held the pointee — but a `Box` field broke the native
build: pyo3 cannot convert a `Box<i64>` into a Python object, and the language
has no reason to expose one.

### Fix

Pointer fields are stored but not exported on the native class, so pyo3 never
tries to convert them; the language reaches them through `*`. `Rc`/`Arc` add a
count: native uses `std::sync::Arc` for both (an `Rc` in a `#[pyclass]` would
break `Send`), Python keeps the value plus a counter, and clone increments the
counter instead of copying the pointee. `*x` lowers to a helper that unwraps the
Python handle; `Rc::strong_count(&x)` reads it.

### Lesson

The expensive part of an owning pointer is who may read it, not who allocates
it. The allocation was already there on both sides; the missing piece was that
a field can hold the pointer without pyo3 insisting it become a Python object.


## FFI layout: `#[repr(C)]`

`#[repr(C)]` and `#[repr(packed)]` now survive parsing on `StructDecl` and are lowered by Rust, C99 and Zig;
C99 already emits declaration order, and Python has no field-offset consumer. A generic
struct is rejected where no single layout exists. `#[repr(transparent)]` was already
validated on Rust (8.23.7); all three rows leave the skip table.

## A policy that is never executed — `pylint -E`

`pylint` had been in the dev extras since the first tranche and had never been
run once: not by a script, not by CI, not by anyone's habit. A linter in that
state is worse than a documented gap, because the dependency list reads as a
promise and the repository behaves as if it were kept. The fix was the narrower
one — run `-E`, errors and fatals only — and the gate paid for itself on the
first run with two defects that no test had ever touched.

### Bug 1 — `while let` raised `AttributeError` instead of inferring

**Symptom:** a `while let` loop never reached a diagnostic; type inference
raised `AttributeError: '_ExpressionInferrer' object has no attribute
'_infer_block'`.

**Cause:** the inferrer has `_walk_block`, `_infer_branch` and `_infer_expr`;
one call site spelled the first of those `_infer_block`. Nothing exercised a
`while let` body through expression inference, so the suite stayed green.

**Fix:** the call now names `_walk_block`, and
`tests/test_types_rollout.py::test_while_let_body_is_inferred` drives a
`while let Some(x) = xs.pop()` loop and asserts no diagnostics.

**Lesson:** a name that is only read at run time is exactly what a second
static checker is for. Ruff's pyflakes half resolves ordinary attributes; the
one class it cannot resolve is also the class a test forgets to cover.

### Bug 2 — a bodyless function without `extern` raised `TypeError`

**Symptom:** a function with a declaration and no body, and no `extern "C"`,
took the diagnostic path that reports `E003` and raised `TypeError: _fail()
takes 2 positional arguments but 3 were given` instead.

**Cause:** `_fail` switched to keyword-only parameters for `reason` and
`help_text`, and one call site still passed `fn.line` third.

**Fix:** `_fail` takes `line: int = 0` and forwards it to `PolyglotError`, and
the call site says `line=fn.line`. The diagnostic now carries `at: line 1,
column 0`, and `tests/test_zig_backend.py` asserts the code, the location and
the fact that it is an `E003` rather than a host exception.

**Lesson:** keyword-only parameters move a mistake from "wrong value" to
"crash", which is fine only if something runs the call.

### What the gate retired by being true

The remaining findings were statements about the code that were accurate and
unnecessary to live with: nine `_fail` helpers annotated `-> None` although
every path raises (now `NoReturn`); a protocol method whose implementations
accept two more keywords (now declared with `@overload` on the registry that
knows the concrete class); and four tests reading a dictionary value they never
asserted the type of (now `isinstance` assertions, which is a better test than
the suppression would have been).

Two suppressions survive, each inside the function that needs it and each with
its reason written down: the two hotpatch methods that reach `sys.monitoring`
through a local alias (a pattern cannot match an alias) and the `api` package's
`__all__`, which names a PEP 562 lazy attribute that exists only after
`__getattr__` runs. There is no `disable` key in `pyproject.toml`, and
`tests/test_finish_script.py` asserts that, so a future contributor cannot
quietly turn the gate back into a policy nobody executes.

## Issue #5 — the parity stage checked a backend it had never installed

The report was "wasm disagrees with python on CI but not locally, and the value
changes between runs". Two weeks of looking at the harness found neither
explanation, because neither was true: the runner had no `wasmtime`, the WASM
leg returned `E007` ("the wasm backend needs wasmtime") as an *error outcome*,
and the comparison reported a divergence between `14` and `None`. The
"changing value" was two entries in one truncated list.

### What made it legible

Both CI jobs installed `.[dev]`, which does not include the `wasm` extra, while
the stage ran a backend named `wasm`. Nothing in the harness said "this backend
could not start" — it said "these two backends disagree", which is the one
sentence guaranteed to send the reader into the wrong file.

`66c1fe1` installs `.[dev,wasm]` in both jobs and the release-gate matrix.
`21dfb4a` pins `scalar-add` at seed 2026 to the number arithmetic gives (14)
rather than only comparing the backends to each other — two backends agreeing on
a wrong value had been a passing test — and prints one line per mismatch with
both backend names.

### What now cannot recur

`run_three_way_parity` checks the backends it was asked for before the first
case: a missing runtime raises `ParityRequirementError`, the CLI prints one
`error:` line and exits 2, and no case executes. The alternative — the harness
records a skip when `wasmtime` is absent — was rejected on purpose: on 2026-11
CI was exactly that shape, a gate reporting on a backend it never ran, and the
skip is what would have made it green.

**Lesson:** when a stage names a backend, the backend's absence is a
configuration error with a one-line answer, not a data point to reconcile. The
most expensive mistake in this issue was not the missing extra; it was letting
the missing extra be expressed as an integer difference.

## `Pin<T>` — a promise the language can keep

Row 235 sat in the skip table for one reason: a pin is a promise about moves,
and this language had no rule about places to hang the promise on. `Pin` would
have restated `E009` on bindings and taught nobody anything.

What it can honestly mean here is what `Pin<Box<T>>` means in Rust, and that is
one rule, not a trait: the wrapper is an ordinary owned value that moves; the
value inside is a place that may be read when it is `Copy` and may not be moved
out. `Pin::new` moves a value in; `*p` reads an `i64` and refuses a `String` with
E009; `&mut *p` has no meaning, because the surface has one access path.

### Bug 1 — the rule matched the value, not the place

The first version of the mutable check tested the type the deref *produced*. By
then `_deref` had already reduced `Pin<String>` to `String`, so the branch never
matched and `&mut *p` went through. The fix was to ask the operand, not the
result: the place is `p`, and `p` is the one that is pinned.

**Lesson:** a checker that inspects what it computed instead of what it was
given will pass exactly the case it was written for. Both are "the type of an
expression"; only one is the type of the place.

### Bug 2 — zig emitted a type it could not honour

The zig backend accepted `let p: Pin<i64>`, emitted locals, and let the compiler
fail with "Zig build-lib failed" — a message about a toolchain, not about a type
the backend never modelled. It now refuses `Pin` by name, the way c99 and wasm
already did, before emitting anything.

**Lesson:** the boundary between "this backend does not model that" and "the
compiler broke" has to be stated by us, because nobody else knows which one it
is.

### Why the wrapper exists at all

The native side is `PolyglotPin<T>`: a boxed value with `Deref` and no
`DerefMut`. That is deliberate — it makes Rust say E0507 at build time if the
checker ever misses a move out, so the promise has two enforcers of different
kinds. The python side is `_Pin`, which carries the value and proxies the reads
Rust reaches through `Deref`; nothing there can write, because a write to a
pinned value is the one thing the pin is for.

## `String::new()` reached the host as a bare `new()` — the sibling of a fixed bug

**Symptom:** `let s: String = String::new();` on the Python lane failed with
`NameError: name 'new' is not defined` at run time. The same file was fine on
the native lane, and `Vec::new()` was fine on both, so the shape looked
supported until the benchmark set happened to use `String` growth.

**Cause:** `String` lowers to a Python `str`, and `str` has no `new()`.
`Vec::new()` had an explicit branch because it hit the same failure earlier;
`String::new()` had none, so it fell through to the generic call path that
emits `new(...)` verbatim.

**Fix:** a branch next to `String::from` that emits the empty string literal.
`tests/test_python_lane_specials.py` covers `String::new()` alone, `String::new()`
grown by `+`, and `Vec::new()` so the existing branch cannot regress while the
new one lands.

**Lesson:** when one host type needs a special spelling, its siblings need the
same review in the same commit. The gap survived because the fix for `Vec` was
written as "make this case work" rather than "list every host type whose
associated functions do not exist". A benchmark that prints a checksum found it
where the test suite had not, which is the argument for `bench/` existing at
all.

## 100 anti-bug rules — the ids are claims, not labels

**Symptom:** the skip-reason check was written under `AB-089`, "a test suite
never reaches the network". The check ran, found nothing, and would have
fitted neatly into the gate — as a lie, because `AB-085` is the rule about
skips explaining themselves.

**Cause:** rule ids were assigned while writing the sheet, then reused as
variable names while writing the tool, with the intervening text read once.

**Fix:** every check now registers the id of the rule it decides, and
`check_rule_sheet` fails when a rule cites a check that does not exist, or
when a check exists that no rule cites. A wrong id is a build failure, not a
typo.

**Lesson:** in a list of invariants, the identifier is the assertion. If the
tool can cite an id the sheet does not back, the sheet has stopped being a
contract and become prose with numbers in front of it.

## `result { let x = 1 }` — a scope that parsed as two statements

**Symptom:** `result { let x = 1; let! y = Ok(x); return y; }` compiled without
an error and produced nonsense. The parser had read `result` as an identifier
expression, `{ let x = 1; ... }` as an ordinary block statement, and the `let!`
inside it was then refused — but in a source file where a struct named `result`
existed, nothing was refused at all, and the value was `()`.

**Cause:** scope detection asked the wrong question. It looked for `let!` or
`return` immediately after `{`, so a scope whose first statement was a plain
`let` never matched, and the identifier + block reading won by default.

**Fix:** the decision moved to shape: a brace body is field-shaped
(`name:` / `name,` / `..rest` / `}`) or it is not, and `result` / `option`
only claim a body that is not. `tests/test_r2_computation_expressions.py`
covers the plain-`let`-first body, the struct-literal body and the
empty-scope refusal.

**Lesson:** "is the new syntax present?" is not the same question as "could an
older reading already explain these tokens?" Only the second one refuses a
misparse. The generator's `scope_let_chain` template exists because of this
line.

## `#[extend]` — an attribute the method table never reads

**Symptom:** `docs/round1/r1-3-record-with-extension.md` shows `#[extend] impl
String { fn shout(&self) -> String { self.to_upper() + "!" } }` and
`greeting.shout()`. `polyglot check` returned 0 with no output; `polyglot run`
then printed `error[E003]: unknown method or field on this value` with
`note: a check that should have run before execution did not recognise this` and
`at: <unknown>`. An ordinary `impl Point { fn double }` in the same session
printed `8`, so methods in general work.

**Cause:** `#[extend]` is parsed as an ordinary attribute and nothing consumes it.
The Python translator collects `ImplBlock`s into `self.impl_blocks` and emits an
orphan `class String:` for the target (`translator.py:4654`, `:4707`), but the
receiver is a host `str`, so the generated class is never reached. Nothing
registers the methods as free functions on the host type, and nothing rewrites a
call on a `String` value to reach them. This is a missing lowering, not a parse
gap.

**Fix:** `ImplBlock` now carries its attributes, and the translator reads
`#[extend]` where `impl_blocks` is filled. An extended method lowers to a
module-level `_extend_<target>_<name>(self, ...)` function and the call site is
rewritten to pass the receiver as the first argument, because a host `str` or
`int` cannot carry methods. The translator also types `self` inside any impl
body, which is what let `self.iter()` reach the collection rewrite in
`#[extend] impl Vec<i64>::total`. A receiver with no static type resolves when
exactly one extension owns the method name; two candidates fall back to the
ordinary path instead of guessing. `test_extend_method_is_callable` passes.

**Lesson:** an attribute that nobody reads is worse than an unknown one, because
`check` treats it as evidence the feature exists. The detector that would have
caught it is "every accepted attribute must have a reader", which is cheap and
was never written.

## `&.m` — a method reference lowered to a value

**Symptom:** `ps.map(&.x)` on `Vec<Point>` passed `check` and then raised
`TypeError: 'int' object is not callable` with no error code and `at: <unknown>`.

**Cause:** the `&.x` form reaches the translator as a member expression and is
lowered as `x` (the field value) instead of a one-argument callable that invokes
`.x`. `.map` then tries to call the integer it was handed.

**Fix:** `&.m` stays one closure node, but the Python lane now lowers it by
trying the language method table first and falling back to `_member_ref(recv,
"m")`, which returns the attribute when it is a value and calls it when it is a
method. That is what keeps both `ps.map(&.x)` over a field and `ss.map(&.len)`
over `String` correct. `test_method_reference_maps_fields` passes.

**Lesson:** this is the only defect in the batch with no error code at all, so
`polyglot explain` cannot help. A construct that lowers through the generic
member path inherits that path's silence.

## Guard on an `Option` — `None` is truthy, so the guard falls through

**Symptom:** `guard p else { return -1 }; p.unwrap().x` with `p = None` returned
nothing and panicked with `called `Option::unwrap()` on a `None` value`. The
same function with `Some(Point { x: 5 })` printed `5`, and `guard n > 0` on an
`i64` printed `-1` for the false branch.

**Cause:** the condition form of `guard` evaluates its operand for truthiness
and never checks that it is a `bool`. An `Option` value is accepted, and on the
Python lane `None` is falsy only when the generated code tests it as such —
here the guard was lowered as a non-`None` test that a `None` payload fails
silently, or the truthiness test is skipped for non-bool operands. Either way
the failure is invisible at check time.

**Fix:** when the condition is a known `Option`, the guard now tests `is_none`
instead of truthiness: every object is truthy in Python, so `not p` could never
take the else branch. A `bool` operand keeps the plain negation.
`test_guard_option_none_returns_early` passes.

**Lesson:** `r1-1` documents two guard forms — `guard let` and a condition — and
only the condition form can be silently wrong, because it has a value to test
rather than a pattern to match. The type of that value was never checked.

## `as` between declared unit scales — the conversion the error tells you to write

**Symptom:** the `speed` example in `docs/round1/r1-4-units-of-measure.md` §2 —
`let v = speed(d as f64<m>, t as f64<s>);` with `d: f64<km>`, `t: f64<h>` —
failed with `error[E017]: `km` cannot be converted to `m`` and
`help: convert with `as` before combining different units`, on the line that
already uses `as`. Mixing units without `as` is caught correctly
(`f64<m> + f64<s>` → `E017: `m` and `s` are different units`).

**Cause:** the checker compares unit names for equality and treats `as` as a
no-op rename, so a declared scale (`unit km = 1000.0 m;`) is never applied and
`km` is never a member of `m`'s dimension.

**Fix:** the checker's `as` path already folds `scale(src)/scale(U)` once the
units share a dimension, and with `unit km = 1000 m;` / `unit h = 3600 s;` the
documented example prints `6.25`. The original probe declared `unit km;`, which
is a *new base unit*, so the refusal was correct there; the defect was the
message, which now names the declared-scale form. The regression test declares
scales, and `test_unit_as_conversion_is_accepted` passes.

**Lesson:** the error message is the specification here, and it told the user to
do the thing the line already did. A rule whose fix hint repeats the failing
input has not been tested against its own documentation example.

## `?` inside a scope — refused as a parse error the parser never raised

**Symptom:** `result { let x = one(5)?; let y = one(6)?; return x * y; }` was
refused with `error[E003]: `?` exits the enclosing function, not the scope; use
`let!` inside a result/option scope`, plus
`note: the parser stopped where the grammar expected the next item` and a
column pointing at the `?`. `docs/r2/r2-1-computation-expressions.md` says `?`
inside the braces is accepted as sugar for one `let!`.

**Cause:** the scope desugaring handles `let!` and `return` and has no branch
for the postfix `?`; the refusal is emitted from the expression parser and
therefore borrows the parse-error shape, including a note about the grammar
stopping, which did not happen.

**Fix:** the scope desugaring rewrites `let x = e?;` into the bang-let form,
which already means "bind on success, leave the scope with the error"; the
blanket parse-time refusal is gone. Outside a scope `?` keeps its early-return
reading. `test_question_inside_scope_binds` passes.

**Lesson:** a semantic restriction raised from inside the parser inherits
parse-error wording, and the wording is what users believe. The `note` should
be supplied by whoever raises, not by the code path.

## A hex literal with a unit suffix — right rejection, wrong code

**Symptom:** `let t = 0x10_ms;` was refused as
`error[E003]: expected SEMI, got IDENT '_ms'`, while
`docs/round1/r1-4-units-of-measure.md` §3 says hex, binary and octal literals do
not take suffixes and that writing one is `E017`. The decimal form is
implemented: `10_ms` prints `10`.

**Cause:** the suffix rule in the lexer is applied to decimal literals only, so
`0x10` is followed by an identifier token and the statement fails at the
semicolon — a parse error that reports the consequence rather than the cause.

**Fix:** the lexer now offers the unit suffix after a hex, binary or octal
literal too, and the parser refuses it with `E017` ("hex, binary and octal
literals do not take unit suffixes; write the literal in decimal"), which is
the code the spec assigns. The distinguishing rule (`10_000` is one number,
`10 _ms` is an identifier) is unchanged. `test_hex_unit_suffix_reports_units_code`
passes.

**Lesson:** "the program is rejected" and "the program is rejected for the
reason the document gives" are different guarantees, and only the first one was
ever checked.

## Translated pages — siblings, a fingerprint, and a switcher that cannot lie

**Question:** where do translations live, and what stops a language list from
promising pages nobody wrote?

**Decision:** beside the source, never in a language sub-directory:
`README.zh-Hant.md` next to `README.md`, `CONTRIBUTING.zh-Hant.md` next to
`CONTRIBUTING.md`. Each translated file carries one fingerprint comment and a
switcher block that `tools/md_i18n.py --switcher` regenerates from the files
that exist. `--check` refuses a stale fingerprint, a heading skeleton or link
set that differs from the source's, and a switcher naming a page that is not
there; a missing translation is coverage and only `--report` counts it.

**Why siblings:** a translation in `docs/i18n/zh-Hant/` has to rewrite every
relative link (`../../../SECURITY.md`), and the moment one link is rewritten by
hand it can point at a different file than the English does, with nothing to
compare against. Siblings keep `[GUIDE.md](GUIDE.md)` byte-identical, so the
checker can demand that the two pages link to the same set of files — the
strongest structural claim cheap to verify.

**Why a fingerprint and not a diff:** a diff tells you *what* changed and
nothing about whether the translation now covers it. A twelve-hex digest of the
source bytes answers one question honestly — "has the English moved since a
human last read this translation and said it matches?" — and `--bless` is that
statement, recorded in one line. The tool never rewrites prose and never claims
the prose is good; `docs/i18n/README.md` says so in one paragraph rather than
in a footnote.

**Why a missing translation must not fail the gate:** translations arrive one
document, one language at a time, and a gate that refuses the gap would either
be disabled or be fed placeholder pages. Placeholders are the failure mode this
project keeps meeting elsewhere (the `E013` that printed without its code, the
matrix cell that claimed "E003 by name" for a lane that did not). A page that
exists and drifted fails; a page that does not exist is absent from the
switcher, so the reader is never sent to it.

**Cost:** the checker proves shape, not meaning. A translator who writes fluent
nonsense under the right headings passes, and only review catches that. Said
plainly in `docs/i18n/README.md` so nobody reads a green gate as a translated
page that a reader can trust.
## `a?.m()` — the chain's `Option` called as a method

**Symptom:** `some?.twice()` on `Option<Box>` compiled and then raised
`TypeError: '_Option' object is not callable` with `at: <unknown>`. On the
native lane the same source emitted `match Option::Some(a) { … }`, which wraps a
subject that is already an `Option`, so no step after the first hop can
type-check once the method call is in the expression.

**Cause:** two separate gaps. The `?.` postfix appended a field step and
`continue`d, so the `(` that followed the member name was left to the generic
postfix call and became `Call(OptChain, ..)` — a call on the chain's result. And
the native lowering treated the subject as a plain value, so a second step
matched `Option::Some(subject)` and bound the `Option` itself rather than its
payload.

**Fix:** `a?.m(..)` and `a?.m { .. }` are now a `("call", (name, args))` step
read inside the `?.` branch, so a `None` subject skips the call. The Python
helper resolves the method on the value it has reached and raises when the name
does not exist (E003, not `None`), unwraps an `Option`-returning method the way
it already unwrapped an `Option`-valued field, and the native lane matches the
subject once and then takes plain accesses. `test_optional_chain_method_step_*`
and `test_native_lane_matches_the_subject_once` pass.

**Lesson:** a postfix operator that only claims part of its own syntax (`?.`
without the call that follows the name) hands the rest to a neighbour, and the
neighbour's semantics are wrong in a way no parser test can see. The spec said
method steps were "refused by name (E003)"; nothing refused them, because the
refusal was never written — the feature was not declined, it was forgotten.

## A misspelled field on a known struct — `check` passes it, the chain answers `None`

**Symptom:** with

```poly
struct S { x: i32 }

fn main() {
    let s = S { x: 1 };
    let r = s.missing;
}
```

`polyglot check` exits 0, and the program then fails at run time with
`AttributeError: 'S' object has no attribute 'missing'` — an exception the CLI
formats as an uncaught Python error, because it carries no code. The same
annotation drives the chain form

```poly
struct S { x: i32 }

fn main() {
    let s: Option<S> = Option::Some(S { x: 1 });
    let r = s?.missing;
}
```

and that one is worse: `check` exits 0 *and* running it prints nothing at all.
`s?.missing` answers `Option::None`, so a typo in a field name is
indistinguishable from a genuinely absent value, and the program continues down
the `None` path of its own accord. Two probes made the shape clear: `.missing`
and `?.missing` both passed `check`, while `s?.x` and `s.x` on the declared
field kept working, and `s?.misssing()` (a call step) already produced E003.
Field steps were the one kind of step that never asked whether the member
exists.

**Cause:** field existence was never a check. `Field` lowering went straight to
`ast.Attribute(value=recv, attr=e.name)`, and the chain helper's field branch
read

```python
if not hasattr(current, "missing"):
    return _Option.none()
```

so the runtime treated "this member does not exist" as "this hop is absent".
The translator holds `struct_fields` (declared on every `StructDecl` and
`ExceptionDecl`) and `struct_field_types`, and the `with` update and the struct
pattern already consulted them — the plain field access and the chain field
step were the two paths that did not. Part of the reason is that the front end
does not track the payload of an `Option`: `let s: Option<S>` records the
binding as `"Option"` and drops `S`, so a chain check had nothing to check
against unless the payload name is carried alongside.

**Fix:** a field access now asks the type. `_known_expr_type` resolves a
receiver (annotation, parameter type, struct literal, field of a known struct)
to a type name; when that name is a struct this program declares and does not
carry the field, the translator raises E003 (`S` has no field `missing`) with
the nearest declared fields as a suggestion. Both the plain
`.` path and the chain path run the same check, the chain walking its steps so
the first step whose receiver type is known is the one that fails, and a new
`_option_value_types` map (annotated `let`, `Option<T>` parameters, restored
around each function like `_map_value_types`) supplies the payload name a chain
starts from. In the runtime helper the field branch now raises
`OptionalChainMemberError` instead of returning `None`, which is the same E003
the call step already raised. `s.missing` and `s?.missing` both stop at
`check`, `s?.x` still answers `Some(1)`, and `some?.xs?[1]` still short
circuits.

**Lesson:** "absent step" is a fact about a value; "no such member" is a fact
about a type. A runtime that answers `None` for both cannot tell an `Option`
that is legitimately empty from code that names a field the struct never had,
and the static layer is the only place where those two can be separated. The
check was not missing because it was hard — `struct_fields` was already there
and already used by `with` — it was missing because the field path never asked
a question that the method path did.

## `p?.x` on a plain struct — the operator that never asked for an `Option`

**Symptom:** the short-circuit contract of `?.` is "an absent hop answers
`Option::None`", and a subject that is not an `Option` has no hop to be absent
from. The compiler accepted it anyway:

```poly
struct Point { x: i32 }

fn main() {
    let p = Point { x: 1 };
    println!("{}", p?.x);
}
```

`polyglot check` exits 0 and the program prints `1`: the `?.` quietly behaved
as a `.`. Worse, when the step did not resolve the answer was E003 from the
run time rather than the E014 the specification names, so the code a reader is
told to write for a mistyped hop was the code for a different defect. The
specification has said since Round 1 that "the subject must be an `Option`; a
non-`Option` subject is E014"; nothing in the compiler asked the question.

**Cause:** `_runtime_opt_chain` unwraps only when the subject happens to be an
`_Option` (it is an `isinstance` test), and otherwise takes the subject as the
payload and walks the steps with `getattr`. The typing layer knew the subject's
name — `_binding_types` had `"Point"` for it — but the chain lowering never
looked: the only questions asked were about the steps, never about the thing
they step through.

**Fix:** `_check_chain_subject` runs before the chain is lowered. It resolves
the subject through the same `_known_expr_type` the field check uses, accepts
`None`/`Some(..)` literals and anything whose type is an `Option` or unknown,
and raises `OptionalChainSubjectError` (E014) when the type is anything
else, naming it: `?.` needs an `Option`, but `Point` is not one. `p?.x` on a
struct, an `i64`, or a `Vec` now stops at `check`; `None?.x`, `Some(..)?.x` and
an `Option<Point>` subject still step, and `.` on the same struct keeps working.

**Lesson:** a rule that lives only in the specification is not a rule. This is
the second defect of the same shape in two rounds — method steps were "refused
by name (E003)" and nothing refused them, and a non-`Option` subject was "E014"
and nothing raised it. The spec's refusal clauses are the ones to audit: each
one needs a branch that raises, and a case that proves the branch is reached.

## `a?.b.len()` — the `.` that landed on the wrapper

**Symptom:** `a?.b` answers an `Option<Box>`, and the `.` that follows it applies
to that `Option`, not to the `Box`. So `a?.b.len()` is a request for `len` on
the wrapper:

```
TypeError: object of type '_Option' has no len()
```

with no error code and no position. On the same spot `a?.b.is_some()` returns
`true` and `a?.b.unwrap()` returns the payload, because those really are
members of the wrapper — the defect was not that the `.` was wrong, it was
that nothing said which members the wrapper has. The field form was quietly
worse: `a?.b.c` compiled and failed with a codeless `AttributeError`.

**Cause:** a postfix `.` after a chain is an ordinary `MethodCall` (or `Field`)
whose receiver is the `OptChain` node. The `OptChain` node carries no type, so
`_known_expr_type` answered `None` and every check stood down. The wrapper is a
class in the emitted runtime; its member list was never mirrored on the
compiler side, so nothing could be compared against.

**Fix:** `_OPTION_MEMBERS` mirrors `_Option`'s public API (`is_some`, `unwrap`,
`map`, `take`, `ok_or`, …) and `_OPTION_PASSTHROUGH_METHODS` carries the three
methods the language rewrites for any value (`clone`, `into_iter`, `to_owned`).
`_check_chain_result_member` runs on the load path, the store path and the
method call, so `a?.b.len()`, `a?.b.c` and `a.b.len()` on an `Option` are
E003 that name both ways out: write `?.len()` as a further hop, or `.unwrap()`
first. A `.` that names a real member (`is_some`, `unwrap`, `map`, …) is left
alone. `test_option_member_table_matches_the_runtime_class` reads `_Option` with
`inspect` and fails if the table loses a member.

**Lesson:** a wrapper type is a type, and its API is an interface. "One more
hop answers an `Option`" is the whole reason `?.` chains compose, so the
`Option` that a hop produces has to be visible to the checker as an `Option` —
otherwise the next `.` is checked against nothing and the run time invents a
message. The list is short enough to mirror; the mirroring is the work.

## `for v in o.into_iter()` — the `Option` that was not a sequence

**Symptom:** the language offers `into_iter()` for every value, and for an
`Option` that spelling could not be looped over at all:

```
TypeError: '_Option' object is not iterable
```

with no code and no position. `o.iter()` — the other spelling of the same
idea — answered a list (`[1]` or `[]`) and looped fine, which made the failure
look like a quirk of one method rather than a missing capability.

**Cause:** `into_iter` and `to_owned`/`clone` are passthrough methods: the
emitted code hands the receiver straight back, on the premise that every value
is already the thing the method is supposed to produce. That premise holds for
a list and a string. It did not hold for the wrapper: `_Option` answered
`iter()` with a list but had no `__iter__`, so Python found nothing to loop
over when the receiver came back as itself.

**Fix:** `_Option.__iter__` yields the payload at most once — `Some(v)` loops
once, `None` loops zero times — which is the shape every language this
mirrors gives an `Option`. `for v in o`, `for v in o.into_iter()` and
`for v in o.iter()` now all agree, and `while let Some(v) = o` is untouched.
`into_iter` stays a passthrough, because now the receiver really is iterable.

**Lesson:** a passthrough method is a promise about the receiver's type, not
about the method's name. The day the wrapper gained a member list for the `.`
check it should also have gained the one protocol method that makes it a
sequence; the two are the same statement — "this wrapper is a value of a known
shape" — written in two places.

## `make()?.missing` — the chain that never asked what the function returns

**Symptom:** both halves of Section 14.2 went quiet as soon as the subject of a
`?.` was a call rather than a binding:

```poly
fn make() -> Option<Point> { Some(Point { x: 1 }) }
fn make_plain() -> Point { Point { x: 1 } }

let a = make()?.missing;    // passes `check`
let b = make_plain()?.x;    // passes `check`, prints 1
```

The first reached the run-time helper, which reported it from line 0, column 0
because a runtime helper has no source position; the second degraded `?.` to a
plain `.`, which is exactly the behaviour E014 exists to prevent.

**Cause:** `_chain_subject_struct` and `_check_chain_subject` read two
sources: the binding tables (`_option_value_types` for the payload) and
`_known_expr_type`, which answers for literals, fields, bindings and `infer_type`
results — never for "whatever the callee declares". A call was therefore the
one subject shape the front end could not name, and an unnamed subject is a
subject every check stands down for.

**Fix:** pass 1 already recorded `_function_return_types` as a flat string,
which loses `Option<T>`'s payload; it now also records `_function_return_nodes`
for free functions. `_call_option_payload` reads the payload of an
`Option<T>` answer (`make()?.x` is checked against `Point`), and
`_call_declared_name` reads a plain struct answer so `make_plain()?.x` is E014
naming `Point`.

The second pass over the same hole added the two other call shapes: an
associated function (`Point::make()`) and a method call whose receiver type is
known (`p.get()`). `_method_return_nodes` records each `impl` and `#[extend]`
method's declared answer next to the flat string the older code used, and
`_call_declared_type` reads it for both shapes — `Self::` resolves against
`_current_impl_type` when the chain is inside the `impl`. What is still
untracked is a callee the call's spelling does not name: a function held in a
binding (`let f = make; f()?.missing`), a method on a receiver of unknown type
and a collection or scalar answer. Those answer `None` and the run-time helper
reports them, so the check never invents a refusal.

**Lesson:** "the type is unknown" has to mean *unknown*, not *not a binding*.
Every new subject shape (call, method call, `if` expression, match arm) is a
new hole in a resolver that reads only one table, and a hole in the subject
resolver silently disables both the field check and the E014 check at once.

## SPEC 14.4 and 14.9 said `E003` — the native lane says `E007`

**Symptom:** the spec was twice specific about the native lane and twice wrong:

```
$ polyglot check native.poly     # xs.tally()
error[E007]: `tally` is python-lane only in Round 1 ...
```

Section 14.4 said "the native lane refuses them by name (E003)" and the 14.9
table said `E003 by name` for the seven methods and for `?[i]` index steps.

**Cause:** the refusal is `UnsupportedNativePatternError`, whose code is E007 —
"stable Rust cannot represent this" — and it predates the Round-1 prose. The
prose was written from the c99/zig/wasm/jit column, where a missing lowering is
an ordinary `TranslateError` (E003). Two different refusals, one word.

**Fix:** 14.4 and the two 14.9 cells name E007 for the native lane, and
`tests/test_r1_trailing_enumerable.py` now pins the code of both refusals
(`tally` and `?[i]`), so the sentence cannot drift away from the binary again.
The c99/zig/wasm/jit cells keep E003, which is what those lanes raise.

**Lesson:** "refused by name" is half a promise; the code is the other half.
A spec sentence that no test reads is a comment, and comments about
diagnostics age faster than the diagnostics do.

## `xs with { len: 1 }` — the record update that accepted a list

**Symptom:** `with` is a record update, so its base has to be a record. A list
had no fields to replace, and the program said so one level too late:

```
AttributeError: list has no field 'len'
```

with no code, no position and no mention of `with`.

**Cause:** the field check ran only when the base was an `Ident` bound to a
type in `_binding_types`, and only to compare field names against
`struct_fields`. Nothing asked whether the base *was* a struct, so a `Vec`, an
`i64`, an `Option<T>` or a host type fell through to `_struct_with`, which
copied the value and then read a field off it at run time.

**Fix:** `_expr_struct_type` (which already resolves an `Ident`, a struct
literal, a field and an `impl` call) answers the base's type; a type that is
not in `struct_fields` is E016 naming it (`with` needs a struct, but `Vec` is
not one), and a declared struct keeps the unknown-field check it already had.
An untyped base is still left alone: refusing on a guess would refuse working
code.

**Lesson:** "field names must exist" presupposes that fields exist. The second
half of the promise needs its own check, and it needs it *before* the emit
path, because the emit path is where the codeless AttributeError was born.

## Two `#[extend]` blocks, one method name — the conflict that silently won

**Symptom:** SPEC 14.6 says two extension blocks that declare the same method
for the same type are E016. They were not:

```poly
#[extend] impl S { fn twice(self) -> i64 { self.n * 2 } }
#[extend] impl S { fn twice(self) -> i64 { self.n * 3 } }
```

printed `6`, i.e. the second body, with no diagnostic at all.

**Cause:** pass 1 wrote `_extend_helpers[(target, method)] = helper_name` for
every `#[extend]` method and never looked at what was already there, so the
later block overwrote the earlier one's entry. Nothing else noticed, because
the helper name is derived from the target and the method — the second block
aimed at the same slot.

**Fix:** the registration raises E016 when the key is already present, naming
the method and the type. The check runs in pass 1, before any helper is
emitted, and it keys on the same registry the emitter reads, so a duplicate
cannot be introduced by a path the check does not see.

**Lesson:** a lookup table filled by "last writer wins" is a silent merge
policy. Where the spec says two declarations conflict, the write has to be a
read first — the overwrite *is* the bug, not a side effect of it.

## Refusals that carried a code and printed without one

**Symptom:** three lanes promise a code and printed none of it:

```
error: the c99 backend does not support `println!` macro at line 1; ...
  note: C99UnsupportedError
```

`C99UnsupportedError` had no `code`, `WasmUnsupportedError` had none,
`JITUnsupportedError` had none — and even `WasmUnavailableError`, whose
docstring says it keeps `E013` so a host can branch on it, printed codelessly,
because `api/cli.py` read `error.code` **only when `runtime_failure` was set**.
SPEC 14.9's third column ("E003 by name") and every "❌ E003" cell in
`docs/backend-matrix.md` therefore described something the tool never did.

**Cause:** the formatter's code line was written when the only coded errors
were `TranslateError` (which carries its own `format()`) and runtime guards
(which set `runtime_failure`). Every later refusal class was added on the
assumption that declaring `code` was enough; it was not.

**Fix:** the formatter reads `error.code` whenever the class declares one, and
the three construct-refusal classes declare `E003` — the code whose title is
already "translation error (unsupported construct)". `WasmUnavailableError`
keeps `E013` and no longer repeats the code inside its prose, since the block
now prints it. A host that cannot run a lane at all (`JITUnavailableError`:
not macOS on arm64) is *not* a construct refusal, so it stays codeless on
purpose.

**Lesson:** a diagnostic contract has two halves — the class declares the code
and the renderer prints it — and a test that reads only the class proves half.
`tests/test_diagnostic_contract.py` now reads both, through the same payload an
editor sees.

## The zig lane refuses a new method too late

**Symptom:** the Round-1 collection surface is refused by name on the python
and native lanes, and on the zig lane it is not refused at all:

```
$ polyglot build --backend zig tally.poly
Zig build-lib failed:
polyglot_zig.zig:246:31: error: no field or member function named 'tally' in
        'struct { comptime comptime_int = 1, comptime comptime_int = 2 }'
```

Zig's own words, no Polyglot code, no source position, and no mention of the
method being unsupported.

**Cause:** a small `[1, 2]` literal lowers to a Zig anonymous struct rather
than a `PolyVec`, so the call never reaches `_emit_vec_method` — the only
place on that lane with a name-based refusal ("Vec method ... is not
supported by the Zig backend"). The generic method emitter falls through and
prints the call verbatim, leaving zigc to discover the problem.

**Status:** open. The record stays `Fixed: false` with no fix commit: making
this right needs the zig Vec lowering to keep the method surface (or a
front-end refusal that does not depend on the receiver's lowering), and the
gate host has no guarantee of the zig toolchain. `docs/backend-matrix.md`
keeps the cell open rather than claiming the row.

**Lesson:** "refused by name" is a property of a lane's *front end*, not of its
diagnostics. A lane that emits a call it cannot resolve has not refused
anything; it has deferred the refusal to a compiler that speaks a different
language.

## `polyglot doc` — one question, three shapes, no second index

**Question:** `explain` says what a code means; `docs` lists and serves the
pages. Neither answers the question a reader actually has while debugging —
*where is this written down?* — for a clause number, a word from the spec, or a
code whose meaning is one line of two different pages.

**Decision:** one subcommand with one entry point, `polyglot doc <topic>`, and
three resolutions, each from a file that already exists:

- `E003` reads `_ERROR_EXPLAINERS`, the same dict `explain` prints, so a code
  lookup cannot disagree with the code explanation. The translated title comes
  from the same catalog (`i18n/*.yaml`), which is why `--lang zh-Hant` works
  without a second translation table.
- `14.6` quotes `SPECIFICATION.md` up to the next heading of the same level.
  The body is quoted verbatim, including code fences, because a doc command
  that reformats the spec becomes a place the spec is wrong.
- anything else searches the entry pages and `docs/*.md` as text, ranking a
  matched heading above a mentioned line, and capping matches per file so one
  chapter cannot fill the screen.

**Why text and not an index:** the manual is prose, and a parser for it would be
a second thing to keep in step with the first. A heading that contains the term
outranks a passing mention because that is what the reader means when they type
`guard`: they want §14.1, not the changelog entry that names it.

**What it refuses:** to guess. An unknown code exits 1 and lists the codes that
exist; an unknown clause exits 1 and says headings look like `14.6`; an absent
word exits 1 with the two commands that would find it. No "nearest match", no
"did you mean" invented from a distance.

**Cost:** a word search reads every page, so it is linear in the manual and
prints file:line, not page content. That is the deal: the command points, the
editor opens.

## Dependency pins — audit the copies, never pick a version

**Question:** the repository states the same version in more than one place —
`requires-python` and the ruff target, one project across `dependencies` and an
extra, the rust channel in `rust-toolchain.toml` and, when CI writes it out, a
literal in a workflow, the zig version three times in `ci.yml`. Which copies
still agree?

**Decision:** `tools/audit_deps.py` compares them and reports two severities.
An *error* is a disagreement a release would discover: a floor the linter does
not parse, one project with two different floors, a CI toolchain literal that
contradicts the file that owns the pin, two zig versions in the workflows. A
*note* is an unpinned requirement (`fastapi` in the dev extra): the extra is
allowed to float, and pinning it for the sake of a green line would be a
decision made by a tool. `--strict` turns notes into failures for a caller who
wants a reproducible install, and the gate runs without `--strict`.

**Why the tool never suggests a newer version:** a pin here is a decision with a
reason in a comment (rustc 1.97.1 because native tests assert on its wording; zig
0.17.1 because that is what the backend was validated against). A tool that
recommended "latest" would delete the reason, not the drift.

**Cost:** the CI side is read by regex, so it understands the workflow files as
they are written today — a target literal in a `uses:` line, the zig download
URL. A workflow that pins a toolchain through a variable is invisible to it, and
the tool says nothing rather than guessing.

## A typo'd method compiled, then failed at run time

**Question:** `polyglot check` accepts `xs.lengh()` on a `Vec`, and the program
fails only when it runs, with `'list' object has no attribute 'lengh'`. The
front end already knows `xs` is a `Vec`, so why is the typo invisible?

**Decision:** at the one point where a method call would fall through to `recv
.method(...)` untouched — the tail of `_handle_tail_methods` — a name close to
one the value really answers is refused as E003 with a `help:` hint. The check
runs for the four types whose surface this backend owns: `Vec`, `VecDeque`,
`String`/`str`, `BTreeMap`/`HashMap`. R1-5's matcher already existed for fields
and for the `Option` wrapper; this is the same question asked of the method
surface, so the typo becomes a check-time refusal instead of a run-time
`AttributeError`.

**Where the vocabulary comes from:** the dispatch table
(`_METHOD_HANDLER_NAMES`), the names that rewrite to a free function (`clone`,
`to_owned`, `len`, `iter`, ...), the `Option` wrapper's members, and — the part
the first draft got wrong — the *host object's* own surface, read with
`dir()`: a `Vec` is a Python `list` at run time and the tail emits
`recv.method(...)` verbatim, so `reverse`, `sort`, `clear` and `extend` are
language surface even when no branch names them. A `VecDeque` lowers to the
runtime `_VecDeque`, so its surface is read off that class. Without the host
half the check refused fourteen working tests, which is exactly the failure
mode a whitelist built from branches alone produces.

**What it leaves alone:** only a name within the suggestion threshold of one of
those names is refused; `xs.frobnicate()` is not close to anything and stays a
host attribute error. A well-spelled method from the wrong family
(`s.push(1)` on a `String`) is also left alone, because no table records which
family a handler belongs to, and a refusal there would be a guess.

**Binding coverage:** an annotated binding (`let s: String = ...`) is already
in `_binding_types`; an inferred one (`let s = "hi"`, and `let u = s`) was not,
so `translate_let` now records it in `_string_bindings` for the method check.
`Vec` bindings were already visible to `_is_vec_expr`.

**Cost:** one set lookup plus `dir()` of five builtin types per method call that
reaches the tail, and a distance search only when the name is absent from the
vocabulary. The suggestion list is the same one the field case would print,
since both call `compiler/core/suggest.py`.

## Names nothing refuses — why R1-5 has no identifier, type, path or unit site yet

**Question:** R1-5 lists seven sites. Field and method hints are in; identifier,
type, keyword, unit and module-path hints are not. This batch probed all five
before writing any of them.

**What the probe found:** `let total = 1; println!("{}", totl);` compiles, a
`Piont` annotation with a `Piont { .. }` literal compiles, `std::pirntln(..)`
compiles, and `let t: mss = 5;` compiles while units are in scope. The keyword
case is the odd one out: `gurad n > 0 else { .. }` is accepted by the parser as
something, and only a later position reports `expected expression, got ELSE`.

**Why that blocks the sites:** a hint is computed where the diagnostic is
*created*. These four have no creation point — identifiers lower to the target
language's names verbatim, type annotations are erased before code generation,
a module path resolves lazily, and the units checker is deliberately
conservative about operands it cannot prove. Adding a hint would mean adding a
name-resolution pass first, which is a slice of its own and not something to
graft onto a diagnostic this round.

**Decision:** record the gap (`unknown-name-passes-check`, fixed: false) and
leave the four sites open, rather than bolt a distance search onto a compiler
that never refuses the name. The unit name is the nearest candidate for a small
follow-up: `check_units` already holds the declared table, so a typo against a
declared unit could be refused there without a resolver.

## Half a shared lowering layer — observe before replacing

**Question:** the two lanes desugar the same R1 surface twice: `?.` in
`backends/python/translator.py`, again in `backends/rust/codegen.py`; `with`,
guards and units likewise. "One language, several backends" therefore rests on
two hand-written interpretations that can drift without any test noticing, and
a full shared lowering layer is too large to land before R1 is finished.

**Decision (the half that is safe now):** build the observation half only.
`api/lowering.py` turns the front end's AST into one canonical IR tree and
names the nodes the R1 surface is made of — `OptionalChain`, `RecordUpdate`,
`GuardBind`, `GuardCheck`, `UnitLiteral` — with every other node keeping its
AST name. `polyglot lowering <file>` prints it, `--summary` prints one count
per kind, `--json` prints the tree, and
`tests/cases/lowering/r1_surface.summary.json` pins the counts as a snapshot.

**What it deliberately does not do:** no backend reads this tree, no desugaring
moves out of the translators, and the command is not in the gate as a diff
against either lane — that comparison needs a second consumer, and inventing
one now would be the replacement by the back door. The observer exists so a
later phase can ask "do the lanes agree with this record?" instead of
comparing two translators by eye.

**Contracts written into the IR, because both lanes already honour them and a
diff that ignored them would report false drift:** a unit literal keeps its
base value and its unit (`10_ms` is value 10, unit `ms`) since every backend
erases the unit; a guard keeps its halves apart, `GuardBind` for the pattern
and `GuardCheck` for the condition, both carrying the else block; a record
update is `RecordUpdate` rather than a `StructLiteral` with a merged field
list, because the field list of the new value is what the desktop needs to
name.

**Cost:** one dataclass walk per invocation, no new dependency, and eight
tests. The command is outside `make check`: it is a tool a person runs, not a
gate that can fail a commit.

## Phase 2 of the observer — the lanes answer the same question

**Question:** Phase 0 printed one tree and left the obvious next question
unanswered: do the two lanes still agree with that tree? Comparing whole trees
is the wrong test, because the lanes are free to desugar differently — Python
turns `?.` into `_opt_chain(...)`, Rust into a `match` — so a tree diff would
report drift on every correct lane.

**Decision:** compare the parts that *are* contractual. `api/lowering_diff.py`
reports, per R1 feature, the reference tree's count and a verdict per lane:
does that lane's output for this program still contain the named seam its
desugaring must pass through (`_opt_chain(`, `_struct_with(`,
`_polyglot_guard_`, `if not ` for Python; `Option::None => Option::None`,
`let mut _with_`, `let Some(`, `if !(` for Rust), and for `UnitLiteral`, does
the unit suffix actually disappear (`\b10_ms\b` must not survive as a literal).
`polyglot lowering diff <file>` prints the table, `--json` the rows, and
`--emit-record` the NOTES block a drift would be filed as; the exit code is 1
when anything drifted, 0 otherwise.

**Verdict precedence, and why:** `drift` beats `lane-error` beats `expected`
beats `match`. A lane that refuses the source is not evidence of agreement, but
it is also not evidence of divergence — reporting it as `drift` would send
someone hunting a desugaring bug that is a front-end refusal. An allowlisted
pair (`lowering_allowlist.toml`, `[[allow]] feature/lane/reason`) is reported
as `expected` rather than silently dropped, so the exemption stays visible in
the table.

**A false-drift trap found while writing the erasure check, and the fix:** the
first version asked whether any lane text contains the bare substring `_ms` or
`_s`. Both lanes carry their own helpers with those fragments
(`polyglot_sleep_ms`, `_some`), so the check fired on healthy output. Absence
has to be spelled as what the unit really is — a numeric literal with that
suffix, `\b\d+(?:\.\d+)?_<unit>\b` — and only then is a surviving `10_ms`
evidence. The same lesson applies to every seam: a marker is a shape, not a
word.

**What it deliberately does not do:** no line numbers, no node-by-node
alignment, and no reading of the lane's IR — it compares text the two existing
translators already emit, so the diff cannot itself become a third
interpretation of the language. `make lowering-diff` runs `check-lowering`
(report plus its eleven tests) in `make check`; `check-fast` stays static and
does not run it.

**Cost:** one `ast.unparse` of the Python output and one Rust generation per
file, no new dependency, a 12-line allowlist file that is empty on purpose —
today every feature matches on both lanes, and an empty allowlist is the honest
record of that.

## Phase 3 — the table became data, the snapshot became the contract

**Question:** Phase 2 left three copies of the same facts: the seam markers
inside the diff, the allowlist's admitted pairs, and the prose that told a
reader which features could be compared at all. Three copies drift.

**Decision:** move the seam contract to `api/lowering_adapter.py` as
`Surface` records — feature, reference kind, per-lane seams, and whether the
contract is erasure. The diff, the coverage page and the allowlist validator
read that one table; a lane that changes a seam now breaks one place, and
`tests/test_lowering_adapter.py` pins the table's shape (every non-erasure
surface has a seam on every lane, every reference kind is a node the observer
really emits).

**The allowlist got a status, because "accepted" was hiding two situations.**
`status = "ok"` is a documented difference; `"pending"` is one accepted until
an issue closes it, and it carries `issue`/`target` so the reader can follow it;
`"blocked"` is known and *not* accepted, so the report still fails. Unknown
feature, lane, status and duplicate pairs are rejected by name at load time
rather than silently ignored. An exemption now has a reason and an end.

**Two escape hatches, both about scope rather than permission:** `--lane python`
reads one lane and reports the other `skipped`, so a lane under repair can be
watched alone; `--strict` fails on a drift the allowlist calls `expected`, so a
release gate can refuse the whole category without editing the file.

**Snapshots, because a report nobody re-runs is an opinion:**
`tests/lowering_canon/<case>.json` stores the whole report for each canonical
case (`plain.poly` for the not-in-source rows, `r1_surface.poly` for all five),
and `tools/lowering_golden.py` compares byte for byte; `--update` rewrites them
so a moved seam arrives as a reviewable diff. `docs/lowering-coverage.md` is
generated from the same table and lists, per feature, the reference kind, both
seams, the cases and tests that exercise it, and any allowlist entry — with
`--check` in the gate, so the page cannot claim coverage the code lost.

**What Phase 3 did not do, and why:** there is no `--lowering=shared|legacy`
switch. A flag that routes codegen through the observer needs the observer to
be complete enough to lower every construct the lanes lower, and none of the
alternatives are honest: a flag that silently falls back to legacy is a
comment, and a flag that half-lowers is a second interpreter with the same
drift problem plus a new one. The adapter is the prerequisite — seams are
data, and a lane can be *checked* without being replaced — so the switch waits
for R2's surface rather than arriving as scaffolding.

**Cost:** three new tools, 21 tests, two snapshot files, one generated page,
and a gate step that runs in seconds because it never compiles anything.

## `f64<mss>` — the unit annotation nothing resolved

**The hole:** `f64<mss>` in a `let`, a parameter or a return type passed `check`
whenever the initialiser carried no unit of its own. `let t: f64<mss> = 5.0;`
compiled, ran, printed `5.0`, and the typo cost nothing until someone wrote
`5.0_ms` next to it and got E017 for the *value*.

**Why it passed:** `units._bind` resolved the annotation and compared it to
the value's unit only when the value carried a suffix. A lone annotation was
never looked at, and `check_units` read params and return types through the
same permissive path. The checker was asking "do these two units agree",
never "is this a unit at all" — so an annotation with nothing to disagree
with was free.

**The fix:** `_require_known_unit` resolves every unit that is written down,
value or no value: the `let` annotation in `_bind`, each parameter, and the
return type. An unknown name is E017 as before, and `_suggestion` adds a
`did you mean` tail when a declared unit is one edit away — `mss` answers
`ms`, `sc` answers `s`, and `frobnicate` gets no guess at all, because a
worse hint than none is a worse diagnostic. `difflib` with a `0.6` cutoff
is the whole mechanism; no edit-distance code was written for it.

**The boundary that stayed open:** `let t: mss = 5;` still compiles. A bare
name in type position is a *type name*, not a unit — the parser builds
`TypeName(name='mss', unit=None)` and the type has no resolution pass to
refuse at, which is the `unknown-name-passes-check` record, not this one.
Both are real; they are not the same site, and a fix for one does not touch
the other. Writing the probe before the fix is what separated them.

**Cost:** one helper, three call sites, four tests, three generated cases.

## `println("hi")` — a call `check` allowed and `run` could not keep

Three one-line programs, all of them accepted by `check` and all of them
refused by `run` with the same five lines and no position:

```
fn main() { println("hi"); }          # check 0 / run 1
fn main() { str::concat("a", "b"); }  # check 0 / run 1
fn main() { std::math::sqrt(4.0); }   # check 0 / run 1
```

`run` printed `error[E003]: unknown name: the identifier was never declared`
over `at: <unknown>`. Three spellings, one answer, two programs disagreeing
about the same source.

**Why `check` passed:** the generic tail of `translate_expr`'s `Call` branch
lowered the callee without asking what it was. A one-segment `Ident` became
`ast.Name(id="println")` — the source spelling, carried into Python as a
name nobody had bound. A `Path` that no special branch claimed fell through
`translate_expr(Path)`'s generic case to `ast.Name(id=segments[-1])`, so
`std::math::sqrt` arrived as a bare `sqrt`. `check` stops before `exec`,
so both were just strings and both were fine.

**Why `run` failed:** `exec` resolves them. Python raised `NameError`,
`api/cli.py`'s `_format_five_line` rewrote that into E003 — it is the
fallback for a name the lane cannot explain — and there was no node left
to take a span from, hence `<unknown>`. Nothing was wrong with `run`'s
diagnostic; the hole was that `check` had never asked.

**Ruled out first, by probe:** a missing builtin scope (a purely local
program ran, and `exec` adds `__builtins__`), a missing `std::io` (nothing
different about `str::concat`), and terminal versus venv (`sys.executable`
on both paths). What was left was the translation, and the translation
agreed with itself — it was just answering a different question in each
command.

**The fix asks the emitted callee, not the source spelling.** `_require_resolvable_callee`
runs at the very end of the `Call` branch, after every special case has had
its chance, and inspects the `ast.expr` the tail produced. Only `ast.Name`
is interesting: for it the question is whether any binder in the program
answers that id. The binders come from `compiler/analysis/names.py`, which
walks the program once and collects every `PatIdent`, `FnDecl` (including
functions declared inside `mod`), `ConstDecl` and `EnumVariant` name. Answering
also counts the runtime namespace's own spellings (`drop`,
`encode_uri_component`), read off `_runtime_namespace` — the table
`compile_rust` already built, moved out of the function so it can be asked
without a compile — plus the prelude constructors, Python builtins, and
`_`-prefixed helpers.

**Coarse on purpose.** The walk does not know scopes: a binding in one function
answers a call in another. It is not a name-resolution pass and does not
pretend to be one; it refuses names that *nothing* binds, and says so at the
call with a span, a did-you-mean over the call candidates, and a message that
names the shape it saw:

- ``unknown function `println`: no declaration answers it``, with
  ``did you mean `println!`, `print!` or `eprintln!`?``
- ``unknown name `concat` in `str::concat`: `concat` is a method of a receiver, not a module member``
- ``unknown name `sqrt` in `std::math::sqrt`: nothing defines it``

The second message is the one that pays: the path was *plausible*, and the
diagnostic says why it is not a path at all, instead of pretending a
one-segment name went missing.

**Three surfaces too broad to refuse, each given an answer instead of a hole:**
a function inside `mod inner` is a `FnDecl` too, so `inner::helper()` stays
callable; a name `#[cfg]` removed is recorded on the `Program` as `cfg_dropped`
(10.202), so the branch `cfg!` folded away over a source call stays compilable —
without that, three existing cfg tests went red, which is how the field was
found; and `pyo3::exceptions::X::new_err(m)` lowers to `Error(m, X)`, the lane's
existing error *value*, rather than to a Python constructor it never had.

**The REPL needed a word:** a session holds names the line does not, so
`translate_program` takes `extra_names`, and `api/repl.py` passes its
namespace. Without it, the second line of an interactive session was refused
for calling the function the first line had defined.

**Boundary that stayed open:** this refuses *calls*. `let total = 1;
println!("{}", totl);` still compiles and still fails at run time, because a
value read is not a call; `Piont` in type position and `let t: mss = 5;` are
untouched. `std::pirntln` is now refused, which closes the module-segment
half of `unknown-name-passes-check`; its identifier, type-name and unit
halves stay open, and the unit half is the separate record above this one.

**On the code:** E003 is this lane's only source-level refusal channel (10.31
calls E003 "well formed, cannot express it"). This case is well formed by
syntax and not by name, and the front end has no pass that could say so, so
the refusal reuses the channel and the note says why rather than stretching
the clause silently.

**Cost:** one analysis module, one tail check, a namespace table moved out of
`compile_rust` (same contents, no behaviour change, cast helpers keep their
branch), one keyword argument for the REPL, thirteen tests, three generated
cases.

## A shared lowering layer that emits — three lanes, one set of type facts

**Question:** the observer phases answered "what does the front end mean?" but
no backend read the answer. The two translators still desugar `?.`, `with`,
guards and units each in their own hand, so a third and fourth lane would mean
a third and fourth interpretation. The emitting half had to be real: one IR,
and code out of it.

**Decision:** `compiler/lowering/` is a separate package from the observer.
`ir.py` is total over the AST — an unmodelled node becomes
`EUnsupported`/`SUnsupported`/`IUnsupported` carrying the AST class name, so
`polyglot lowering gaps` can report it. `types.py` computes the type facts
once and writes them onto `Expr.ty` and `Pat.ty`; a lane reads them and never
infers. A lane that cannot spell a node raises `NotLowered(lane, node, detail,
loc)`, which the CLI prints as `error[E002]` plus a note listing the IR holes
still in the program. Nothing is guessed and no lane degrades into another
language.

**The three lanes, and what each cost:** `python_lane.py` is the reference
backend's semantics, re-read out of the IR (`Vec`, `str`, `Result`, `?`,
guards, chains, `with`, payload enums, defer/errdefer/catch/raise).
`c99_lane.py` needed GNU statement expressions for value position, a tagged
struct for enums, `_PlOpt_*`/`_PlRes_*` typedefs, a `_PlVec_*` runtime and a
declaration order that puts the vec typedef before the option typedef that
names it. `zig_lane.py` runs on 0.17, where `@cImport` and `std.fs.File` no
longer exist: it declares `extern fn fwrite`, prints through
`std.fmt.bufPrint` into a buffer, uses `_Vec(T)`/`_Res(T)` generics, `?T` with
`orelse`, labeled blocks for values and renames the Result field from `error`
to `code` because `error` is a keyword.

**Refusals that are part of the design:** C99 and Zig refuse `exception`,
`catch`, `raise`, `defer` and closures by name instead of inventing an exit
path; `lowering lanes` prints those holes, so the table cannot claim a feature
a lane dropped. A `for` or an `if` in statement position is emitted as a plain
statement: wrapping it in `({ ... })` made gcc warn that the loop condition
reads a variable the body writes, and the value was discarded anyway.

**What the tests pin:** `tests/test_shared_lowering.py` asserts every corpus
case lowers with `gaps == {}`; the Python lane reproduces the reference stdout
(or the written expectation for `defers`, which the reference rejects); the
C99 and Zig lanes compile with `-Wall -Werror` and reproduce the same stdout;
and both refuse `defers` with a message that names the node. A missing toolchain
skips, it does not fail.

**Two real defects the typing test found:** `EAssign` returned `UNIT` without
visiting its target or value, so every right side of an assignment was
untyped; and `PLit`/`PRange` patterns set their own type but never typed the
literal expressions inside them. Both were invisible while only the Python
lane ran (it needs no types) and became refusals in C and Zig.

**Cost:** one package, three lanes, ten corpus cases one file each, one test
file of 55 cases, two CLI subcommands plus `gaps`, and a Zig build on every
run — the slowest test in the file is a zig compile.

## `o?` — the Option unwrap that became an AttributeError

`?` was implemented only for `Result`. An `Option<T>` subject lowered to the
same `.__try__` call, but `_Option` never defined it, so `check` was green and
`run` stopped with `AttributeError: '_Option' object has no attribute
'__try__'`. The optional chain had the same hole: `o?.x?` first answers an
`Option`, then asks it to unwrap itself.

The Python lane has no early-exit wrapper for Option-returning functions, so
inventing one here would change control flow. The honest boundary is E014 at
check time, pointing at the supported spelling (`guard let Some(v) = ... else`
or `match`), with `_Option.__try__` kept as a runtime backstop for an
untypeable receiver.

<!-- BUG: option-try-attribute-error -->
- Area: R1-1 optional chaining and `?` on the Python lane
- Symptom: `fn take(o: Option<i64>) -> Option<i64> { o? }` compiled; calling it raised `AttributeError: '_Option' object has no attribute '__try__'`
- Root: `Try` lowered every non-`parse` subject to `.__try__`, but only `_Result` defined that method; `_Option` had no equivalent and no early-exit wrapper existed
- Fixed: true
- Fix-commit: 92fc8ae
- Note-section: `o?` — the Option unwrap that became an AttributeError
- Gen-template: none
- Template-note: the refusal is a boundary decision, not a generated expected value; a template would have to encode Option-return control flow
<!-- END BUG -->

## Fast differential fuzzing — one sweep, six defects

The old fuzzers compiled through Cargo, so a run was minutes before the first
case and a bug report arrived after the reviewer had moved on. `tools/fast_fuzz.py`
turns the two lowerings that read the same IR into the oracle instead: the
shared Python lane against the reference takes no compiler at all, and the C
lane costs one `cc` build per sampled case. On this VM (two cores) the fast
pass runs **50 000 cases in 159 s** at ~315 cases/s and the C-lane pass ~30
cases/s.

The cache (`tools/fuzz_cache.py`) is what makes the second run different from
the first: branch labels are discovered from `ir.py` and the lane sources,
`source_hash` over `compiler/lowering/**/*.py` decides when they must be
rebuilt, hits on labels that survive are kept, and a method that appears for
the first time arrives *uncovered*, which is how a newly added feature becomes
a target without anyone listing it. Seeds whose features still have uncovered
labels are weighted up, and one case in ten is the untouched seed.

Three lessons came out of the tuning, each of which had produced a wall of
false candidates:

- a `SIGALRM` that lands inside `import asyncio` leaves a half-initialised
  module behind and every later case dies with `NameError: base_events` — so
  the reference is imported before the first alarm;
- a pending alarm must be drained (`pthread_sigmask` + `sigtimedwait`) or it
  fires inside the next case and the pool dies;
- a lane that hangs on a program the reference rejects at run time is not
  hanging on valid input, so `invalid_hang` is counted apart from `lane_hang`.

The first full sweep found six defects, five of them in the young C lane and
one in the Python lane's arithmetic; five are fixed in the same change and one
is left open because the fix spans both lowerings. Every one of them came with
a `.poly` file under `build/fuzz/`, and the seed that produced it stayed in
`tools/fuzz_targets.py`, so the regression is one `--baseline` away.

## Seven fuzz findings, of which three were the harness talking

A 50 000-case fast sweep reported `distinct bugs: 7` -- two
`runtime_divergence` sharing one fingerprint and six `lane_hang`. Eight
candidate files, all reproducible. None of the seven was a wrong answer, and
the sweep as a whole still turned up a real language defect, which is the
useful part of the story: a fuzzer's reports are evidence, not verdicts.

**The six hangs were the harness.** Every candidate was emitted and run on its
own: `rc=0` in 0.16-0.27 s including interpreter start-up, for programs whose
own work is milliseconds. The reported `lane_hang` cases were a `&mut` borrow
pair, a record update, `while let Some(x) = source.pop()`, an index read, a
`match` on `Option`, and an optional-chain read -- nothing with a loop that
could fail to terminate. The budget is `STEP_SECONDS = 0.25` of wall clock and
the sweep runs eight workers across two cores, so a worker that is descheduled
misses the deadline with a program that would finish instantly. The existing
inline retry (`RETRY_SECONDS = 3.0`) runs inside the same oversubscribed pool
and is preempted for the same reason, so it confirmed the false positive
instead of refuting it.

The fix is to move the decision out of the contended phase: a lane timeout now
reports `suspect`, and the case is not counted until the pool is torn down and
`_confirm_hangs` re-emits it and runs it serially with `VERIFY_SECONDS = 15.0`.
Only a timeout with the machine otherwise idle is a `lane_hang`. The same pass
votes `raise` into `lane_crash` rather than clearing it, because emitted code
the host rejects is a defect of its own -- and that branch is what surfaced the
third finding.

**The two divergences were the oracle, not the lane.** Both candidates put a
unit-valued `if` in a condition position (`while if 99 > 100 { .. }`). `polyglot
run` rejects that with `E003` -- "condition has no value, give it a `bool`" --
but `_reference` only called `typecheck_assignment_diagnostics`, so the oracle
translated a program the CLI refuses, the unit condition lowered to a
`None` where an `int` was expected, and the reference raised `TypeError` while
the lane produced a value. The report then described the lane as diverging from
a crash that only the oracle could produce. `_reference` now runs
`check_array_lengths` and `check_foundations` -- the same gates `_load_program`
applies -- and answers `refused`.

**The real defect: an empty block emitted no statement.** Chasing the `raise`
branch of the new confirmation turned up `if x > 0 { }` compiling to

```python
if (x > 0):
return x
```

on the Python lane, which is an `IndentationError` at `exec`. Empty bodies are
legal Polyglot everywhere a block is -- `if`, `else`, `while`, `for`, and an arm
spelled `1 => { },` -- and the reference backend had the same hole in a worse
place: its match lowering built `ast.If(body=[])`, so `compile()` failed with
the bare `ValueError: empty body on If` that reached the user as
`error: empty body on If / note: ValueError`, with no source position. Both
sides now emit `pass`: `Emitter.mark()`/`since()` let the lane measure whether a
suite produced a line and append `pass` when it did not (which also covers the
`defer`-only block, whose marker is not a statement), and the reference inserts
`ast.Pass()` for an empty arm body. The C99 lane already emitted `;` and is
pinned so it stays that way.

A fresh 50 000-case sweep now reports `distinct bugs: 0`, `agree=40362`,
`both_hang=220`, no `candidate` and no `suspect`. `tests/test_empty_suite.py`
holds the shapes on both Python paths and the C99 lane; `tests/test_fast_fuzz.py`
holds the three verdicts of the serial confirmation and the oracle gate.

Lesson: the sweep's two kinds of false report had opposite causes -- a wall
clock that measures the machine rather than the program, and an oracle that
asked fewer questions than the product does. The second is the dangerous one,
because it does not look like noise: it accuses the lane with a specific
exception and a repro. Any diagnostic added to `run` belongs in `_reference` in
the same commit, and a timing verdict belongs to a phase with nothing else
running.

## `?` on an `Option`: five more seeds, and a rule the runtime had backwards

`SPECIFICATION.md` 5.2.1 rejects `?` only on a value that is neither `Option`
nor `Result`, and 10.223 requires the two sides to carry the same carrier. So
`?` on an `Option` inside an `Option`-returning function is legal -- and
`compiler/analysis/question_marks.py` allows exactly that, rejecting only the
mixed program.

The Python runtime disagreed. `_Option.__try__` raised `E014` ("`?` cannot
unwrap an `Option`; use `guard let` or `match`") with a comment claiming the
checker refused the shape before emission. It does not: `check` passed, `run`
panicked, and the shared lowering's Python lane -- which implements the
propagation -- answered the value. A new seed (`option_question_none`) found it
in one baseline pass, as `lane=ok`, `reference=raise`.

`_Result.__try__` already had the pattern: raise `_ResultErrSentinel`, let the
function body catch it and return the carried `Err`. `_Option` now does the
same with `_OptionNoneSentinel`, and an `Option`-returning function whose body
contains a `?` is wrapped to answer `None` on it. The wrapper is conditional
(`_body_tries`) so the generated source of the other `Option` functions does
not move. `SPECIFICATION.md` 10.223 now states the propagation as a rule
rather than leaving it implied, and `tests/test_combinators.py` pins
`some=9` / `none2` on every backend that runs.

The seed set is 42 now. The five added in this pass cover what the earlier
three dozen never reached: `result_question_chain` (two `?` in one body),
`option_question_none`, `option_iflet_whilelet` (`if let`/`while let`/`match`
over the same `Option`), `result_early_in_loop` (`return Ok/Err` from inside a
`while` plus `match` on a `pop`), and `vec_option_mix` (`while let` draining a
`Vec` of `Option` payloads). All 42 agree with the reference; a 28 160-case
sweep over them reports no candidate.

## Iterator adapters, block-valued arms, and a closure that read the caller's temp

Five more seeds, four findings, three fixes. The seeds were chosen for shapes
the corpus had never put together: a closure that returns `Option`, a chain of
iterator adapters, a `match` whose arms are blocks, `?` in front of a `match`,
and `?` inside an arm.

**The lane had no iterator adapters at all.** `SPECIFICATION.md` line 200 lists
`map`, `filter` and `fold` as normative, and the reference lowers them onto a
`_reduce` helper, but the Python lane's method table ended at `len`, `push`,
`pop`, `first`, `last`, `get`, `iter`, `clone`, `sort`, `reverse`, `contains`.
Everything else fell through to `no lowering for EMethod`: `xs.fold(0, |acc, x|
acc + x)` was a `lane_refuses` candidate on the first baseline. The adapters are
comprehensions and two prelude helpers now, and `types.py` gives the chain a
type so `xs.iter().map(..).sum()` does not land in the `unknown` branch that
`Option::map` occupies. `iter` on a Vec also types as the Vec it returns, which
is what makes the rest of the chain dispatch. `skip` and `take` clamp their
count at zero: Python's `xs[-1:]` wraps around and answers the last element
where the reference skips none, which an explore round turned into a
`value_mismatch` of 612 against 710 on a mutated seed.

**A `match` arm whose body is a block dropped its value.** `branch_value` has a
shortcut: if the rendered code *looks* like a temp (`_i7`, `_mv3`, `_b12`), it
returns without copying it into the branch's own temp. That was meant for a
branch that already wrote its value into the branch temp, but no branch does
that — every expression node writes to a temp of its own. So
`match x { 0 => { 10 }, _ => { 20 } }` set `_b3 = 10` and `_mv2` stayed `None`,
and every arm-bodied block in the corpus read as `None`. The copy is restored;
the shortcut is gone, because a temp is exactly what needs copying.

**A closure whose body is an `if` leaked its statements into the caller.**
`expr_closure` special-cased an `EBlock` body with no statements and then called
`self.expr(body)` for anything else. For `EIf` that writes an `if` into the
enclosing function and returns the temp it filled — a temp the lambda evaluates
once, at closure creation, with the closure's parameter unbound. The emitted
code raised `NameError: name 'n' is not defined`. A body that needs statements
now becomes a nested `def` at the point the closure is built: the statements
stay inside the closure, the parameters are its parameters, and the name the
expression returns behaves like the lambda it replaced. A body with real
statements (`|x| { let y = x + 1; y }`) stays refused on both sides, because the
reference refuses it too.

The seed set is 47. The 28 160-case sweep in the previous round would have
found none of these three: it never produced a block-shaped arm, an adapter
chain, or a closure with a branch in it. That is the argument for seeds that
combine constructs rather than for a longer run of the same ones.

## Bug records — machine-readable

## The fuzzer stops throwing its own findings away

The report used to be the only thing a sweep left behind, and it named files the
next run rewrote: `build/fuzz/candidates/<kind>_<fingerprint>.poly`. A 50 000-case
run on 2026-12-20 reported seven distinct bugs; by the time they were read, the
candidates were gone and none of the seven could be reproduced. The harness was
right about the bugs and wrong about keeping them.

`build/fuzz/cases/<kind>_<fingerprint>/` is now written for every candidate:
`source.poly`, `manifest.json` with the seed, index, mutations and both source
hashes, `lane.log` and `reference.log` apart, and a `reproduce.sh` that finds the
checkout by walking up to `api/cli.py` (or takes `REPO=`) and runs `check`, `run`,
both `emit` lanes and the C build. The flat `.poly` stays beside it for reading.
`--minimize` adds `minimized.poly`, a line-and-literal reduction that keeps the
fingerprint; the predicate is the case itself, re-run in-process.

`--replay DIR` answers the question a findings directory cannot answer on its
own: which of these still fail. It walks `source.poly` files and the older flat
candidates and prints `still` or `fixed` per case. This is how a fix gets
verified: break the lane, sweep, keep the case, fix, replay, read `fixed`.

Three more things changed in the same pass:

* `panic_mismatch` is a new kind. `both_raise` used to cover every pair of
  failures, so a lane raising `AttributeError` where the reference raised
  `ValueError` looked like agreement. The comparison is by exception class, and
  it is deliberately forgiving: the reference wraps what it reports
  (`RuntimeFailure: ZeroDivisionError: ...`, `OptionalChainMemberError: ...`), a
  diagnostic code in the reference's message means it rejected the program
  rather than crashed (`error[E003]`), and a message that differs within one
  class is prose. Nine of the first twelve `panic_mismatch` candidates were the
  wrapper class or the diagnostic, which is why those three exemptions are
  written down in `_panic_verdict`.
* The summary line names the machine: `host: 2 cpus, 2 workers, load 1.4`. A
  wall-clock budget makes the host part of the verdict, and a `suspect` count
  reads differently on an idle box than on a loaded one.
* Six seeds cover `Option`/`Result` combinators — `result_contract`,
  `result_try`, `result_expect`, `option_pop_chain`, `option_branch_tail`,
  `option_map_closure` — because the existing seeds reached `unwrap_or` and
  little else. They found two defects before they ever fuzzed.

**`Option::map` wrapped its argument in a lambda.** The lane emitted
`{recv}.map(lambda _pl_v: {arg})`, so `Some(4).map(|x: i64| x * 2)` called the
closure with the payload and returned a *function* instead of the doubled value;
`doubled.unwrap_or(0) + ...` then raised `TypeError: unsupported operand type(s)
for +: 'function' and 'int'`. `unwrap_or_else` had the same shape
(`lambda: {arg}`), so `None.unwrap_or_else(|| 99)` returned the closure. Both
prelude helpers already call what they are handed (`_pl_Opt.map` calls
`fn(self.value)`), so the wrapper was pure duplication; passing the value
through fixes it, and `tests/test_return_context.py` pins the emitted text and
the answer (110, the reference's).

**`return Err(x)` had no return type.** A tail `Ok(n)` inherits the function's
type from its position; a `return` does not. C99 rendered `Err` against an
unsettled payload and asked for `_pl_res_unknown_err`, a helper nothing defines,
so `cc` rejected a valid `Result<i64, i64>` function with "incompatible types
when returning type 'int'". Zig refused the same program earlier, at `emit`,
with "no settled type for Result value" — the same missing context, one layer
up. Both lanes now render a returned expression at `self.ret_ty`
(`value(expr.value, self.ret_ty)`), which also fixes `return None` from an
`Option<T>` function. The seed that found it is `result_try`, whose `?`
propagation was fine all along: the `return Err` in the *helper* was the break,
and without the seed no run would have compiled that function.

Lesson: a harness that cannot hand back what it found is measuring, not
fuzzing. Keeping the case, shrinking it and replaying it are not conveniences
around the sweep — they are what makes a sweep's output a fact.

The format is documented in [docs/bug-records.md](docs/bug-records.md) and
validated by `tools/bug_index.py` (`make bug-index`, part of `make check`). One
block per defect that reached a commit; the narrative above stays the long
form.

`tools/corner_cases.py` is the other reader: `make corner-cases` expands the
`Gen-template` names into `tests/cases/bug/`, `make corner-cases-check` fails
when the manifest is stale, when a name has no implementation, or when a
template no record names. Fourteen records produce fourteen cases, and all
fourteen pass: the five front-end defects were fixed in `6a50e1f`, which is the
same change that turned their cases from `xfail` into passes. The records that
say `none` are pinned by a named test already, so a generated duplicate would
only add noise. The six records opened on `2026-12-11` all say `none`: each is
pinned by `tests/test_probe_regressions.py`, where an `xfail` flips to a pass
when the rule lands.

<!-- BUG: option-map-wraps-closure -->
- Area: `compiler/lowering/codegen/python_lane.py`, `Option` combinators
- Symptom: `Some(4).map(|x: i64| x * 2)` evaluated to a function, so a later `+` raised `TypeError: unsupported operand type(s) for +: 'function' and 'int'`; `None.unwrap_or_else(|| 99)` returned the closure itself
- Root: the lane emitted `{recv}.map(lambda _pl_v: {arg})` and `{recv}.unwrap_or_else(lambda: {arg})`, wrapping an argument the prelude helper already calls, so the closure was returned instead of its result
- Fixed: true
- Fix-commit: 3b3a637
- Note-section: The fuzzer stops throwing its own findings away
- Gen-template: none
- Template-note: pinned by `tests/test_return_context.py::test_a_combinator_argument_is_passed_through_not_wrapped`, which asserts the emitted text and the value the reference prints
<!-- END BUG -->

<!-- BUG: return-err-without-context -->
- Area: C99 and Zig lanes, `return` rendering
- Symptom: `fn narrow(n: i64) -> Result<i64, i64> { if n > 10 { return Err(0 - n); } Ok(n) }` failed to compile on C99 (`_pl_res_unknown_err` is undefined; `cc` reported "incompatible types when returning type 'int'") and was refused by Zig as "no settled type for Result value"
- Root: `return` rendered its expression without the function's return type, so `Ok`/`Err`/`None` had no payload context; a tail expression got it from its position, a `return` has none
- Fixed: true
- Fix-commit: 3b3a637
- Note-section: The fuzzer stops throwing its own findings away
- Gen-template: none
- Template-note: pinned by `tests/test_return_context.py`, which compiles both lanes for `return Err(..)` and `return None` and compares with the reference
<!-- END BUG -->

<!-- BUG: match-arm-block-drops-value -->
- Area: `compiler/lowering/codegen/python_lane.py`, `branch_value`
- Symptom: `fn arm(a: i64) -> i64 { match a { 0 => { 10 }, _ => { 20 } } }` answered `None` on every arm while the reference printed the number
- Root: `branch_value` returned early whenever the rendered branch code looked like a temp, on the assumption that the branch had already stored its value; no branch node stores into the arm's temp, so the copy was always skipped
- Fixed: true
- Fix-commit: 309a43e
- Note-section: Iterator adapters, block-valued arms, and a closure that read the caller's temp
- Gen-template: none
- Template-note: a rule about block values, pinned by `tests/test_lane_gaps.py::test_a_block_arm_keeps_its_value`
<!-- END BUG -->

<!-- BUG: closure-if-body-emitted-in-caller -->
- Area: `compiler/lowering/codegen/python_lane.py`, `expr_closure`
- Symptom: `let mk = |n: i64| -> Option<i64> { if n > 4 { Some(n) } else { None } };` emitted an `if` into the enclosing function and a lambda that returned a temp, and the emitted module raised `NameError: name 'n' is not defined`
- Root: only an `EBlock` body was unwrapped; any other body went through `self.expr`, which writes statements to the current emitter and answers a temp, and a lambda cannot hold statements
- Fixed: true
- Fix-commit: 309a43e
- Note-section: Iterator adapters, block-valued arms, and a closure that read the caller's temp
- Gen-template: none
- Template-note: a closure-lowering rule, pinned by `tests/test_lane_gaps.py::test_a_block_body_closure_becomes_a_nested_function`
<!-- END BUG -->

<!-- BUG: lane-missing-iterator-adapters -->
- Area: `compiler/lowering/codegen/python_lane.py`, `expr_method`; `compiler/lowering/types.py`, `_method_ty`
- Symptom: `xs.fold(0, |acc: i64, x: i64| acc + x)` refused with `the python lane has no lowering for EMethod`, while `SPECIFICATION.md` line 200 lists `map`, `filter` and `fold` as normative and the reference runs them
- Root: the lane's Vec method table stopped at the container mutators, and the type pass left an adapter chain `unknown`, which is the branch `Option::map` occupies
- Fixed: true
- Fix-commit: 309a43e
- Note-section: Iterator adapters, block-valued arms, and a closure that read the caller's temp
- Gen-template: none
- Template-note: a documented capability, pinned by `tests/test_lane_gaps.py::test_the_iterator_adapters_match_the_reference`
<!-- END BUG -->

<!-- BUG: option-question-runtime-panic -->
- Area: `backends/python/translator.py`, `_Option.__try__`
- Symptom: `fn main() -> i64 { let o: Option<i64> = Some(4); let n = o?; n }` passed `check` and printed `4` through the shared lowering's Python lane, but the reference raised `E014` -- "`?` cannot unwrap an `Option`; use `guard let` or `match`"
- Root: `_Option.__try__` refused the shape outright, on a comment that claimed `compiler/analysis/question_marks.py` rejects it first; that checker only rejects the mixed carrier, and `SPECIFICATION.md` 5.2.1 plus 10.223 make an `Option` operand in an `Option` function legal
- Fixed: true
- Fix-commit: 9ba2cb2
- Note-section: `?` on an `Option`: five more seeds, and a rule the runtime had backwards
- Gen-template: none
- Template-note: a language rule, pinned by `tests/test_combinators.py::test_option_question_mark_propagates_none`, which asserts `some=9` and `none2` on every backend that runs
<!-- END BUG -->

<!-- BUG: fuzz-oracle-skips-foundations -->
- Area: `tools/fast_fuzz.py` reference oracle
- Symptom: two `runtime_divergence` candidates where the reference raised `TypeError: int() argument must be ... not 'NoneType'` and the lane returned a value, for programs `polyglot run` rejects with `E003`
- Root: `_reference` only ran `typecheck_assignment_diagnostics`, so it translated and executed a unit-valued condition that `_load_program` rejects in `check_foundations`
- Fixed: true
- Fix-commit: 9c705a4
- Note-section: Seven fuzz findings, of which three were the harness talking
- Gen-template: none
- Template-note: the contract is between two tools, not a language rule, so the pin is `tests/test_fast_fuzz.py::test_the_oracle_refuses_a_unit_condition_before_translating`
<!-- END BUG -->

<!-- BUG: fuzz-wallclock-timeout-false-hang -->
- Area: `tools/fast_fuzz.py` timeout verdict
- Symptom: six `lane_hang` candidates in one 50 000-case sweep, each of which ran to completion in under 0.3 s when re-run on its own
- Root: the per-case budget is wall clock and the inline retry ran inside the same oversubscribed pool, so a descheduled worker timed out twice and confirmed its own false positive
- Fixed: true
- Fix-commit: 9c705a4
- Note-section: Seven fuzz findings, of which three were the harness talking
- Gen-template: none
- Template-note: a harness scheduling property, pinned by `tests/test_fast_fuzz.py::test_a_timeout_alone_is_cleared_once_the_pool_is_gone`
<!-- END BUG -->

<!-- BUG: empty-block-no-statement -->
- Area: Python lane and reference emitter, empty block bodies
- Symptom: `if x > 0 { }` emitted `if (x > 0):` with no suite -- `IndentationError` at `exec` on the lane, and `ValueError: empty body on If` as a bare host error on the reference, reported as `error: empty body on If` with no source position
- Root: both emitters printed the header and then dedented without checking that the body produced a statement; the lane had no way to ask, and the reference built `ast.If(body=[])` for an empty match arm
- Fixed: true
- Fix-commit: 9c705a4
- Note-section: Seven fuzz findings, of which three were the harness talking
- Gen-template: none
- Template-note: pinned on both Python paths and the C99 lane by `tests/test_empty_suite.py`, which is more than a generated corner case can express
<!-- END BUG -->

<!-- BUG: scope-body-misparse -->
- Area: result / option scope detection in the parser
- Symptom: `result { let x = 1; let! y = Ok(x); return y; }` parsed as an identifier plus a block, so the scope never existed and the value was `()`
- Root: scope detection checked whether `let!` or `return` followed the `{`, so a body starting with a plain `let` fell through to the older identifier + block reading
- Fixed: true
- Fix-commit: 5a0f49b
- Note-section: `result { let x = 1 }` — a scope that parsed as two statements
- Spec-ref: 15.1
- Gen-template: scope_let_chain, scope_struct_literal, scope_empty
<!-- END BUG -->

<!-- BUG: string-new-bare-new -->
- Area: Python-lane lowering of `String::new()`
- Symptom: `String::new()` became a bare `new()` at run time and raised `NameError`, while `Vec::new()` and the native lane were fine
- Root: `String` lowers to a Python `str`, which has no `new()`; only `String::from` had a special branch, so `new` fell through to the generic call path
- Fixed: true
- Fix-commit: ef090f4
- Note-section: `String::new()` reached the host as a bare `new()` — the sibling of a fixed bug
- Spec-ref: 4.2
- Gen-template: host_type_associated_fn
<!-- END BUG -->

<!-- BUG: rtld-default-not-null -->
- Area: hot-patch runtime symbol resolution on Linux
- Symptom: the ubuntu release gate died with SIGSEGV inside `resolve_symbol` while the macOS job on the same commit passed; no exception, no return value
- Root: `RTLD_DEFAULT` was written as `c_void_p(-2)`, which is the dyld spelling; glibc expects `NULL` and treats every other handle as a `link_map *`
- Fixed: true
- Fix-commit: faecce8
- Note-section: The Linux CI segfault — `RTLD_DEFAULT` is not -2 everywhere
- Spec-ref: 10.147
- Gen-template: rtld_handle_value
<!-- END BUG -->

<!-- BUG: derive-list-ignored -->
- Area: `#[derive(...)]` on structs, and `{:?}` formatting
- Symptom: `#[derive(PartialEq)]` compiled and then failed with `E0369` on Rust while `==` worked on Python; `println!("{:?}", p)` failed on Python with an unsupported format spec
- Root: `generate_struct` emitted one constant derive list and never read the attributes, and the macro lowering passed `{:?}` straight to Python's `str.format`
- Fixed: true
- Fix-commit: dc19f0f
- Note-section: Derive was a comment, and `{:?}` was Python's repr
- Spec-ref: 8.7
- Gen-template: derive_attribute_list
<!-- END BUG -->

<!-- BUG: parity-stage-missing-backend -->
- Area: cross-backend parity harness
- Symptom: CI reported that wasm disagreed with python, with a value that changed between runs, while the same commit agreed locally
- Root: neither CI job installed the `wasm` extra, so the wasm leg returned `E007` as an error outcome and the comparison reported a divergence between `14` and `None`
- Fixed: true
- Fix-commit: 66c1fe1
- Note-section: Issue #5 — the parity stage checked a backend it had never installed
- Spec-ref: 13.2
- Gen-template: none
- Template-note: the fix is a gate property (a requested backend must be installed before any case runs), so the case is CI's own run rather than a program
<!-- END BUG -->

<!-- BUG: incremental-rebuild-warm-scope -->
- Area: native incremental-rebuild test
- Symptom: the test failed inside `pytest -q` with the rebuild costing more CPU than the build it was meant to beat, and passed when run alone
- Root: the test pinned one `cache_scope`, so every run reused a warm cargo target directory; a per-run module name kept the artifact distinct but not the compile cache
- Fixed: true
- Fix-commit: 3adae98
- Note-section: The incremental-rebuild test was timing a warm scope
- Spec-ref: 8.2
- Gen-template: none
- Template-note: the case needs cargo and a cold crate build; it lives in tests/test_native_skeleton.py behind the toolchain gate
<!-- END BUG -->

<!-- BUG: python-310-grammar -->
- Area: source syntax against the declared Python floor
- Symptom: `python3.10 -m compileall` refused 25 modules of the toolchain
- Root: the project ran on 3.14 from the first commit, so PEP 758 / 695 / 701 syntax was free; ruff's `target-version` followed the running interpreter and CI only installed 3.14
- Fixed: true
- Fix-commit: 8918f8e
- Note-section: Reading the source on Python 3.10
- Gen-template: none
- Template-note: the case needs a Python 3.10 interpreter to compile the tree; ruff's target-version and CI's matrix carry it
<!-- END BUG -->

<!-- BUG: wasm-string-heap-overlap -->
- Area: WASM backend string data segment and heap layout
- Symptom: `println("hello " + x)` printed NUL bytes and a block size, and `len()` returned a heap field instead of the string length
- Root: the heap was placed with `align(self._string_end)` before emission, while string offsets are discovered during emission, so the data segment and the first heap blocks claimed the same addresses
- Fixed: true
- Fix-commit: 1ef0fbf
- Note-section: WASM strings — memory that overlapped its own data segment
- Spec-ref: 13.2.7
- Gen-template: none
- Template-note: the case needs wasmtime to instantiate, and the Python lowering cannot emit the aggregate in this program
<!-- END BUG -->

<!-- BUG: antibug-cite-wrong-id -->
- Area: docs/antibug/rules.md and tools/antibug.py
- Symptom: the skip-reason check was filed under `AB-089` ("a test suite never reaches the network") while the rule about skips explaining themselves is `AB-085`
- Root: ids were assigned while writing the sheet and reused as names while writing the tool, with the rule text read once in between; nothing compared the two
- Fixed: true
- Fix-commit: 57e29c4
- Note-section: 100 anti-bug rules — the ids are claims, not labels
- Gen-template: antibug_rule_ids
<!-- END BUG -->

## Front-end hardening — five parser defects, fixed

Found by reading `compiler/frontend/parsing.py` against its own callers, not by
the generator: the generator is the response, not the discoverer. The five sat
here as `Fixed: false` for one batch, long enough for `tools/corner_cases.py`
to produce the cases that name them; they are fixed in the same change that
turns those cases from `xfail` into passes.

**Fixed.** Each defect is now answered by a named test in
`tests/test_frontend_parsing.py` beside its generated case:

1. `parse_statement_kind` maps `"defer"` to `parse_defer`; a defer statement
   was never classified because the method table, not the keyword table, was
   the one missing an entry.
2. `parse_arm_guard_simple` slices at the guard's own index. The old
   `tokens[1:]` was correct only because the lexer emits no trivia — a
   guarantee that belongs to the lexer, so the caller stopped assuming it.
3. `_token_span` and `_group_end` ask `token_end` for the extent of the raw
   lexeme. The module already did this two hundred lines above for full spans;
   the bug was two helpers in one file disagreeing about where a token ends.
4. `_split_groups` compares each closer against the opener it closes and
   rejects an `opener`/`closer` pair that does not belong to each other, which
   also makes the `closer` argument load-bearing for the first time.
5. `parse_struct_fields` splits from the body brace — the first brace after the
   struct keyword at depth zero — and a unit struct answers `[]` instead of
   searching for a body it does not have.

`defer` kept `Gen-template: stmt_kind_defer` while the guard helper still has
`none`: the guard case needs a lexer that emits trivia, and inventing a fake
token stream to test a slice would test the fake.

All five carry `Fix-commit: 6a50e1f`.

**1. `defer` is a keyword with no parser method.** `_ITEM_KEYWORDS` maps
`TokenType.DEFER` to `"defer"`, but the method table in `parse_statement_kind`
lists only `let`, `errdefer` and `item`, so `"defer"` falls through to
`parse_expr`. `parse_statement_kind("defer cleanup();")` answers `"unknown"`; a
defer statement is never classified, and anything that dispatches on the kind
never sees one.

**2. The guard helper consumes the `if` by position.** `parse_arm_guard_simple`
finds the first non-EOF token, checks it is `if`, and then slices `tokens[1:]`.
That is correct only while the lexer emits nothing but real tokens and EOF. It
is a latent defect: a leading EOF, or whitespace or comment tokens, would drop
the guard silently. Recorded with no template, because a case cannot be built
without a lexer that produces the token the assumption excludes.

**3. A string literal's span excludes its quotes.** `_token_span` answers
`[pos, pos + len(value)]`, and the lexer's `STRING` value is the unquoted text,
so `"hello"` at offset 8 reports `[8, 13]` where the literal occupies
`[8, 15]`. The same arithmetic is inside `_group_end`, which is what
`parse_struct_fields` reports as a field's `char_span`.

**4. `_split_groups` never checks which delimiter closed.** `_DEPTH_CLOSE` is a
flat set, so any closer pops any opener: `{ [1, 2) }` yields a group instead of
`E003`, and a `}` inside `[ ]` is appended to the group as content. The `closer`
parameter is accepted and never read, which is why the signature looked like it
already handled this.

**5. The struct body is the first `{` in the file.** `parse_struct_fields` calls
`_split_groups` on the whole token stream, so `#[repr({ "C" })]` makes the
attribute's brace the body and the field lookup fails with
`E001 field 'x' not found`. A unit struct has no brace at all and reports
`E006 missing LBRACE`, though `struct Empty;` is legal.

<!-- BUG: parser-defer-statement-kind -->
- Area: front-end statement classification (`parse_statement_kind`)
- Symptom: `parse_statement_kind("defer cleanup();")` answers `"unknown"`, so a defer statement is never classified as one
- Root: `_ITEM_KEYWORDS` maps `DEFER` to `"defer"` but the method table has no `"defer"` entry, so the kind falls through to `parse_expr`
- Fixed: true
- Fix-commit: 6a50e1f
- Note-section: Front-end hardening — five parser defects, fixed
- Spec-ref: 6.4
- Gen-template: stmt_kind_defer
<!-- END BUG -->

<!-- BUG: parser-guard-token-slice -->
- Area: front-end match-arm guard helper (`parse_arm_guard_simple`)
- Symptom: a leading non-`if` token is dropped by the `tokens[1:]` slice instead of being diagnosed, and the guard is lost silently
- Root: the `if` is located by filtering EOF but consumed by position; the two only agree while the lexer emits no other token kinds
- Fixed: true
- Fix-commit: 6a50e1f
- Note-section: Front-end hardening — five parser defects, fixed
- Spec-ref: 6.5
- Gen-template: none
- Template-note: a case would need a lexer that emits trivia, which would test the fake rather than the slice
<!-- END BUG -->

<!-- BUG: lexer-string-token-span -->
- Area: front-end token and group spans (`_token_span`, `_group_end`)
- Symptom: `"hello"` at offset 8 reports `[8, 13]` where the literal occupies `[8, 15]`, so diagnostics underline the text and stop before the closing quote
- Root: the end offset is `pos + len(value)`, and the lexer's `STRING` value is the unquoted text
- Fixed: true
- Fix-commit: 6a50e1f
- Note-section: Front-end hardening — five parser defects, fixed
- Spec-ref: 6.1
- Gen-template: token_span_literal
<!-- END BUG -->

<!-- BUG: parser-group-mismatch -->
- Area: front-end delimiter grouping (`_split_groups`)
- Symptom: `{ [1, 2) }` produces one group instead of `E003`, and a `}` inside `[ ]` is appended to the group as content
- Root: `_DEPTH_CLOSE` is a flat set, so every closer pops every opener; the `closer` argument is never read
- Fixed: true
- Fix-commit: 6a50e1f
- Note-section: Front-end hardening — five parser defects, fixed
- Spec-ref: 6.2
- Gen-template: group_mismatch
<!-- END BUG -->

<!-- BUG: parser-struct-unit-and-attr -->
- Area: front-end struct field spans (`parse_struct_fields`)
- Symptom: `struct Empty;` reports `E006 missing LBRACE`, and `#[repr({ "C" })] struct P { x: i64 }` reports `E001 field 'x' not found`
- Root: the body is taken to be the first `{` in the token stream, so an attribute's brace wins and a unit struct has nothing to find
- Fixed: true
- Fix-commit: 6a50e1f
- Note-section: Front-end hardening — five parser defects, fixed
- Spec-ref: 6.3
- Gen-template: struct_body_anchor
<!-- END BUG -->

<!-- BUG: extend-method-unregistered -->
- Area: `#[extend]` and the method table
- Symptom: a `#[extend] impl String` method passes `polyglot check` and then fails at run time with `E003: unknown method or field`, `at: <unknown>`
- Root: `ImplBlock` had no `attributes` field, so `#[extend]` was collected and dropped; the methods were never emitted as callable helpers
- Fixed: true
- Fix-commit: c021224
- Note-section: `#[extend]` — an attribute the method table never reads
- Spec-ref: 14.6
- Gen-template: extend_method_helper
<!-- END BUG -->

<!-- BUG: method-reference-not-callable -->
- Area: method reference `&.m` in the Python lane
- Symptom: `ps.map(&.x)` compiles and raises `TypeError: 'int' object is not callable`, with no error code
- Root: `&.m` lowered through the generic member path, so the attribute was called as a method; a field is a value there
- Fixed: true
- Fix-commit: c021224
- Note-section: `&.m` — a method reference lowered to a value
- Spec-ref: 14.3
- Gen-template: method_reference_member
<!-- END BUG -->

<!-- BUG: guard-option-falls-through -->
- Area: condition form of `guard`
- Symptom: `guard p else { return -1 }` with `p: Option<Point>` holding `None` falls through and the next `unwrap()` panics
- Root: the operand was tested for truthiness, and every `Option` object is truthy, so `None` never reached the else branch
- Fixed: true
- Fix-commit: c021224
- Note-section: Guard on an `Option` — `None` is truthy, so the guard falls through
- Spec-ref: 14.1
- Gen-template: guard_option_none
<!-- END BUG -->

<!-- BUG: unit-as-conversion-refused -->
- Area: units of measure, `as` conversion
- Symptom: `d as f64<m>` with `d: f64<km>` fails with `E017: km cannot be converted to m`, on the line the help text tells the user to write
- Root: `as` already folds the declared scale once the units share a dimension; the probe declared `unit km;` (a new base unit), so the refusal was right and the message was the defect
- Fixed: true
- Fix-commit: c021224
- Note-section: `as` between declared unit scales — the conversion the error tells you to write
- Spec-ref: 14.8
- Gen-template: unit_declared_scale
<!-- END BUG -->

<!-- BUG: question-in-scope-refused -->
- Area: `?` inside `result { .. }` / `option { .. }`
- Symptom: `let x = one(5)?;` inside a scope is refused as `E003` with a note saying the parser stopped, which it did not
- Root: the scope desugaring had no branch for postfix `?` and the expression parser refused it with parse-error wording
- Fixed: true
- Fix-commit: c021224
- Note-section: `?` inside a scope — refused as a parse error the parser never raised
- Spec-ref: 15.2
- Gen-template: scope_question_bind
<!-- END BUG -->

<!-- BUG: hex-suffix-wrong-code -->
- Area: unit suffix on non-decimal literals
- Symptom: `0x10_ms` is refused as `E003: expected SEMI, got IDENT '_ms'`; the document says `E017`
- Root: the suffix rule ran after decimal literals only, so a hex literal left a stray identifier for the parser to trip over
- Fixed: true
- Fix-commit: c021224
- Note-section: A hex literal with a unit suffix — right rejection, wrong code
- Spec-ref: 14.8
- Gen-template: unit_suffix_on_hex
<!-- END BUG -->

<!-- BUG: optional-chain-call-step -->
- Area: optional chaining `?.`, a method step
- Symptom: `some?.twice()` on `Option<Box>` raised `TypeError: '_Option' object is not callable`, and the native lane wrapped the already-optional subject as `Option::Some(subject)`
- Root: the `?.` postfix claimed only the member name, so the following `(` became a call on the chain's result; the native lane also wrapped the subject as a plain value
- Fixed: true
- Fix-commit: 2757d82
- Note-section: `a?.m()` — the chain's `Option` called as a method
- Spec-ref: 14.2
- Gen-template: optional_chain_call_step
<!-- END BUG -->

<!-- BUG: unknown-field-passes-check -->
- Area: member access, a field name no struct declares
- Symptom: `s.missing` and `s?.missing` both pass `polyglot check`; the plain form then fails at run time with a codeless `AttributeError`, and the chain form answers `Option::None`, so a misspelled field passes for an empty optional
- Root: `Field` lowering emitted `ast.Attribute` without consulting `struct_fields`, and the chain helper's field branch returned `_Option.none()` for a member that does not exist
- Fixed: true
- Fix-commit: ee39df1
- Note-section: A misspelled field on a known struct — `check` passes it, the chain answers `None`
- Spec-ref: 14.2
- Gen-template: unknown_field_passes_check
<!-- END BUG -->

<!-- BUG: optional-chain-plain-subject -->
- Area: optional chaining `?.`, the subject's type
- Symptom: `p?.x` on a plain struct passed `check` and printed `1`, because the `?.` degraded to a `.`; the specification's E014 for a non-`Option` subject was never raised
- Root: the runtime helper unwraps only an `_Option` subject and otherwise treats the value as the payload, and no check-time branch asked what the subject's type was
- Fixed: true
- Fix-commit: 2ae2802
- Note-section: `p?.x` on a plain struct — the operator that never asked for an `Option`
- Spec-ref: 14.2
- Gen-template: optional_chain_plain_subject
<!-- END BUG -->

<!-- BUG: dot-after-chain-wrapper -->
- Area: optional chaining `?.`, a `.` on the chain's result
- Symptom: `a?.b.len()` passed `check` and failed at run time with a codeless `object of type '_Option' has no len()`, while `a?.b.c` failed with a codeless `AttributeError`
- Root: a postfix `.` after a chain is a `MethodCall`/`Field` on the `OptChain` node, whose type was unknown, so no member check ran and the wrapper's API was never mirrored
- Fixed: true
- Fix-commit: 2ae2802
- Note-section: `a?.b.len()` — the `.` that landed on the wrapper
- Spec-ref: 14.2
- Gen-template: dot_after_chain_wrapper
<!-- END BUG -->

<!-- BUG: option-into-iter-is-not-iterable -->
- Area: runtime wrapper, `Option` as a sequence
- Symptom: `for v in o.into_iter()` failed with a codeless `TypeError: '_Option' object is not iterable`, while the same loop over `o.iter()` worked because that method answers a list
- Root: `into_iter` is a passthrough that hands the receiver back, and `_Option` answered `iter()` with a list but defined no `__iter__`, so the receiver had nothing to loop over
- Fixed: true
- Fix-commit: db036c8
- Note-section: `for v in o.into_iter()` — the `Option` that was not a sequence
- Spec-ref: 14.2
- Gen-template: option_into_iter_is_not_iterable
<!-- END BUG -->

<!-- BUG: chain-subject-return-type-unknown -->
- Area: optional chaining `?.`, a call as the subject
- Symptom: `make()?.missing` passed `check` and reported from line 0, column 0 at run time, and `make_plain()?.x` passed `check` and printed `1` by degrading `?.` to `.`
- Root: `_chain_subject_struct` and `_check_chain_subject` read only the binding tables and `_known_expr_type`, which resolves no call, and pass 1 kept return types as a flat string that loses the `Option<T>` payload
- Fixed: true
- Fix-commit: db036c8
- Note-section: `make()?.missing` — the chain that never asked what the function returns
- Spec-ref: 14.2
- Gen-template: chain_subject_return_type_unknown
<!-- END BUG -->

<!-- BUG: native-refusal-codes-drift -->
- Area: documentation, the native lane's refusal code
- Symptom: SPEC 14.4 and two 14.9 cells promised `E003` for a native refusal of `tally`/`each_cons`/`?[i]`, while the binary raises `E007` from `UnsupportedNativePatternError`
- Root: the refusal predates the Round-1 prose, and the prose was written from the c99/zig/wasm/jit column where a missing lowering is an ordinary `TranslateError` (E003)
- Fixed: true
- Fix-commit: db036c8
- Note-section: SPEC 14.4 and 14.9 said `E003` — the native lane says `E007`
- Spec-ref: 14.4, 14.9
- Gen-template: none
- Template-note: the claim is about the native lane's diagnostic code, which the generator cannot execute (no `cargo` on the gate host); `tests/test_r1_trailing_enumerable.py` pins both codes instead
<!-- END BUG -->

<!-- BUG: with-base-must-be-a-struct -->
- Area: record update `with`, the base's type
- Symptom: `xs with { len: 1 }` on a `Vec` failed at run time with a codeless `AttributeError: list has no field 'len'`, and the same shape on a scalar or an `Option` did the same
- Root: the field check ran only for an `Ident` bound to a type, and only compared field names against `struct_fields`; nothing asked whether the base was a struct before `_struct_with` read a field off it
- Fixed: true
- Fix-commit: 363f14d
- Note-section: `xs with { len: 1 }` — the record update that accepted a list
- Spec-ref: 14.6
- Gen-template: with_on_a_non_struct
<!-- END BUG -->

<!-- BUG: duplicate-extend-method -->
- Area: `#[extend]` blocks, two declarations of one method
- Symptom: two extension blocks on one type declaring `twice` both compiled, and the second body silently replaced the first (`6` instead of E016)
- Root: pass 1 wrote `_extend_helpers[(target, method)]` unconditionally, so the later block overwrote the earlier registration and nothing compared the two
- Fixed: true
- Fix-commit: 363f14d
- Note-section: Two `#[extend]` blocks, one method name — the conflict that silently won
- Spec-ref: 14.6
- Gen-template: duplicate_extend_method
<!-- END BUG -->

<!-- BUG: backend-refusal-codes-dropped -->
- Area: diagnostics, the code on a backend refusal
- Symptom: the c99, wasm and jit lanes printed `error:` with no code and `note: C99UnsupportedError`, and `WasmUnavailableError` lost the `E013` its docstring promised, while SPEC 14.9 and the backend matrix said those refusals carry E003
- Root: `api/cli.py` read `error.code` only when `runtime_failure` was set, and the three construct-refusal classes never declared a code in the first place
- Fixed: true
- Fix-commit: 363f14d
- Note-section: Refusals that carried a code and printed without one
- Spec-ref: 14.9, 10.31
- Gen-template: none
- Template-note: the case is a diagnostic contract, not a language case; `tests/test_diagnostic_contract.py` reads the code from the class, the five-line block and the JSON payload for every lane
<!-- END BUG -->

<!-- BUG: zig-lane-refuses-late -->
- Area: the zig lane, the Round-1 collection surface
- Symptom: `xs.tally()` is not refused by name on the zig lane; the emitted `xs.tally()` reaches `zig build-lib`, which fails with `no field or member function named 'tally'` in Zig's own words, with no code and no position in the Polyglot source
- Root: a small `[1, 2]` literal lowers to a Zig anonymous struct rather than `PolyVec`, so the method call never reaches `_emit_vec_method`, whose "not supported by the Zig backend" refusal is the only name-based one; the fallback emits the call verbatim
- Fixed: false
- Note-section: The zig lane refuses a new method too late
- Spec-ref: 14.9, 1.7
- Gen-template: none
- Template-note: needs the Zig toolchain on the gate host and a Vec lowering that keeps the method surface; until then the row in `docs/backend-matrix.md` stays open
<!-- END BUG -->

<!-- BUG: method-typo-passes-check -->
- Area: diagnostics, a method name on a container or string binding
- Symptom: `xs.lengh()` on a `Vec` and `s.lenth()` on an inferred string both compiled; the program failed only at run time with a codeless `'list'/'str' object has no attribute ...`
- Root: the method path lowered whatever name the source carried to an attribute call; only the `Option` wrapper and struct fields were checked, so no candidate list was consulted for a container method
- Fixed: true
- Fix-commit: 2a1d593
- Note-section: A typo'd method compiled, then failed at run time
- Spec-ref: 14.9
- Gen-template: container_method_typo
<!-- END BUG -->

<!-- BUG: unknown-name-passes-check -->
- Area: name resolution, unknown identifiers, type names and module segments
- Symptom: `let total = 1; println!("{}", totl);` compiles and fails at run time with a codeless `NameError`; a type annotation and struct literal written with a typo of a declared struct (`Piont`) compile as well; an unknown unit name in an annotation (`let t: mss = 5;`) compiles and is silently treated as a host type. The module-segment half (`std::pirntln` passed `check`) was the first to close, under `free-callee-passes-check`
- Root: the front end has no name resolution pass to refuse at. Identifiers lower to the target language's names verbatim, type annotations are erased before code generation, and a module path is resolved lazily at run time, so there is no creation point where R1-5 could attach an identifier, type, path or unit hint
- Fixed: false
- Note-section: Names nothing refuses — why R1-5 has no identifier, type, path or unit site yet
- Spec-ref: 14.9
- Gen-template: none
- Template-note: the symptom is a compile that silently passes; the generator's case model records stdout or an error code, and neither shape can express "this should not have compiled"
<!-- END BUG -->

<!-- BUG: unit-annotation-typo-passes-check -->
- Area: units of measure, a unit written in an annotation with no value to compare
- Symptom: `let t: f64<mss> = 5.0;`, `fn wait(d: f64<mss>)` and `fn tick() -> f64<sc>` all passed `check`; the typo surfaced only once a suffixed literal appeared next to it
- Root: `units._bind` and `check_units` resolved a written unit only when the initialiser carried a unit of its own, so an annotation with nothing to disagree with was never resolved, and an unknown name in it was never raised
- Fixed: true
- Fix-commit: 7b0b06d
- Note-section: `f64<mss>` — the unit annotation nothing resolved
- Spec-ref: 14.9
- Gen-template: unit_annotation_typo
<!-- END BUG -->

<!-- BUG: free-callee-passes-check -->
- Area: name resolution, a free call whose callee nothing declares
- Symptom: `fn main() { println("hi"); }` returned 0 from `polyglot check` and 1 from `polyglot run` as `error[E003]: unknown name: the identifier was never declared` at `<unknown>`; `str::concat("a", "b")` and `std::math::sqrt(4.0)` behaved identically
- Root: the generic tail of `translate_expr`'s `Call` branch lowered the callee without asking what it was — an `Ident` became `ast.Name` carrying the source spelling and a `Path` fell back to `segments[-1]` — and only `run`'s `exec`, never `check`, resolved that name
- Fixed: true
- Fix-commit: e764aff
- Note-section: `println("hi")` — a call `check` allowed and `run` could not keep
- Spec-ref: 10.31
- Gen-template: free_callee_not_declared
<!-- END BUG -->

<!-- BUG: assign-and-pattern-types -->
- Area: shared lowering type facts (`compiler/lowering/types.py`)
- Symptom: in a `catch` body, `total = risky(-2)` left both the target and the call untyped; in `match n { 0 => 10, 1..=9 => 20 }` the literal and range ends were untyped too. The Python lane never noticed because it needs no types; the C and Zig lanes refused or guessed
- Root: `_infer` returned `UNIT` for `EAssign` and `ECompoundAssign` without descending into target or value, so no expression on the right of any assignment was ever visited; `bind_pattern` set `pattern.ty` for `PLit`/`PRange` but never inferred the literal expressions they hold
- Fixed: true
- Fix-commit: 29c16f4
- Note-section: A shared lowering layer that emits — three lanes, one set of type facts
- Spec-ref: 14.4
- Gen-template: none
- Template-note: no generated case: the defect lived in a fact the lanes read, and `tests/test_shared_lowering.py::test_every_expression_carries_a_settled_type` pins it by walking the corpus; a generated program would duplicate that walk
<!-- END BUG -->

<!-- BUG: c99-let-shadowing-redeclared -->
- Area: C99 lane statement lowering (`stmt_let`)
- Symptom: `let x = 1; let x = x + 2;` failed to compile with `error: redefinition of 'x'`, and the shadowing seed also emitted a self-read `long long x = (x + 99LL);`
- Root: `stmt_let` emitted the source name for every binding, but C has one namespace per function, so a rebinding is a redeclaration; the lane had no name map at all
- Fixed: true
- Fix-commit: 90c6f89
- Note-section: Fast differential fuzzing — one sweep, six defects
- Gen-template: none
- Template-note: the case model compares stdout; a C build error is a different outcome shape, and the seed `shadowing` already pins it through `--baseline`
<!-- END BUG -->

<!-- BUG: c99-none-argument-unknown-option -->
- Area: C99 lane call arguments (`expr_call`)
- Symptom: `take(None)` on `fn take(v: Option<i64>)` emitted `_pl_opt_unknown_none()` and failed with `incompatible type for argument 1 of 'take'`
- Root: arguments were rendered with `expr`, which derives the type from the node, and a bare `None` has none on its own; only known-type positions went through `value`, which folds `None` into the context `Option<T>`
- Fixed: true
- Fix-commit: 90c6f89
- Note-section: Fast differential fuzzing — one sweep, six defects
- Gen-template: none
- Template-note: `tests/test_fast_fuzz.py` pins argument rendering through the C-lane oracle; a generated stdout case would need cc on the gate machine
<!-- END BUG -->

<!-- BUG: c99-vec-preamble-option-type -->
- Area: C99 lane preamble (`c_type` for `Vec<T>`)
- Symptom: any program that used `Vec` without naming an `Option` failed with `unknown type name '_PlOpt_i64'` at the `pop`/`first`/`last` helpers
- Root: the vec helper block is always emitted and its `pop`/`first`/`last` helpers return `Option<element>`, but the `Option` typedef was emitted only when some node asked for an `Option` type
- Fixed: true
- Fix-commit: 90c6f89
- Note-section: Fast differential fuzzing — one sweep, six defects
- Gen-template: none
- Template-note: the defect is an ordering fact inside the preamble; the `index_edge` seed covers it in `--baseline` and in the C-lane runs
<!-- END BUG -->

<!-- BUG: c99-chain-index-unguarded -->
- Area: C99 lane optional-chain index step (`chain_body`)
- Symptom: `arr?[3]` on a three-element array printed heap garbage (`134481`) while the Python lane answered `None`; `arr?[-3]` read before the buffer
- Root: the index step emitted `storage.data[i]` with no bounds test, so a miss was an out-of-bounds read instead of `None`
- Fixed: true
- Fix-commit: 90c6f89
- Note-section: Fast differential fuzzing — one sweep, six defects
- Gen-template: none
- Template-note: the mutation that reaches it is a numeric rewrite of the index; the `chains` seed plus the mutator reproduces it, and a fixed template would freeze one index value
<!-- END BUG -->

<!-- BUG: py-lane-int-division-floor -->
- Area: shared Python lane arithmetic (`expr_binary`)
- Symptom: `-7 / 2` printed `-3.5` and `-7 % 2` printed `1`, while the reference printed `-3` and `-1`
- Root: the lane emitted the raw Python operator; the reference lowers `/` and `%` through `_div`/`_mod` because Rust truncates toward zero and keeps the dividend's sign
- Fixed: true
- Fix-commit: 90c6f89
- Note-section: Fast differential fuzzing — one sweep, six defects
- Gen-template: none
- Template-note: `int_math` in `tools/fuzz_targets.py` is the case; the mutation set already varies its operands, and the oracle compares against the reference
<!-- END BUG -->

<!-- BUG: block-let-shadowing-leaks -->
- Area: block scoping of `let` in the Python lane and the reference
- Symptom: `let x = 1; if x > 0 { let x = x + 1; total = total + x; } total + x` answers 4, not 3: the inner binding is still visible outside the block, and the C lane answers 3
- Root: the Python lane keeps one flat environment dictionary per function and never restores bindings at a block exit, and the reference backend flattens Python blocks the same way, so the two agree with each other and with neither the language nor the C lane
- Fixed: true
- Fix-commit: 3e66669
- Note-section: A condition must be a `bool`, and a block binding stays in its block
- Gen-template: none
- Template-note: the `nested_blocks` seed reports the shape in `--baseline`; `tests/test_block_scoping.py` pins the `if`/`while`/`for`/`loop` cases with `break` and `continue`, and a generated case would freeze one of them
<!-- END BUG -->

<!-- BUG: pattern-scope-shadow-bindings-leak -->
- Area: pattern bindings (`match` arm, `if let`, `while let`, `for`) in both Python emitters and the C99 lane
- Symptom: `let v = 5; if let Some(v) = Some(2) { total = total + v; }; total + v` answers 4 where the language says 7; `for v in [1, 2]` and `while let Some(v) = items.pop()` are short by the same amount; on the C99 lane the same shapes emit `v__1` and then read an undeclared `v__1`
- Root: pattern bindings do not go through either `let` path, so nothing scoped them: both Python emitters write into one namespace per function and never restore the outer name, while `c99_lane.rebind` writes into one function-level `cnames` table and never reclaims the entry
- Fixed: true
- Fix-commit: 98b755d
- Note-section: A pattern binding stays inside the body its pattern guards
- Gen-template: none
- Template-note: the `nested_blocks` seed already reports the shape through `pat_*` mutations; `tests/test_pattern_scoping.py` pins all four constructs, and a generated case would freeze one nesting depth
<!-- END BUG -->

<!-- BUG: zig-fn-type-was-c-abi -->
- Area: Zig lane type rendering for `TypeFn`, and where `std:iter`'s `fold` can live
- Symptom: `fold(digits(), 0, add)` fails to build with "expected type '*const fn (i64, i64) callconv(.c) i64', found '*const fn (i64, i64) i64'", and the same helper refuses on WASM with "unsupported parameter type 'TypeFn'"
- Root: a Polyglot `fn` value is an ordinary Zig `fn`, but the type was rendered as a C-ABI pointer; and WASM has no function-typed parameter at all, so a helper taking one cannot be in a module that promises every lane
- Fixed: true
- Fix-commit: 98b755d
- Note-section: `std:iter_fn`: one helper that takes a function
- Gen-template: none
- Template-note: the defect is a type spelling in one emitter plus a surface decision; `tests/test_std_iter_stdlib.py` pins both the working lanes and the WASM refusal
<!-- END BUG -->

<!-- BUG: unit-if-as-condition -->
- Area: front-end condition typing, `if`/`while` conditions (`_require_condition`)
- Symptom: `if if 3 > 100 { .. } { total + x }` passed `check`, then `polyglot run` died with `TypeError: int() argument must be a string, a bytes-like object or a real number, not 'NoneType'` while the shared lane answered `None`; the fuzzer reported it as `runtime_divergence` 21 times in a 50 000-case sweep
- Root: an `if` without `else` answers `()`, but `_infer(cond, env, bool)` passes `bool` down as `expected` and the `IfExpr` branch never unifies against it, so the unit read as `bool` at the condition site; the reference then rendered the condition as `int(...)` and the lane as `if None:` or `while None:`; the fuzzer's oracle translated without the front end's verdict, so the same program was scored as a reference crash with the lane blamed
- Fixed: true
- Fix-commit: 3e66669
- Note-section: A condition must be a `bool`, and a block binding stays in its block
- Gen-template: none
- Template-note: the shape is a condition whose source has no value, which the mutation set already reaches (`wrap_block` + `conditions`); a fixed template would pin one nesting depth
<!-- END BUG -->

<!-- BUG: fuzz-lane-timeout-preemption -->
- Area: `tools/fast_fuzz.py` per-case budget
- Symptom: `lane_hang` candidates whose programs run in three milliseconds when re-run alone; three of them in a 50 000-case sweep on a two-core box with four workers, two on the Mac with two workers
- Root: the per-case budget is wall clock (`STEP_SECONDS = 0.25`), so a worker the OS descheduled past the budget reports a timeout without the program looping; a single `lane_hang` is now re-run once with `RETRY_SECONDS = 3.0` and only a second timeout counts
- Fixed: true
- Fix-commit: 3e66669
- Note-section: A condition must be a `bool`, and a block binding stays in its block
- Gen-template: none
- Template-note: the defect is in the harness, not in a program shape; a generated case cannot reproduce a scheduler decision
<!-- END BUG -->

<!-- BUG: negative-index-wraps -->
- Area: sequence indexing on the Python backend and the reference
- Symptom: `[1, 2, 3][-1]` answers 3 through `polyglot run`; the C lane answers `None` for the same optional-chain step, and a plain `v[i]` with a negative `i` reads before the buffer
- Root: the reference guards `i >= len` but not `i < 0`, so Python's negative indexing passes through, and the shared Python lane emits the raw subscript; SPEC 2.9.1 asks for a located `E002` guard on an out-of-bounds read
- Fixed: false
- Note-section: Fast differential fuzzing — one sweep, six defects
- Spec-ref: 2.9.1
- Gen-template: none
- Template-note: the record is a semantics decision first (fold from the end, or refuse); a generated case would pick one answer before the spec does
<!-- END BUG -->

<!-- BUG: with-on-optional-chain -->
- Area: Python lane record update (`StructUpdate`) over an optional chain
- Symptom: `let q = o?.x with { y: 9 };` compiled, then failed at run time with `_Option has no field 'y'`
- Root: `StructUpdate` asked `_expr_struct_type` first and `_known_expr_type` second; the chain's payload struct (`P`) came back from the second call, so the lowering emitted field access on the `_Option` wrapper instead of refusing a non-struct base. A chain answers `Option`, so `with` has no struct to copy
- Fixed: true
- Fix-commit: ceb2d3a
- Note-section: R1-1 x R1-3: `with` and extension methods on optional chains
- Gen-template: none
- Template-note: the defect is a type decision before lowering; a generated case would need the oracle to know that a chain is not a struct, which is exactly what the test asserts
<!-- END BUG -->

<!-- BUG: extend-method-on-optional-chain -->
- Area: Python lane optional-chain call step with `#[extend]` methods
- Symptom: `o?.moved()` on an `#[extend] impl P` method reported `moved is not a method on P` at check time, and the ordinary `getattr` path would have raised `AttributeError` at run time because the extension lowers to a module-level helper, not an attribute
- Root: the chain emitted only `("call", name)` steps and the runtime used `getattr`; extension methods live in `_extend_helpers` by `(type, method)` and are called as `helper(receiver, args)`, so the chain had neither the helper nor a way to pass it
- Fixed: true
- Fix-commit: ceb2d3a
- Note-section: R1-1 x R1-3: `with` and extension methods on optional chains
- Gen-template: none
- Template-note: the case needs a declared extension and a chain in the same program; the fixed seed in `test_r1_guard_optional_chain.py` is the template
<!-- END BUG -->

## R1-1 x R1-3: `with` and extension methods on optional chains

The last gaps in the R1 batch sat at the crossing of two slices. `with`
(R1-3) needs a struct base, and `?.` (R1-1) answers an `Option`; the lowering
asked for the base's struct type and accepted the *payload* struct, then
emitted field access on `_Option`. `o?.x with { y: 9 }` compiled and failed
at run time. The fix refuses the chain at check time as E016.

The second gap was the reverse direction: `?.` reaching an R1-3 extension
method. Extension methods lower to module-level helpers, so `getattr` cannot
find them. The chain step now carries the helper callable and the runtime
calls `helper(payload, args)`, which keeps `Some` working and lets `None`
short-circuit before the call. Both cases are pinned in
`tests/test_r1_guard_optional_chain.py`.

## Function calls: defaults and named arguments

A trailing parameter may now carry a literal default, and a call may name its
arguments. The design keeps one calling convention across lanes: the front end
puts every call back into parameter order and fills omitted defaults before
lowering, so neither backend needs a second call node. Python still emits the
defaults on the `def` (a method default works without rewriting), and the Rust
generator expands both free-function and method calls because Rust has no
default parameters. The parser refuses a non-trailing default, a default that
is not a literal, a positional argument after a named one, and two private
functions with one name. The call check refuses unknown, duplicated, missing,
and positionally-plus-named parameters; an unknown name carries the R1-5 hint.

Overloading by parameter type is deliberately not part of this model. A
duplicate `pub` function is left to the FFI surface checker, which owns the
"one symbol, one signature" rule and reports `FFI005`.

## FFI export: C99 is compiled and executed, not merely written

`polyglot export` used to stop at "the header and source exist". The new
`--run` flag (and `run_c99` in `api.ffi_export`) builds the C with the host
`cc`, links a `main`, and executes it. Without `--main` the exporter writes a
smoke main that calls every export with sample arguments; with `--main FILE`
the caller's own main is compiled against the generated header. The test
`tests/test_ffi_export_run.py` holds both paths, so the contract sentence in
`docs/ffi.md` is now a build claim.

The C99 lane also stopped refusing `Vec<i64>`, `Option<i64>` and
`Result<i64, i64>` at the function boundary. Its existing tagged structs were
already the right layout; the work was to remove the boundary refusal, add an
index-loop lowering for `for x in v`, and give the exporter header aliases
(`poly_vec_i64`, `poly_option_i64`, `poly_result_i64_i64`). A `Vec` parameter is
borrowed: the caller keeps the buffer, the callee never frees it. A returned
`Vec` still transfers ownership through `poly_vec_i64`. Structs and wider
payloads stay refused by name.

## The campaign got a grammar, a wall reader, and two more emitters

The six capabilities a modern fuzzer needs were already half-present in
`tools/fuzz_*.py`: a schedule, a store, an oracle, a corpus. What was missing
was the part that makes a campaign compound instead of repeat, and none of it
belonged in a seventh file. Each capability went into the module that already
owned the question.

**Grammar** (`fuzz_targets.py`, `fuzz_corpus.py`). Four structural mutations
join the lexical seven — insert a statement, wrap the tail expression in a
block, append a helper function, append a struct — and half the picks are now
structural. The corpus also reads `tests/cases/bug/**/*.poly` every fifth case:
those 53 programs were curated for odd shapes and are already syntactically
interesting, which is input the campaign never had to invent. A template only
qualifies if it agrees *unmutated*; 9 of 53 survive that. The other 44 are
intentional diagnostics or carry a divergence the lanes never agreed on, and
seeding from them would report the same known drift forever.

**Walls** (`fuzz_oracles.py`). A diagnostic is a comparison: `expected X, got Y`
carries the pair a mutator needs, and `the python lane has no lowering for Z`
carries it for the lowerer. `walls()` reads both out of a message, the driver
counts them into `stats.walls`, and `fuzz_targets.repair()` splices the missing
token back in and re-parses. A mutation that used to be thrown away for breaking
the grammar is now often saved, and the corpus records `name+fix`.

**Energy** (`fuzz_state.py`). Priority answers "which label", energy answers
"which seed". A seed that keeps finding new labels earns up to 3x budget; one
that has not for `DECAY_RUNS` cools to 0.6x, floored at 0.2. Rare labels get a
rarity multiplier, so a shape only one case reaches is not crowded out by a
popular one. All of it persists with the store; a generator-hash rebuild keeps
the seed table.

**Persistent rounds** (`fuzz_driver.py`). `--rounds N` keeps one pool alive for
the whole campaign and reschedules between rounds: harvest re-read, hot labels
recomputed, energy re-derived, state checkpointed. The import cost that used to
be paid per restart is now paid once.

**Differential lane** (`fuzz_oracles.py`, layer 4). On `--diff-every N` clean
cases the source goes through the Zig emitter (`zig build-exe … -lc`) and
through `cc -std=gnu11 -O2`, and both stdouts are compared against the Python
lane's. The Zig lane needs `-lc`: without it `fwrite`/`stdout` do not link.

**Triage** (`fuzz_artifacts.py`, `fuzz_report.py`). Harvested seeds are pruned by
content digest before they can cost a read, `walls.json` is written for the next
round to consume, and an allow-file entry may now be a *list*, so one narrow
claim ("the lane does not typecheck `?.`, so E014 refusals are expected") no
longer has to excuse every future drift of the same kind.

The differential lane found six Zig emitter defects in its first 400 cases, all
in programs the front end accepts:

- `let x` in a nested block is emitted as another `const x`: Zig refuses both
  shadowing and redeclaration, so the emitter has to uniquify by scope;
- a `let` that is never read is still emitted: Zig errors on unused locals;
- a statement after a `return` or `break` survives into the emitted block and
  Zig calls it unreachable code;
- `%` on `i64` is emitted as `%`: Zig requires `@rem` for signed integers;
- an integer operator applied to an `f64` operand is emitted unchanged, and the
  build stops at "expected integer or vector, found 'f64'".

None of the six is fixed here: they are lowering defects in the Zig lane, not
fuzzer defects, and each needs its own review. They are recorded so the next
tranche starts from the list rather than from a cold run.

## One function, one name — and the closure that quietly did nothing

Two rules about the function model were implemented earlier (trailing literal
defaults, named calls) and held up; two were wrong in ways a reader could not
see from the outside.

The first was the duplicate-function diagnostic. It said "function `add` is
declared twice: overloading by parameter type is not supported" for both
mistakes, and never named the first declaration. The two cases need different
fixes — delete a copy, or rename — so they now say different things and both
carry the line of the first definition. Overloading by parameter type stays out
of the model: the FFI surface owns "one symbol, one signature" (`FFI005`), and a
name that means two functions cannot be exported or called across the C ABI
honestly.

The second was worse. A closure whose body ran a statement was translated to
`lambda: None` whenever the statement was not one of the map-slot mutators:

```polyglot
let mut total = 0;
let bump = || { total = total + 1; };
bump();
println!("{}", total);   // printed 0
```

The write went into a lambda that discarded it. No diagnostic, no `None`, no
hint: a program that reads as "increment" printed the old value. Multi-statement
bodies and `println!`-only bodies did the same. The lane now refuses both with
`a closure body that runs a statement cannot be carried by the Python lane;
name the body as a function and call it, or keep the body to one expression`,
which is the same advice the existing multi-statement refusal already gave. A
dead expression (`|| { 1 + 1; }`) still carries, because dropping it changes
nothing; the rule is "would running this have an effect", and it is decided by
walking the statement for calls, assignments, `let`, control flow, `raise`,
`defer`, `yield` and `await`.

What this is not is support. A lambda cannot hold statements, and the fix that
would carry them — hoisting a nested `def` plus `nonlocal` for the names the
body assigns — needs a statement-list hook the translator does not have. Until
then the honest answer is a refusal, and the fuzzer records it as
`lane_refuses` rather than as a value mismatch, so the campaign reports the gap
once instead of inventing a divergence for every shape that hits it.

## The campaign after 50 000 cases: five fixes, no new driver

A 50 000-case run at 294 cases/s reported 0 bugs, 0 harvested seeds and 71%
coverage, and the reason was visible in its own counters: `oracle_hole: 43665`,
`lane_refuses: 6335`, `templates: 0 of 53 survive`, every seed at the energy
floor `0.20`, and `pending_revalidate=85` with `covered=0`. Each of those is a
scheduling decision, not a missing capability, so the fixes went into the
existing modules:

- **The template funnel is three tiers.** Demanding agreement before mutation
  kept 0 of 53 files, because a bug record is either an intentional diagnostic
  or a divergence nobody settled. `template_tiers` now returns A (lowers and
  agrees) and B (front end accepts, lanes disagree); C is dropped. On this tree
  that is A=9, B=42, C=2 — 51 templates instead of 0. A B case is mutated but
  never di**ed, so its known divergence is not re-reported.
- **Energy leans on owed labels.** `Cache.owed_share` measures how much of a
  seed's tag list is `pending_revalidate`, and `weight_for` multiplies by
  `1 + 0.8 * owed`. The floor dropped to `0.15` so a stale seed keeps sampling
  without holding a slot.
- **Refusals are rewritable.** `fuzz_targets.lowering_repair` reads the node out
  of `python: no lowering for X`, tries a source rewrite for that node and
  re-lowers and re-emits the result before accepting it: a candidate that still
  refuses the same node is thrown away. `v.iter().count()` → `v.len()` and
  `for x in v.iter()` → `for x in v` are the proven pair; a successful repair is
  harvested as a `-wallfix` seed.
- **`--mode explore`** (`make fuzz-explore`) keeps the differential lane off and
  credits a lane refusal to front-end coverage, because the case did walk the
  builders that own its labels. That is what closes `pending_revalidate`: the
  same 1 500-case run left `pending_revalidate=0` and `covered=72`.
- **The report has two coverage numbers and a backlog.** Front-end coverage,
  differential coverage and the gap between them, plus a table of the nodes the
  Python lane refused, ordered by count, with the emitter file to edit. The
  last run's order was `EUnsupported` 38, `EMethod` 35, `EField` 20,
  `EAssign` 20, `IImpl` 16, `EClosure` 14.

What this does not do is make the missing lowerings exist. It makes them
visible, cheap to cross where an equivalent spelling exists, and impossible to
mistake for a bug in the language.

## The Python lane's three holes, and the two the report was lying about

The backlog table said `EAssign` 934, `EField` 1176, `EMethod` 1372,
`EClosure` 588, `IImpl` 588 — every row pointing at "add a branch". Reading the
diagnostics behind them showed three different problems wearing one label:

- **`EAssign` was a scoping bug in the mutability set.** One flat
  `self.immutable` set per function meant a `let total` inside a block marked
  `total` immutable for the rest of the function, so a later `total = ..` on a
  *mutable* outer binding was refused. The set is now a stack of frames, pushed
  in `block_stmts` and popped at the end, and `check_assignable` looks the name
  up in the innermost frame that has it.
- **`EClosure` was a missing emission, not a missing capability.** A closure
  whose body is one expression is a Python lambda; reads close over the same
  values the reference lane copies. `expr_closure` emits it, refuses a body that
  runs a statement with the advice to name the function, and refuses a
  non-`name` parameter pattern. A `yield` inside still refuses.
- **`IImpl` on an enum was simply not wired.** `emit` registered impl methods
  only for owners in `struct_fields`; enums were dropped with a diagnostic. The
  registry now accepts enums and `enum()` emits their methods inside the class.
  An `impl` on a primitive stays refused, with a message that says the
  reference backend rejects it too — lowering it as a free function would make
  the lane *more* capable than the oracle and turn a design decision into a
  differential bug.

The other two rows were never emitter gaps at all, and the fuzzer now says so:

- **`refused_by_front_end`**: the lane refusing an assignment to a non-`mut`
  binding is *agreement* with the checker, not a hole. `evaluate` now asks the
  reference translator whether the program is legal before blaming the emitter,
  so those cases stop inflating the backlog.
- **`unlowered`**: `EUnsupported` carries a `node` naming what never became IR.
  `Yield` is the whole of that bucket today, and it belongs to `lower.py`, not
  to the lane. The report's backlog table grew `category`, `edit` and `why`
  columns so each row names the pass that owns it.

Two smaller fixes fell out of the same run:

- `harvest` could delete the seed it had just written: `prune_duplicates` keeps
  the oldest copy, so a duplicate new seed vanished and the next round read a
  path that no longer existed (`FileNotFoundError` inside the worker).
  `prune_duplicates(..., keep=path)` keeps the caller's file, and `generate`
  skips harvested paths that the cap has since removed.
- The report's "suggested step" pointed at `backends/python/translator.py`,
  which is the reference backend. It now names `python_lane.py` or `lower.py`
  depending on the category.

Measured on the same 5 000-case explore run, before and after: `agree` 3328 →
3382, `candidate` 713 → 668, `lane_refuses` 463 → 162, with 175 cases
reclassified as front-end refusals and 135 as lowering gaps.

**Open, recorded rather than fixed:** a block-local `let x` still overwrites the
outer `x` in both the lane and the reference, because both keep one flat
namespace per function. Renaming the inner binding in the lane alone would make
the two disagree; renaming it in both is the real fix and needs the reference
translator to carry the same scope stack.

## Campaign round 3: the gaps a differential run named

The report's backlog was ordered by refusal count, so the first rows were not
all holes. Probing each one against the reference split them three ways:

- `to_vec` on a slice and `iter` on a Vec are real holes: the reference prints
  `[1, 2, 3]` and `6` for programs the lane refused. Both now lower — `to_vec`
  and `clone` build `list(recv)` (a copy, not an alias), `iter` returns the
  sequence itself, and `is_empty`, `sort`, `reverse`, `contains` joined them.
- `opt.len()` and `opt.field` are *not* holes: the front end already rejects
  them with E003. The lane's refusal stayed, but its message now ends
  `(by design: the front end reports E003 for it)`, and the report puts those
  rows in a `by-design` category instead of ordering them as work. Only
  `emitter` and `lowering` rows are work items now.
- `str.len()` and friends were already fine; the probe case that looked like a
  hole was a front-end type mismatch.

Two divergences that the 600-second differential run surfaced turned out to be
lane bugs rather than report noise, and both were cheaper to fix than to
document:

- **A block tail never ran in a unit function.** `match v { … }` written as the
  last statement of `main` is the block's tail, and the lane emitted a tail only
  when the function returned a value, so the whole match disappeared and stdout
  was empty. `function` now emits a unit tail through `stmt_expr`. The same shape
  exists in `c99_lane.py` and `zig_lane.py`; those were left alone because this
  round was about the Python lane.
- **Formatting.** `{}` printed Python's `True` where the language says `true`,
  `{:?}` was printed literally, and `{:?}` of a struct came out as the
  `__repr__` dataclass string. `_pl_show`/`_pl_debug` now spell bools, quote
  strings, render lists, `Some`/`Ok`/`Err`, and structs as `<Name> { f: v }`.
  `split_format` still counts only `{}`, so the emitter adds
  `value.count("{:?}")`.

Still open, recorded: `f64` unit conversions (`255.0 f64<km> / -1.0 f64<h>`)
disagree with the reference, the `c99` lane prints `5` where Python prints
`5.0` for the same program, and three zig builds fail on negative literals —
all of them backend-side and out of scope for this round.

One more, found while chasing the third mismatch: `println!("ell", s.twice())`
printed only `ell`, because the lane ignored arguments past the last `{}` slot —
so the call, and anything it printed, never ran. The reference evaluates every
argument before it prints. `expr_macro` now walks the surplus arguments through
`self.expr` first (`_pl_unused = ...` when the expression is not already a temp).

## `yield` joins the shared IR

`Yield` was the only node the shared layer still turned into
`EUnsupported`, and it owned every `lowering` row in the report — 679 of the
5 000 explore cases. It is not a translator hole: the AST node existed, the
reference backend ran it, and only the pass from AST to IR was missing.

`EYield`/`EYieldFrom` now exist in `ir.py`, `lower.py` maps both, and the Python
lane emits `(yield v)` / `(yield from v)`. A Python `yield` suspends the same
frame the reference suspends, so this lane needs no state machine:
`for x in count_up(3)` sums 3 in both. `c99` and `zig` refuse by name with
`a generator needs a suspended frame, which this lane does not model`, which is
the honest answer while neither lane owns a coroutine frame.

The oracle's `unlowered` bucket therefore stops claiming generators: that
status now only covers nodes that truly never became IR. `tests/test_lane_yield.py`
pins the two Python shapes and the two refusals, and `make fuzz-check` runs it.

## Campaign round 4: five lane bugs the generators exposed

Running the two campaigns after the yield round turned up failures that were not
refusals — the lane emitted code, and it was wrong. Each one is now a test in
`tests/test_lane_yield.py`:

- **`Option::None` as a value became `Option.None`**, a Python syntax error, so a
  whole program failed to compile. Every other constructor was already a call;
  the bare path was the one shape that fell through to `a.b` joining. `EPath`
  now maps the four constructors to `_pl_NONE`/`_pl_some`/`_pl_ok`/`_pl_err`.
- **`String::new()` reached Python as `String`**, a NameError. `String`,
  `Vec::new`, `Vec::with_capacity`, `String::from` and `Box::new` now emit the
  literal each one means. `String` also behaves as `str` for method dispatch:
  the two are the same Python `str` here, and `s.len()` was calling `.len()`.
- **`g.resume()` / `g.send(v)` had no lowering.** They are the generator
  protocol: both return `Option`, and both now go through `_pl_resume` /
  `_pl_send`, which turn `StopIteration` into `None`.
- **`for x in opt?.into_iter()`** iterated the Option wrapper. A `for` now walks
  `_pl_iter(expr)`, which unwraps Option/Result into a zero-or-one list, so an
  absent Option runs the body zero times instead of raising `TypeError`.
- **`guard p else …` on an `Option` never took its else branch.** `_pl_Opt` had
  no `__bool__`, so the wrapper was always truthy and the guard tested nothing.
  Both wrappers now answer `bool` with presence, which is also what a plain
  `if opt` should mean.

The 300-second differential run went from 21 to 17 distinct bugs with those
five in, and the remaining Python-lane failures are now the unit-scale mismatch
and the reference's own `int(None)` crash — neither is a lane defect.

## Campaign round 5: the three cross-lane gaps, closed

The round-4 tail named three leftovers as "representation, not effort". This
round paid for the representation instead of writing them off, and the
differential run went from 17 to **2** distinct bugs.

- **A unit keeps its factor through lowering.** `Ty` now carries the `<unit>`
  text it was parsed from, and `lower_program` builds a scale table from the
  `IUnit` items (`unit_scales`, `unit_scale`, `cast_factor` in
  `codegen/base.py`). A cast across units multiplies by
  `scale(source) / scale(target)`, so `255.0 f64<km> as f64<m>` is
  `255 * 255` on all three lanes. Units are still erased everywhere else: a
  lane never sees a unit except at the cast that has to scale.
- **One float printer, three backends.** The reference prints the shortest
  decimal that round-trips, with a `.0` on whole numbers, `1e+20`, `1.5e-05`,
  `-0.0`, `inf`, `nan`. The C99 lane now carries `_pl_f64` (precision loop 1..17
  with `strtod` round-trip, `.0` suffix, two-digit exponent) and the Zig lane
  carries `_pl_f64`/`_pl_f64_exp` doing the same with `bufPrint` and
  `parseFloat`. The C version deliberately avoids `<math.h>`: the lane must link
  without `-lm`, and `#include <math.h>` broke the native gate in a test that
  builds with plain `cc`.
- **Zig stops folding literals at `f128`.** A float literal is now emitted as
  `@as(f64, …)`, which is what made `0.1 + 0.2` print `0.3` there.
- **Zig `%` is `@rem`.** Zig's `%` keeps the divisor's sign; the language (and
  the other lanes) keep the dividend's. `-7 % 3` was `2` and is now `-1`.
- **Zig casts name their result type.** `@floatFromInt`/`@intCast` have no
  result type of their own, so `int as f64` in an argument position failed to
  build; both are now wrapped in `@as(…)`, and a float-to-float cast is a plain
  `@as(f64, …)` instead of a wrong `@floatFromInt`.
- **Unused locals stopped failing the build.** Zig rejects a `const` nobody
  reads; every `let` now takes `_ = &name;`, which is a use without a call.
- **`/` on floats is IEEE.** `_pl_fdiv` returns `inf`/`nan` (signed by the
  divisor's sign) instead of raising `ZeroDivisionError`, matching the
  reference: `90.0 / 0.0` is `inf`, `0.0 / 0.0` is `nan`, `-1.0 / 0.0` is `-inf`.
- **Front-end rules moved above the lanes.** `check_units` now runs inside
  `lower_program`, so an unknown unit (`mss`), a zero scale or a dimension
  mismatch is an E017 refusal before any emitter runs — the three `false_diag`
  rows in the report were the lane happily executing programs the reference
  rejects. `_check_extend_methods` does the same for E016: two `#[extend]`
  blocks declaring one method on one type. `IImpl` gained an `extend` flag so a
  plain inherent `impl` stays legal.
- **`println!("{}")` with no argument keeps its braces.** The reference only
  runs `format` when it has arguments, so the text is passed through verbatim:
  the Python lane returns the template, C99 escapes `%` and prints it, Zig
  passes it as a `{s}` argument because `bufPrint` would reject a bare `{}`.

Remaining, and recorded in `docs/skipped-items.md` as `fuzz-1..4`: width-aware
integer overflow (the IR carries the spelling but no width), the reference's
own `usize` range check at a cast, the reference's `int(None)` crash, and
`#[extend]` on a non-struct target.

## Building the C artefacts on macOS: two harness bugs, not emitter bugs

The full gate failed on the laptop and passed on Linux, which is the signature
of a harness assumption rather than a codegen defect. Both causes were found
by reading the compiler's own error text.

- **`-I` let a generated header shadow a system one.** `run_c99` compiled with
  `-I <export dir>`, and a program called `math.poly` writes `math.h` there.
  The emitted `#include <math.h>` therefore resolved to the export header, so
  `floor` in `pg_num_round` became an implicit declaration and clang refused
  the unit. The flag is now `-iquote`, which only widens `#include "…"`; the
  angle-include search order is left alone. No emitter change was needed — the
  header was always there, it was being read from the wrong file.
- **`signal.sigtimedwait` is Linux-only.** The per-case alarm drain used it to
  clear a SIGALRM that fired as the budget expired. macOS has `setitimer` but
  not that call, so every oracle evaluation raised `AttributeError` and read as
  an `oracle_hole`. On a platform without `sigtimedwait`, the drain now flips
  the disposition to `SIG_IGN` for the unblock, so the kernel discards the
  pending signal instead of queueing a Python callback.
- **One test main was missing `<string.h>`.** It called `strcmp` with only
  `stdio.h`; gcc warns, clang under `-std=c99` errors. The test now includes
  the header it uses.
## `yield from` gets a frame-plan point, and three bugs fell out of it

`EYieldFrom` had been in the IR since the `yield` round, but it existed in name
only: the HIR/MIR pass from the AST to the shared IR dropped it into an opaque
`op` expression, so the frame plan in `compiler/ir/suspend.py` could not see a
delegation at all. A `yield from` in a native lane was invisible rather than
refused, which is the worse of the two failures.

`yield_from` is now an HIR kind and one MIR instruction, and the frame plan
treats it as its own suspend kind:

- `_is_suspend` reports `yield_from` for it, tagged `delegate: True` on the point.
- Its live set always contains the child handle, whether or not a later
  statement reads it. The next `resume` of the outer frame advances the child,
  so "nothing reads it again" is not the same as "it is dead"; the ordinary
  liveness rule would have spilled nothing and resumed a dangling handle.
- `suspend_frame_layout` lists those `pc` values under `delegates`, the set a
  resume has to route into a child rather than into its own state.
- The point's output type is the child's element. When the operand is a call
  whose result type the lowering could not recover (`yield from inner()`), it
  falls back to the enclosing function's declared `Iterator<T>` element, and
  only then to `unknown`.

Reaching that point exposed three defects downstream, none of them about
delegation itself:

- **The Python lane dropped every non-function block tail.** `block_stmts` never
  emitted `block.tail`, so `loop { let n = g.resume(); match n { Some(v) => ..,
  None => break } }` lost the whole `match` and turned into a spin on
  `_pl_resume`. `c99_lane` and `zig_lane` both handle a block tail; only this
  lane did not. `block_stmts` now takes `tail: bool = True`, and its two value
  consumers (`function`, `EBlock`) pass `tail=False`.
- **A control-flow arm in `branch_value` became an assignment.** A `match` arm
  whose body is `break` emitted `_t = break`, a syntax error. Arms that are
  `EBreak`/`EContinue`/`EReturn`/`ERaise`, and any emitted text that is a
  statement rather than an expression (labelled `break`, `pass`), now go through
  `stmt_expr`; `is_statement_code` decides which.
- **Reference: a `break` arm was E003.** `backends/python` only had a statement
  form for control flow, so `None => break` reached `translate_expr` and failed
  with `unsupported expression Break`. `_translate_match_body` and the block-tail
  path now re-enter such a node as a statement.

Two more reference gaps came from the same program: `backends/python/runtime.py`
had no `__repr__` on its `_Option`, so `println!("{:?}", g.resume())` printed a
memory address instead of `Some(1)` (the translator's own `_Option` already had
one), and a function declared `Iterator<T>` with an empty body compiled to a
plain function returning `None`, so `yield from empty()` delegated to a
non-iterable. Both sides now emit an unreachable `yield` for a declared
generator that never suspends, because CPython decides generator-ness by
compiling the body.

The completion value of a delegation is unit: `Iterator<T>` has one type
parameter, so there is nowhere to say what a `yield from` returns, and a value
tail inside a generator is an E003. `tests/test_generator_delegate.py` pins that
rule instead of leaving it to be rediscovered, and runs eight delegation shapes
on both the reference and the lane requiring identical output.

## A condition must be a `bool`, and a block binding stays in its block

The 50 000-case sweep on the Mac reported three defects: one
`runtime_divergence` seen 21 times and two `lane_hang`. Re-running the sweep
here reproduced the divergence, produced four more *different* fingerprints of
the same shape, and showed the hangs were an artefact of the harness.

**The divergence: an `if` without `else` in a condition slot.** The mutated
program was

```
if if 3 > 100 { let x = x + 1; total = total + x; }
{ total + x }
```

The inner `if` has no `else`, so it answers `()`. Nothing rejected that, so the
reference lowered the condition to `int(...)` and the host raised
`TypeError: int() argument must be ... not 'NoneType'` while the shared lane
answered `None` and called it agreement-free. The inferrer could not see the
unit either: `_infer(cond, env, bool)` hands `bool` down as `expected`, the
`IfExpr` branch returns `then_ty or else_ty` and unifies nothing, so an
`if` without `else` *reads* as `bool` at this site. The rule is a shape fact,
not a type: an `if` with no `else`, a `while`, a `loop`, or a block with no tail
has no value, and no `expected` gives it one.

`compiler/types/framework.py` now has `_require_condition`, called from the
`IfExpr` and `While` branches. It reports `E003` with origin `condition` — the
origin is what lets `check` and `run` both trust it without also trusting the
inferrer's known reference-only gaps — and `_condition_source_is_unit` walks
`Paren` so `if (if c { 1 }) { .. }` is the same defect one wrapper deeper.

- `api/cli.py` picks the `help:` line by origin, so the five-line report says
  "give the condition a `bool`" instead of "make the value match the declared
  type at this operand".
- The lane refuses the same program instead of emitting `if None:`
  (`condition_code`, `NotLowered: ... condition must be bool, found ()`), so a
  program the language refuses cannot quietly answer something in a lane.

**The `lane_hang` rows were preemption.** Each artifact ran in three
milliseconds when re-run alone. The per-case budget is wall clock
(`STEP_SECONDS = 0.25`), and this box has two cores; four workers mean a worker
can be descheduled past the budget without its program looping. `fast_fuzz`
now re-runs a lone lane timeout once with `RETRY_SECONDS = 3.0` before it
counts: only a second timeout is a hang, and if the re-run finishes the case
goes on to the ordinary output comparison. `both_hang` still short-circuits, so
the generous budget is only ever spent on a result that could be a defect.

The same sweep showed why the divergence survived the first fix: the oracle
compiled the AST with `backends.python` and never asked the front end, so a
program `run` refuses (`E003`) was scored as a reference crash. `_reference`
now calls `typecheck_assignment_diagnostics` first and reports `refused`, which
is the same verdict `api.cli._precheck_types` gives, so a fuzz finding and the
CLI cannot disagree about whether a program is legal.

**A block `let` no longer escapes its block.** `block-let-shadowing-leaks` had
been open since the 2026-12-13 sweep, waiting on a semantics decision. The C
lane already scoped it (3), the C99 lane agreed, and both Python emitters leaked
(4). The decision is Rust's, which is what the C lane has been implementing all
along: a `let` in a nested block shadows for that block only.

The two Python emitters share one namespace per function, so the fix is to save
the outer value when the block starts and restore it when the block ends — in a
`finally`, which is what makes `break`, `continue` and `return` restore too:

- `python_lane.block_stmts` pre-scans the block for `SLet`/`PIdent` names an
  outer frame owns, emits `_pl_shN_name = name` around a `try:`/`finally:`, and
  `block_body` holds the statement emission the save/restore wraps.
- `backends/python` keeps `_visible_names` (one set per open block, reset per
  function with the parameters in the outermost frame). `translate_block_as_body`
  wraps its body in `ast.Try(finalbody=[restore])`. Static slots and closure
  cells are skipped: assigning the saved value back would bypass the cell.

`tests/test_block_scoping.py` pins 3 and 221 across `if`, `while`, `for`,
`loop`, `break` and `continue`, and asserts the lane emits no saved slot when
nothing shadows.

Pattern bindings were the narrower shape of the same defect: `match` arms,
`if let`, `while let` and `for` targets bind through their patterns, which do
not go through either `let` path. They are fixed in the next section.


## A pattern binding stays inside the body its pattern guards

The block-`let` fix left one shape open on purpose: bindings that come from a
pattern rather than from a `let`. `let v = 5; let mut total = 0; if let
Some(v) = Some(2) { total = total + v; }; total + v` answered 4 where the
language says 7, and the same off-by-the-inner-value showed up through
`match` arms (6 vs 8 with an `if let` after them), `for v in [1, 2]` (5 vs 8)
and `while let Some(v) = items.pop()` (4 vs 8). The C99 lane had the mirror
defect, one rename worse: it renamed the arm's `v` to `v__1`, kept the rename
for the rest of the function, and then emitted a trailing read of `v__1` that
does not exist -- a compile error rather than a wrong answer.

A pattern binding is a binding. It shadows for the body it guards and no
further, and after the body the outer name means what it meant before. Each
of the three emitters now implements that with its own mechanism, because each
one keeps names differently:

- **`backends/python` (the reference).** `_visible_names` gains a frame per
  pattern (`_pattern_scope`), so a nested `let` inside an arm still sees that
  it shadows. `_shadow_slots` allocates `_pl_shN` slots for the names the new
  body shadows, and `_shadowed_block_body` wraps the body in
  `try`/`finally` with the restores, which is the same trick the block path
  uses and the reason `break`, `continue` and `return` restore too.
  `translate_match_stmt` collects every arm's `bindings` first and wraps the
  whole match, because an arm can shadow and another arm can read the outer
  name. `translate_if_let_stmt`, `translate_while_let` and `translate_for` use
  `_loop_with_restores` around the loop, and `translate_for` takes its names
  from `_for_pattern_names`, so a tuple target works.
- **`python_lane`.** `pattern_names` walks a pattern for every name it binds
  (`PIdent`, `PBind`, `PStruct`, `PEnum`, `PTuple`, `POr`), and `guard_bindings`
  saves the slots that already exist in any open `self.scopes` frame and
  restores them in `finally`. `expr_iflet`, `expr_match` and `expr_for` emit
  through a closure so the guard wraps the body and not the probe.
  `expr_while_let` had to be rewritten rather than wrapped: the loop condition
  is `items.pop()`, so the value must be re-evaluated on each iteration inside
  the loop, and moving it out turned the loop into a spin.
- **`c99_lane`.** The lane's `rebind()` writes into one function-level
  `self.cnames` table and never reclaims an entry, so a shadowed `let v` left
  `v__1` behind for every later read. `name_scope()` snapshots that table and
  restores it on exit; `block_to_lines`, `branch_value` and `expr_block` open
  one, which covers arms, `if let` bodies and value-position blocks.

`tests/test_pattern_scoping.py` pins all four constructs on both Python paths
against `polyglot run`, checks that a shadowing body emits a `_pl_shN` slot and
a non-shadowing one does not, and compiles the two shapes the C99 lane can
lower (`match` arm and `if let`) with `cc`. The `for` and `while let` shapes
still refuse on C99 for an unrelated reason -- `for over a non-range iterable`
-- which is a lowering gap, not a scoping one.

Lesson: the same bug has three different mechanisms because three emitters keep
names three different ways, and the C99 lane failed in the opposite direction
from the Python ones. A differential test that only compares answers would have
called C99 "refused" and stopped there; compiling it is what turned the rename
into evidence.

## `std:iter_fn`: one helper that takes a function

`fold(values, start, step)` is the first `std:iter` helper whose rule comes
from the caller (`step: fn(i64, i64) -> i64`), and a function-typed parameter is
the one shape WASM has no type for: `WasmUnsupportedError: function 'fold' has
an unsupported parameter type 'TypeFn'`. Putting it in `std:iter` would have
made the module -- and every program that includes it -- fail on WASM, so it
ships in `stdlib/iter_fn.poly` instead and `std:iter` keeps its promise that
each helper runs on all four lanes.

Zig had a second, narrower break: `TypeFn` was rendered as
`*const fn(i64, i64) callconv(.c) i64`, which is a C-ABI pointer, while a
Polyglot `fn` value is an ordinary Zig `fn`. `fold(digits(), 0, add)` therefore
failed with "expected type '*const fn (i64, i64) callconv(.c) i64', found
'*const fn (i64, i64) i64'". The rendering is now the plain pointer type.

`tests/test_std_iter_stdlib.py` runs `fold` on Python, C99 and Zig, and pins
the WASM refusal in its own test so the split is a decision rather than an
accident: if WASM gains a funcref parameter, that test fails and the helper can
move back into `std:iter`.

## A format string means the same thing above the lanes

The tour is documentation, so writing it is how the third round's gaps were
found: `docs/tour.md` step 4 promised `fold`/`filter`, and the example printed
`total = {total}, evens = {evens}` on the reference and `total = {total}, …` on
the Python lane. The difference was not in the lane's formatting helpers —
`_pl_fmt` already handled `{}` and `{:?}` — but one level up: `polyglot run`
rewrites `{name}` holes into positional slots before any backend sees them
(`compiler/analysis/interpolation.py`), and `lower_text` did not. The lane was
being handed a tree the reference never sees.

The fix is that pass, not a lane copy of it: `lower_text` now calls
`expand_inline_args` right after parsing, which also gives `c99` and `zig` the
same holes, and `tools/fast_fuzz.py` builds its programs the same way so the
oracle and `run` answer the same question. A first attempt implemented the
rewrite inside `python_lane.py`; it made the lane agree with the reference while
leaving the two other lanes behind, which is the wrong shape for a front-end
rule.

With holes arriving as positional slots, what was left was the *spec*:

- `_pl_fmt` only knew `:?`. Every other spec was dropped, so `{:>5}` printed
  `{:>5}`.
- the macro path counted slots as `split_format(...)[1] + text.count("{:?}")`,
  which counts `{}` and `{:?}` and nothing else. A template whose only slot was
  `{:>5}` therefore looked slotless and took the "print the literal" branch.

`_slot_count` scans for `{`..`}` and skips `{{`/`}}`, so every field counts
whatever its spec; `_pl_format` applies the spec through `format`, with `?`
routed to `_pl_debug` and an empty spec to `_pl_show`. `{:>5}`, `{:#x}`,
`{:05}` and `{n:>5}` now match the reference byte for byte.

Two seeds joined the corpus (`named_capture_print`, `format_specs`, 49 total).
The second one immediately found a hole on the *other* side of the oracle:
`println!("{:?}", r)` for a `Result` raised
`TypeError: unsupported format string passed to _Result.__format__`, because the
reference runtime classes had no `__format__` and Python's default refuses a
non-empty spec. Both classes answer `""` and `"?"` with their structural
`repr`, which is what the lane prints.

<!-- BUG: named-capture-not-interpolated -->
- Area: shared lowering front end (`lower_text`) and every lane
- Symptom: `print("total = {total}")` printed `total = {total}` on the Python lane while `polyglot run` printed `total = 14`; `println!("label = {label}")` behaved the same way
- Root: `polyglot run` calls `expand_inline_args` after parsing, and `lower_text` started straight from `lower_program`, so the lane was handed a tree the reference never sees; `_pl_fmt` only substitutes positional slots
- Fixed: true
- Fix-commit: e9a128e
- Note-section: A format string means the same thing above the lanes
- Gen-template: none
- Template-note: the case needs a named hole in a print string plus a matching local; `test_an_implicit_capture_is_interpolated` is the template
<!-- END BUG -->

<!-- BUG: format-spec-printed-verbatim -->
- Area: Python lane prelude (`_pl_fmt`) and the print macro slot count
- Symptom: `println!("w = [{:>5}]", n)` printed `w = [{:>5}]`, and a named field `{n:>5}`, `{:#x}`, `{:05}` all reached stdout as literal text
- Root: `_pl_fmt` mapped only `:?` and fell back to `_pl_show` otherwise; the macro path counted slots as `split_format(...) + text.count("{:?}")`, so a template whose only field carried another spec looked slotless and took the print-the-literal branch
- Fixed: true
- Fix-commit: e9a128e
- Note-section: A format string means the same thing above the lanes
- Gen-template: none
- Template-note: the case needs one field per spec family on an `i64`; `test_a_spec_reaches_the_formatter` is the template
<!-- END BUG -->

<!-- BUG: reference-result-format-raises -->
- Area: reference runtime (`backends/python/translator.py`, `_Result` and `_Option`)
- Symptom: `println!("{:?}", r)` on a `Result` raised `TypeError: unsupported format string passed to _Result.__format__`, while the lane printed `Ok(3)`
- Root: neither wrapper defined `__format__`, and Python's `object.__format__` refuses a non-empty spec, so the spec the interpolation pass hands to `format` could not be applied
- Fixed: true
- Fix-commit: e9a128e
- Note-section: A format string means the same thing above the lanes
- Gen-template: none
- Template-note: the case needs a `Result` and an `Option` printed with `{:?}`; `test_a_spec_reaches_the_formatter` covers the `i64` shape and `println!("r = {r:?}")` is the record's own shape
<!-- END BUG -->

A 240-second campaign on the new seeds (38 656 cases, 161/s) then found the
fourth defect, and a different one: `|x: i64| x % 100 == -3` matched nothing on
the lane. `expr_binary` routes `/` and `%` through `_pl_div`/`_pl_mod` only when
the left operand carries an integer type, and a closure parameter arrives
untyped, so the operator fell through to Python's `%`, which keeps the
*divisor's* sign: `-3 % 100` is 97 there and -3 in the reference. The `%` branch
now routes an untyped operand through `_pl_mod`, and `_pl_mod` treats a float
operand with `math.fmod` (NaN on a zero divisor) instead of the integer
identity. Replayed through `--replay`: `fixed … agree`.

<!-- BUG: closure-remainder-keeps-divisor-sign -->
- Area: Python lane binary operators (`%` on an untyped operand)
- Symptom: `xs.iter().filter(|x: i64| x % 100 == -3).count()` answered 0 where the program's own `fold` showed the `-3` element was there; the same program returned 107 on the lane and 108 on the reference
- Root: `expr_binary` chose `_pl_div`/`_pl_mod` only when `expr.left.ty` was an integer kind, and a closure parameter reaches the operator untyped, so `%` fell through to Python's modulo, which keeps the divisor's sign
- Fixed: true
- Fix-commit: 42ec69f
- Note-section: A format string means the same thing above the lanes
- Gen-template: none
- Template-note: the case needs a negative dividend in a closure predicate; `test_a_remainder_keeps_the_dividend_sign_inside_a_closure` is the template
<!-- END BUG -->

## A guard reads the name its pattern binds

The five seeds were supposed to be insurance against the features they name —
a generator with `?`, a `Vec<Result>`, an early `return` from nested loops, a
`collect`ed sequence of results, a guarded `match`. Writing them was instead the
run that found the defects: every seed that disagreed named a hole somewhere
else, and the seed that agreed twice in a row did so because a bug had already
been patched under it.

The first was the guard. `match xs.get(2) { Some(v) if v > 1 => ... }` is the
shape the tour teaches, and both paths got it wrong in the same direction: the
pattern's bindings were emitted *inside* the arm, after the guard had already
been tested. On the lane that is `if v > 1:` above `v = (_m1)` and Python
answers `UnboundLocalError: cannot access local variable 'v'`; on the reference
it is `if guard:` wrapping `v = ...`, and the checker answers `unknown name`.
Neither failure is exotic — it is the first guarded pattern anyone writes. The
lane now folds each binding into the condition as an assignment expression, and
the reference does the same in `translate_match_stmt`, which is the one place
that lowers a `match` as a statement rather than as an expression valued by a
lambda. `while let` had the milder version of the same order bug: its bindings
ran after the guard test, so a guarded `while let` read a name that had not been
assigned on the first iteration.

The second was structural rather than semantic. `first`, `last`, `get` and `pop`
answer `_pl_some(x) if x is not None else _pl_NONE`, which is a conditional
expression, and a conditional is not an atom. `.unwrap_or(-1)` appended to that
text binds to `_pl_NONE` alone, so `xs.first().unwrap_or(-1)` became
`_pl_some(x) if x is not None else _pl_NONE.unwrap_or(-1)` — the *default* got
the call and the arm's value stayed a wrapper. The seed printed `Some(10)` where
the reference printed `10`, and the fix is three pairs of parentheses at the
three sites that emit a conditional as a receiver.

The third was the harness. The seed `named_capture_print` diverged with
`reference raised KeyError: 'total'; lane returned None`, and the reference's own
stdout showed `total = {total}` — the hole had never been expanded. The oracle
in `tools/fuzz_oracles.py` parsed with `Parser(Lexer(source).lex())` and nothing
else, so the pass that rewrites `{total}` into a positional slot with the
expression appended as an argument never ran; the reference then handed the raw
template to `str.format` and got a `KeyError` for a name that exists in the
program. `polyglot run` had always expanded first, which is why the same file
ran clean by hand. The oracle now runs `expand_inline_args` and
`expand_byte_strings`, in the same order as `api.cli`, and the case replays as
`agree`.

The fourth and fifth are capability holes rather than disagreements, and they
only surface once a seed writes the ordinary thing. `"missing".to_string()` is
how the tour spells an owned `Err` payload, and the lane had no entry for it, so
the whole program was refused with `E002` while the reference ran it; the lane
treats `to_string`, `clone` and `to_owned` as the same identity now, and
`types.py` types the result `str` so a `.len()` chained after it is a `len`.
`collect()` was simply absent from the adapter table: the lazy adapters already
answer Python lists, so collecting from one is that list, and the binding's
declared element type is what lets `.iter()` after it be typed at all.

The fifth seed also turned up a diagnostic that was lying. `println!("{:>5}", n)`
on c99 and zig answered "a format string whose placeholder count does not match
its arguments", which reads like a bug in the program. It was a bug in
`split_format`: it counted `{}` and nothing else, so a template whose only field
carried a spec looked slotless and every following check compared against the
wrong number. `split_format_fields` now splits any `{...}` field and returns the
spec after its colon; c99 and zig accept `{}` and `{:?}` on a scalar — where
debug and display print the same thing — and refuse `{:>5}`, `{:05}`, `{:#x}`
and `{:?}` on a string with a message that names the spec. `docs/backend_gaps.md`
turns the rest of that survey into a table: measured status per feature per lane,
with a priority, whether it blocks anything, and an estimate.

<!-- BUG: vec-accessor-ternary-swallows-chain -->
- Area: Python lane method emission (`first`, `last`, `get`, `pop`)
- Symptom: `xs.first().unwrap_or(-1)` printed `Some(10)` where the reference printed `10`, and an empty vec printed the wrapper instead of the default
- Root: those four methods answer a conditional expression, and `.unwrap_or(..)` appended to that text bound to the `else` branch alone (`_pl_NONE.unwrap_or(-1)`)
- Fixed: true
- Fix-commit: f42dec5
- Note-section: A guard reads the name its pattern binds
- Gen-template: none
- Template-note: the case needs a vec with an element and an empty vec, chained through a fallback; `test_a_chain_continues_past_a_vec_lookup` is the template
<!-- END BUG -->

<!-- BUG: match-guard-reads-before-binding -->
- Area: match and while-let guards, both the lane and the reference
- Symptom: `match xs.get(2) { Some(v) if v > 1 => ... }` raised `UnboundLocalError` on the lane and `unknown name` on the reference
- Root: the pattern's bindings were emitted inside the arm, after the guard test, so the guard read a name that was assigned only on the way into the body
- Fixed: true
- Fix-commit: f42dec5
- Note-section: A guard reads the name its pattern binds
- Gen-template: none
- Template-note: the case needs a guard that reads its own binding, on both an `Option` and a nested `Option`; `test_a_match_guard_sees_the_name_its_pattern_binds` is the template
<!-- END BUG -->

<!-- BUG: oracle-skips-hole-expansion -->
- Area: fuzz funnel (`tools/fuzz_oracles.py`)
- Symptom: `named_capture_print` reported `reference raised KeyError: 'total'; lane returned None`, and the reference's stdout showed `total = {total}`
- Root: the funnel parsed with `Parser(Lexer(source).lex())` only, skipping `expand_inline_args`, so the reference received the raw template and `str.format` looked up a field no argument filled
- Fixed: true
- Fix-commit: f42dec5
- Note-section: A guard reads the name its pattern binds
- Gen-template: none
- Template-note: the case needs a string hole on a `print` and on a `println!` and a run through the oracle; `test_the_oracle_expands_string_holes_like_the_cli` is the template
<!-- END BUG -->

<!-- BUG: lane-refuses-str-to-string -->
- Area: Python lane (`str::to_string`)
- Symptom: `Err("missing".to_string())` — the tour's own spelling — was refused with `E002: `to_string` on str has no lowering here`, while the reference ran it
- Root: the lane's `kind == "str"` branch listed `clone` and `to_owned` but not `to_string`, and `types.py` had no entry either, so a chained `.len()` was `unknown` as well
- Fixed: true
- Fix-commit: f42dec5
- Note-section: A guard reads the name its pattern binds
- Gen-template: none
- Template-note: the case needs a `to_string` on a literal that is then measured; `test_to_string_on_a_str_is_the_value_itself` is the template
<!-- END BUG -->

<!-- BUG: c99-zig-count-only-bare-holes -->
- Area: shared lowering (`split_format`) and the c99/zig printf
- Symptom: `println!("{:>5}", n)` on c99 and zig answered "a format string whose placeholder count does not match its arguments" for a program with one hole and one argument
- Root: `split_format` counted `{}` and nothing else, so a field carrying a spec was treated as literal text and the count disagreed with the argument list; the lane had already moved to `_slot_count`
- Fixed: true
- Fix-commit: f42dec5
- Note-section: A guard reads the name its pattern binds
- Gen-template: none
- Template-note: the case needs one spec'd hole per lane; `docs/backend_gaps.md` records the shape and the two lanes refuse the rest by name
<!-- END BUG -->

<!-- BUG: lane-unknown-collect -->
- Area: Python lane adapter table (`collect`)
- Symptom: `xs.iter().map(|v| f(v)).collect()` was refused with `E002` for an unknown method, while the reference answered a `Vec`
- Root: `_seq_adapter` had no `collect` row and `types.py` had no return type for it, so the call was `unknown` and any `.iter()` after it untested
- Fixed: true
- Fix-commit: f42dec5
- Note-section: A guard reads the name its pattern binds
- Gen-template: none
- Template-note: the case needs a `collect` into a declared `Vec` and a second `collect` into `Vec<Result<..>>`; `test_collect_builds_the_sequence_the_adapters_produced` is the template
<!-- END BUG -->

## A closure keeps its temp, and a constant has to fit its type

The campaign that followed the last commit ran for fifteen minutes and found
two programs. Neither was arithmetic; both were places where a rule existed
somewhere and the front end had not heard of it.

The first is the shape the tour teaches for a nested `Option`:
`nested(5)?.map(|inner: Option<i64>| inner?.unwrap_or(1))`. The lane refused it
with `NameError: name 'inner' is not defined` — and not because the closure ran,
because it never ran at all. `?.` answers through a temp, the emitter writes that
temp as a statement, and a lambda body holds one expression: the line landed in
`main`, reading `inner` where `inner` is only bound inside the lambda. An `if` or
a `match` body already went through `_closure_def`, which builds a nested `def`
and puts the statements back inside the closure; a chain body did not, because a
chain is an expression on the page. It is not one in the output. The emitter now
asks the question directly — emit the body, then look at how many lines it wrote
— and `Emitter.rollback` is what lets it put the buffer back and try the other
way. The mark sits before the body, so a body that wrote nothing keeps its
lambda and one that wrote a temp becomes a `def`.

The second is `let mut i: usize = -3;`, which the numbers mutation produced by
changing a `usize` initialiser. `polyglot check` accepted it, the lane ran it
with -3 in place, and only the reference complained — at run time, after every
door had opened. The value has no spelling in the type, so the rule belongs
where the other "this constant does not fit" rule already lives, in the constant
folder: a negative constant bound to an unsigned type is a diagnostic, and every
lane reaches it before it reaches a lane. `fold_constants` is also the pass the
two fuzz front ends were not applying; both now fold before running either side,
so a program the front end refuses is never stored as a divergence — the fix
would otherwise have left the case in the corpus forever, replaying as a
mismatch between a compiler that refuses and a lane that runs.

<!-- BUG: closure-temp-outside-the-lambda -->
- Area: Python lane closure emission (`expr_closure`) and `?.` chains
- Symptom: a closure whose body contains a `?.` chain raised `NameError: name 'inner' is not defined` at the point the closure was defined, on a program the reference ran
- Root: `expr_chain` answers through a temp statement, and a lambda body holds one expression, so the temp line was emitted in the enclosing function reading a name only the closure binds
- Fixed: true
- Fix-commit: a1ceb50
- Note-section: A closure keeps its temp, and a constant has to fit its type
- Gen-template: none
- Template-note: the case needs a `?.` chain inside a closure that is passed to an adapter; `test_a_chain_inside_a_closure_stays_inside_the_closure` is the template
<!-- END BUG -->

<!-- BUG: unsigned-negative-constant -->
- Area: front end (`compiler/analysis/const_fold.py`)
- Symptom: `let mut i: usize = -3;` passed `check`, ran in the lane with -3 in place, and was refused only by the reference, at run time
- Root: no pass compared a constant against the range of the type it was written against; the lane ignores integer widths, so only the reference's runtime cast noticed
- Fixed: true
- Fix-commit: a1ceb50
- Note-section: A closure keeps its temp, and a constant has to fit its type
- Gen-template: none
- Template-note: the case needs a negative constant bound to an unsigned annotation; `test_a_negative_constant_does_not_fit_an_unsigned_type` is the template
<!-- END BUG -->


## `int()` of a wrapper is a front-end refusal, and a cast the lanes never had

The 2-hour exploration on the Mac ended with two fingerprints and one shape:
`int()` handed an `Option`. `0d96349493cf` died inside the reference with
`TypeError: int() argument must be ... not '_Option'`; `9e73128963db` mutated a
block until the wrapper went in through an `if`. Both were stored as
`reference_divergence`, and neither diverged in any useful sense — the lane
printed what the program printed, and the reference crashed on a program the
checker had no opinion about.

**The checker had no opinion because it does not know `int`.** `_infer_call`
resolves user signatures, then the print family, then falls through to an
unknown callee and answers `None`. `int` and `float` are not signatures; they
are builtins the reference reaches through Python's own `int()`/`float()` at
lowering time. So `let b = int(a)` where `a: Option<i64>` inferred clean and
`check` exited 0. The same question had already been answered once for
conditions — `_require_condition` reports through an origin that `api/cli.py`
trusts for the `help:` line — so the conversion check is the same mechanism,
not a new one: `_SCALAR_CONVERSIONS` names the two functions, `_require_convertible`
infers the arguments first (so a bad argument still gets its own diagnostic
first) and reports through origin `conversion` when the resolved base is
`Option` or `Result`. A user `fn int(x: i64) -> i64` shadows it, because the
branch is guarded by `name not in self.signatures`; that case prints 5, and a
test pins it.

**The lanes did not have the feature at all.** That only became visible after
the front end started refusing, because the two new fuzz seeds wrote the legal
shapes: `int(n)` after `unwrap()`, `float(n) / 2.0`, `int(a)` out of a `match`.
`fast_fuzz --baseline` reported `candidate:c99_build` on the first run — c99
emitted `int(n)` where `n` is a `long long`, and `case.c:84` was
`expected ')' before 'n'`. The lane had been treating `int` as an identifier,
not a conversion, because nothing had ever asked it to. c99 now casts to the
target type; zig goes through `@as(i64, ...)`, `@intFromFloat` or
`@floatFromInt` depending on the argument's own kind; both refuse a string
argument with `` `int()` of a string has no C form `` rather than emitting a
cast the C compiler will reject for a different reason.

That exposed a second, quieter defect: `println!("{}", float(n))` printed
`140731020808360` on c99. The format picker asks the expression for its type,
`ECall` had no `int`/`float` branch, so the type was unknown and the fallback
was `%lld` for a `double`. `compiler/lowering/types.py` now types the call:
`int` is `I64`, `float` is `F64`. Both lanes print `2.5` after that.

**The fuzz funnel was comparing programs the CLI refuses.** `evaluate()`
applied the passes `run` always applies — byte-string expansion, inline args,
constant folding — and then ran both sides. It never applied
`typecheck_assignment_diagnostics`, which is what `_precheck_types` calls, so a
program `check` rejects was scored as a divergence whenever a lane produced
output. That is the mechanism behind the same class of noise `fold_constants`
fixed for the unsigned-constant bug, one layer up. `_front_end_refusal` now
runs at the end of that block and returns `refused_by_front_end` with the
diagnostic as its detail, which is why replaying `0d96349493cf` reports
`both_refuse`.

The alternative was to read a reference `TypeError` as `oracle_hole`. That was
written and reverted: `oracle_hole` already means "both sides hit a hole", and
reclassifying one side's crash would have hidden a real reference defect if one
appeared. The funnel should not decide which side is right; it should not be
comparing a program the front end rejects.

<!-- BUG: conversion-of-a-wrapper -->
- Area: front end (`compiler/types/framework.py`) and the CLI's help table
- Symptom: `let a: Option<i64> = Some(1); let b = int(a);` passed `check` and reached the reference, which raised a bare `TypeError`; fuzz stored it as `reference_divergence 0d96349493cf`
- Root: `_infer_call` knew signatures, the print family and nothing else, so `int`/`float` resolved as unknown callees and the wrapper was never looked at
- Fixed: true
- Fix-commit: 84890bc
- Note-section: `int()` of a wrapper is a front-end refusal, and a cast the lanes never had
- Gen-template: none
- Template-note: the case needs `int()` or `float()` applied to an `Option`/`Result` binding; `test_an_option_into_int_is_refused_by_check_and_run` is the template
<!-- END BUG -->

<!-- BUG: lane-conversion-cast -->
- Area: c99 and zig `expr_call`, plus the shared type of a conversion call
- Symptom: `int(n)` where `n` is a `long long` emitted `int(n)` into C (`expected ')' before 'n'`), and `println!("{}", float(n))` printed `140731020808360`
- Root: neither lane knew `int`/`float` as conversions, and `ECall` had no type for them, so the format picker fell back to `%lld` for a `double`
- Fixed: true
- Fix-commit: 84890bc
- Note-section: `int()` of a wrapper is a front-end refusal, and a cast the lanes never had
- Gen-template: none
- Template-note: the case needs a numeric conversion whose result is printed; `test_int_of_float_truncates` is the template
<!-- END BUG -->


## A string conversion is a parse, and `%g` was spelling floats wrong

Two things came out of finishing `int()` for a string. The first was the parse
itself; the second was hiding behind it.

**The parse.** `int("42")` reached Python's own `int()`, which skips the
surrounding space, wants at least one digit, and refuses anything left over.
Both lanes refused the string form outright, so the program that ran on the
reference had no lane form at all. c99 now carries `_pl_int_of_str` /
`_pl_float_of_str` over `strtoll` / `strtod` — skip the space, require that the
scan consumed something, require that what follows is only space — and zig the
same two rules over `std.fmt.parseInt` / `parseFloat` with `_pl_trim`. A string
that is not a number stops the program with the reference's own sentence
(`invalid literal for int() with base 10: 'abc'`, `could not convert string to
float: 'abc'`) and exit 1, so a reader sees one failure, not a lane-specific
one. The one thing the lanes cannot copy is Python's arbitrary precision: they
carry i64 / f64, and c99 refuses an out-of-range `int()` with `int() of a
number wider than i64 in '<text>'` instead of wrapping to a wrong number.

**The float.** `float("2.5e2")` is 250.0, and the c99 lane printed `2.5e+02`.
That was not the parse: the same program with a bare `250.0` printed `2.5e+02`,
and `1000000.0` printed `1e+06`. `_pl_f64` was taking `%.*g` at the shortest
precision that round-trips, and `%g` switches to an exponent at its own
precision — 4 for a 2-digit number — where Python switches only below `1e-4` or
at `1e16`. The fix is not a bigger precision: it is to take the shortest
exponent form (`%.*e` with p digits, round-trip checked) and then spell it by
the exponent's value, fixed when it is between -4 and 15, scientific with a
padded two-digit exponent otherwise. `printf` cannot express that threshold, so
the helper places the point itself. Two spells of the same value now agree with
the reference at every magnitude a program is likely to print.

The zig lane had already spelled it correctly, which is why the divergence
looked like a missing feature rather than a formatting bug.

<!-- BUG: lane-string-conversion -->
- Area: c99 and zig `expr_call` and their preludes
- Symptom: `int("42")` and `float("3.75")` were refused by both lanes (`no C form` / `no Zig form`) while the reference ran them
- Root: neither lane carried a parse helper; the conversion branch only knew casts, and a cast of a `str` would not compile
- Fixed: true
- Fix-commit: 35c7214
- Note-section: A string conversion is a parse, and `%g` was spelling floats wrong
- Gen-template: none
- Template-note: the case needs a numeric string fed to `int()` or `float()`; `test_the_c99_lane_matches_the_reference[int-of-string]` is the template
<!-- END BUG -->

<!-- BUG: c99-f64-printf-threshold -->
- Area: c99 lane prelude (`_pl_f64`)
- Symptom: `println!("{}", 250.0)` printed `2.5e+02` and `1000000.0` printed `1e+06`, where the reference prints `250.0` and `1000000.0`
- Root: the shortest spelling came from `%g`, which chooses an exponent at its own precision rather than at Python's `1e-4` / `1e16` thresholds
- Fixed: true
- Fix-commit: 35c7214
- Note-section: A string conversion is a parse, and `%g` was spelling floats wrong
- Gen-template: none
- Template-note: the case needs a float whose spelling sits between `%g`'s threshold and Python's; `float-spellings-of-magnitude` is the template
<!-- END BUG -->

## A string is not an `Option`, and `int()` reads a whitelist

The fuzz page named one bug and the name pointed at the wrong place.
`0d96349493cf` was stored as `reference_divergence` with the reference raising
`TypeError: int() argument must be a string ... not '_Option'`, and the obvious
reading — a wrapper walked into `int()` — was already fixed: `_require_convertible`
refuses an `Option` or a `Result` argument, and it does so before any lane runs.
The saved case says otherwise. Its program never calls `int()` on a binding:

```
let s = "ell";
let upper = s?.to_upper();
...
if s?.contains("a") { ... }
```

The reference lowered `n` — the result of `s?.len()` — through `_cast(n, 'i64')`,
and the cast found an `_Option` because the chain produced one. The lane's
`_pl_chain` produced `Some(3)`, and the two agreed about stdout until the exit
code. So the divergence was never about conversion; the wrapper got in because
`?.` accepted a `String` subject.

**Why `?.` did.** `_check_chain_subject` asked two questions — is this a call to
a declared function, and what does `_known_expr_type` say — and a binding made
from a string literal answers neither: the literal's type lives on the node
(`literal_type_name`), and a string binding is recorded in `_string_bindings`,
not in the binding table. `let s = "ell"; s?.len()` therefore looked like an
untyped receiver, and an untyped receiver is not judged. Both lookups are now
consulted, so the subject resolves to `String` and the chain is `E014`. The
regression test uses the saved case's own shape, since the mutation that found
it was one `optional` edit away from a seed the suite already had.

**`int()` had a blacklist where it needed a whitelist.** Refusing `Option` and
`Result` left every other non-numeric type walking into CPython: `int(vec)`,
`int(struct)`, `int((1, 2))` and `int({ 1; })` all reached the reference and all
died with a bare `TypeError`, which the funnel reads as a divergence, not as a
refusal. The rule is now the question a reader would ask — can this value be
read as a number? — so `_CONVERTIBLE_NAMES` is the numeric names plus `bool`,
`String` and `str`, and anything else is `E003` naming the type it saw. A unit
shaped argument (`()`, an empty block, a loop, an `if` without `else`) gets its
own sentence, because "give the block a tail" is the fix and "cannot take `Vec`"
is not. A type variable is not evidence of a misuse: `fn g<T>(x: T) { int(x) }`
is a promise about every instantiation, so the check reads the enclosing
function's generics and lets it through.

**A condition is a `bool`, and a block without a tail is not one.** The backlog
had `EIf` at 66 refusals with `if condition must be bool, found ()`. Two shapes
produced it, and neither was an emitter bug: `fn u() {}` used as `if u()`, and
`let c = { 1; }; if c`. The first needed the declaration — a signature carries
`None` for both "answers unit" and "not annotated", and only the body's tail
tells them apart — and the second needed block inference to stop answering the
last statement's type. `_declared_unit_source` reads the declaration, the
`ast.Block` branch answers unit when there is no tail, and `if`/`while` now
infer the condition *before* unifying it with `bool`, so the specific sentence
survives instead of being replaced by a generic `type mismatch`.

**The biggest backlog row was not a backlog row.** `EMethod` sat at 1,090
refusals under `emitter`, next to a file to edit. Sampling the generator shows
what those cases are: `impl Box { fn doubled(self) }` called on `Option<Box>`,
and `a.x()` where `a` has no type at all. The first is a program `check` already
rejects, and the second cannot be judged by any pass below the front end because
the receiver never carried a type. Only after the sample did the report gain a
`typing` category and a per-reason histogram: one node can be refused for two
reasons, and a row that blames one of them sends the reader to the wrong file.
`EMethod` now reads `typing (by-design 43 + emitter 12)`, and the 12 are the
honest remainder — a member that does not exist on a receiver whose type is
known, which `check` still lets through and the reference catches with
`AttributeError`. Closing that means a member table for the scalar surfaces,
which is a language decision, not a branch.

**The generator was making cases no compiler can judge.** Mutation applied
`optional` and `try` to any base, including a base with no wrapper in it, which
is where `a.x()` on an untyped `a` came from. Those two mutations now apply only
to text that already mentions `Some(`, `None`, `Option`, `Ok(`, `Err(`,
`Result` or `unwrap`, and a new seed walks the conversion paths that are legal:
`unwrap_or`, two `match` arms, and `int()` on each result. Fifty-eight seeds
agree in baseline.

**The page keeps its runs.** `report.md` used to describe one sweep, and the
campaign page was the only place two sweeps met. The run page now accumulates:
`report-runs.json` holds every run's numbers and section, the page is rebuilt
from it, totals cover all runs, and the oldest sections past twelve keep their
numbers but lose their prose. A page written before this change has no run list
behind it, so it is kept as `report.md.bak` rather than parsed back out of
prose. `--no-append-report` runs without touching a page, and `--report-summary`
prints both pages, because a reader opens the report, not a mode.

<!-- BUG: optional-chain-on-a-string -->
- Area: front end (`backends/python/translator.py`, `_check_chain_subject`)
- Symptom: `let s = "ell"; s?.len()` was accepted, the chain produced an `Option`, and the reference raised `TypeError: int() argument must be ... not '_Option'` where the lane printed `Some(3)`; fuzz stored it as `reference_divergence 0d96349493cf`
- Root: the subject check consulted the call table and the binding table only, and a string literal's type lives on the node while a string binding lives in `_string_bindings`
- Fixed: true
- Fix-commit: fdaf557
- Note-section: A string is not an `Option`, and `int()` reads a whitelist
- Gen-template: chain_on_a_string_subject
<!-- END BUG -->

<!-- BUG: conversion-of-a-non-number -->
- Area: front end (`compiler/types/framework.py`, `_require_convertible`)
- Symptom: `int(vec)`, `int(my_struct)`, `int((1, 2))` and `int({ 1; })` passed `check` and died inside the reference with a bare `TypeError`
- Root: the check listed the two wrapper types it refused, so every other non-numeric type was allowed by omission
- Fixed: true
- Fix-commit: fdaf557
- Note-section: A string is not an `Option`, and `int()` reads a whitelist
- Gen-template: conversion_of_a_non_number
<!-- END BUG -->

<!-- BUG: unit-in-a-condition -->
- Area: front end (`compiler/types/framework.py`, `_require_condition` and block inference)
- Symptom: `fn u() {} if u() { .. }` and `let c = { 1; }; if c { .. }` passed `check`, and the Python lane refused them with `if condition must be bool, found ()`; the backlog counted 66 such refusals as an emitter hole
- Root: a block without a tail answered its last statement's type, and a signature cannot tell "answers unit" from "not annotated", so the condition slot had nothing to report
- Fixed: true
- Fix-commit: fdaf557
- Note-section: A string is not an `Option`, and `int()` reads a whitelist
- Gen-template: none
- Template-note: the case needs a unit-valued condition, by call or by block binding; `test_a_call_that_answers_unit_is_refused_as_a_condition` and `test_a_block_without_a_tail_binds_unit_not_bool` are the templates
<!-- END BUG -->

<!-- BUG: c99-labels-unreachable-in-explore -->
- Area: fuzz driver (`tools/fuzz_oracles.py`, `tools/fuzz_driver.py`)
- Symptom: 867 250 cases over eighteen explore batches reached 202 labels in the first batch and none afterwards; `distinct bugs` stayed at one and the page read as a saturated corpus, while 104 `c99:*` labels sat uncovered
- Root: `c99:*` labels are written by the c99 lane, and explore mode only ever calls the Python lane; c99 runs in `deep` mode or on a `--diff-every` sample, so no amount of explore cases could credit one
- Fixed: true
- Fix-commit: 3fc30c2
- Note-section: An explore run can credit a lane it never runs
- Gen-template: none
- Template-note: the defect is in the harness, not in a program shape; `test_an_emit_only_lane_credits_its_labels_and_nothing_else` is the equivalent
<!-- END BUG -->

<!-- BUG: boundary-refusal-read-as-divergence -->
- Area: fuzz oracle (`tools/fuzz_oracles.py`, reference observation)
- Symptom: `fn main() -> i64 { let v: Vec<i64> = Vec::new(); v.len() }` was stored as `reference_divergence` with `TypeErrorForBoundary: error[E001] type mismatch`, although `polyglot check` and `polyglot run` both refuse it
- Root: `TypeErrorForBoundary` is not a `TranslateError`, so the reference observation recorded it as a crash in generated code instead of the front-end refusal it is
- Fixed: true
- Fix-commit: 3fc30c2
- Note-section: An explore run can credit a lane it never runs
- Gen-template: none
- Template-note: the case needs a value whose type disagrees with the signature it returns from; `test_a_boundary_refusal_is_not_a_divergence` is the template
<!-- END BUG -->

## An explore run can credit a lane it never runs

Eighteen explore batches, 867 250 cases, and the coverage table did not move
after the first. The obvious reading is a corpus that has learned everything it
can reach, and it was wrong: the labels that stayed uncovered were the ones a
backend owns, and explore mode never calls a backend. `fuzz_cache.discover_targets`
makes one label per IR class and one per lane method, `fast_fuzz._instrument`
wraps those methods on every lane, and `fuzz_oracles.evaluate` lowers and emits
with the Python lane only. c99 runs when `deep` builds C on one case in eight,
or on a `--diff-every` sample, and explore has neither. No number of cases was
going to credit `c99:expr_match`; the mode had no path to it.

The fix is to ask the lane a question it can answer without a compiler: lower
this program and tell me what you touched. `--emit-every N --emit-lanes
c99,zig` does that on every Nth case, in the worker that already holds the
typed IR, and records the answer per lane (`c99: ok`, `c99: refused (...)`,
`c99: <Exception>: ...`). Nothing is built and nothing is run, so the labels it
reaches are front-end coverage and not evidence: `evaluate` returns them
separately as `emit_hits`, the driver touches them for coverage and skips them
for `verify`, and the report prints its own line — how many cases asked, and
what each lane answered — instead of folding them into the differential share.

The effect is not subtle. Two thousand explore cases with `--emit-every 20
--emit-lanes c99,zig` cover 38 of 44 c99 labels and 31 of 33 zig labels, all of
them verified by nothing, which is exactly right: the coverage rose and the
differential share did not. At `--emit-every 3` it is 40 of 44 and 33 of 33.
The four that stay uncovered — `expr_while`, `expr_for`, `expr_loop`,
`expr_while_let` — fire only for a loop in expression position, and
`let x = while … { }` is `E003 unsupported expression Loop` in the reference
itself. They are dead branches in the lane until the language decides that
construct is legal, and `docs/fuzzing.md` now says so instead of leaving them
looking like work nobody got to.

The other half of the same complaint was the harvested seeds. Batch seven
produced seventeen of them, and every later batch mutated them in strict
rotation, so a seed harvested at the end of a batch waited behind sixteen
others before its first mutation. The rotation is now a weighted wheel:
`harvested_weights` gives a never-picked seed `2.0`, a picked one
`max(0.35, energy)`, and `pick_harvested` walks the wheel with a golden-ratio
stride so consecutive windows land on different seeds while the weights still
decide the mix. The driver computes the weights once per run, not once per
case: 250 files times 50 000 cases is a quarter of the budget spent looking up
energies.

Two smaller things came out of the same test run. Writing the weighted draw
again inside `generate` shadowed the module's own `weights(cache)`, and the
function that calls it at the end died with `UnboundLocalError` on the first
case that had no harvested seed to pick from — a name that reads like a local
is a local. And `test_a_program_the_front_end_refuses_is_not_a_reference_crash`
expected `both_refuse` for a unit-valued `while` condition; the condition slot
now refuses the program while lowering, so one refusal replaces the pair, and
the assertion follows the status rather than the wording.

<!-- BUG: campaign-header-counts-fixed-bugs-as-open -->
- Area: campaign page (`tools/fuzz_history.py`, `render`)
- Symptom: after `--replay --update-report` marked the campaign's only bug `fixed`, the header still read `distinct bugs: **1**`, so a reader could not tell a fixed campaign from an unexamined one
- Root: the header counted every fingerprint in `history.bugs`, and status lived only in the per-bug table
- Fixed: true
- Fix-commit: 3bc77ba
- Note-section: A fixed campaign stops counting itself open
- Gen-template: none
- Template-note: the defect is in the page, not in a program shape; `test_the_header_says_how_many_bugs_are_still_open` is the equivalent
<!-- END BUG -->

## A fixed campaign stops counting itself open

`--replay --update-report` has been able to close a bug for two rounds: it
re-runs the saved cases, marks each fingerprint `fixed` or `confirmed`, and
rewrites both pages. The header did not follow. It counts `history.bugs`, and
a fixed bug is still a bug that was found, so the number never moved: a
campaign that fixed its only defect and a campaign nobody had looked at both
read `distinct bugs: **1**`.

That number is the first line a reader checks, so it now answers the question
it looks like it answers. The total stays, because a fixed bug is part of the
campaign's history, and the open count is appended once it differs:
`distinct bugs: **2** (1 still open)`. Open means anything a replay has not
marked `fixed`, which deliberately includes `confirmed`: a bug re-proved on
the current compiler is the most open thing on the page.

Checked end to end rather than by unit test alone: a page carrying
`0d96349493cf` reads `distinct bugs: **1**`, and after the real replay of
`build/fuzz/cases/reference_divergence_0d96349493cf` — which now reports
`fixed … reference_refused`, `0 of 1 cases still fail` — it reads
`distinct bugs: **1** (0 still open)` with the bug's row flipped to `fixed`.

<!-- BUG: int-of-a-unit-call-passes-check -->
- Area: front end (`compiler/types/framework.py`, `_conversion_source_is_unit`)
- Symptom: `fn nothing() {}` and `int(nothing())` passed `check` with exit 0 and then failed `run` inside the reference with `TypeError: int() argument must be … not NoneType`; the corner-case generator could not pin the diagnostic code because there was none
- Root: the unit shapes were recognised syntactically (`()`, a block without a tail, a loop, an `if` without `else`), and a call to a function declared without a return type is none of those, so the conversion fell through to the translator
- Fixed: true
- Fix-commit: 88a053e
- Note-section: A call that declares no return type answers unit
- Gen-template: conversion_of_a_non_number
<!-- END BUG -->

## A call that declares no return type answers unit

`check` and `run` are supposed to agree about which programs exist. They
disagreed about one: `fn nothing() {}` followed by `int(nothing())` exited 0
from `check` and died in `run` with a host `TypeError`, which is the shape
2.4.16 to 2.4.18 were written to remove.

The conversion check refuses a value that has no numeric reading by looking at
the shape of the argument, because the inferrer answers `None` both for "this
is unit" and for "I have not worked this out yet". The shapes it knew were a
unit literal, a block without a tail, a loop, and an `if` without an `else`;
a call was not one of them, so `int(nothing())` looked like an expression
nobody had typed yet and was left alone. It is not: a function declared
without a return type answers `()`, and a `print` family call does the same,
so both are now unit by declaration and the argument is refused with `E003`
before any backend sees it.

The corner-case work is what surfaced it. Two records from the previous round
named `option_conversion_paths` as their `Gen-template`, which is a seed name,
not a template: `make corner-cases-check` fails on a name it cannot expand, and
it had been failing since those records landed. Both records now name real
templates — `chain_on_a_string_subject` and `conversion_of_a_non_number` — and
the templates write the same cases a hand-written regression would: the two
literal and binding forms of `s?.len()`, the four non-numeric conversions, and
a control case beside each so a passing suite says the refusal is narrow and
not a blanket `int()` ban.

That generator also ran its programs straight into the backend, so a case
could only observe what the translator raised. It now applies the same
precheck `run` and `check` share, which is why `int(nothing())` failed there
first: with the gate in place the case reported the `TypeError` instead of
`E003`, and the hole in the shape table was the reason.

## The lanes that refused the vector loop

`docs/backend_gaps.md` carried G-12 for two rounds: "`for v in vec` — c99 and
zig refuse it". Neither lane refused the loop. Measured one case at a time,
`for x in v` already ran on both; what failed was the vector the loop was
walking, and it failed for a different reason on each lane.

On zig, `let v = vec![1, 2, 3]` with no annotation was recorded as `i64`. The
parser lowers `vec![a, b]` to the same `ArrayExpr` an array literal uses, and
zig printed every `ArrayExpr` as `.{ ... }`, a tuple; `_infer_type` then
answered the element type for the binding, so `_emit_for` chose
`for (v) |x|` instead of `for (v.items()) |x|` and `zig build-lib` answered
"tuple field index must be comptime-known" — a message about indexing that
names neither the vector nor the loop. The type now follows the literal in both
directions: a `vec![]` value infers `PolyVec(elem)`, a binding annotated
`Vec<T>` emits `PolyVec(T).from(&[_]T{ ... })`, and an annotation of `[T; N]`
keeps the tuple form so a fixed-length array does not quietly become a vector.
`PolyVec` grew the `from` it needed; its parameter is called `source` because
`items` collides with the method of that name.

On c99, `Vec::new()` was read as an enum variant: `E003 unknown enum variant
'Vec::new'`. The emitter had one place that knew how to spell an empty vector —
the annotation hint that a `vec![]` binding sets — and `Vec::new()` never
reached it, because a call on a `Path` first goes through the container-literal
table. `Vec::new()` and `Vec::with_capacity(n)` are now in that table, typed by
the same hint; with no annotation there is no element type to spell, and the
refusal says so instead of naming an enum.

zig had a third defect on the same path, and it was the wider one: `println!`
with any hole did not work at all. `std.debug.print` was handed the format and
the arguments flattened into one tuple, and `{}` went through verbatim — Zig
prints a slice as a pointer pair and a `bool` as `true`/`false` only when the
specifier says so, and a `{}` with two arguments and one tuple is a compile
error. `_zig_format` rewrites the template hole by hole against the argument's
type (`{d}`, `{s}`, `{}`), doubles literal braces, and `_emit_print` builds the
tuple. The test suite had never caught it because every zig test compares a
return value: `compile_zig` hands back a namespace and nothing printed. The new
case captures fd 2 through `capfd`, which is what a Zig `std.debug.print` writes
to.

## A deref the lookup could not see

`*w` has projected through `impl Deref` since 11.73, and the docs said method
calls did not follow it. They now do, in the python lane, as a rewrite rather
than a runtime fallback: before dispatch, a call whose receiver type does not
declare the name is wrapped in `*` — the same node `*w` uses — and the walk
repeats while the next type is itself a `Deref` author, up to four steps. Two
consequences fell out of writing the step into the tree rather than hiding it in
a helper: the Vec and String predicates now see `*w` as the type lookup arrives
at, so `push` lowers to `_vec_push` on the projected list instead of reaching the
host as `dataclass.push`; and the index path gets the same treatment, so `w[3]`
reads through the step. A name the receiver type declares still wins, because
the walk checks `_method_return_types` before it takes a step.

`_known_expr_type` learned one rule to make this work: `*e` answers the `Target`
of `e`'s type when that type writes one. That rule is what the Vec/String
predicates consult, and what made the frozen `type Target` declaration load
bearing rather than decorative.

Two things are deliberately still outside: coercion at a call site (Rust accepts
`&Wrapper` where `&Vec<i64>` is declared; the checker does not adjust arities
that way) and the refusal Rust makes for `*p` on a type without `Deref`. Both are
stated in 8.23.25 and in `docs/skipped-items.md` instead of being left to a
reader's guess.

The translator's `int()` grew the guard the skip table asked for last round. The
checker refuses a container, a struct, an enum, and unit (2.4.16), but a value it
cannot type still went to CPython's builtin, which answers `TypeError: int()
argument must be a string... not '_Option'` with no position — the shape the
fuzzer first reported as `0d96349493cf`. Such a call now goes through
`_runtime_convert`, which names the value's type and carries the call site, so
the reference fails with the language's own sentence and a location.

<!-- BUG: zig-vector-literal-loses-its-element-type -->
- Area: zig backend (`zig/backend.py`, `_infer_type`, `_emit_let`, `_emit_expr`)
- Symptom: `let v = vec![1, 2, 3]; for x in v { }` failed as `Zig build-lib failed: tuple field index must be comptime-known`, naming neither the vector nor the loop; `docs/backend_gaps.md` had recorded the same program as a missing `for` over a `Vec`
- Root: the parser lowers `vec![...]` to the same `ArrayExpr` an array literal uses, and this lane printed every `ArrayExpr` as a tuple while `_infer_type` answered the element type for the binding, so `_emit_for` chose the tuple loop
- Fixed: true
- Fix-commit: aa2121d
- Note-section: The lanes that refused the vector loop
- Gen-template: none
- Template-note: the shape needs three statements and a loop body, which no `tools/corner_cases.py` template writes; `test_zig_an_unannotated_vec_literal_is_a_vector` is the equivalent
<!-- END BUG -->

<!-- BUG: zig-print-holes-pass-through-as-is -->
- Area: zig backend (`zig/backend.py`, `_emit_print`, `_zig_format`)
- Symptom: `println!("{}", 5)` did not compile at all, and `println!("{} {}", a, b)` was worse — the format and both arguments were flattened into one tuple, so Zig refused the call
- Root: `std.debug.print({args})` was emitted with the macro's arguments joined, and `{}` was not translated to Zig's spelling (`{d}`, `{s}`, `{}`), which Zig reads as its own default for the argument's type
- Fixed: true
- Fix-commit: aa2121d
- Note-section: The lanes that refused the vector loop
- Gen-template: none
- Template-note: printing is observed through fd 2, not through a return value, so the equivalent is `test_zig_print_fills_format_holes` with `capfd`
<!-- END BUG -->

<!-- BUG: c99-vec-new-read-as-an-enum-variant -->
- Area: c99 backend (`backends/c99/codegen.py`, `_container_literal`, `_vec_hint`)
- Symptom: `let mut v: Vec<i64> = Vec::new();` was refused with `E003 unknown enum variant 'Vec::new'`, which points at the wrong construct on a lane where `vec![]` in the same binding works
- Root: only an empty `ArrayExpr` set the element-type hint, and a `Path` call fell through the container-literal table into the enum-constructor path
- Fixed: true
- Fix-commit: aa2121d
- Note-section: The lanes that refused the vector loop
- Gen-template: none
- Template-note: `Vec::new()` needs a `let` with an annotation to mean anything, and the corner-case templates write expressions; `test_vec_new_with_an_annotation_agrees` is the equivalent
<!-- END BUG -->

<!-- BUG: deref-methods-unreachable-through-method-lookup -->
- Area: python lane (`backends/python/translator.py`, `_autoderef_chain`, `_autoderef_receiver`)
- Symptom: `w.push(4)` on a `Wrapper` with `impl Deref for Wrapper { type Target = Vec<i64>; }` passed `check` and then failed `run` as `AttributeError: 'Wrapper' object has no attribute 'push'`, which the CLI could only re-label as `E003 unknown method or field on this value`
- Root: `*w` projected through `impl Deref`, but method dispatch read the receiver's own impl blocks only, so a name that lives on the `Target` was never found; the docs recorded the gap rather than the shape
- Fixed: true
- Fix-commit: aa2121d
- Note-section: A deref the lookup could not see
- Gen-template: none
- Template-note: the shape needs a struct, a trait impl with an associated type, and a method call; `test_method_lookup_walks_one_deref_step` is the equivalent
<!-- END BUG -->

<!-- BUG: int-of-an-untyped-value-reaches-cpython -->
- Area: python lane (`backends/python/translator.py`, `_runtime_convert`)
- Symptom: a value the checker could not type reached CPython's `int()` and raised `TypeError: int() argument must be a string... not '_Option'` with no position — the reference-side shape the fuzzer filed as `0d96349493cf`
- Root: the conversion check refuses the shapes it can name (2.4.16), but an argument whose type the inferrer leaves open was passed to the builtin unchanged
- Fixed: true
- Fix-commit: aa2121d
- Note-section: A deref the lookup could not see
- Gen-template: none
- Template-note: the guard fires only where the checker leaves the type open, which a template cannot promise; `test_a_conversion_the_checker_leaves_open_is_guarded_at_run_time` is the equivalent
<!-- END BUG -->

## A name the enclosing scope did not bind

The identifier check had one set of names for the whole program. `_declared_names`
walked every declaration and every `let`, then `_check_ident` asked whether a
name appeared in that set. Two failures followed from that and both were visible
from the outside. A typo in a `println!` was caught — the name was missing
everywhere — but a name that exists in *another* function was accepted, because
the set is program-wide:

```polyglot
fn width() -> i64 { let w = 4; w }
fn main() { println!("{}", w); }   // w is not in main's scope
```

That program passed `check` and then failed at run time with a Python
`NameError`, which the CLI could only re-label. The second failure was the
typo's message: `E003 unknown name` with no suggestion, because the set held no
notion of "close enough and nearby".

What was missing was not effort but a representation: a scope. `compiler/analysis/scope.py`
builds one now. `Scope` is a parent link plus the names it binds; `Resolver`
walks the program and keeps a stack. A `FnDecl` opens a child scope for its
params and generics, a `Block` opens one, a `LetStmt` walks its value *before*
binding its pattern (so `let x = x;` still reads the outer `x`), a `For` walks its
iterable before the pattern binds inside the body, and `MatchArm`, `Closure`,
`IfLet` and `WhileLet` each get their own. Two of these were not obvious:
`GuardLet` has to bind into the *current* scope, not a child, because the code
after the guard reads it; and a macro's braced payload is a `str` in this AST, so
`MacroCall` walks only the list-shaped arguments — `println!("{x}")` is text, not
a name reference.

`Unresolved` carries the node it came from, so the translator can ask
`id(node) in self._unresolved_idents` at the point where it already had the node
in hand. That is why the change only ever *adds* a refusal: if the rewrite pass
swapped a node out and the identity no longer matches, the old coarse answer
stands. `tools/name_resolution.py --check examples stdlib` reports 42 files and
zero unresolved names, which is the false-positive budget for the whole corpus;
the one remaining hit in `tests/cases` is the fixture that is meant to fail.

## Entries that shared a number

`SPECIFICATION.md` called two different entries `9.9.2` — an annotation rule and
the CLI floor — because each was appended next to the other in a later pass.
Ordering had also drifted: `10.87` sits between `10.144` and `10.145`, and
`10.289` between `10.94` and `10.95`. The numbers are not decoration; `10.305`
is cited from `tools/`, `11.79` from `CHANGELOG.md`, and a reader following a
citation to a number that names two things cannot tell which one is meant.

Rather than renumber (which would break every existing citation), the later
entry became `9.9.4` and the append-only rule moved into §0 where a contributor
will read it: a new entry takes the next free number in its section, and
`python -m tools.spec_order --check` enforces uniqueness and the version claim in
the title. The ordering drift is reported by `--list` and left alone, because
re-ordering is exactly the change that breaks citations.

<!-- BUG: a-binding-in-another-function-answers-this-one -->
- Area: python lane (`backends/python/translator.py`, `_check_ident`, `_declared_names`)
- Symptom: `fn width() { let w = 4; }` plus `fn main() { println!("{}", w); }` passed `check` and failed at run time with a Python `NameError`, which the CLI could only re-label as `E003`
- Root: the identifier check held one set of names for the whole program, so a `let` in any function satisfied a use in any other; there was no scope to ask, and no node identity to point a message at
- Fixed: true
- Fix-commit: 883dac6
- Note-section: A name the enclosing scope did not bind
- Gen-template: none
- Template-note: the shape needs two functions and a use in the wrong one; `test_a_binding_in_another_function_does_not_answer` is the equivalent
<!-- END BUG -->

<!-- BUG: spec-entry-number-written-twice -->
- Area: `SPECIFICATION.md` (§0, 9.9.2/9.9.4)
- Symptom: two different entries both carried `9.9.2` — the annotation rule and the CLI floor — so a citation to that number named two rules; `10.87` and `10.289` were also out of order relative to their neighbours
- Root: entries were appended by hand next to a related one, and nothing checked uniqueness or the version named in the title
- Fixed: true
- Fix-commit: 883dac6
- Note-section: Entries that shared a number
- Gen-template: none
- Template-note: `tests/test_spec_order.py` pins the scanner against synthetic text; the real file is checked by `python -m tools.spec_order --check`, which `make docs-sync` runs
<!-- END BUG -->

## The rename that had to rewrite the whole file

`textDocument/rename` replaced every identifier with the spelling under the
cursor. On a file where two functions each declare `x`, that is wrong: renaming
`x` in `b` also rewrote `a`'s `x`, and the edited file still compiled, which is
the worst kind of wrong — the compiler agreed with the mistake.

The cause was the same missing representation as the identifier check's: nothing
said *which* binding a use means. `Symbol` knows module declarations; a `let` has
no symbol at all, so `definition` on a local variable returned nothing and
`rename` fell back to matching the word.

`compiler/analysis/scope.py` now records a `Binding` per binder — module
declaration, parameter, type parameter, `catch` name, and every `let`/`for`/arm/
`if let`/`while let`/`guard let` binder — and appends to it every `Ident` the walk
resolves to it. The traversal is the one that already answered "does anything
bind this", so there is no second opinion to drift: `unresolved()` reports the
nodes no binding claims, `bindings()` reports the ones a binding claims.

What the language server does with it is deliberately narrow. `binding_at()`
takes a 1-based position, so `definition`, `references` and `rename` all agree on
which binding the cursor is on; rename emits the declaration plus that binding's
uses and nothing else. Two shapes stay lexical, and both are stated in 10.306
rather than papered over: a function or type is renamed across the whole file,
because a `Path` segment (`pkg::name`) is not a use this walk reads and a
scope-accurate rename of an item would therefore miss call sites; and a `mod`
member is not a binding here at all, because namespacing owns that resolution.
The tests pin both — `test_a_path_segment_is_not_a_use_of_the_item_binding` and
`test_a_module_member_is_not_a_binding_of_this_walk` — so the fallback is a
recorded limit, not a surprise.

## A `void` that no compiler accepted

The new `value_loops` seed exists because seven `c99:` labels had never been
reached: `expr_for`, `expr_while`, `expr_loop`, `expr_while_let`, `expr_block`,
`block_to_lines`, `printf_value`. Six of them need a construct in *value*
position, and the generator had none.

Writing the seed found something better than a label. `let hit = for i in
0..limit { i };` lowered on the c99 lane to:

```c
void hit = ({ for (long long i = 0LL; i < limit; i += 1) { i; } });
```

which `cc` rejects three ways (`variable or field 'hit' declared void`, `void
value not ignored`). The reference had already refused the same program —
`error[E003]: type mismatch: expected i64, found ()`, because a loop's type is
`()`, so `break out;` carries no value and `let chosen = loop { ... }` is `()`.
The C lane took that `()` straight into the declaration and printed it.

The fix is a refusal, not a lowering: there is no unit *value* in C to store, and
`stmt_let` now raises `a loop used as a value` for `for`/`while`/`while let`/
`loop` in an initialiser (10.307). Naming the shape is honest — the lane cannot
emit it — and it keeps `cc`'s three errors out of the report, where they read as
compiler bugs rather than as the missing type check they were.

The seed that found it is kept, minus the value-position loops: `sum_to`,
`countdown`, `first_some`, `scoped`, a string `println!` and a block expression.
Both lanes print `6 0 3 5 / text / 14` for it, so it can earn those labels without
resolving anything the language does not have.

<!-- BUG: c99-loop-in-value-position-emits-void -->
- Area: c99 lane (`compiler/lowering/codegen/c99_lane.py`, `stmt_let`)
- Symptom: `let hit = for i in 0..limit { i };` lowered to `void hit = ({ for (...) { i; } });`, which `cc` rejects with `variable or field 'hit' declared void`; the reference refuses the same program first with `E003: type mismatch: expected i64, found ()`
- Root: a loop's type is `()`, and `stmt_let` took the initialiser's type into the C declaration without asking whether a binding can hold it — so a type the reference rejects became invalid C instead of a named refusal
- Fixed: true
- Fix-commit: 33f6c9c
- Note-section: A `void` that no compiler accepted
- Gen-template: none
- Template-note: the shape needs a loop in a `let` initialiser; `test_c99_refuses_a_loop_used_as_a_value` in `tests/test_lane_gaps.py` is the equivalent
<!-- END BUG -->

## The span that covered the whole body

An offset map is easy to write and easy to get subtly wrong, and the first
version of `binding_at_offset()` was both. It asked each binding's declaration
node one question — "does your span contain this offset?" — and took the first
yes. On a cursor sitting on `total` in `total + 1`, the answer came back `main`:

```
use x -> ('x', 'local', 2)
```

was what the smoke test should have printed, and the first run printed a
function. A `FnDecl`'s span covers the whole function body, so *every* offset
inside `main` was "covered" by `main`, and the loop returned on the first
binding that claimed it.

The fix is the discipline the module was already named after: look for the
smallest covering extent, and match the *name's* extent rather than the node's.
A declaration node is not a name — its span is a declaration. So
`_name_span()` slices the source and asks whether those characters spell the
name, falling back to the recorded `(line, col)` only when the text there
agrees. After that the function answers for its own name, the local for its own,
and a cursor on `->` answers nothing at all.

Two things this episode settled:

- The tests are what caught it. `test_binding_at_offset_answers_the_local_not_
  the_function` was written before the code was wired into the language server,
  which is the only reason the server never served `main` as the type of `total`.
- "Contains" is the wrong question for a tree. `innermost_at()` already knew
  that; the binding lookup was a second implementation of the same question that
  had not learned it yet. The two now share the answer instead of the rule.

## A hover that had no type to show

Hover worked for anything with a `Symbol` and said nothing about a local, because
a `let` inside a function is not a module declaration and was never indexed. The
gap was not that the type was unknown — the declaration one line above spells it
— but that nothing on the hover path had kept it.

`Binding` keeps it now (`annotation`), straight from the `let`'s `ty` or the
parameter's, and `Scope.owner` records which function the scope belongs to. Hover
prints `let total: i64`, the binder kind, `in main`, and the declaration
position.

The interesting decision is the one it refuses to make. For `let plain = 2;`
there is no annotation, and the honest hover says so: "no type annotation; the
type is whatever codegen infers". Guessing `i64` from the literal would be right
most of the time and wrong exactly when it matters — after a mutation, a trait
method's return type, or an integer the front end widens differently per lane. A
card that admits it does not know is more useful than one that is sometimes
wrong, and it matches the line this project draws everywhere else: state the
boundary, do not paper over it.

A pattern that binds several names drops the annotation rather than sharing it.
`let (a, b): (i64, i64) = p;` types the tuple; attaching `(i64, i64)` to `a`
would be a plausible lie. `_bind_pattern()` carries the annotation through a
single-name pattern and sets it to `None` otherwise — the same distinction, made
once, where the pattern is walked.

## Skipped-items batch — fixes that refuse, exports that say what they did not run

**Scope.** Nine rows left `docs/skipped-items.md` (129, 130, 148, 178, 179,
180, 227, 228, 230) and three were narrowed (23, 175, 229). The common rule is
that a surface may land with a limit, but it must refuse the case it cannot
prove and say so in the output.

**`lint --fix` and `refactor --apply` write last.** Both build the edited text
in memory, run the language server's own document validator, and write only
when it reports no diagnostic. `lint --fix` deletes an unused `let` only when
the initialiser is literals (a name would make deletion a drop-order and
ownership change), and inserts `#[inline]` for a hint. `refactor --apply`
extracts a block that declares every name it uses; it replaced only the safe
half of the row and leaves loop-to-for read-only, because the rewrite needs the
loop's entry value and a proof the counter is not read afterwards.

**The free-name check had two blind spots.** The language server scanned the
block text as-is, so `print("same")` looked like a free variable `same` and a
legal extraction was refused; the scan now strips string and character
literals and comments. It also did not know the builtin call forms (`print`,
`vec`, `panic`, the async drivers), which are names a block uses without
declaring. Both were found by writing the apply test first; the LSP's own
extract action benefits from the same fix. Pinned by
`tests/test_refactor_apply.py` and `tests/test_lint_fix.py`.

**The visualizer exports build the scene the live page lacks.**
`api/visualizer_export.py` lays the AST out as one column per leaf and one row
per depth, draws it as SVG, caps the drawing at 240 nodes and puts the cap and
"no program was run" in the footer. `--diff` reuses the existing AST diff page
so both programs live in one file. `--explain` indexes nodes by their source
line and pairs each diagnostic with the nodes on that line; a clean program
says there is no diagnostic-to-node pair, because explaining a line that did
not fail would be a lie. PNG stays skipped: there is no rasteriser. Pinned by
`tests/test_visualizer_export.py`.

**Native async is a redesign, not a name table.** Row 23 said the missing step
was a native name map. Reading the generator showed otherwise: a native
`async fn` returns `PyResult<PyFuture>` at the Python boundary, so a call from
Rust code hands back a wrapper that cannot be awaited, and `block_on` has no
mapping at all. Mapping `sleep_ms` would compile a program that still cannot
run. The row now names an internal plain-Rust future and a driver mapping as
the precondition, and the same redesign gates 172/174/175's native half.

**`timeout` is a Result, not a stall.** `timeout(ms, future)` answers
`Result<T, String>`: `Ok(value)` inside the budget, `Err("timed out after N
ms")` otherwise. `asyncio.wait_for` cancels the losing future, and a settled
value is refused by name instead of being wrapped in a wait that never
happened. The display of a `String` payload prints the host's quotes
(`Err('...')`); the test asserts the shape and the message, not the quote
style, because that spelling is pre-existing lane behaviour and not this
helper's promise.

**Debug flags without a map are honest.** `--break-on-panic`, `--trace-calls`,
`--watch-locals`, `--profile`, `--record` and `--replay` run over the Python
trace hook. The banner still says the namespace carries no source lines unless
a map is supplied, and every line event falls back to the generated line
rather than inventing a `.poly` line. `api/source_map.py` defines the shape;
emitting it from a backend is what 147 still needs.

**Source lines are stamped, not guessed.** `_apply_source_lines` in the python
lane walks the generated module and sets each declaration's line to the
`.poly` line it came from; nested statements inherit that line because the
language has no per-statement map. The translator keeps the same data as a
`SourceMap`, `PythonBackend` exposes it as `last_source_map`, and the debugger
reads it. A stop in `main` at line 5 now says line 5, and a runtime failure at
line 4 says line 4. Two edges mattered: a node that already carried
`end_lineno` had to move both ends (a start past its end is rejected by
`compile()`), and a nested definition with its own source line keeps it, so a
method is not attributed to its class. Pinned by `tests/test_source_lines.py`.

**A native timer is a name, not a redesign.** The native reactor already had
`polyglot_sleep_ms`; the missing piece for an exported async function that
sleeps was the mapping from the language name. `sleep_ms(ms).await` now emits
`polyglot_sleep_ms(ms).await` and the awaited value is driven by the reactor.
`tests/test_native_async_timer.py` builds one such function with cargo and
awaits it from Python. The drivers around it (`block_on`, `spawn`, `select!`)
still need a plain-Rust future: a native `async fn` hands back `PyResult<PyFuture>`
at the Python boundary, and a wrapper is not something Rust code can await with
a value type. That redesign is still open, so row 23 stays.

**Remaining rows.** Fourteen: 23, 129 (rename half), 130 (rename half), 147,
172, 174, 175 (native), 177, 195, 229 (native), 242, 243, 245, fuzz-1. Each
needs a representation the tree does not have (a Rust future, a rename-based
splice, a process protocol, a rasteriser, deref coercion at a call site, a
suspension frame, width-aware arithmetic). The table says which.

**Remaining rows.** Twelve: 23, 147, 172, 174, 175 (native), 177, 195, 229
(native), 242, 243, 245, fuzz-1. Each needs a representation the tree does not
have (a Rust future, a process protocol, a rasteriser, deref coercion at a
call site, a suspension frame, width-aware arithmetic). The table says which.

## A rename that had to agree with itself

The scope walk made `rename` in the language server possible, and the command
line was still stuck with a lexical `rename`: replace the token everywhere, be
careful, hope. The gap was never "how do I replace text" — it was "how do I know
the replacement was the one I meant".

So `refactor --rename --at` answers that question instead of asserting it. The
edits come from one binding's declaration extent and its use list, which is why
a same-spelling local in the next function is untouched and a `"x"` inside a
string is not even a candidate. Then the spliced text is parsed again and walked
again, and the *binding signature* — every binding as `(name, kind, use count)` —
has to equal the old signature with exactly one name swapped. Anything else and
nothing is written; the file does not get a half-applied edit to apologise for.

Two details are worth keeping:

- Applying edits right to left is not an optimisation, it is what keeps earlier
  offsets valid. Left to right, renaming `x` to `total` shifts every later
  offset by four and the second edit lands in the wrong place — the kind of bug
  that only shows up when a name appears twice, which is when a rename is used.
- Refusing a name that is already bound in that scope is not politeness. A
  rename onto `y` would not rename anything; it would shadow, and the program
  would compile and mean something else.

The old whole-file `rename` command stays, and it is not redundant: an `item`'s
uses include `Path` segments the scope walk does not read, so a scope-aware
rename of a function would silently miss `mod::fn`. Two commands, two honest
capabilities, and `--at` is the one that cannot rename the wrong `x`.

## The bool that printed as a number

Deep mode finally ran the zig lane, which is why it is slow, and while it was
there it compared C stdout: `c='1\n' python='true\n'`.

`println!("{}", true)` lowered to `printf("%d\n", true)`. The type was never in
doubt — the argument's `ty` is `bool` at the print site — the conversion table
simply had `%d` for it, and in C a `_Bool` promotes to `int` and prints as `1`.
Every other display path already spelled the word: a bool inside a struct's
`{:?}` printed `true`, so the language was already consistent and only this one
call site was not.

The fix is `%s` over `((value) ? "true" : "false")`, chosen because it keeps the
format string and the argument in the same order and needs no buffer. What made
it a bug rather than a preference is that the reference and the lane disagreed
about what the *same program prints* — the one claim the differential fuzzer
exists to test, and the reason a 12 000-case deep run is worth 12 000 explore
cases.

<!-- BUG: c99-bool-prints-as-a-number -->
- Area: c99 lane (`compiler/lowering/codegen/c99_lane.py`, `conversion` and `printf_value`)
- Symptom: `println!("{}", true)` printed `1` from the C lane while the reference printed `true`; `println!("{} {}", true, false)` printed `1 0`
- Root: the conversion table answered `%d` for `bool`, so a `_Bool` promoted to `int` and `printf` wrote the number; every other display path (struct `{:?}`, the python lane) already spelled `true`/`false`
- Fixed: true
- Fix-commit: 96547a9
- Note-section: The bool that printed as a number
- Gen-template: none
- Template-note: the shape is `println!("{}", <bool>)`; `test_a_bool_prints_as_a_word_on_the_c_lane` in `tests/test_lane_units.py` compiles and runs the C, so the test fails if the conversion regresses
<!-- END BUG -->

## The statement after the break

A 24-case probe finally built real Zig — `tools/zig_probe.py` pays the seconds
per case that a fuzz sweep cannot — and the first build it attempted died with
`main.zig:267:105 error: unreachable code`. The emitted Zig looked like this:

```zig
it = _blk2: { if ((v > 2)) { break :_blk2 null; } else { break :_blk2 (v + 1); } unreachable; };
```

Both arms break the labelled block, so the `unreachable;` after them can never be
reached — and Zig treats dead code as an error rather than a warning. The net
was there for a reason (a value block whose arms *can* fall out would otherwise
be a `void` where an `i64` was promised), so the fix is not to delete it but to
pay for it only where a path can fall out: an `else` arm, a catch-all prong, or
a body whose last emitted statement is already a `break :label` turns it off.

Two things generalise. A safety net that is emitted unconditionally becomes
dead code the moment the case it guards for is impossible, and the checker for
"impossible" is usually sitting right next to the emitter — here, a two-line
scan of the block's own last line. And a lane that has never been compiled is
not a lane that compiles: `zig: ok 632` in a fuzz report means the lowering
returned a string, nothing more.

The same probe found the other half of the same story. A program with
`let x = 1;` outside and `let x = x + 1;` inside an `if` built nothing:
`error: local constant 'x' shadows local constant from outer scope`. Zig has no
shadowing at all, while the reference language allows it, so the lane cannot
represent that program without renaming — and a rename has to rewrite every
reference in the scope, which needs a scope-aware renamer the lane does not
have. It now refuses with that reason. `zig_refused` is the honest bucket for a
construct the lane does not lower; a build error is not.

<!-- BUG: zig-dead-unreachable-after-break -->
- Area: zig lane (`compiler/lowering/codegen/zig_lane.py`, `block_value`, `expr_if`, `expr_iflet`, the switch and if-ladder value forms)
- Symptom: `zig build-exe` failed with `error: unreachable code` for any value block whose arms all broke the label, e.g. `let v = if c { 1 } else { 2 };` inside a `while let` loop (corpus case 7, `value_loops`)
- Root: every value form appended `unreachable;` after the arms unconditionally, so a block that cannot fall through got a dead statement; Zig rejects dead code as an error
- Fixed: true
- Fix-commit: 99b38bc
- Note-section: The statement after the break
- Gen-template: none
- Template-note: `tests/test_zig_dead_net.py` pins all three shapes — an exhaustive value `if` and a catch-all `match` carry no net, a ladder without a catch-all keeps it, and no net ever follows a `break :label`
<!-- END BUG -->

<!-- BUG: zig-refuses-shadowing -->
- Area: zig lane (`compiler/lowering/codegen/zig_lane.py`, `stmt_let` and `block_stmts`)
- Symptom: `zig build-exe` failed with `error: local constant 'x' shadows local constant from outer scope` on a program the reference runs fine (corpus case 9, `nested_blocks`)
- Root: the language allows shadowing and Zig forbids it; the lane emitted the source name directly, and renaming would require rewriting every reference in the scope
- Fixed: true
- Fix-commit: 99b38bc
- Note-section: The statement after the break
- Gen-template: none
- Template-note: `tests/test_zig_shadowing.py` asserts a nested re-declaration is refused with a reason while two sibling blocks may still reuse a name
<!-- END BUG -->

## Three native failures a slow run carries

The slow lane is the only place the native (cargo + pyo3) backend is exercised,
so it is also the only place its gaps surface. A full `-m slow` run on this VM
ends with three failures, none of them related to the Zig work in the entry
above, and all three reproduce at `9e704ca` in a worktree, so they are recorded
here open rather than fixed in passing:

- `test_cross_backend_parity[language_edges]` — the example declares
  `fn inc(r: &mut i64)`, and the emitted `#[pyfunction] fn inc(mut r: &mut i64)`
  is not something pyo3 can extract: `&mut i64` is not a `PyFunctionArgument`.
  A `&mut` to a scalar has no Python-side referent, so the boundary has to take
  the scalar by value, make a local, and copy it back — which is a decision
  about *semantics* (does the caller see the mutation?) before it is codegen.
- `test_cross_backend_parity[yield_demo]` — the example returns
  `Iterator<i64>`, which the Rust codegen prints verbatim, and a bare trait is
  not a type (`E0782`, needs `dyn` or `impl`). Generating a real Rust iterator
  from a `yield` body is a generator transform the native backend does not have.
- `test_audit_bugs_8::test_result_err_in_unannotated_scope[source2-block-native]`
  — `{ if true { Err("block") } else { Ok("ok") } }` reaches rustc with two
  `Result` types that never unify (`E0308`), so the native lane does not infer a
  common `Result<String, String>` for an unannotated block.

Every one of them is the same shape: a construct the Python lane answers
exactly and the native lane has no representation for. That is what the slow
lane is for; turning them into refusals at the backend would turn three red
tests into three green ones without making a single program run.

<!-- BUG: native-boundary-gaps -->
- Area: native backend (`backends/rust/codegen.py` signatures, `boundary.py`, generator support)
- Symptom: `pytest -m slow` ends with three failures — `&mut i64` at the pyo3 boundary, a bare `Iterator<i64>` return type, and two `Result` arms that do not unify
- Root: no `&mut`-to-scalar boundary rule, no generator transform, no `Result` unification for unannotated blocks
- Fixed: false
- Note-section: Three native failures a slow run carries
- Gen-template: none
- Template-note: the three named tests are the cases; a fix should turn exactly those green and leave the rest of the slow lane untouched
<!-- END BUG -->

## What a 30-item audit of `std:gui` turned up

`stdlib/gui.poly` is 2 400 lines of raster, bitmap-font and widget code with no
dependencies, which makes it a good place for an audit to find real defects
rather than style: it has its own arithmetic, its own string handling and its
own geometry, and nothing upstream catches a mistake in any of them.

Four of the thirty items were bugs. Three of them are arithmetic:

- A glyph row is one `i64`, drawn from bit `stride - 1` with
  `stride = gui_ceil8(width)`. Width 57 already pads to 64, so the leftmost
  pixel lands on bit 63 and `gui_pow2(63)` overflows. The loaders capped width
  at 63 — every width from 57 to 63 walked straight into it. The real limit is
  56, and the reason is now in `gui_glyph_width_limit()`.
- `backspace` counted bytes with `text.len()` and stripped characters with
  `chars()`, so the two disagreed the moment the box held anything above
  U+007F. The box is ASCII-only by construction (`insert_char` takes 32..126),
  so the fix was to hold that invariant at the other entrance —
  `set_text_value` — and drop the last *byte*.
- `Rect::inset`/`pad` built the struct directly and skipped the clamp in
  `Rect::new`, so insetting past the edge gave a negative width and a `right()`
  to the left of `x`. Anything that then intersected it got a rect that looked
  non-empty to `intersection`'s max/min pair.

The fourth was a metric: `Image::draw_text` advanced `8 * s + 2 * s` per line
while `Image::text_height` reserved `10 * s`, two literals that happened to
agree. They now share `gui_builtin_line_height()`.

Two things surfaced while fixing it that are *not* gui problems, and are
recorded below rather than worked around silently.

<!-- BUG: gui-glyph-row-overflow -->
- Area: `stdlib/gui.poly` (`gui_fnt_from_text`, `gui_xbm_from_map`, `gui_bdf_from_text`, `Font::draw_line`)
- Symptom: a font with a glyph 57–63 px wide loaded happily and then drew garbage or panicked; `gui_pow2(63)` is one past `i64::MAX`
- Root: the width cap was `63`, but the cap that matters is the *stride*: `ceil8(57) == 64`, and the draw loop starts at bit `stride - 1`
- Fixed: true
- Fix-commit: c4a8bbf
- Note-section: What a 30-item audit of `std:gui` turned up
- Gen-template: none
- Template-note: `test_a_glyph_row_wider_than_56_pixels_is_refused` walks 55, 56, 57 and 64 through all three loaders and asserts the message says 56
<!-- END BUG -->

<!-- BUG: numeric-to-char-only-in-methods -->
- Area: `compiler/types/inference.py` (`infer_cast_type`) and wherever method bodies are checked
- Symptom: `let ch = (code as u8) as char;` is accepted inside an `impl` method and rejected as `error[E003]: cannot cast u8 to char` in a free function; `self.s as i64` where `s: String` passes `polyglot check` inside a method
- Root: `infer_cast_type` has a `char -> numeric` branch and no `numeric -> char` one, and method bodies are not run through cast validation at all, so the two paths disagree about the same expression
- Fixed: false
- Note-section: What a 30-item audit of `std:gui` turned up
- Gen-template: none
- Template-note: the gui module spells the cast out inside each method, which is the form that works today; a fix should make the free-function helper compile and should reject the `String as i64` method cast
<!-- END BUG -->

<!-- BUG: method-call-on-struct-temporary -->
- Area: Python lane (`backends/python/translator.py`), call receiver lowering
- Symptom: `Rect::new(4, 4, 2, 2).inset(8)` raises `TypeError: object of type 'Rect' has no len()` at runtime; binding the constructor to a local first works
- Root: a method call whose receiver is a struct constructor is lowered as if the constructor's arguments were a collection
- Fixed: false
- Note-section: What a 30-item audit of `std:gui` turned up
- Gen-template: none
- Template-note: `test_insetting_past_the_edge_gives_an_empty_rect` binds the constructor to a local with a comment-free `let`, so it covers the clamp and not this
<!-- END BUG -->

## What a collections audit got right and wrong

`stdlib/collections.poly` is the smallest of the stdlib modules and the one most
likely to be audited by a model, because five containers in 340 lines look
tractable. An audit arrived with one "compilation-level problem" and a list of
nits. The compilation-level problem did not exist, and two of the nits could not
be applied as written. What follows is the item-by-item result, because a
plausible audit is more dangerous than an obviously wrong one.

**The `HashMap` finding was wrong, and acting on it would have broken the
parser.** The audit said `dict_from_pairs` referenced an undefined type and
should be deleted or rewritten to return `Vec<(K, V)>`. `HashMap` is built in:
`_CONTAINER_ALIASES` in `compiler/core/parser.py` maps `Map` onto it, and
`docs/backends.md` lists it as supported on python and native. Worse, the parser
lowers `{k => v for … in …}` directly onto a call to `dict_from_pairs`, and
`compiler/analysis/monomorph.py` uses it as a generic seeding example. Deleting
the function deletes dictionary comprehensions. It stays, with a comment saying
what it is and pointing at `map_from_pairs` as the ordered, `Vec`-backed
counterpart.

That also corrected a belief of mine: the module does *not* need a dict literal.
`{"a" => 1}` is a parse error in this language — `_dict_comprehension_ahead`
sees the top-level `=>` and then demands `for`. Only the comprehension form
exists, and it always lands on `dict_from_pairs`.

**`pub` was the opposite case: not urgent, but right.** The audit said every
method lacked `pub` and was therefore unusable outside the module. Through
`include!("std:collections")` that is false, because the expansion is textual
and lands in one scope; a private method is callable. Through the module path
(`use polyglot::collections::Stack;`) the failure is `NotLowered`, from the
backend, before `pub` is consulted. So `pub` gates nothing observable today. It
is still correct to add: the other stdlib modules spell their surface `pub fn`,
and the module path is where the compiler is heading. Every method now has it,
and `test_every_container_method_is_pub` keeps it that way.

**Renaming `SetI64`/`MapI64` to `Set`/`Map` is impossible.** The audit read the
`I64` suffix as an inconsistency with `Stack` and `Queue`. Both names are
already taken: the parser's container aliases turn `Set` into `HashSet` and `Map`
into `HashMap` before the name ever resolves. The suffix is the reason those two
containers exist under a distinct name at all, so it stays, and the module
header now says so.

**The field names needed changing, but not to what the audit proposed.** It
called `map_keys`/`map_values` redundant and asked for `keys`/`values`. Those
collide with the accessor methods of the same name. The field wins in the Python
lane and the call becomes `TypeError: 'list' object is not callable` — at
runtime, with `check` silent, which is recorded as a bug below. `key_order` and
`value_order` say what the fields actually are (insertion order) and do not
collide.

**Two `insert`s that return different things are intentional.** `SetI64::insert`
returns whether the value was absent; `MapI64::insert` returns the previous
value. Both match their standard-library counterparts elsewhere, and each now
cross-references the other in a comment so the next reader does not "fix" one
into the other.

**`Counter` did have a real duplicate.** `add` and `add_many` were implemented
twice, in two separate `impl` blocks, and the two copies had to be kept in step
by hand. They are now one block, `add` delegates to `add_many(key, 1)`, and the
parallel-array invariant (`names` and `counts` are the same length, no duplicate
names, every write goes through `add_many` or `remove`) is stated once at the top.
`add_many` documented the case it had been silently permitting: a negative
amount, which makes the counter a multiset with possibly negative counts, and
`top_key` then returns the largest of them whatever its sign. `merge` takes its
argument by value and consumes it; changing the signature to `&Counter` works,
but is a breaking change to a published module for no behavioural gain, so the
comment says "consumed — clone first if you need it after".

**Complexity was undocumented and is now on every method.** Everything here is a
`Vec` scan: `O(n)` for `insert`/`get`/`contains`/`remove` on all four containers,
`O(1)` push for `Stack`, `O(n)` for `Queue::dequeue` because it shifts rather
than keeping a head index, `O(n)` copies for every `to_vec`. The module is for
short collections, and the header now says that instead of leaving the next
caller to measure it.

**Not done, and said instead of faked:** there is no iterator protocol for these
structs. The language has no way to implement `IntoIterator` for a user type
yet, so `for x in counter` cannot be spelled; `to_vec` returns a copy because
there is no way to lend out a `&Vec` from behind `&self`. Both are in comments
where a caller will look.

<!-- BUG: field-shadows-method -->
- Area: Python lane (`backends/python/translator.py`), member access; `check` accepts it
- Symptom: a struct with a field `keys` and a method `keys()` compiles and then `b.keys()` raises `TypeError: 'list' object is not callable`, because the field access wins over the method
- Root: member lookup is attribute lookup on the translated object; a field and a method share one namespace, and nothing rejects the collision at check time
- Fixed: false
- Note-section: What a collections audit got right and wrong
- Gen-template: none
- Template-note: `stdlib/collections.poly` avoids the collision by naming the fields `key_order`/`value_order`; a fix should diagnose it instead of leaving it to a runtime `TypeError`
<!-- END BUG -->

## A YAML module that did not lex, and the second rewrite

`stdlib/yaml.poly` arrived in `b4dde44` as "minimal YAML API surface (reference
lane, parser pending)". It never lexed: `Ok("\"\".to_string();` is a string
literal with no closing quote, so `polyglot check stdlib/yaml.poly` failed at
line 94 before any backend was reached. Nothing noticed, because nothing
referenced it — not `tests/test_stdlib.py`'s `MODULES`, not `docs/stdlib.md`,
not `prelude`, not one test. An unreferenced module is not covered by the suite
even when the suite is green.

A rewrite was drafted against that version and audited before merging. The audit
found the class of defect that only shows up when the draft is actually compiled:

- `bytes.pos()` — a method that does not exist in this language.
- `fn reject unsupported(what: &str) -> !` — an identifier with a space in it.
- `match chars.next() { ... }` nested inside another `match` arm, re-binding the
  outer variable, so the "unknown escape" message printed the wrong character.
- `Some(c) => ...` matched against an already-unwrapped `char`.
- `parse::<i64>()` and `map_err`, neither of which the language has.
- A dead `trimmed == ""` branch, and a `check_tab_indent` that no caller ever
  invoked — tab indentation was documented as refused and never checked.
- `&str` parameters, while every other stdlib module passes `String` by value.

The draft also deleted the mapping and sequence branches while its header still
promised them, which is a regression dressed as a fix. So the rewrite here is
not that draft: the module was written again from the documented contract, and
everything in the header is something the code does.

What the module is now: `parse_map` returns `Vec<Entry>`, `parse_seq` returns
`Vec<String>`, `parse` returns canonical text, `lookup`/`has_key` answer per key,
`parse_scalar` normalises one value, `stringify_entries`/`stringify_seq` write it
back. It refuses, with the line number, everything it does not read: indentation,
tabs, nested blocks, flow collections, anchors, tags, block scalars, document
markers, unknown escapes, and integers outside `i64`. Integer canonicalisation is
done on the digit string rather than by arithmetic, so `-9223372036854775808`
reads and `9223372036854775808` is rejected without any overflow path.

Two things about the shape are compiler constraints, not taste. There is no
`Document` wrapper: `parse_map` returns a `Vec` because a method call on a struct
that came back through `Result` does not lower on the Python lane — `doc.len()`
became Python's `len(doc)` and `doc.is_empty()` died inside on `self.items.len()`.
And `Entry`'s fields are `key_text`/`value_text`, not `key`/`value`, because a
field and a method of the same name collide (see the bug below).

`tests/test_stdlib.py` now lists `yaml` in `MODULES` and runs a probe over a
document with comments, a duplicate key, `+007`, `~`, an escaped string and a
single-quoted string, over a sequence, and over seven refusal cases.

<!-- BUG: struct-method-on-result-payload -->
- Area: Python lane (`backends/python/translator.py`), method dispatch on a struct value that came out of `Result`/`Option`
- Symptom: `let doc = parse_map(text)?; doc.len()` raises `TypeError: object of type 'Document' has no len()` — the call is emitted as Python's `len(doc)`; `doc.is_empty()`, whose body is `self.items.len() == 0`, fails the same way inside the method
- Root: the receiver's struct type is not tracked through `?`/`unwrap`/`match`-binding, so a method named like a builtin (`len`) is lowered to the builtin, and `self` inside the method is not typed either
- Fixed: false
- Note-section: A YAML module that did not lex, and the second rewrite
- Gen-template: none
- Template-note: `stdlib/yaml.poly` avoids the problem by returning `Vec<Entry>` and using free functions (`lookup`, `has_key`, `stringify_entries`); `tests/test_stdlib.py::test_yaml_parses_flat_documents` would start failing if the wrapper came back, which is the signal that the lane was fixed
<!-- END BUG -->

## An LLM client the language can call, and the four things that blocked it

`std:llm` is the chat-completion protocol layer: it renders an
OpenAI-compatible request body, reads the reply, and reports a typed failure. It
opens no socket. The transport is a parameter —
`send: fn(String) -> Result<String, String>` — because the four lanes share only
`__fs_*` and `__time_*` as host seams, and a module that called a network
primitive directly would need one new seam per lane and could not be tested
without a live endpoint. A caller with an HTTP client passes a closure over it, a
test passes a literal, a lane with no network passes one that returns `Err`. The
module cannot tell the difference, so the lanes agree by construction rather than
by four parallel implementations that drift.

`LlmError` has three variants and they mean three different things:
`Transport(String)` when `send` itself failed, `BadResponse(String)` when the
body arrived but did not parse or carried an error object, `BadRequest(String)`
when the request was refused before `send` was called — an empty message list,
for instance, so a caller cannot spend a request the endpoint would reject.

`LlmResponse::truncated()` is the reason `finish_reason` is kept rather than
dropped at parse time: a reply that stopped at the token limit is
indistinguishable from a complete one if the caller only reads `text()`.

Writing it surfaced four defects, three of them in the compiler:

<!-- BUG: zig-char-literal-not-escaped -->
- Area: Zig backend (`zig/backend.py`), `LitChar` emission
- Symptom: any character literal reaching Zig was written as `'<value>'`, so `'\\'` came out as `'\'` and Zig rejected the unit with "character literal contains invalid byte"
- Root: the emitter spliced the literal's value into quotes without applying Zig's escape table, while the string-literal path already escaped
- Fixed: true
- Fix: `_CHAR_ESCAPES` plus `_quote_char()` mirror the string escaper for the five characters Zig spells differently (`\\`, `'`, `\n`, `\r`, `\t`) and emit `\xNN` for other bytes; `tests/test_zig_char_literal.py` pins each case without needing a Zig toolchain
- Fix-commit: 95bc5c2
- Note-section: An LLM client the language can call, and the four things that blocked it
- Gen-template: none
- Template-note: the five escaped characters and one non-printable byte are pinned by `tests/test_zig_char_literal.py`; a generated case would need a Zig toolchain, which the gate does not assume
<!-- END BUG -->

<!-- BUG: zig-has-no-chars-lowering -->
- Area: Zig backend (`zig/backend.py`), `String::chars()`
- Symptom: `text.chars()` is emitted verbatim into the generated Zig, so the unit fails with "no field or member function named 'chars' in '[]const u8'" — `std:llm` cannot build on this lane, although it runs on the reference lane
- Root: the Zig string is `[]const u8` and the backend has no char-view lowering (neither a struct that indexes codepoints nor a rewrite of the consuming loop); `str_utils.poly` avoids the method, so nothing caught it
- Fixed: false
- Note-section: An LLM client the language can call, and the four things that blocked it
- Gen-template: none
- Template-note: recorded as `zig-1` in `docs/skipped-items.md`; the module header states the lane status instead of implying parity, and `stdlib/llm.poly` starts building on Zig the moment `.chars()` lowers
<!-- END BUG -->

<!-- BUG: string-push-char-unknown-method -->
- Area: Python lane (`backends/python/translator.py`), `String::push`
- Symptom: `let mut s = String::new(); s.push('x');` fails at run time with `unknown method or field on this value`, with or without an explicit `: String` annotation, whether the argument is a literal or an indexed character, and whether the result is printed or returned
- Root: `String` is Python `str`, which has no `push`; the method table lists `push` for `Vec` only and method resolution does not redirect it for `String`
- Fixed: false
- Note-section: An LLM client the language can call, and the four things that blocked it
- Gen-template: none
- Template-note: `stdlib/llm.poly` accumulates with `format!("{}{}", out, ch)` instead, which every lane lowers; `stdlib/yaml.poly` reaches the same shape from the other side — its `unquote` no longer pushes characters, which is why a quoted scalar parses even though `String::push` is broken
<!-- END BUG -->

The fourth was a design rule rather than a defect: a struct field and a method of
the same name share one namespace on the Python lane (see
`field-shadows-method`), so `LlmResponse` carries `body_text`, `model_name`,
`reason_text`, `prompt_count`, `completion_count` and `raw_body` behind the
getters `text()`, `model()`, `finish_reason()`, `prompt_tokens()`,
`completion_tokens()` and `raw()`.

`tests/test_stdlib_llm.py` runs real Polyglot programs and checks the request
body with `json.loads` rather than by substring, so a field that is rendered
wrong cannot pass: omitted fields stay omitted, `temperature` is rendered at
milli precision (including `1.005`, which a float formatter would print as
`1.0049999999999999`), quotes and newlines survive a round trip, and a reply with
`finish_reason: "length"` is the only one reported as truncated.

## An HTTP layer with no socket, and three name-resolution surprises

`std:http` is the request/response shape a caller builds and classifies, with the
transport as a parameter for the same reason `std:llm` has one: the lanes share
`__fs_*` and `__time_*` and nothing else. What is new is the error contract and
the retry policy, because those are the two things a hand-written request gets
wrong every time.

The contract splits along the line between "the caller can fix this" and "the
network can". `InvalidUrl` and `InvalidRequest` are decided by `validate` before
a transport is called, so a malformed request never spends an attempt;
`Transport` and `Timeout` are the two failures a second attempt may outlive;
`BadResponse` covers a status no server may send (outside 100..=599);
`UnsupportedBackend` says the lane has no transport rather than pretending the
request failed. `is_retryable_status` is 429 and 5xx and nothing else — 408 is a
client error whose retry is the client's decision, not this module's.

Credentials were a design constraint rather than an afterthought: `redacted_url`
strips the query string (`?api_key=…` is the usual accident), and
`describe_request` prints method, redacted url, timeout, header count and body
size — no header value at all, so a new sensitive header cannot leak by not
being on a list.

`std:llm` now sits on top of it: `chat_request` builds the POST, `chat_over_http`
sends it and maps `HttpError` onto `LlmError` with the split above, and the old
`chat(config, messages, send)` with a bare String transport stays for callers who
already have one.

Three surprises, all in name resolution:

<!-- BUG: parameter-loses-to-included-function -->
- Area: Type checker, name resolution for a parameter that shares a name with a function from `include!`
- Symptom: `fn run(send: fn(String) -> String)` plus `include!("std:http")` (which declares `pub fn send`) reports `expected HttpRequest, found String` at the call `send(body)` — the module function wins over the parameter
- Root: included items are merged into the program scope before the function body is resolved, and the parameter binding is not allowed to shadow them; two same-file functions do shadow correctly (`fn send(x: i64)` plus a `send` parameter resolves to the parameter), so the merge is what changes the outcome
- Fixed: false
- Note-section: An HTTP layer with no socket, and three name-resolution surprises
- Gen-template: none
- Template-note: `stdlib/llm.poly` named its transport parameter `transport` rather than `send`; a caller's own parameter named after an included function would hit the same wall
<!-- END BUG -->

<!-- BUG: included-name-collision-silent -->
- Area: Include expansion, two modules exporting the same top-level name
- Symptom: with `std:llm` and `std:http` both included, both declare `pub fn describe`, and one silently wins — a call still type-checks against the surviving signature and the other becomes unreachable, with no duplicate-definition error
- Root: the expander merges items by name; nothing compares signatures or refuses a redefinition across modules
- Fixed: false
- Note-section: An HTTP layer with no socket, and three name-resolution surprises
- Gen-template: none
- Template-note: `std:http` calls its own rendering `describe_error` so the two modules can be included together; `tests/test_stdlib_http.py` and `tests/test_stdlib_llm.py` each pin their own name
<!-- END BUG -->

<!-- BUG: closure-body-with-statements -->
- Area: Python backend, closure bodies longer than one expression
- Symptom: a closure whose body holds `let` or `if` is refused at run time with "a closure body with statements is not supported on the Python backend; name the body as a function"
- Root: the closure lowering emits a single Python expression, so any statement in the body has nowhere to go
- Fixed: false
- Note-section: An HTTP layer with no socket, and three name-resolution surprises
- Gen-template: none
- Template-note: both new test files put a branching transport in a top-level `fn` and pass it by name; the refusal is clean (no partial output) but it does mean a transport that inspects the request cannot be written inline
<!-- END BUG -->

## The transport under HTTP, and two rules the language would not bend

`std:http` had a contract and no socket; `stdlib/http_urllib.poly` is the socket,
on the reference lane only. It is deliberately the smallest module in the library
— validate, call one seam, decode a reply — because everything that can be
decided without a network already lives in `std:http`.

The seam is `__http_send(method, url, headers, body, timeout_ms)` and its payload
is text, not JSON, which is the one design decision worth defending. JSON was the
obvious envelope until `stdlib/json.poly` turned out to be a stub whose `parse`
returns `Err("json parser not implemented")`; a transport that cannot decode its
own reply is not a transport. The text envelope — a status line, `name: value`
lines, one blank line, then the body verbatim — costs about sixty lines of
scanning and has one property JSON would not give for free: the body is not
inspected, so a blank line inside a plain-text body, an empty body and a body
that happens to look like a status line all survive unchanged.

Two policy decisions sit in the transport rather than the caller, because a
caller that gets them wrong gets them wrong silently: a redirect is returned, not
followed (a 3xx comes back with its `Location`, so no chain can loop inside the
library), and a non-2xx status is a response, not an error (a 404 is `Ok` with
status 404 and its body). Only the failure to get any reply is an `Err`, and
`timeout` is the one reason string the seam spells exactly, so it can become
`HttpError::Timeout` instead of a `Transport` whose message happens to mention
time.

Two rules of the language refused to bend on the way:

<!-- BUG: included-module-shadows-call-site-arity -->
- Area: Include expansion, a module that redefines a function `include!` already brought in
- Symptom: `stdlib/http_urllib.poly` first exported `pub fn send(request)`, and `include!("std:http_urllib")` then failed inside `http.poly`'s own body with `error[E003]: send expects 1 argument, got 2` — the nine hundred lines below the include compiled against the shadowing one-argument `send`
- Root: the expander merges top-level names, so the last definition of a name wins for the whole program, including for the module that defined it first; there is no duplicate-definition diagnostic, so the failure surfaces as an arity error in a file the author did not touch
- Fixed: false
- Note-section: The transport under HTTP, and two rules the language would not bend
- Gen-template: none
- Template-note: the public names in `http_urllib` are `send_request`, `transport` and `send_request_with_retry` rather than `send` and `send_with_retry`, purely so they cannot collide with `std:http`; `tests/test_stdlib_http_urllib.py::test_no_top_level_name_shadows_std_http` fails if a future name brings the collision back
<!-- END BUG -->

<!-- BUG: unary-tail-disables-return -->
- Area: Parser, function body whose final expression is a unary-minus literal
- Symptom: `fn d(c: String) -> i64 { if c == "7" { return 7; } -1 }` is refused with `error[E003]: return cannot appear in a block expression`; the same body with `0 - 1` as the tail compiles and returns `-1`
- Root: a trailing `-1` is parsed as a unary expression statement, which makes the block a value block, and a value block rejects `return`; `0 - 1` is a binary expression and takes the ordinary statement path, so the body stays a statement block
- Fixed: false
- Note-section: The transport under HTTP, and two rules the language would not bend
- Gen-template: none
- Template-note: `hu_digit` in `stdlib/http_urllib.poly` ends with `0 - 1`; any stdlib function that returns early and ends in a negative literal needs the same spelling
<!-- END BUG -->

The pattern in both is the same as the chapter before it: the language's
composition rules — include merging, and what makes a block a value — are older
and stronger than any single module's naming or formatting preference, so the
module bends first and the rule gets written down.

## The same request, with nothing borrowed

`http_urllib` hands the url to a client the host already has. `http_socket` does
not: it splits the url, writes the request line, writes the headers, reads the
reply and parses the status line and headers itself, and the host is asked for
one thing — open a connection, write these bytes, read until the peer hangs up.

The seam is therefore `__tcp_exchange(host, port, request, timeout_ms)`, which
knows nothing about HTTP. The interesting consequence is not the seam, it is
that `Connection: close` becomes a correctness requirement rather than a
politeness: if EOF is the end of the message, the server has to close, and if it
does not, the read never finishes. That single decision then forces the one
refusal in the module — `Transfer-Encoding: chunked` cannot be framed by EOF, so
it comes back as a `BadResponse` whose message says so, rather than as a body
with chunk sizes left in it. A loud refusal is cheap; a silently wrong body is
not.

Two smaller decisions worth writing down. An explicit default port is dropped
from `Host:` (`example.com`, not `example.com:80`), because that is what every
client does and a server that compares the header byte-for-byte would reject the
longer form. And `Host`/`Connection`/`Content-Length` are the module's to write,
so a caller header with one of those names is filtered out instead of producing
a duplicate `Host` — a duplicate is a protocol error, and filtering is what
keeps the caller from being able to create one.

The scope is small on purpose, and every edge is named rather than half-done:
`https` is refused instead of downgraded, `POST` is refused by name instead of
sent without `Content-Length`, redirects come back as responses instead of being
followed, and the authority is split on the last colon with no IPv6 bracket
support. Writing the module also made one gap plain: the standard library has no
`contains`, no case-conversion and no `char` to `int`, so the module carries its
own `hs_upper` (via the alphabet, not a 26-arm chain) and its own digit table.
That is the price of doing the protocol in the language rather than in the host,
and it is the point.

## An enum the program declared, as the error of `Result`

The three HTTP modules all return `Result<T, HttpError>`, and `HttpError` is an
enum the module declares. That is ordinary on the reference lane, where a
fallible call is a Python call that raises. On the native lane it did not
compile at all, and the error was not about sockets: `the trait bound
HttpError: PyErrArguments is not satisfied`.

The cause was a single design decision, made early and never revisited: a
fallible function boundary is `PyResult<T>`, so `Err(value)` became
`PyRuntimeError::new_err(value)`. `new_err` wants `PyErrArguments`, which a
`String` satisfies and a generated enum does not — not even `Debug`, since a
payload enum is emitted as a bare `enum Name { .. }` with no derives at all.

The first half of the fix is the obvious one: render the value. Each enum now
gets `__poly_<Name>_text(&E) -> String` — one arm per variant, `Variant` or
`Variant(payload)` — plus `impl From<E> for PyErr` and a `Debug` that forwards to
the same text, so `unwrap()` works and `{:?}` cannot disagree with the
diagnostic. A payload whose type has no `Display` renders as the bare variant
name: dropping information is better than printing a debug form nobody can rely
on.

Rendering alone was not enough, and the second half is the part worth recording.
`match transport(req) { Ok(r) => .., Err(e) => describe_error(e) }` is the shape
the module is built around, and the native lane lowered an `Err` arm to
`let e = __polyglot_err_text(&err)` — the error *as a message string*. That is a
real design choice, not an oversight: if `Result` always collapses to `PyErr`,
nothing but the message survives, so matching on a variant is impossible and
`describe_error(e)` cannot type-check. Rendering the enum would have made the
message nicer and left the module still uncompilable.

So a `Result<T, E>` whose `E` is a declared enum now stays a Rust
`std::result::Result<T, E>` inside the program:

- the body is emitted under `__polyglot_result_<name>`, and the exported name is
  a thin `#[pyfunction]` wrapper that calls it and applies `map_err(Into::into)`
  — the boundary is still `PyResult`, because a Python caller can only receive an
  exception;
- every call site is rewritten to the inner name, including a function used as a
  *value*, because `send(request, socket_transport)` passes a `fn` and the
  wrapper's `PyResult` return would not meet a `Result<.., HttpError>` parameter;
- an `Err` arm binds the variant itself, at the enum's type, whenever the matched
  expression is known to carry a typed error (a call to such a function, a
  binding from one, or `.clone()` of either). Everywhere else the old
  collapsed text form is kept unchanged;
- a function whose signature names a payload enum (by value, or inside a
  parameter) is not exported at all: that enum has no Python representation on
  this lane, so `describe_error(HttpError)` stays callable from Polyglot and
  unreachable from Python rather than being a `#[pyfunction]` that cannot
  compile;
- `?` on a host seam inside such a function is refused with a message rather than
  guessed: a seam fails with a `String`, and there is no implicit
  message-to-variant rule. The modules already match on the seam explicitly, so
  nothing had to move.

Two supporting changes came out of making the modules compile. A payload enum
now derives `Clone`, because `match outcome.clone()` is ordinary code and the
clone needs `Result<_, E>: Clone`. And `fn(A) -> B` in a type position lowers to
`fn(A) -> B` instead of `()`, which had been silently turning `transport`
parameters into unit.

The stdlib then had three latent type errors that no lane had ever caught,
because no lane had ever compiled it: `chars.len()` is a `usize`, and the
counters around it are `i64`. They are now counted once per function in the
counter's type. `http_urllib.send_request` also had a partial move — the body was
taken out of the request before `request_value.clone()` was read — which the
reference lane hides because a copy of a field is not a move there.

What this does not solve is `?` across two different error types. In
`stdlib/http_socket.poly` the seam is matched explicitly and each failure becomes
a named variant; a program that wrote `__tcp_exchange(..)?` inside a function
returning `Result<_, HttpError>` would be refused with that message rather than
silently flattened. That refusal is the honest position until the language has a
conversion rule.

## Five fuzzers behind one oracle, and three things that went wrong first

The campaign had one generator and one mutation set, so the set of programs it
can ever see is fixed. Five established fuzzers were added on top of the same
oracle — reference lane against Python lane — rather than as five new oracles,
because the oracle is the part that took months and is the part worth keeping.
Each writes through `fuzz_artifacts.write_case`, so a case found by libFuzzer
replays through `tools/fast_fuzz.py --replay` like one found in-house.

Three things went wrong before any of them worked, and all three are the same
kind of mistake: a harness that looks fine and quietly measures nothing.

**Atheris over program text measures the lexer.** libFuzzer mutates bytes; fed
as source, almost every input is a parse error, a parse error reaches no lane,
and the coverage signal that guides it is entirely inside the lexer. The first
run found nothing in twenty seconds and could not have found anything. The fix
is `decode_decisions`: the bytes pick a seed and then a sequence of mutations,
so every input that is generated at all parses and the signal is about
lowering. The cost is that it is no longer a fuzzer over the language's syntax
— Grammarinator covers that — and the benefit is that its corpus means
something.

**A second fuzzer re-reports the campaign's known drifts.** The first useful
Atheris input was the `defer` program, and it came back as a new bug:
`false_diag`/`exception`, which `tools/fuzz_allow.json` has carried since the
`defer` decision was made. Five backends that each ignore the allowlist is five
ways to train people to ignore the output. `allowed()` now implements the file
properly, including the shape that had never been exercised: `false_diag` maps
to a *list* of rules — one for `defer`, one for an `E014` the Python lane does
not check — and a rule may narrow itself by `codes` or `fingerprints`. A rule
with no constraint means the whole kind.

**An out-of-budget case hung the property suite for fifteen minutes.** A
mutated seed whose `while` never moves its counter is legal Polyglot, and the
suite had no bound, so pytest sat on it until an outer `timeout` killed the run
with an empty log — the worst possible failure: no output at all. `evaluate()`
now arms a five-second `SIGALRM` and returns a `hang`. It is deliberately *not*
a bug: `tools/fast_fuzz.py` already owns that verdict, with a verification
re-run on a quiet machine, and a second weaker verdict would be noise.

Two smaller ones. `hypofuzz` needed three separate corrections: `python -m
hypothesis` does not exist (the package has no `__main__`, so the failure reads
like a missing tool), pytest flags must go after `--`, and it refuses to start
unless the *loaded* profile has a database — so it runs with
`POLYGLOT_HYPOTHESIS_PROFILE=fuzz`. And it never exits on its own, which is the
point of a fuzzer, so `_run_bounded` kills the process group at the budget; the
first version waited on a pipe inherited by xdist workers and overran its
budget by three minutes.

Grammarinator needed a grammar that is honest about what it is: `program :
statement+`, no `while` (a generated loop is a hang per case), `NONZERO` as the
only divisor (`x / 0` panics, and two lanes panicking with different messages
is a false divergence), and `NUMBER` without leading zeros. It is used as a
seed factory, not an oracle: output is parsed, kept only if it parses, and
written into `build/fuzz/harvested/` where the campaign already looks.

## A field and a method with the same name collide on the Python lane

`std:http_core` keeps its parser phase in a field named `phase` and needs to
report it, so the first version had both `phase: i64` and `fn phase(&self)`.
`check` accepted it; `run` failed with `non-default argument 'remaining' follows
default argument 'phase'`, a `TypeError` raised while the generated Python class
was being defined, with no source location. The method becomes an attribute of
the same name, so the field's dataclass entry inherits the method as its default
and every later field is left with a default following it. Renaming the method
(`current_phase`, `last_problem`) fixed it. The diagnostic is the real finding:
a name collision between a field and a method should be refused at `check` time
with a location, not surface later as a Python `TypeError` naming neither.

## Three traps found while wiring a socket to the new HTTP parser

**A `__name` written inside an `impl` is mangled by the Python lane.** The new
transport calls host seams (`__tcp_send`, `__tcp_recv`) and the first version
called them straight from `impl Connection` methods. `check` passed, and the
failure arrived at run time as `NameError: name '_Connection__tcp_send' is not
defined`: Python mangles any `__identifier` written inside a class body, and the
emitted call sits inside the generated class. `std:json_text` never hit this
because its one seam (`__chr`) is called from a module-level function. The
transport now goes through module-level wrappers (`tcp_send_raw` and friends).
The real fix is in the emitter: a host-helper call should be emitted as
`globals()["__tcp_send"](…)`, which no class body can mangle, and a `__`-prefixed
name should never be emitted verbatim into a class body.

**`handle` is a keyword.** `let handle = …` is refused, and since this note was
first written the refusal names the reason: `` `handle` is a reserved word and
cannot name a binding ``, with the line and column of the `let`.

**A qualified std module name only resolves for a directly-included module.**
`include!("std:http_client")` pulls in `std:http_connection`, whose functions are
callable bare, but `http_connection::reply_header(…)` from that program fails
with `unknown name`. The prefix is registered for the module the program
includes, not for its transitive includes. Fixed: the expander no longer
relabels a nested module's items with the includer's origin (see below).

## JSON text, the host bridge and the match-arm return that is still refused in a nested expression

`stdlib/json_text.poly` is a strict RFC 8259 reader and writer in the language,
kept beside the `stdlib/json.poly` stub rather than replacing it. Three things
had to be fixed before its tests passed. The `__chr` host seam was called inside
`Parser` methods, where Python mangles `__chr` to `_Parser__chr`; a top-level
`jt_chr` wrapper (the same rule `std:io` follows) keeps the seam out of the
class body. `as_i64` refused `-9223372036854775808` because the overflow check
used the positive bound for both signs; the negative bound is one larger and is
now reachable only as the last digit of a negative number. And `MAX_DEPTH` was
128, but the reference lane's recursive object parser uses several Python frames
per level and hit the host recursion limit before the refusal could run at 128
nested objects; it is now 64, so the refusal beats a stack overflow on both
nested arrays and nested objects.

Two limitations remain and are recorded in `docs/skipped-items.md` as `json-1`
and `ret-1`:

<!-- BUG: return-in-nested-value-match-arm -->
- Area: `compiler/types/framework.py`, `backends/python/translator.py` (`_translate_match_expr`, `_block_valued`)
- Symptom: `return` inside a `match` arm works in a tail `match`, a `let` initialiser, a `return` value and a statement, but a `match` in a nested value expression such as `g(match n { 0 => { return 1; } _ => { return 0; } })` is refused with `error[E003]: return cannot appear in a block expression`
- Root: `translate_expr` lowers a value-position `match` to a Python lambda, and `_translate_block_expr` cannot put a `return` inside an expression; only the `let`, tail and `return` paths hoist the `match` to statements
- Fixed: false
- Note-section: JSON text, the host bridge and the match-arm return that is still refused in a nested expression
- Gen-template: none
- Template-note: the reference-lane regression tests in `tests/test_block_valued_branches.py` pin the hoisted forms; a generated case cannot cover the remaining nested-expression shape until the translator hoists every value-position match
<!-- END BUG -->

<!-- BUG: json-host-bridge-shadows-stdlib -->
- Area: `backends/python/translator.py` call lowering and `stdlib/json.poly`
- Symptom: `json::parse(..)` and `json::stringify(..)` run Python's `json` module, so edits to `stdlib/json.poly` are never used by `json::` calls
- Root: call lowering rewrites `json::parse`/`json::stringify` (and `JSON::`) directly to `_json_parse`/`_json_encode` before any bundled module is resolved; `stdlib/json.poly` remains a stub that `json::` never reaches
- Fixed: false
- Note-section: JSON text, the host bridge and the match-arm return that is still refused in a nested expression
- Gen-template: none
- Template-note: `tests/test_tier3_batch_d.py` pins the host bridge's own accessor behaviour; proving which implementation a call resolved to needs an inspection of the lowering path, not a generated program
<!-- END BUG -->
## The mangling fix, and two smaller ones it uncovered

The transport's seams are now looked up by name: a call to a helper in
`_FS_HELPERS` is emitted as `globals()["__tcp_send"](…)` rather than
`__tcp_send(…)`. Python mangles an identifier with two leading underscores when
it is written inside a class body, so the previous emission became
`self._Connection__tcp_send` inside a generated method and failed with a
`NameError` at run time — after `check` had passed. `stdlib/http_connection.poly`
now calls its seams straight from `impl Connection` methods, which is the
regression test that the fix holds.

`include!` no longer relabels a nested module's items. Loading
`std:http_client` pulls in `std:http_connection`; the expander used to overwrite
every spliced item's origin with the includer's, so `http_connection::reply_header`
resolved to nothing for a program that only included the client. Direct items
still take the includer's origin — that is what textual splicing means — but an
item whose recorded origin is the included file's *own* path keeps its own.

A reserved word used as a binding is now refused where it is written:
`let handle = 1;` reports `` `handle` is a reserved word and cannot name a binding ``
with a line and a column. It previously parsed as a pattern-less `let`, bound
nothing, and failed much later as an unknown name with no location. The pattern
reader checks the token's text against `KEYWORDS` before treating it as a
binding, so the failure lands at the `let` and not at the first use.

## Selenium, and five things writing it found

`std:selenium` drives a browser through ten seams, and the module is thin enough
that the language holes showed up one per function.

A three-segment path does not resolve: `selenium::BrowserConfig::new(...)` is
`unknown name`, while `LlmConfig::new(...)` inside the module works because
`include!` merges the item. So the module exposes `config(kind)` and
`open_with_config`, and a caller never writes three segments.

A field and a method may not share a name: `Element { selector }` plus
`fn selector()` returned the string and then said `'str' object is not callable`
when it was called. The method is `css_selector`; the earlier note about a
`gui` field shadowing its method was the same trap.

`String` has no `push`: `let mut out = String::new(); out.push(c)` lowers `push`
to a str method call and dies with `'str' object has no attribute 'push'`.
Building a string means `out = out + piece`, which is what the rest of the
library does. `sl_slice` was rewritten that way.

`defer` is lexed and parsed but no lane lowers it: `defer browser.close_browser()`
is `unsupported statement DeferStmt`, while SPEC 8.12.24 already leans on
`defer name.deinit()`. Recorded as `defer-1`; the module tells callers to close
explicitly and makes a second close succeed.

`Ok(1,)` and `Err(msg,)` were parse errors — `expected RPAREN, got COMMA` — while
an ordinary call accepts a trailing comma, because the three constructors are a
special case in the primary parser. Fixed there, with a test in
`tests/test_frontend_parsing.py`.

One more, not fixed: passing a `String` where a `Result<T, E>` is declared is not
diagnosed at check time. It reaches the host and dies as
`int() argument must be a string, a bytes-like object or a real number, not
'NoneType'`, which names neither the argument nor the function.

The batch lookup (`query_all_css`) brought no new language hole, but it did force
one semantic choice. `presence_of_all_elements_located` waits for the *first*
match, not for the list to stop growing, so the result is a snapshot: a table
that appends rows while the call runs yields only the rows present at that
moment. And a batch that matches nothing returns `Err("timeout: …")` rather than
an empty vector — a caller looping over the result cannot otherwise tell "the
page has none of these" from "none appeared in time". Both rules are in
`docs/stdlib.md`, and `tests/test_stdlib_selenium.py` pins them (ten cases,
including that the empty case is an error rather than a length of zero).

Two refinements on top of that, both driven by the same rule — never let a
result mean two things:

- `query_all_css_or_empty` exists because a page that legitimately has zero rows
  is not an error, while a call that *failed* is. It swallows the zero-match
  `timeout` and nothing else, so the empty vector it returns can only mean "the
  page was read and nothing matched".
- `element.query_all_css` is a separate seam (`__selenium_query_all_css_in`)
  rather than a filter over the page-wide result: a page with two tables would
  otherwise hand back rows from the wrong one, and only an element-scoped search
  can say which container a row belongs to. The wait there polls the element
  (`find_elements(...) or False`), and a container the page re-rendered under us
  is `detached`, not `element` — the caller has to look the container up again.

`Element` therefore carries the timeout it was found under, so a nested lookup
inherits the browser's timeout instead of inventing a third default.

v0.3 finished the verbs a real scrape needs — `get_title`, `execute_js`,
`scroll_to`, `wait_page_ready`, and on the element `get_attribute`, `clear`,
`scroll_into_view`. Seven seams, eighteen in all. Three things worth keeping:

`execute_js` returns text, not a value. The language has no `Any`, so a script
result is a string as-is, `null` as `""`, and anything else as JSON for
`std:json_text`. Arguments go in as strings: a selector or a cookie name is what
a script needs, and no DOM node crosses into a script because no seam type could
carry one back out.

`get_attribute` says `element` for an absent attribute rather than returning
`""`. "The element has no `href`" and "the `href` is empty" are different
answers, and a caller that cannot tell them apart writes a link with no target.

`scroll_into_view` centers instead of scrolling to the top edge: a sticky header
covers the top edge, and the click that follows lands on the header. The same
class of bug as a batch lookup that says "none" when it means "not yet".


## Regular expressions, parsed and run in the language

`std:re` is a regex engine with no host regex under it: a tokenizer, a
recursive-descent parser, a tree-to-program compiler and a backtracking virtual
machine, all in `stdlib/re.poly`. Writing it was mostly an exercise in finding
what the language will not let a library do, so the constraints are the story.

A `&Vec<T>` parameter cannot be indexed: `fn first(items: &Vec<char>) -> char {
items[0] }` is `E003: type mismatch: expected an indexable container, found
&Vec<char>`. Ownership is inferred rather than declared at the call, so the
checker sees a borrow where the index needs an owner. The workaround shapes the
whole module: every vector that gets indexed lives in a struct field, and the
code that walks it is a `&self`/`&mut self` method. That is why `ReVm`,
`ReParser` and `ReBuilder` exist as types instead of as functions taking their
inputs — the types are not ceremony, they are the only legal way to say
`self.chars[i]`.

`stack.pop().unwrap()` loses its element type: the binding is an `Option`, so
`frame.pc` on the next line is `E003: pc is not a member of Option`. Splitting the
call into `let maybe = stack.pop(); let frame = maybe.unwrap();` gives the
checker a type to hold on to. Worth knowing before writing any stack machine.

`String` has no `push`, so building text is `out = out + piece` — the same
constraint `selenium` hit, and it shows up here in every one of the six
scanning functions.

Two real defects the tests found, both in the scanning loops rather than the
matching:

- `split` and `sub_all` searched only at the current position and stopped at
  the first position that failed. On `"a,b,,c"` the first byte is `a`, the
  pattern is `,`, so the answer was the whole text as one piece. A scan has to
  advance one character on a miss and only stop when the subject ends; the
  tests now pin `"bcXbc"` with a gap between the two matches, which is the case
  that fails if the loop stops early.
- `find_all` on a pattern that can match the empty string would match forever
  at one position. A zero-width match now advances the scan by one character,
  so `a*` on `"ba"` reports `(0,0)`, `(1,2)`, `(2,2)` — the same three answers
  Python's `re.finditer` gives.

`(a*)*` on a subject with no `a` can repeat an empty body forever, and a
backtracking VM has no way to notice: the `split` at the top keeps deferring a
branch and the body keeps succeeding at zero width. The guard is a step budget
(2,000,000 by default, `compile_with_budget` for less), reported as
`runtime:` — the one error a *match* can raise. A Thompson simulation would
avoid the loop instead of reporting it, but it also cannot answer "which text
did group 3 capture on the last pass", which is the answer a caller of `std:re`
actually wants.

## A generator that is only a frame, and the libc symbols that came with printing

The Zig generator used to be a same-thread stack switch: a 512 KiB heap stack,
a guard page below it, `std.os.linux.mprotect` to place the guard, and a
`callconv(.naked)` function that moved `rsp`/`rbx`/`rbp`/`r12`–`r15`. It worked,
and it made every program containing a generator a compile error on anything
other than x86-64 Linux — a `@compileError` said so, which is honest but useless
on the machine I actually run tests on. The fix is not a second architecture, it
is removing the reason for the first: `yield` never needed a stack, it needed
somewhere to keep the locals and a way to come back to the right place.

So a Zig generator is now a frame struct with a `pc`, and `pg_<fn>_step` is a
`switch` on that `pc` inside `while (true)`. Each state ends by naming the next
one; `yield` stores its value on the generator and returns `true`; running off
the end of the body returns `false`. Control flow is compiled into the state
graph rather than left to the machine stack: `while`'s condition state is filled
in after its body, `if`/`else` are two edges, `for x in gen()` keeps the inner
generator in a field and disposes it on both exits, and `break` out of that loop
carries the dispose with it. The whole emitter is one Python class,
`_GeneratorMachine`, whose states are built backwards from the continuation —
which is also why every `let` in a block has to claim its frame slot in a first
pass before any statement is compiled: the assignment `i = i + 1` is compiled
before the `let mut i` that introduces `i`.

Three things this cannot do, and they are refused by name rather than
miscompiled: `yield` in an expression position, `yield from` as a `let`
initialiser, and `defer` or a nested `item` inside a generator. A `for` over
something that is neither a generator, a range nor a local `Vec` is refused.

Those last two shapes were the interesting ones, because both need a type the
frame did not previously hold. `stdlib/iter.poly` writes `take_while` as `for
value in values` over a parameter declared `Iterator<i64>`, and nothing in the
body binds that iterator — so the element type has to come from the parameter
list, which is now read once per generator (`_iterator_param_elems`) and kept on
the machine. A `for` over a local `Vec` stores a pointer to the vector plus an
index rather than copying the buffer, so the vector keeps the owner it already
had and each state reads `items()[i]`; a copy would have made the state machine
the owner of a buffer it never frees. Before this, `std:iter`'s zig cases failed
with `a 'for' over a non-generator inside a generator body`.

Two emitter bugs surfaced while regenerating the ABI probe, both older than this
work. An unused parameter was renamed `_name`, and Zig rejects that just as
firmly as an unused plain name — only the bare `_` is a discard, and it may
repeat. And the `PolyVec` prelude named `truncate`'s argument `keep`, so a probe
declaring `fn keep(..)` could not compile at all: a parameter may not shadow a
container declaration. The argument is `keep_len` now, and an unused parameter
is emitted as `_`.

The second half of the same problem was printing. `std.debug.print` goes through
`std.Options.debug_io`, the debug Io singleton, and that singleton brings threads,
TLS and libc stream handling with it. On Linux that left `getauxval` and
`__tls_get_addr` undefined in a library that was supposed to need nothing; on
darwin the same path is where the `_stdout`/`_stderr` imports came from. The
replacement is four lines — `write` on fd 1 or 2, `bufPrint` into a 1 KiB stack
buffer and `allocPrint` only when that overflows — and the difference is
measurable: the aarch64-macOS dylib now imports `write`, `mmap`, `munmap`,
`memcpy`, `memset` and `exit`, and the Linux build imports nothing at all.
`@panic` had to go with it: the panic handler formats through the same debug Io,
so an allocation failure now prints and exits 134 through `pg_oom`.

One test had pinned the old behaviour and was wrong: `println!` used to land on
stderr because `std.debug.print` writes there. It writes to fd 1 now, like the
python lane's `print`, and `test_zig_print_fills_format_holes` checks `out`
rather than `err`.

## A frame field is the only place a generator's type survives

`stdlib/iter.poly` grew to a hundred helpers in `0fc356d`, and every one of them
builds a `Vec` inside a generator body. That broke the Zig lane with
`use of undeclared identifier 'allocator'` — a name no function declares. The
reason was inference, not allocation: inside a generator every local has moved
into the frame, so `_locals` is empty and `_infer_type(Ident)` answered `i64`
for everything the machine owned. A `Vec<i64>` local therefore missed the
`PolyVec` branch of `_emit_method` and fell through to the slice form
`append(allocator, value)`.

The fix is one lookup: `_infer_type` asks the machine for the frame field's
declared type before falling back to `i64`. The same rule already governed how
a field is *emitted* (`_sm_field`); the type side had simply never been wired.

The WASM lane did not survive the same commit, and that one is a real gap rather
than a bug I could close here: its vectors are compile-time tuples, so a runtime
index into one is refused, and `count_distinct` needs exactly that. `include!
("std:iter")` therefore fails to build on WASM even when `main` calls nothing
from the module. It is recorded as `wasm-1` in docs/skipped-items.md, the three
WASM cases in `tests/test_std_iter_stdlib.py` are `xfail` with that ID, and
docs/generators.md no longer claims the module runs on every lane.

## A blanket impl Rust already had, and a thread that ran ahead

Two Mac-only failures came from code that was correct on this Linux machine.

**`IntoIterator` was declared twice.** The native prelude emitted

```rust
impl<T: Default + Send + 'static> IntoIterator for PolyglotGenerator<T> { ... }
```

next to an `Iterator` impl for the same type. That is `E0119` in every Rust
version, because `std` already has `impl<I: Iterator> IntoIterator for I`: any
type that is an `Iterator` is *already* iterable by value. The line was dead
weight from before the `Iterator` impl existed. Deleting it changed nothing —
`into_iter()` on a `PolyglotGenerator<T>` still resolves, now through the
blanket impl — and the whole native lane went from "every parity test fails to
compile" to green.

**The pthread carrier let its body run ahead.** On macOS the c99 generator is a
thread, not a `swapcontext` pair, and its handoff used a `pending`/`ack` pair of
flags. Two things were wrong with that:

* the caller read `pending` but only the body cleared it, so a caller that
  advanced twice could read the same value twice — and the sums came out as
  plausible-looking garbage (`sum(numbers(4))` returning 3206);
* worse, a flag only says "a value is waiting", not "the caller has staged the
  next `sent`". A thread wakes the moment its value is taken, reads `sent`
  before the caller writes it, and races to the next `yield`. `let got = yield
  1;` then saw `0` instead of the `7` sent one step later — `relay` printed 109
  where the reference prints 179.

Both are fixed by counting instead of flagging: `produced`, `taken`, `resumed`.
A `yield` returns only when `taken == produced` *and* `resumed > produced` —
this value has been read, and the resume that will supply the next `sent`
exists. That is exactly the suspension `swapcontext` gives for free, and it makes
the thread path answer what the stack path answers.

The regression test is `tests/test_c99_generator_threaded_path.py`: it compiles
the same program twice, once plain and once with `-D__APPLE__`, and requires both
to equal the reference. The `__APPLE__` branch is reachable on Linux on purpose —
a bug that only reproduces on the one machine you are not testing on is a bug you
find once a week.

**A literal index is not an in-bounds index.** The c99 lane emitted `v[3]` and
`a[3]` as bare C subscripts in two places: for a fixed array (which has always
been a real C array), and for a `Vec` whose index happened to be a non-negative
literal. The second was reasoning from the wrong premise — "the buffer was built
from a literal, so a literal index must fit it" — which only holds for a literal
that the same expression just built. `let v = vec![1, 5, 9]; v[3]` reads the word
after the three allocations, and that word is whatever the allocator left there.
The test that caught it only asked for a non-zero exit, so on Linux it passed for
the wrong reason — the read returned a stale word and `main` returned non-zero —
and on macOS the same read returned 0, which is how the hole surfaced. A raw C
read never fails loudly, so whatever followed the buffer was taken as the answer.

Both paths now go through a check. Fixed arrays call `pg_check_index(3LL, i)`;
`Vec` indexing always calls its per-instantiation `<name>_index`. A literal that
is provably inside a fixed array keeps the direct spelling, because that one is
checked by the length in its own type.

## Classes, anchors and a flag word: `std:re` v0.2

The two review lists for `std:re` were worked in one pass, so the engine now
reads a class (`[abc]`, `[a-z0-9_]`, `[^0-9]`), both anchors (`^`, `$`), the
lazy repeats (`a*?`, `a+?`, `a??`), and a flag word that carries
case-insensitivity and multiline mode. Every change kept the v0.1 program shape,
which is why the old tests needed no edits.

**How the set travels.** A class is not one character, so `ReToken`, `ReNode`
and `ReInst` each grew three fields — `los`, `his`, `neg` — and a tokenizer pass
(`re_scan_class`) turns `[...]` into a range list before the parser ever sees
it. Ranges are validated there, not at match time: `[z-a]` is a `compile:`
error, and an empty `[]` is refused by name instead of becoming a class that
matches nothing. Matching is one instruction (`op 7`) that walks the range list,
trying the folded character too when the flag word asks for it.

**How the flag word travels.** It is not a parse-time rewrite: a class has no
single character to fold, and `^`/`$` only mean "line edge" if the machine knows
what a line is. So `Regex` carries `flag_bits`, the builder stamps it into every
character instruction, and `op 8`/`op 9` consult it for `^` and `$`. An unknown
bit is refused at compile time with the names of the two flags that exist.
Deliberately no `s`/dotall flag: `.` has always matched a newline here, so a
flag that changed nothing would be a trap. `$` without multiline is the end of
the subject and nothing else, which is the one place this engine is stricter
than Python's `re` (`a$` does not match `"a\n"`); the tests pin both readings.

**Three cost bugs, one of them semantics.** The review called these "真 bug", and
the second one changed an answer, not just a constant:

- the budget was created per starting position, so a `re_search` over a long
  subject could spend the whole budget at every position — a scan could not be
  bounded at all. `ReVm::steps` now lives for the whole operation, `vm()` is
  built once per call, and the tests pin both readings: `(a*)*` still stops with
  `runtime:`, and a 400-character subject still scans inside one budget;
- `compile_with_budget` cloned the whole program per attempt, and `slice_chars`
  rebuilt the tail of the subject one character at a time. Both are now one
  clone per operation, with `&Vec<char>` passed down instead of a fresh
  `Vec<char>` per call; `slice_chars` and `expand_replacement` also collect
  their pieces and `join` once, because appending one character at a time
  recopies the whole prefix on every step and made a long subject quadratic. The `&Vec<char>` parameter that v0.1 could not
  index (see the section above) indexes today, so the workaround that shaped
  v0.1 is no longer needed at the leaf;
- `kind == 8` (the empty group) emitted a `jump` to the next instruction. It
  emits nothing now, and `debug_dump("()")` walks the four saves and `match`
  with no jump between them.

**`find` was already taken, by a name rewrite.** The reference lane lowers every
`x.find(y)` to `_string_find` while translating, before any type is known — an
untyped `let r = re::compile(..).unwrap()` has no type there at all. So
`Regex::find` compiled and then failed at run time with `'<' not supported ...
'_Result'`, because `_string_find` does `position < 0` on a `_Result`. Fixing it
by type would mean teaching that rewrite to wait for inference it does not have;
instead the helper now answers for `str` and hands any other receiver back to its
own `find`. `String::find` keeps its `Option<i64>`-of-bytes answer either way,
and `tests/test_stdlib_re.py` pins a string `find`, a struct's own `find` and
`Regex::find` in one module that includes `std:re`.

The same class of trap as the field/method collision above showed up twice more:
`Match` had both a `groups` field and a `groups()` method, so the dataclass gave
the field a default and the call resolved to the `int`; the test caught it with
`'int' object is not callable`. The fields are now `group_total` and `flag_bits`,
with `groups()` and `flags()` as the methods, and the rule is written down here
because the compiler still does not refuse the pair at `check` time.

Lane status is unchanged and now measured again: c99 refuses `Vec<ReToken>`
("supported: i64/f64/bool/String scalars, …"), and zig refuses `Vec::clone`
(`E008`). Neither is about `re`; both are the `Vec` gaps the other modules meet.

## Named groups, shorthands and a prefix scan: `std:re` v0.3

v0.3 is the list of things a reader of v0.2 would have asked for next, done in
one pass: the pattern language grew named groups, plain grouping and the
shorthand classes; the surface grew a cache, a trace and the two pieces a caller
keeps re-implementing; and the scan got a fast path.

**The pattern language.** `(?P<name>…)` is a numbered group plus an entry in a
name table — `Regex::names`, with `group_names()`, `group_index(name)` (`-1` for
a name no group carries) and `group_by_name(name, text)`. The name is recorded
by the parser as the group opens, so numbering is still by opening paren and a
named group is still reachable by number. Two groups sharing a name is a
`compile:` error rather than one silently shadowing the other. `(?:…)` is a new
node kind (16, a plain grouping) that the builder lowers to its body, so it
groups and gives a repetition something to hang on without taking a slot.

`\d \w \s` and `\D \W \S` are not a new node: the tokenizer turns them into an
ordinary class token with the ranges filled in, so the VM's class instruction
does the work and nothing downstream knows shorthands exist. Inside `[...]` the
same helper contributes its ranges to the class being built, which makes
`[\d_]` a union; a *negated* shorthand cannot be unioned, so `[\D_]` is refused
by name and `[\D]` (or `[^\d]`) — where it is the whole class — folds to the
negation instead.

`flag_ignore_whitespace()` (`x`, bit 4) drops blanks outside a class and treats
`#` as a comment to the end of the line. Both happen in the tokenizer, after the
`[` branch, so `[a ]` still means "a or space": the only way to name a space is
inside a class, and swallowing it there would make the flag lossy.

**The surface.** `sub_n`, `split_keep`/`split_keep_n` (each separator kept as
its own piece, so the pieces concatenate back to the subject), `error_kind`
(`"compile"` / `"invalid"` / `"runtime"` / `""`), `is_valid_with`, `prefix()`,
`trace(text)` and `ReCache`.

`ReCache` is keyed on the source text plus the flag word, hands out a clone of
the engine (so `Regex` gained `#[derive(Clone)]`, which is shallow enough: all
fields are `Vec`/`i64`/`String`), and does **not** remember a failure — a typo
would otherwise pin an error in place for the rest of the run. `trace` builds a
machine with `tracing = 1` and records `pc op sp` per instruction entered, plus
`start n`, `matched a..b` or `no match`: `debug_dump` shows what was emitted,
`trace` shows what ran, and the gap between them is where a wrong program lives.

**The prefix scan.** `re_prefix_chars` walks the left spine of the parsed tree
while it is literal text (through concat and through groups) and stops at the
first repetition, class, `.` or anchor; the characters are folded with the `i`
flag so the scan compares directly. `search_from` then skips any start where the
prefix does not fit, before entering the machine. Measured on this 3GB VM: a
`needle` search over 20,000 `x` characters with a literal pattern takes 0.036 s,
against 7.7 s for a pattern led by `[a-z]+` (no prefix, so one machine run per
position). No semantics changed: a skipped position could not have matched.

**Traps, all met again in this pass.**

- *A field may not share a method's name.* `Regex::prefix` as a field shadowed
  `prefix()` on the emitted dataclass and the call answered a `list`; the field
  is now `lead`. Same shape as `groups`/`group_total` in v0.2, now happened
  twice: `ReCache`'s `hits`/`misses` fields became `hit_total`/`miss_total`.
- *`Result<Option<T>>` needs two unwraps.* `re_search(..).unwrap()` is an
  `Option`, so `.start()` on it is an `AttributeError`; the tests carry a `found`
  helper that unwraps twice and an `absent` helper, instead of writing
  `is None` — which is false for an `Option::none()` wrapper.
- *A move inside a loop that is used after the loop is `E009`.* `trace` returned
  `Ok(out)` from inside the `while`, so the second pass would have used a moved
  value; it now sets `matched = true` and leaves the loop with `start = count+1`.
- *`&Vec<char>` subscripting is what `2a79b34` fixed for the type checker.* New
  code walks `Vec<char>` by value or through `self`, and `re_prefix_chars` takes
  `nodes` by value, because the checker refuses `&Vec<char>` in a callee.

`tests/test_stdlib_re.py` grew from 86 to 121 tests; all of them pass, and the
v0.2 semantics are unchanged. The full-suite baseline in README/SPEC is still
the 2026-12-25 run (6175 passed); this pass adds 35 tests, so the next full run
should report 6210, but the number is not claimed here until it is measured.

## Counted repetition and backreferences: `std:re` v0.4

`{n}`, `{n,}` and `{n,m}` compile by **unrolling**, and `\1`..`\9` /
`(?P=name)` compile to one new instruction. Both decisions came out of the
shortest thing that would keep the machine unchanged.

**Unrolling instead of a counter.** The program has one counter already — `pc` —
and a repeat instruction would need a second one plus a per-attempt stack of
counts that backtracking rewinds. So `a{2,4}` becomes two required copies and
two optional ones, each optional copy a plain `split`, which means a counted
repetition backtracks with exactly the code `a+` already uses. `max == 0`
returns `here()` and emits nothing. The price is program size, so a bound above
1000 is a `compile:` error rather than a 10,000-instruction program built from
one line of source.

The bug that decision produced: `{n,}` first emitted `emit(2, …)` straight into
`body` and built the inner node once — which is `+`, not `n` copies. `\s{2,}`
then accepted exactly one space. It is `emit(2, …)` with `body = here()`, then
`build(a)`, then a `split` whose `a` goes back to `body` and whose `b` goes to
the end: `n` copies and then a `*`.

**A backreference is a comparison, not a copy.** `op 10` carries the group
number, reads `start = here[g*2]` and `end = here[g*2+1]`, and compares the
subject at `sp` against the subject between them. Three details are load-bearing:

- An unset slot (`-1`) fails the attempt. Not "compares against an empty
  string": `(a)?\1` must not match `"a"`, because the group never captured
  anything. Python agrees, and this is the case a copy-based implementation gets
  wrong.
- Under the `i` flag both sides fold through `re_lower_char`, so a backreference
  cannot become the one place case-insensitivity leaks.
- The token carries a single character, so `\1` is `ch = "1"` and the parser
  turns it into an index. `\0` stays "not an escapable character".

**The group-numbering bug this uncovered, which was older than this pass.**
`atom()` incremented `self.groups` *after* parsing a group's body, so numbers
were handed out in closing-paren order: `(a)(b(c))` named group 2 `"c"` and
group 3 `"bc"`, and `(b|(?:a)(.|c))` answered `-1` for group 1. That was true in
v0.1 and nobody had a pattern that could see it, because nothing else referred
to a group by number. A backreference refers to one by number, so the bug became
visible immediately. Numbers are now taken at the opening paren (`mine`), the
name table is pushed in the same step so `names[i]` is still group `i+1`, and
`(?:…)` still takes no number. `git worktree add /tmp/base 733d9c0` gave a
baseline tree to confirm the defect predates the change rather than being
introduced by it; `tests/test_stdlib_re.py` had one test pinning the old
semantics (`group(2) == "c"`), which now pins the Python answer instead.

**Differential testing against Python's `re`.** A generator built 1,500 random
patterns from a small grammar — atoms `a b c . [ab] [^a] \d \w [a-c]`, quantifiers
including `{2} {1,2} {0,2} {2,} *? +? {1,3}?`, `(A|B)`, `(?:…)`, `(X)` with a
quantifier, and one third of the cases a backreference shape — over subjects of
length 0–6. Compared: the first match's span and every group's `(start, end)`
against `re.search`. 1,497 of 1,500 agreed exactly; the three that did not were
patterns whose nested quantifiers exhausted the step budget, which is the
engine's stated behaviour rather than a difference. Hand-written probes covered
what the generator cannot say: `find_all`, `split`, `sub`, lazy bounds, `i`-flag
folding through a backreference, and the four error messages.

**Two test-authoring traps, both mine.** `hit()` is anchored at position 0, so
four probes written with `hit(pattern, r"(a)\1", "xaay")` failed for a reason
that had nothing to do with the engine; `found()` searches. And a Python
expectation written as `"compile: \2 refers…"` is an octal escape — the test
compared against `\x02`. Both are now `found()` and `chr(92)`.

`tests/test_stdlib_re.py` grew from 121 to 144 tests. 1,497 random patterns
against Python `re`: zero differences.

**Unrelated, but the gates would not go green without it.** The selenium commit
that landed on `main` (`a115f9b`) left `backends/python/translator.py` with one
`ruff` S110 (`try`/`except Exception: pass` in `_host_selenium_quit_all`) and
unformatted. It now uses `contextlib.suppress`, with the reason stated: a browser
that already died is the case `quit_all` exists for, so one failing `quit()` must
not stop the others from closing.

## Zero-width assertions, and the sub-program they needed: `std:re` v0.5

`(?=…)`, `(?!…)`, `(?<=…)`, `(?<!…)`, `\b`, `\B` and `(?#…)`. Four of those need
something the program did not have: the ability to run a *second* program at a
position and come back to it. A jump cannot do that, because the assertion's
body has to fail back into the instruction that called it, and has to leave the
cursor where it was.

**Sub-programs, sharing the capture slots.** Each assertion body is compiled
into a program of its own, held in a table on `Regex`, and the instruction
carries its index. They share the main program's `caps` vector, so a group
inside `(?=(a))` is group 1 of the whole pattern — which is what Python does,
and what the alternative (a separate slot space merged back afterwards) would
have made harder rather than easier. `build_sub` sets the outer program aside
while the inner one is emitted, which is also how nesting works: `(?=(?=a))`
compiles the inner assertion as a sub-program of the sub-program.

The VM runs a sub-program by swapping `self.insts` for the duration of the call
and swapping it back after:

    let outer = self.insts.clone();
    self.insts = self.subs[slot].clone();
    let out = self.run_prog(at, caps);
    self.insts = outer;
    return out;

`out` is captured before the restore, so a `runtime:` error leaves the machine
holding its own program rather than an assertion's — the one place this design
could corrupt a machine, so the swap is undone on both paths and there is no
`?` between the two assignments. The cost is two program copies per assertion
evaluation; measured on this 3GB VM, `(?<=word )w` over 20,000 characters and
3,999 matches takes 1.4 s, against 0.13 s for `\bword\b`. That is a price worth
paying for a design with one loop body instead of two.

**Lookbehind has to know its width before it matches.** It starts the body
`width` characters to the left, so `width` has to be a number at compile time:
`re_node_width` walks the subtree and answers -1 for anything whose length is a
run-time fact — a `*`, a `+`, a `{2,4}`, a backreference, or an alternation
whose branches disagree. `(?<=ab|cd)` is two characters either way and is
accepted; `(?<=a+)` and `(?<=a{3,4})` are `compile: lookbehind requires a fixed
width`, the same answer Python gives. A counted repetition of one exact count is
fixed (`a{2}` is 2), which is why that case is allowed.

The sub-program is required to *end* exactly where the assertion stood
(`done.end == sp`). With a fixed width a successful match always would, so the
check is redundant — but it is the property that makes the width correct, and
the day someone relaxes the width rule it is the check that keeps a short match
from passing as a full one.

**`\b` is a position test, so it cannot be a class.** `\b` and `\B` became
tokens of their own rather than another entry in `re_shorthand_class`, because a
shorthand is a member of the character alphabet and a boundary is not: it reads
the characters on both sides of the cursor and consumes neither. Python reads
`\b` inside a class as backspace; that is refused here instead of being
silently the boundary, because a class is a set of characters and this is not
one.

**A repetition of an assertion still loops.** `(?=a)*` spends the 2,000,000-step
budget and reports `runtime:`, exactly as `(a*)*` does. Nothing detects a
zero-width loop, and adding that detection is a change to the repetition
instructions rather than to assertions, so it is not this version's business.
Both cases are documented.

**Verification.** 900 randomly generated patterns over 60 subjects, 2,700
comparisons of `find_all` spans and every group's text against Python's `re`:
zero differences. 18 hand-written edge cases — a capture inside a lookahead, a
nested lookahead, a backreference naming a group captured in an assertion,
`(?<=a|b)`, `(?=(AB))` under the `i` flag, a lookbehind around another
assertion, `(?#…)` holding brackets — all agree. `tests/test_stdlib_re.py` went
from 144 to 173.

**Two test-authoring traps, again.** `\Bfoo\B` on `"xfooy"` ends at 4, not 5:
the non-boundary is between `o` and `y`, so the match stops before `y`. And
`(?<=(ab))c` returns group 1 `"ab"`, because the lookbehind keeps what it
captured — which is the whole reason sub-programs share the slot vector.

**A block-bodied `errdefer` was a marker the suite also ran.** `fuzz_targets`'
`errdefer_stmt` seed disagreed with the reference for weeks, and the note on it
said "the lane runs errdefer on a normal return". Two defects sat behind that
one symptom. The suite loop skipped `SDefer` and not `SErrDefer`, so the handler
body was also emitted in statement position: `errdefer { println!("failed"); }`
then `0` printed `failed` and returned. And `block_stmts` restored its defer
frames with `pop()` followed by `extend(saved)`, which re-added every frame the
block inherited — so a *block-bodied* marker, whose body opens one more frame,
left two copies behind. `err_defers()` reads the frames at handler time, so it
printed the body twice; a marker with an expression body, which opens no frame,
was printed once and hid the second defect from the corpus.

**`errdefer` is function-scoped, so it is now emitted from one place.** The
reference answers nothing for a marker a nested block owns — the block is gone
by the time the function returns its Err — and it does run the body-level one on
both error exits. So the lane collects the function body's markers once
(`fn_err_defers`), the handler emits them, and the suite skips them. The dep-free
`return Err(..)` path had no way to reach that handler: a plain `return
_pl_err(..)` never raises `_pl_Propagate`. `_pl_exit_err(..)` raises it for an
Err value and passes an Ok through, so both exits share one copy of the cleanup;
functions with no `errdefer` still emit the plain `return`, which is most of
them. `tests/test_defer_lowering.py` pins the reference and the lane on five
programs (block-bodied `defer`, block-bodied `errdefer` on a clean exit, through
`?`, through `return Err(..)`, and one nested marker that must stay inert), and
`errdefer_stmt` moved back into `SEED_LABEL_CASES` so `ir:SErrDefer` is credited.

## Bytecode phase 13: `Option` / `Result` methods

**The type pass names neither wrapper.** `Some(3)` and `Ok(3)` both arrive as a
`Ty` whose `kind` is `opt` / `result` and whose `name` is empty, and a read of a
`let` binding has no `ty` at all, so `o.unwrap()` and `v.push(1)` are the same
node shape. The method table is chosen from the *declaration's* spelling
(`_Scope.types`, filled by `record_type` at `let` and at a parameter), with the
annotated type preferred when it says something the tables understand. Reading
only `name` sees nothing; reading only `kind` misses a `Ty` built from a
spelling. Both fields are read, in that order.

**A chain answers `?`.** `a.map(|x| x).unwrap()` lives entirely inside method
calls, and the type pass answers `?` for any call. So the receiver's kind is
derived from the *previous* call (`method_result_kind`): `map` keeps the wrapper,
`ok_or` turns an `Option` into a `Result`, `ok`/`err` turn a `Result` into an
`Option`. A method that answers a plain value has nothing after it, which is
why `.unwrap().map(..)` stays refused instead of guessing.

**The error text is the reference's, the class is not.** ``called
`Option::unwrap()` on a `None` value`` and `boom: 'bad'` are what a program
prints; the reference raises `ValueError`/`RuntimeError`, this VM raises its own
`VMError` with the same text, like every other error here.

**`ok_or(..).map(..)` is refused by the reference, not by this lane.** The
reference's `ok_or` hands back a `_Result`, but `map` dispatches to the `Option`
implementation and it raises `TypeError: '_Result' object is not iterable`. The
source says "convert, then map", so this lane builds an `Ok` and maps it
(`Ok(2)`), and the case is pinned as VM-only rather than claimed as parity.

**Wrappers made by a method go into the arena.** `Some`/`None`/`Ok`/`Err` built
by `map`/`ok`/`err` were plain Python objects, so a collection could not see
their payload and a snapshot could not describe them. They are `heap.alloc`ed
now, the same as `ALLOC_ENUM`.

Phase 13 raises `PHASE` to `phase 13`; the phase-5 coverage corpus gained a
`wrappers` entry so every `bc:option:*` / `bc:result:*` label stays reachable.

## Bytecode phase 14: narrow integers, `f32`/`f64`, `char`

**The reference truncates in four places, and only four.** Measured one at a
time: a narrow declaration (`let a: i8 = 200` is `-56`), a narrow arithmetic
result (`i8 100 * 3` is `44`, and it applies even without a declaration —
`let b = a + 1` is `-128`), a narrow return including a tail expression
(`fn h(x: i8) -> i8 { x }` answers `-56` for `200`), and a cast. It does *not*
truncate a parameter (`fn f(x: i8) -> i64 { x as i64 }` answers `200`) or a
struct field, so `WRAP` is emitted at exactly those four sites and the width
comes from the type pass, which keeps an integer's `bits` but not its spelling.

**A literal cast that does not fit is an error, a variable does not overflow.**
`println(300 as i8)` raises `OverflowError: value 300 does not fit in i8 (range
-128..=127)` there, while `let x = 300; x as i8` truncates to `44`. The literal
is the only case checked, and the message is copied.

**`f32` is rounded at the declaration, not at every operation.** `let c: f32 =
1.0 / 3.0` prints `0.3333333432674408`, but `let d: f32 = 0.1; println(d + 0.2)`
prints `0.30000000149011613` — the f64 sum of the rounded `d` and `0.2`. Rounding
per operation (which is what "f32 semantics" sounds like) disagrees with the
second one, so the narrower rule is the measured one. The type pass answers an
`f32` as `kind='f64'`, so the width has to come from the spelling: the
declaration, a cast's target, or an `f32`-spelled operand of a binary.

**A float prints Python's spelling minus a trailing `.0`, except inside an
aggregate.** `100000.0` is `100000`, `1e16` is `1e+16` (Python switches to
exponent form there by itself), `-0.0` is `0`, `NaN`/`inf` keep the reference's
capitalisation; a struct field and a vector element keep the `.0`
(`P { x: 1.0 }`, `[1.5, 2.0]`).

**`%` on floats is `fmod`, and division by zero is IEEE.** `-5.0 % 2.0` is `-1`
where Python's floor-mod answers `3.0`, and `1.0 / 0.0` is `inf` rather than a
`ZeroDivisionError`. Integer division kept its truncate-toward-zero and now says
`division by zero`, the reference's text.

**A `char` needs its own type.** The reference keeps one as a Python string, so
`'a' == 97` is false and a vector of them prints `["a", "b"]` while
`println('a')` prints `a`. A plain int would answer `97` on both counts, so the
code point travels in `CharVal` and every place that prints or compares one
knows what it has. `'a' + 1` and `'z' < 100` are `TypeError`s there, so they are
refused by name here instead of answering a number.

`PHASE` moves to `phase 14`; the phase-5 coverage corpus gained a `numbers`
entry so `bc:value:wrap|float|char|cast` stay reachable, and the phase-1
"unsupported" list traded its float and narrow-integer rows for the cases that
are still refused (`char` arithmetic, `char` ordering against a number, `as
String`).

## Bytecode phase 15: the differential fuzz smoke

The smoke is deliberately small and deterministic: 120 cases at seed 20261230,
`--bytecode-every 1`, `--no-global-record`, its own ledger file. Two runs
answered the same numbers — 95 sampled, 40 agree, 55 skipped, 23 `bc:*` labels —
which is what makes it a test instead of a survey.

The split is the interesting part. The VM produced **no** disagreement in either
run: every sampled case either agreed or was refused by name. The run's two
suspects were both lane-side and both pre-existing: an `IUnion` program the
python lane has no representation for (`E002`, expected), and a `defer` inside
`catch` where the lane answers 6 and the reference 5. The second one reproduces
on `2029d04~1` with the same 6, so it is older than the errdefer fix and has
nothing to do with the VM; both are recorded here rather than fixed, because
this phase is the smoke.

The 55 skips are a measurement of the subset, not a defect count, and they can
be itemised: over `iter_cases(20261230, 120)` lowered one by one, 87 programs
fall outside the subset — `println!` 17, optional chain 9, unknown method call 8,
`if let` 6, `while let` 5, let-else 4, `raise` 4, then a long tail (range
pattern, struct update, labelled loop, `fold`, `unwrap` arity, tuple, array
repeat, bytes literal, `await`, nested item). That list is the next phase's
order of work.

One real find from the same run, outside the bytecode lane: `std:llm`'s stream
parser makes the python lane emit a file that raises `SyntaxError` at line 4781
of the generated source (`runtime_divergence_8f2ff08b29c3`), while the
reference runs it and prints. Not touched here.

## Test-infra: artifact cache, persistent workers, and a filesystem surprise

This round was asked as "cut the repeated compile/link overhead". The premise
was half right: the suite does not spawn a process per test case, but it does
link a binary per compile test, and on this VM that link is the expensive part.

**The cache** (`tools/test_artifacts.py`, `POLYGLOT_TEST_CACHE_DIR`,
`build/cache/test_artifacts`) keys on backend + kind + flags + toolchain version
hash + source, writes into `<key>.partial/` and renames, and writes
`failed.json` so a failing build is never reused. Wired into
`backends/c99/compiler.py`; `tests/test_c99_backend.py` goes 11.15 s → 1.72 s
(76 hits, 0 misses) once warm. `--no-cache` bypasses and is counted as bypassed.

**The workers** (`tools/test_workers.py`, `--persistent-workers`) serve the
repo's own CLI calls from one long-lived process per backend over a dedicated
fd, snapshot/restore env, cwd, argv, sys.path, streams, warning filters, imported
modules and the diagnostic language per case, and verify the first
`--worker-verify N` cases against a real spawn (a mismatch retires the worker).
20 identical CLI calls: 25.75 s → 1.45 s. But the repo only has 83 CLI call
sites across 64 modules, so a spawn-heavy sample only moves 47.3 s → 37.0 s:
the switch is correct and fast where it applies, and it applies to less of this
suite than the brief assumed.

**The surprise**: `/home/user` is a host-mapped filesystem here, `/tmp` is local
disk. `zig build-exe` writes its output in 2.8 s to `/tmp` and **46.6 s** into
`build/`. The same Zig test, unchanged, with its basetemp under `/tmp`: 43.4 s →
3.4 s. That is the largest single lever on this machine, and it is a property of
the mount, not of the code. `tools/bench_suite.py` now defaults
`--basetemp-root` to `/tmp/polyglot-bench`.

Both switches stay opt-in (`--persistent-workers`, and the cache only turns on
when `POLYGLOT_TEST_CACHE_DIR` is set, which `conftest.py` does for pytest runs).
No assertion changed; 188 tests across the two new files, `test_c99_backend.py`
and `test_f1_cli.py` pass with `-n 2`.
