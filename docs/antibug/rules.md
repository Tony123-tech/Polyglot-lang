# Anti-bug rules

100 rules, each tied to a defect class this repository has actually produced or
is structurally exposed to. Every rule ends with one marker, and the marker is
the claim about how it is enforced:

- `〔auto〕` — `tools/antibug.py` decides it on every `make check`. Twelve rules
  are here today; the tool refuses to run if a rule cites a check that does not
  exist, or if a check exists that no rule cites.
- `〔auto: AB-0NN〕` — enforced by the check belonging to AB-0NN, because the
  two rules describe one invariant from two sides.
- `〔gate: <target>〕` — enforced elsewhere in `make check` (`lint-docs`,
  `docs-sync`, `skip-check`); naming the target keeps the reader from looking
  for the wrong tool.
- `〔review〕` — only a reviewer can decide. Most of the list is here, and that
  is the honest state: a static tree check cannot tell whether a parser guesses
  a type, whether desugaring kept a span, or whether a parity test compares
  behaviour rather than text.

Moving a rule from `review` to `auto` means writing the check **and** a fixture
that fails on it (AB-098); `tests/test_antibug.py` is that fixture set, and it
fails if a rule silently stops running.

The rule IDs are stable: cite `AB-0NN` in a review comment, a test name, or a
NOTES entry.

## A. Lexer and parser (AB-001 – AB-020)

- **AB-001 Positions never lie.** Every token and node keeps its original line,
  column and offset span. A diagnostic points at the source file, never at a
  rewritten node. 〔review〕
- **AB-002 Soft keywords stay soft.** A word that a construct consumes
  positionally (`guard`, `with`, `unit`) is not a lexer keyword; a function may
  keep that name. 〔auto: AB-020〕
- **AB-003 Keywords live in one table.** The reserved-word set comes from the
  lexer's single table; no construct re-declares its own keyword list. 〔review〕
- **AB-004 Every operator has a lexing test.** Adding a symbol token
  (`?.`, `?[`, `&.`, `!` after `let`) lands with a lexing test for the symbol
  alone and for the pair that must *not* combine. 〔review〕
- **AB-005 Adjacency rules are byte-exact.** Suffixes and postfix markers
  (`1.0_m`, `let!`, `return!`) require the marker to start exactly where the
  previous token ends. Whitespace separates; it never joins. 〔review〕
- **AB-006 Numeric literals keep their separators.** `10_000` is one
  literal, `10 _ms` is two tokens. Both shapes have a test. 〔review〕
- **AB-007 Tail detection excludes diverging statements.** `return`, `break`,
  `continue`, `raise` and `while let` are statements, never a block's tail
  expression. A regression here makes `guard` refuse a correct else block. 〔review〕
- **AB-008 Struct literal and block disambiguation is explicit.** Every
  construct that can start with `IDENT {` states which it is and why; the
  `_no_struct_literal` counter is the only switch. 〔review〕
- **AB-009 A misparse is worse than an error.** If a new syntax can be read as
  two old statements, add the guard that refuses the reading, not just the
  happy path. 〔review〕
- **AB-010 The parser never guesses a type.** Type decisions belong to the
  shared analysis; the parser only records syntax. 〔review〕
- **AB-011 Scope detection asks about shape, not about keywords.** `result
  { .. }` vs `result { x: 1 }` is decided by whether the body is field-shaped. 〔review〕
- **AB-012 Statement loops terminate on both `}` and EOF.** A recovery path
  that only checks `}` loops forever on a truncated file. 〔review〕
- **AB-013 Error recovery resynchronises once.** A failed statement consumes to
  a safe point and resumes; it does not re-enter the same production. 〔review〕
- **AB-014 Precedence has a table, not if-chains.** A new operator lands with
  its binding power written where every parser reads it. 〔review〕
- **AB-015 Trailing constructs consume their terminator.** `guard`, `let!`
  bindings and `with` updates eat their `;` or brace exactly once; a double eat
  swallows the next statement. 〔review〕
- **AB-016 No silent dropping of tokens.** If a token is consumed and not
  represented in the tree, that is either a documented erasure or a bug. 〔review〕
- **AB-017 Parser flags are saved and restored.** `_no_struct_literal`,
  `_scope_depth`, `_parsing_for_iter` are restored in `finally`, so an error
  inside one construct cannot corrupt the next. 〔review〕
- **AB-018 Deeply nested input has a bound.** A 10 000-brace file fails with a
  located error, not a host stack overflow. 〔review〕
- **AB-019 Every acceptance test for syntax also asserts the refusal.** The
  legal shape and the shape that must be rejected are written together. 〔review〕
- **AB-020 The soft-keyword list is one constant.** `SOFT_KEYWORDS` is the
  single source the lexer and the parser both consult. 〔auto〕

## B. AST and spans (AB-021 – AB-032)

- **AB-021 New node fields default.** A field added to an existing dataclass is
  keyword-only or defaulted, so every construction site keeps working. 〔review〕
- **AB-022 Defaulted fields are pruned from JSON.** A field that carries
  "unset" (`unit: None`, `bang: False`) is removed before serialisation, so an
  unchanged program keeps an unchanged JSON shape. 〔review〕
- **AB-023 AST JSON shape is a contract.** A shape change needs a test update
  in the same commit; never a silent diff in `ast_to_json`. 〔review〕
- **AB-024 One node type per concept.** A sugar form may desugar to existing
  nodes, but it may not introduce a second node for the same meaning. 〔review〕
- **AB-025 Spans are half-open and non-negative.** `0 <= start <= end <=
  len(source)`; a span outside that is a bug, not a warning. 〔review〕
- **AB-026 Pattern bindings are validated before use.** A guard or scope binding
  checks that every name it introduces is a plain binding before lowering. 〔review〕
- **AB-027 Nodes are hashable by identity only.** No dataclass equality that
  could merge two distinct nodes in a set. 〔review〕
- **AB-028 Display helpers are shared.** `type_display_name` and pattern text
  live in one place; no backend invents its own spelling of a type. 〔review〕
- **AB-029 The union covers every node.** A new node joins `Expr`/`Stmt`
  unions in the same commit, or the walk silently skips it. 〔review〕
- **AB-030 Walkers handle cycles and shared subtrees.** A traversal is tested
  on a graph with a cycle, not only on a tree. 〔review〕
- **AB-031 Desugaring is deterministic.** Same source in, byte-identical tree
  out; generated names are counter-based, not hash-based. 〔review〕
- **AB-032 Desugaring preserves the original span.** A rewritten node keeps the
  span of the construct it replaces, so the diagnostic points at the user's
  line. 〔review〕

## C. Shared analysis (AB-033 – AB-050)

- **AB-033 All verdicts run before any lowering.** Legal/illegal is decided in
  the shared front end, so no backend can disagree about a program's legality. 〔review〕
- **AB-034 Every check has a positive and a negative case.** A rule that only
  proves acceptance proves nothing. 〔review〕
- **AB-035 Approximations are documented where they run.** A bounded analysis
  (E009 NLL, `#[terminates]`) says what it does not cover, in the module
  docstring and in SPEC. 〔review〕
- **AB-036 An approximation never claims safety.** The message says "not
  rejected", not "safe". 〔review〕
- **AB-037 Unit checks are conservative by design.** Check only when both sides
  carry a known unit; a scale difference is an error, never an implicit
  conversion. 〔review〕
- **AB-038 Checks are idempotent.** Running the same pass twice changes no
  verdict. 〔review〕
- **AB-039 A pass that mutates the tree says so.** The docstring names it a
  rewrite, and the pass runs at one place, not per backend. 〔review〕
- **AB-040 Type naming does not depend on the order of inference.** A name
  printed in a diagnostic is the source spelling, not an internal alias. 〔review〕
- **AB-041 Termination hints stay conservative.** A legal recursive shape is
  more valuable than a liberal checker; mutual recursion is stated as
  unimplemented. 〔review〕
- **AB-042 Every error code has a stable identity.** Code, class and message
  key are one-to-one; a reused code for a second meaning is a bug. 〔auto: AB-070〕
- **AB-043 Checks read only what they need.** A pass does not depend on a
  backend being configured, or the Python lane would compute a different
  verdict than the native lane. 〔review〕
- **AB-044 Counters are reset per compilation.** A module-level counter that
  accumulates across compiles makes the second compile differ from the first. 〔review〕
- **AB-045 Cache keys are content keys.** A cached artifact is keyed by the
  source and the toolchain version, never by path alone. 〔review〕
- **AB-046 Staleness is detected, not assumed.** A cached manifest is checked
  against the current build before use. 〔review〕
- **AB-047 Checks report the first failure deterministically.** Same input,
  same first diagnostic; the order follows source order, not dict order. 〔review〕
- **AB-048 Analysis is pure.** No pass writes files, spawns tools or reads
  environment state; those belong to lowering. 〔review〕
- **AB-049 The gate runs every analysis on the Python lane.** A check that only
  runs behind a toolchain is a check that never runs here. 〔review〕
- **AB-050 Limits are in one document.** The list of what is not guaranteed
  lives in `SECURITY.md`, not scattered across commit messages. 〔auto〕

## D. Lowering and backends (AB-051 – AB-066)

- **AB-051 No debug printing in library code.** `print` belongs to an entry
  point or a CLI; a lowering that prints corrupts the output stream. 〔auto〕
- **AB-052 A backend refuses by name, never by crash.** A construct a lane
  cannot express produces `E003`/`E007` with the construct's name, before
  emitting anything. 〔review〕
- **AB-053 Refusal text is asserted.** A test checks the message contains the
  construct name and the lane, so a neighbouring change cannot weaken it. 〔review〕
- **AB-054 One hop per desugared call.** If a lowering rewrites `a` to `b`, the
  rewrite is visible in the generated text and a test pins it. 〔review〕
- **AB-055 Receiver is the receiver.** A method call lowers on the value before
  the dot; the classic bug is lowering on the whole receiver chain. 〔review〕
- **AB-056 Runtime helpers are namespaced and registered once.** A helper
  defined but not registered passes a unit test and fails in a program. 〔review〕
- **AB-057 Host types do not leak without a branch.** Any `String`/`Vec`
  associated function whose host counterpart lacks `new()` needs an explicit
  branch and a test. 〔review〕
- **AB-058 In-place vs copy is a documented choice.** A method that mutates
  keeps its name; the copying form gets `to_*`. 〔review〕
- **AB-059 Optional lanes are declared optional.** A construct that only one
  lane implements is named in `docs/backend-matrix.md` with the lane. 〔review〕
- **AB-060 Generated code is never hand-edited.** No file under `build/` is a
  source of truth. 〔review〕
- **AB-061 Exceptions in lowering become diagnostics.** A host exception during
  lowering is caught and reported with a code, or it is a bug worth a test. 〔auto〕
- **AB-062 Partial emission cleans up.** A lowering that fails after writing
  half an artifact leaves no artifact usable by a later run. 〔review〕
- **AB-063 Generated identifiers avoid collisions.** Temps include a counter and
  a prefix reserved by the backend. 〔review〕
- **AB-064 Order of emitted items is stable.** Same source, same byte order;
  map iteration does not decide the output. 〔review〕
- **AB-065 Erasure is explicit.** A front-end-only construct (units) is skipped
  in emission by a named rule, not by an `if not isinstance` leftover. 〔review〕
- **AB-066 Parity is tested on behaviour, not on text.** Text tests pin
  structure; behaviour tests prove the value. Both exist for a shipped feature. 〔review〕

## E. Diagnostics and i18n (AB-067 – AB-078)

- **AB-067 One code, one meaning, one place.** The table in
  `docs/error-codes.md` lists every code the code can emit. 〔auto〕
- **AB-068 Generated catalogues are generated.** `i18n/en.yaml` is an artefact
  of `tools/extract_i18n.py`; edit the explainer, then regenerate. 〔auto: AB-069〕
- **AB-069 Catalogues stay in step.** Every locale has the same message count
  and the same keys. 〔auto〕
- **AB-070 No orphan or duplicate codes.** A code referenced in code exists in
  the table; a code in the table is referenced somewhere. 〔auto〕
- **AB-071 Messages name the thing.** "unknown field `lenght`" beats "invalid
  field"; the did-you-mean line is additive, never a new code. 〔review〕
- **AB-072 Message text is not translated in place.** Translators get the
  source English as a note, so a wrong translation is reviewable. 〔review〕
- **AB-073 A new code lands with an explainer.** `polyglot explain E0xx`
  answers meaning, wrong example, fixed example, tip. 〔review〕
- **AB-074 Diagnostic spans survive desugaring.** A rewritten construct reports
  the user's line, not the generated match's line. 〔review〕
- **AB-075 Hints are deterministic.** Same input, same suggestion order; no
  set iteration decides the answer. 〔review〕
- **AB-076 A hint never changes the code.** did-you-mean is a `help:` line. 〔review〕
- **AB-077 Errors that a user can cause are codes; errors the project causes
  are bugs.** A bare traceback is a bug report, not a diagnostic. 〔review〕
- **AB-078 The wiki page is regenerated with the table.** `error-codes.html`
  follows the table in the same commit. 〔review〕

## F. Tests (AB-079 – AB-090)

- **AB-079 Every test file states its purpose.** A module docstring names the
  behaviour under test. 〔auto〕
- **AB-080 A fixed bug gets a test in the same commit.** A fix without a test
  reopens the defect at the next refactor. 〔review〕
- **AB-081 Tests assert values, not shapes alone.** A test that only checks
  "compiled" does not notice a wrong answer. Every `parse_*` contract test must
  assert the returned value for a valid input and the refusal for an invalid
  one; a parse that always answers `Some(0)` must fail the suite. 〔review〕
- **AB-082 Negative tests assert the code and the span.** Error text, error
  code, line and column. 〔review〕
- **AB-083 Tests do not depend on host state.** No wall clock, no network, no
  user directory, no ordering of `os.listdir`. 〔review〕
- **AB-084 Slow lanes are marked, not hidden.** A test that needs cargo or zig
  carries `slow`/`native` so the fast gate stays toolchain-free. 〔gate: skip-check〕
- **AB-085 Skips are counted and explained.** A skip states why, so the gate
  output reads as a list of gaps; a silent skip is a hole. 〔auto〕
- **AB-086 Test temp trees are unique per run.** A fixed `--basetemp` leaves a
  busy tree behind after an interrupted run and breaks the next one. 〔review〕
- **AB-087 Every `CORE_ONLY_MODULES` entry exists.** A stale module name makes
  `make core` select nothing. 〔auto〕
- **AB-088 Parity tests compare all three: stdout, exit code, diagnostics.** 〔review〕
- **AB-089 A test suite never reaches the network.** Offline must be a passing
  configuration. 〔review〕
- **AB-090 Regression tests are named after the defect class.** `test_<unit>_<shape>_<refusal>`
  so a search for the refusal finds the test. 〔review〕

## G. Tooling and the gate (AB-091 – AB-100)

- **AB-091 One command decides green.** `make check` is the only gate; adding a
  check means adding it there. 〔gate: make check〕
- **AB-092 The gate is ordered cheapest first.** Format, lint, docs, parity,
  pylint, skips: a formatting slip fails in a second. 〔review〕
- **AB-093 Optional tools cannot hide a core regression.** A test needing an
  external tool sits in the slow lane, never in `make check`. 〔review〕
- **AB-094 Documents are checked by machine.** Section numbers, baselines and
  links are invariants in `tools/lint_docs.py`. 〔gate: lint-docs〕
- **AB-095 Baselines are single-sourced.** README and SPEC 12.1 record the same
  numbers, checked by `tools/check_docs_sync.py`. 〔gate: docs-sync〕
- **AB-096 Every allowlist entry carries a reason.** An exemption without a
  reason is a lost thread. 〔auto〕
- **AB-097 Tools exit non-zero on findings.** A checker that prints and returns
  0 teaches nobody. 〔review〕
- **AB-098 New checks are proven to fail.** Add the check, break a case, see it
  fail, then commit. 〔review〕
- **AB-099 Build output never enters history.** `build/` is disposable and never
  committed. 〔review〕
- **AB-100 The rule set is exactly 100 and numbered.** Adding a rule renumbers
  nothing mid-list; the checker enforces the count and the sequence. 〔auto〕
