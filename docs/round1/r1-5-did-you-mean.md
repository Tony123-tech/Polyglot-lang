# R1-5 — did-you-mean hints

Status: landed for identifier, keyword, unit and type sites; a qualified-call
segment and an arbitrary external type remain out of scope. `compiler/core/suggest.py` (matcher, threshold,
ordering) backs the struct-field, `Option`-member, container/string method,
unit, qualified-call segment and item-keyword hints, and the bare identifier
site is now refused by the checker with a hint instead of reaching the
interpreter as a `NameError`. That identifier check lives in `polyglot check`
(`Translator(strict_names=True)`): plain compilation stays permissive so an
inline-language closure can read its enclosing module's names, and a `select!`
arm binder that exists only as macro text is not mistaken for a typo. The type-name site now diagnoses a near miss against the builtin and declared
type vocabulary (`Strng` → `String`, `Piont` → `Point`). An unrelated unknown
annotation is still erased: refusing every external type would be a semantic
change, not a hint. SPEC target: 14.9.

## 1. Motivation

The language already has a five-line diagnostic format, eight translated
catalogs, `polyglot explain`, and stable codes. What it does not have is the
one thing a beginner needs most: when a name is wrong, the compiler says
"`calculat_total` is not in scope" and stops. A nearest-candidate hint turns
that into a fix.

This slice adds *hints only*. It deliberately adds no error code, because a
hint is never the reason a compilation failed — the existing code still is.

## 2. Surface behaviour

```text
error[E009]: ownership violation
  ...
  help: did you mean `calculate_total`?
```

Cases where a hint is produced:

1. Unknown identifier / variable name (`help: did you mean \`total\`?`).
2. Unknown method on a known receiver type (candidates = that type's method
   surface, inherent + extension from R1-3).
3. Unknown field on a known struct type (candidates = that struct's fields).
4. Unknown type name in a type position (candidates = types in scope).
5. Unknown module path segment after `::` (candidates = that module's items).
6. Typo'd keyword at statement start (candidates = the keyword set the parser
   accepts there, plus `guard` / `with` / `unit` from R1).
7. Unit name typo (candidates = declared units in the module).

Not produced: when the wrong name and the right name differ only by case and
the language is case-sensitive by design; when more than three candidates sit
at the same distance and no tie-break produces a single clear winner (the hint
then lists up to three: `did you mean one of \`a\`, \`b\`, \`c\`?`).

## 3. Algorithm

**Candidate set.** Scope-appropriate, not global:

| site | candidates |
|------|-----------|
| identifier | locals and parameters in scope, then items imported into the module, then prelude exports |
| method | the receiver type's method surface only |
| field | that struct's field list only |
| type | types visible from the module, including generic definitions |
| path segment | the named module's public items |
| keyword | the fixed keyword table (`compiler/core/lexer.py` `KEYWORDS`) filtered by the parser's expectation at that position |
| unit | module unit table (R1-4) |

**Distance.** Levenshtein over code points (not bytes), computed with the
two-row banded algorithm so memory is O(min(len)) and the cost cap below is
meaningful. Threshold:

```
d <= 2                     for names of length <= 5
d <= 3                     for names of length <= 12
d <= min(4, len/4)         otherwise
```

plus a length prefilter `|len(a) - len(b)| <= threshold` so a long name is
never compared against a short one.

**Ordering and tie-break.** Sort by `(distance asc, length asc, ASCII
lexicographic asc)`. The first entry is the single hint; if entries 1–3 differ
by at most one in distance, all three are offered. Deterministic — the same
source always yields the same hint, which the tests assert.

**Cost cap.** At most 10 000 candidates per site, and at most 200 000 total
distance computations per compilation. When either cap is exceeded no hint is
produced (silence beats a slow compile), and the fact is recorded in the
compiler's debug log. Because the banded algorithm short-circuits on the
length prefilter, real projects never reach the cap; the cap exists so a
pathological module cannot make `make test` hang.

**Caching.** Per site, the candidate set is memoised on
`(scope_id, receiver_type, site_kind)` so a file with twenty typos does not
rebuild the local scope twenty times. Cache is per compilation unit, not
process-global (no cross-run staleness).

## 4. Placement in the pipeline

The hint is computed where the diagnostic is *created*, not where it is
printed. That means each existing creation site gains one call:

- `backends/borrow_checker.py` — name resolution ("unknown name" path around
  line 753).
- `compiler/core/parser.py` — statement-start keyword expectation, and
  unknown field in a struct literal.
- `compiler/types/` — unknown type name, unknown unit name (R1-4).
- `backends/python/translator.py` unknown-method path and the Rust codegen
  path — but only as a *reuse of the type checker's* answer: the checker
  records the method-candidate list on the diagnostic, and the backend
  message formatter renders it. Backends MUST NOT run their own distance
  search, or parity breaks.

The hint travels as one extra field on the diagnostic record
(`suggestions: [String]`), so:

- the CLI renders it as a trailing `help:` line in the existing five-line
  layout (`diagnostics/format.py` already builds header/snippet/caret/gutter,
  so this is one more line builder, not a new formatter);
- the JSON/JSONL diagnostic output carries the machine-readable
  `suggestions` array;
- the LSP layer can turn it into a code action without re-parsing.

## 5. Ownership, typing, lowering

None of the three. No type rule changes, no code generation changes, no
borrow rule changes. This slice must not alter any accepted program: its gate
is "same exit code, same first line, one extra help line" on every existing
test.

## 6. Localisation

New keys in all eight catalogs:

```
"hint.did_you_mean": "did you mean `{name}`?"
"hint.did_you_mean_one_of": "did you mean one of {names}?"
```

The candidate name itself is never translated (it is an identifier). The
catalog supplies the sentence that wraps it, so a translated diagnostic reads
naturally around the interpolated name without the name ever being altered.

`polyglot explain` gains no new code, but `docs/error-codes.md` records that
every code may carry a hint, and `make lint-errors` gains a check that the two
hint keys exist in all eight catalogs.

## 7. Acceptance tests

1. `test_r1_dym_identifier.py` — one-edit, two-edit and no-hint cases;
   threshold boundaries at lengths 5, 12 and long names.
2. `test_r1_dym_method.py` — unknown method offers only that receiver type's
   methods (assert a same-distance candidate from another type is *not*
   offered).
3. `test_r1_dym_field.py` — struct field typo.
4. `test_r1_dym_type.py` — unknown type name.
5. `test_r1_dym_keyword.py` — `gurad`/`whith`/`uni` at statement start.
6. `test_r1_dym_unit.py` — unit name typo (depends on R1-4).
7. `test_r1_dym_determinism.py` — the same source compiled twice yields the
   same hint; three-way ties list three names in the documented order.
8. `test_r1_dym_cap.py` — a synthetic 20 000-name scope produces no hint and
   does not slow the run past the recorded budget.
9. `test_r1_dym_no_change.py` — every existing diagnostic snapshot still
   matches except for the appended help line, and `make test` is green with
   the baseline updated intentionally.
10. `test_r1_dym_i18n.py` — both hint keys present in all eight catalogs and
    render in `zh-Hant` and `yue`.

## 8. Out of scope

- Auto-fix (applying the rename). R1 only suggests; a rename code action is a
  separate LSP slice.
- Cross-file rename analysis, and hints for symbols in unimported modules.
- Semantic hints beyond names (e.g. "this borrow ends here").
- Fuzzy matching for numeric literals or string contents.
- Ranked learning from user edits.

## 9. Open questions

1. Should the hint be suppressed when the code already carries a `tip` that
   says the same thing? Proposal: no — a name hint and a fix tip answer
   different questions, and both are one line.
2. Should the threshold differ for method names (usually shorter)? Proposal:
   no; one threshold keeps behaviour predictable and the tests simple.
3. Should hints appear in `--json` only when `--verbose`? Proposal: no;
   machine-readable output should carry them always, because the LSP needs
   them and the field is additive.
4. Parser-level typos need a candidate keyword list per accepted position.
   Proposal: derive it from the parser's existing `check(TokenType.X)` /
   `expect(...)` calls at the failure site, so the list is exactly what the
   grammar wanted there — no hand-maintained mapping.

## 10. Slice plan

- **S1** shared matcher module (banded Levenshtein, threshold, ordering,
  caps, cache) + unit tests for the matcher alone.
- **S2** identifier and type sites wired; `suggestions` field on the
  diagnostic record; CLI `help:` line builder.
- **S3** method and field sites wired from the checker's candidate lists.
- **S4** keyword and unit sites wired.
- **S5** JSON/JSONL output + LSP pass-through.
- **S6** catalogs (eight languages) + `make lint-errors` check + snapshot
  refresh + CHANGELOG + baseline refresh.
