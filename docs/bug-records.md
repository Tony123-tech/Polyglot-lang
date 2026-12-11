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
  family is derivable from this incident yet". A name is a promise in the
  other direction: `tools/corner_cases.py` runs every name in the index or
  fails, so a name it does not implement cannot be silently skipped (AB-098),
  and a template no record names fails the same way.
- Blocks are delimited by `<!-- BUG: id -->` and `<!-- END BUG -->`; a
  stray opener or closer is an error, not a comment.

## Status

`tools/corner_cases.py` exists and reads these blocks. `make bug-index` holds
the records; `make corner-cases` expands them into `tests/cases/bug/`;
`make corner-cases-check` (part of `make check`) fails when a record was
edited without regenerating, or when a template name and an implementation
drifted apart in either direction.

The current index holds 14 records, all fixed. Five of them carry templates —
`scope-body-misparse` (`scope_let_chain`, `scope_struct_literal`, `scope_empty`),
`string-new-bare-new` (`host_type_associated_fn`), and the four front-end
records (`stmt_kind_defer`, `token_span_literal`, `group_mismatch`,
`struct_body_anchor`); the rest say `none`, because their fix is pinned by a
named test already. Fourteen cases come out of that, and all fourteen pass.

`parser-guard-token-slice` is the one fixed record with `none`: its defect was
a slice that leaned on the lexer emitting no trivia, and a case for it would
need a lexer that emits trivia — testing the fake, not the slice.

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

`none` is the ninth name in the index and has no implementation: a case for
`parser-guard-token-slice` would need a lexer that emits whitespace, so the
record carries the reasoning instead of a test that cannot fail.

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
4. `Fixed: true` cases are regressions and must pass. `Fixed: false` cases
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
