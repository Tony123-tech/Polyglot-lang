# DX roadmap — executing agent brief

**This file is temporary.** It exists only to carry the corrected prompt across
machines. When the fourth batch lands, delete it in that same commit
(`git rm TEMP-DX-COORDINATION.md`) and say so in the commit message. Do not move
it into `docs/` and do not keep it as a changelog.

You are implementing 20 developer-experience improvements for `polyglot-lang`,
in four batches, with `pytest -q` green between batches. The list of items is
unchanged; the parts below are the corrections and contracts that the original
prompt did not carry.

## 1. Ground truth, measure it yourself

- **Do not hard-code a baseline.** The numbers in the original prompt
  (3105 passed / 3 skipped / 648 deselected) come from a machine with rust, zig
  and wasmtime installed, where most skips become passes. This VM reports
  **3016 passed / 92 skipped / 648 deselected** for the fast profile and
  **646 passed, 3108 deselected** for `-m slow` at `34415ce`.
- Record what *your* machine prints, in this order: `pytest -q --collect-only`
  (total + deselected), `pytest -q`, `pytest -q -m slow`.
- The baseline lives in exactly three places and they must agree:
  `README.md` ("Current test status", ~line 452), `SPECIFICATION.md` §12.1
  (~line 819), `NOTES.md` ("Latest baseline", ~line 27).
- `tools/check_docs_sync.py` only compares passed / skipped / deselected, and
  its slow regex only parses passed + deselected — keep the slow line in the
  same shape as the existing one.
- `tools/lint_docs.py` enforces the document invariants; run it too.

## 2. Shared checkout protocol

Another agent has been editing this same working tree. Assume it still is.

- Commit with explicit paths: `git add <path> <path> && git commit`. **Never**
  `git add -A`, `git add .`, `git commit -a`.
- Never `git stash`, `git checkout -- .`, `git reset --hard`, or `git clean`
  while foreign modifications are present.
- Before your first batch: `git status --short` and decide, per file, whether a
  modification is yours. If it is not yours, leave it alone and do not commit
  it.
- Baseline is a single-writer field. Whoever commits last re-measures and
  updates the three sites; if you are not last, do not touch the numbers.

**Reserved while the ownership slice lands** (it changes message text and the
fix payload you are about to build on):

```
backends/move_check.py
backends/borrow_checker.py
api/visualizer.py
tests/test_m7_diagnostics.py
```

Read them, build on them, but do not rewrite them. When that slice is in, these
four are the contract described in §3.

## 3. What already exists — build on it, do not fork it

- `backends/move_check.MoveError` — `code = "E009"`, fields `name`,
  `moved_at`, `line`, `col`, `span`, `kind` in {moved, field, index},
  `move_span` (character span of the identifier that did the move), and
  attributes `headline`, `reason`, `help_text`. `format()` prints the five
  lines, ending `note: ownership rules enforced before lowering`.
- `backends/borrow_checker.BorrowError(MoveError)` — same fields plus
  `fn_name`, `headline`, `move_span`; `kind` in {drop, double-drop, moved, borrow}.
- `api/visualizer.FixHint(message, edits)` where `edits` is a list of LSP
  `TextEdit` dicts (`{"range": {...}, "newText": ...}`), already shared by
  `check --error-format json`, the CLI and the language server.
  `fix_hint()` covers `E001` (inserts " as u8"), `E002`/`E003`/`E006`
  (message only) and `E009` (inserts `.clone()` at the move site when the span
  is known; never for a span that came from an included file).
- Five-line format is pinned by tests: `tests/test_move_parity.py` asserts the
  first line, and `tests/test_m7_diagnostics.py` pins the note line. Add new
  material *after* the `at:` line rather than editing the five.

## 4. Corrections to the items

**1 — source-highlighted errors.** Add the frame (gutter, caret run, up to two
lines either side) after the `at:` line, driven by the error's `span`/`line`/
`col`. Keep the five lines byte-identical; a frame is an addition, not a
reformat. Recompute the caret run from `span` against the source text, and
refuse to draw a frame when the span is out of range or came from another file.

**2 — `polyglot fix`.** `FixHint` already carries `edits`; do not introduce a
second representation. If byte offsets are convenient for the writer, derive
them from `edits` through one shared helper — `range` positions are (line,
character) pairs, the source is UTF-8, and character offsets are not byte
offsets once a non-BMP character appears. `fix` applies only edits the compiler
already produced, refuses to rewrite a file that does not parse, is a no-op
with a clear message when `edits` is empty, and never "fixes" by guessing.
Suggested spellings: `polyglot fix <file>` applies, `--check` reports without
writing.

**3 and 14 — `textDocument/codeAction`.** One handler, two kinds: quick fixes
from `fix_hint`, and the refactor you choose (say, extract-function) under the
`refactor` kind. Do not ship two handlers that disagree about ranges.

**5 — E009 ownership path.** `moved_at`, `line`, `help_text` and `move_span`
already exist; the path visualisation is a rendering of those fields
(`moved here` at `moved_at`, `used after move` at `line`), not a new analysis.
Do not re-derive the move site inside the formatter.

**11, 12, 15 — hover, definition, document symbols.** These need the same
symbol table; build one index pass over the checked program and share it. Hover
shows the declared type and the declaration site; definition resolves
functions, parameters and `let` bindings; document symbols follow the LSP
`DocumentSymbol` hierarchy (nested functions inside `impl`), not a flat list.

**13 — semantic tokens.** Emit only token types the grammar can actually
distinguish, and be honest in the README about which ones are not emitted yet.
Delta encoding: every token is 5 integers, positions are relative to the
previous token, and the first token is relative to line 0 / character 0.

**6 — `polyglot repl`.** `code.InteractiveConsole` over the Python backend.
A statement that fails to compile must print the standard diagnostic and
continue the session, not exit. No `eval` of arbitrary Python.

**7 — `polyglot new --tutorial`.** The tutorial file has to stay runnable: if it
contains a deliberate error, the surrounding text must say which line is broken
and what to do, and `new --tutorial` must not be used by any test that expects
`run` to succeed on the scaffold.

**8 — `run --watch`.** Polling with stdlib only (no `watchdog`); debounce
writes; `Ctrl-C` exits cleanly; tests drive it with a short interval and a
temp file, never with a 1 s wall-clock sleep loop.

**9 — `polyglot doctor`.** Report every tool with found/not-found and version,
exit 0 when the Python lane works even if rust/zig/wasmtime are absent, and
never require an installed toolchain in tests.

**10 — `polyglot bench`.** Print measured numbers and say they are
informational. Do not gate CI on wall-clock ratios; a loaded machine would make
it flaky.

**16 — `docs/cheatsheet.md`.** Cross-link it from the README and keep the
examples in it runnable (same programs the examples suite compiles).

**17 — examples.** Every example must still pass the existing example runner;
"has explanatory comments" is not a licence to change behaviour or output.

**18 — `docs --serve`.** Stdlib `http.server`, bind `127.0.0.1`, port 0 in tests
and print the chosen port. No external fetches, no directory traversal outside
the docs root.

**19 — `polyglot upgrade`.** Network access is optional: honour a timeout,
degrade to a clear offline message, and never install anything — print the pip
command only.

**20 — VS Code skeleton.** Manifest, grammar, snippets, README. No build step,
no `node_modules`, no compiled artefact in the tree.

## 5. Batch ritual

After each batch, in this order, and fix before moving on:

```
pytest -q
ruff check .
python tools/check_docs_sync.py
python tools/lint_docs.py
```

For a slow-lane change also run `pytest -q -m slow`. Do not proceed to the next
batch with a failure you cannot explain.

Per item: update the files, add at least one pytest test (editor features may
live in the LSP suite — say which), and update `README.md` /
`SPECIFICATION.md` / `NOTES.md` only where the contract actually changed. A new
flag belongs in all three; a bug fix belongs in `NOTES.md`.

## 6. Standing rules

- English in code, comments, commit messages and docs. Professional, calm,
  understated. No hype, no exclamation marks, no "revolutionary".
- `requires-python >= 3.10`, ruff `target-version = "py310"`. No new runtime
  dependency without saying why in `NOTES.md`.
- If an item needs an architectural rewrite, skip it and report what it would
  cost. Do not half-build it.
- Do not reformat files you are not changing; the diff is part of the review.
- When you are done, delete this file (`git rm TEMP-DX-COORDINATION.md`) in the
  commit that closes the fourth batch, and list the four batch commits in the
  message.
