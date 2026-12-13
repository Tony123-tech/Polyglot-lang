# Bug records

Every defect that reached a commit gets a narrative section in `NOTES.md`
(`Symptom` / `Cause` / `Fix` / `Lesson`) and, next to the rest of them, one
machine-readable block. The narrative is for a reader; the block is for
`tools/bug_index.py` and for the corner-case generator, which reads the
incidents this project actually had and turns each one into the edge cases
that would have caught it.

A record is a claim about history, so it carries the commit that fixed it.

## Format

```markdown
<!-- BUG: <id> -->
- Area: <one line: the feature or module>
- Symptom: <one line: what a user or a gate observed>
- Root: <one line: the mechanism that allowed it>
- Fixed: true | false
- Fix-commit: <short hash>        (required when Fixed is true, absent otherwise)
- Note-section: <the exact text after "## " in NOTES.md>
- Spec-ref: <SPEC clause>         (optional)
- Gen-template: <names> | none    (comma-separated, lowercase snake_case)
- Template-note: <why none>       (required with `none`, forbidden otherwise)
<!-- END BUG -->
```

Rules the index enforces:

- `<id>` is lowercase kebab case and unique. Ids are stable; a re-fix does not
  rename one.
- The six fields `Area`, `Symptom`, `Root`, `Fixed`, `Note-section`,
  `Gen-template` are required, one line each, `- Key: value`.
- `Fixed` is `true` or `false` and nothing else. An unfixed record is a known
  failure, not a to-do: the generator still produces its cases, and the gate
  may deselect them by id.
- `Fix-commit` is required when `Fixed` is `true`, and must not appear when
  it is `false`. The hash is checked by eye, not by the tool: a checker that
  runs `git` cannot work on an exported tree.
- `Note-section` must name an existing `## ` heading in `NOTES.md`, so the
  record points at the long form instead of paraphrasing it.
- `Gen-template` is `none` or a comma-separated list of template names
  (`scope_let_chain`, `scope_struct_literal`, ...). `none` means "no edge-case
  family is derivable from this incident yet", and it must carry
  `Template-note`, one line saying why. A name is a promise in the other
  direction: `tools/corner_cases.py` runs every name in the index or fails, so
  a name it does not implement cannot be silently skipped (AB-098), a template
  that produces no case fails, and a template no record names fails the same
  way. `Template-note` on a record that does name templates is an error: the
  note replaces the cases, it does not decorate them.
- Blocks are delimited by `<!-- BUG: id -->` and `<!-- END BUG -->`; a
  stray opener or closer is an error, not a comment.

## Status

`tools/corner_cases.py` reads these blocks. `make bug-index` holds the
records; `make corner-cases` expands them into `tests/cases/bug/`;
`make corner-cases-check` (part of `make check`) fails when a record was
edited without regenerating, or when a template name and an implementation
drifted apart in either direction; `make corner-cases-report` prints the ledger
— one row per record with its templates, its case count, or its
`Template-note`.

The current index holds 43 records. Thirty-nine are fixed and four are
deliberately left open: `zig-lane-refuses-late`, whose cell in
`docs/backend-matrix.md` stays open too; `unknown-name-passes-check`, which
needs a name-resolution pass the front end does not have; and
`block-let-shadowing-leaks` and `negative-index-wraps`, both found by the fast
fuzzer on 2026-12-13 and both waiting on a semantics decision rather than a
one-line fix. Twenty-five of them
carry templates and produce 63 cases,
all passing: the parser and front-end records
(`scope-body-misparse`, `string-new-bare-new`, `stmt_kind_defer`,
`token_span_literal`, `group_mismatch`, `struct_body_anchor`),
`rtld-default-not-null` (`rtld_handle_value`), `derive-list-ignored`
(`derive_attribute_list`), `antibug-cite-wrong-id` (`antibug_rule_ids`), the
six R1/R2 records closed in `c021224` (`extend_method_helper`,
`method_reference_member`, `guard_option_none`, `unit_declared_scale`,
`scope_question_bind`, `unit_suffix_on_hex`), the chain record
`optional-chain-call-step` (`optional_chain_call_step`), and
`unknown-field-passes-check` (`unknown_field_passes_check`), which carries the
two halves of one defect: the plain `.missing` that only fell over at run time,
and the `?.missing` that answered `None`, plus the two records that closed the
remaining `?.` refusals: `optional-chain-plain-subject`
(`optional_chain_plain_subject`), where a plain subject degraded the operator
to a dot, and `dot-after-chain-wrapper` (`dot_after_chain_wrapper`), where a
`.` after a hop reached the wrapper with no member list to check against, and
the two records closed in `db036c8`: `option-into-iter-is-not-iterable`
(`option_into_iter_is_not_iterable`), where the wrapper answered `iter()` with
a list but was not itself iterable, and
`chain-subject-return-type-unknown` (`chain_subject_return_type_unknown`), where
a call subject was typed from nothing instead of from the callee's declaration.
The records closed after those — `with-base-must-be-a-struct`
(`with_on_a_non_struct`), where a `with` base that was not a struct fell through
to a codeless run-time attribute read, and `duplicate-extend-method`
(`duplicate_extend_method`), where two `#[extend]` blocks on one type silently
overwrote each other, and `unit-annotation-typo-passes-check`
(`unit_annotation_typo`), where a unit written in an annotation with no value
to compare was never resolved at all, and `free-callee-passes-check`
(`free_callee_not_declared`), where a call whose callee nothing declares was
lowered as a bare Python name that `check` never resolved and `run` could not —
take the same route. The remaining nine
say `none`
with a `Template-note`: `parity-stage-missing-backend` (the case is CI's own
run), `incremental-rebuild-warm-scope` (needs cargo), `python-310-grammar`
(needs a 3.10 interpreter), `wasm-string-heap-overlap` (needs wasmtime),
`parser-guard-token-slice` (would need a lexer that emits trivia, testing the
fake rather than the slice), `native-refusal-codes-drift` (the claim is a
diagnostic code only the native lane raises), `backend-refusal-codes-dropped`
(the case is the diagnostic contract, read by `tests/test_diagnostic_contract.py`),
and `zig-lane-refuses-late` (needs the zig toolchain and a Vec lowering that
keeps the method surface).

## Templates

A template is a function, not a pattern language: it returns cases, so the
concrete values that once broke a record live in Python where they can be
read, not in a placeholder string that has to be interpreted.

| Template | Kind | What it pins down |
| --- | --- | --- |
| `scope_let_chain` | program | `result { let ... let! ... }`: a plain `let` before the first `let!`, two `let!` where the second fails, and a binding set with no tail value (`E003`) |
| `scope_struct_literal` | program | `result { v: 7 }` stays a struct literal when a struct is named `result` |
| `scope_empty` | program | bindings without a tail value are `E003`, at the brace |
| `host_type_associated_fn` | program | `String::new()` exists and grows; each host type keeps its own spelling |
| `stmt_kind_defer` | probe | `parse_statement_kind("defer cleanup();")` is `defer`, and `let` still is `let` (control) |
| `token_span_literal` | probe | a string token's span includes both quotes; an identifier's span is unchanged (control) |
| `group_mismatch` | probe | `{ [1, 2) }` is an error, not a group; nested generics still split (control) |
| `struct_body_anchor` | probe | `struct Empty;` has no fields; an attribute's `{` is not the body |
| `extend_method_helper` | program | `#[extend]` on `String`, `i64` and `Vec<i64>`; a plain `impl` stays a method (control) |
| `method_reference_member` | program | `map(&.x)` reads a field; `map(&.len)` calls a language method (control) |
| `guard_option_none` | program | a `None` takes the else branch; a `bool` guard is unchanged (control) |
| `unit_declared_scale` | program | `as` folds a declared scale; an unrelated base unit is `E017` (control) |
| `unit_suffix_on_hex` | program | `0x10_ms` is `E017`; `10_ms` still runs (control) |
| `unit_annotation_typo` | program | `f64<mss>` in a parameter or return type is `E017`; a declared `f64<ms>` annotation runs (control) |
| `free_callee_not_declared` | program | `println("hi")` is `E003` in `check` and `run` alike, and so is a path member nothing defines; a macro call and a closure binding still run (control) |
| `scope_question_bind` | program | two `?` bindings succeed; the first failure leaves the scope with the error |
| `derive_attribute_list` | program | `#[derive(PartialEq, Debug)]` compares and prints the language shape; `{}` normalises a bool (control) |
| `rtld_handle_value` | probe | `RTLD_DEFAULT` carries the platform's spelling (`-2` on darwin, `0` elsewhere) |
| `antibug_rule_ids` | probe | `check_rule_sheet()` finds no rule or check citing a missing partner |

`none` is not a template: it is the absence of one, and it now has to explain
itself in `Template-note` so an oversight cannot look like a deliberate gap.

## What the generator does with a record

1. Read every block through `tools/bug_index.py`, so an invalid record stops
   the generator before it produces a misleading case.
2. Call the template named by `Gen-template`; the template decides the
   skeleton and the record supplies the id the cases are filed under.
3. Write one `.poly` per `program` case with a three-line header — record id,
   template, expected outcome — so a failure points back at history:

   ```poly
   // bug: scope-body-misparse
   // template: scope_let_chain
   // expect: stdout ['3']
   ```

   `probe` cases have no file: they are an expression against the front-end
   API and live in the manifest only.
4. Check the coverage: a record that names a template must produce at least one
   case, and a record with `none` must carry its `Template-note`. `--report`
   prints the same ledger for a reader.
5. `Fixed: true` cases are regressions and must pass. `Fixed: false` cases
   carry `known_failure` and run as `xfail(strict=False)` — an unexpected
   pass is not a failure, because fixing the bug is the point. A `control`
   case asserts behaviour the defect never touched and is never marked, so it
   keeps passing while the record is open. No record is open today: the six
   found by probing the R1/R2 surfaces were closed in `c021224`, and each one
   is pinned by a named test in `tests/test_probe_regressions.py` rather than a
   generated case.

The generator does not invent bugs, and it does not run the cases: it writes
them where `pytest` already looks. A record with no template is still worth
keeping; it is the sentence a future generator will need.
