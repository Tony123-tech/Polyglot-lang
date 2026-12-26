# SPEC version history and diffs

`SPECIFICATION.md` is the source of truth for language rules. To review what
changed between two tagged releases, run:

```sh
git diff v0.4.0..v0.5.0 -- SPECIFICATION.md
```

The GitHub compare view gives the same result with links:

```text
https://github.com/Tony123-tech/Polyglot-lang/compare/v0.4.0...v0.5.0
```

When you change a numbered rule, update `SPECIFICATION.md` in the same change
as the code, and add one line to `CHANGELOG.md` that names the section number.
The test counts and error-code examples stay in sync through
`python3 tools/check_docs_sync.py`.

## v0.5 highlights

- Standard library documentation is generated under `docs/stdlib/`.
- Diagnostics have per-code pages under `docs/errors/`.
- Error output supports SARIF 2.1.0, short text and JSON fields with a schema
  version.
- The CLI has baseline checks, ignore rules and machine-readable doctor and
  version output.
