# Triage labels

One label per axis, assigned when an issue is first read. Two axes are allowed
together (for example `backend-c99` + `bug`); the rest are exclusive.

## Kind (exactly one)

| label | use for |
| --- | --- |
| `bug` | behaviour contradicts SPEC, or a host exception replaces a diagnostic |
| `feature-rfc` | new language or toolchain surface; needs a document in `docs/r2` or `docs/round1` before code |
| `docs` | the shipped behaviour is right and the document is wrong or missing |
| `tooling` | gate, CI, benchmark, packaging; no language surface changes |
| `chore` | versions, formatting, file moves with no behaviour change |

## Area (one or more)

| label | use for |
| --- | --- |
| `core-frontend` | lexer, parser, AST, shared analysis |
| `backend-python` | the Python translator and its runtime helpers |
| `backend-native` | Rust codegen and the PyO3 lane |
| `backend-c99`, `backend-zig`, `backend-wasm`, `backend-jit` | an optional lane |
| `diagnostics` | codes, messages, suggestions, i18n catalogues |
| `dx` | CLI, `explain`, `new`, LSP |

## Status (exactly one, at most)

| label | meaning |
| --- | --- |
| `deferred` | decided not to do for now; must name the reason in the issue |
| `blocked` | waiting on a toolchain, a decision or another issue |
| `security-note` | the issue concerns a documented limit rather than a defect; it points at `SECURITY.md` |

## Rules that matter more than the labels

1. A `bug` that a test would have caught also gets the test. An issue closed
   without one is reopened.
2. `feature-rfc` does not get code before the document states what each backend
   does: implement, refuse by name, or erase before lowering.
3. `deferred` without a reason is not a triage decision, it is a lost thread.
4. A capability gap that is already documented in `SECURITY.md` or
   `docs/backend-matrix.md` is `security-note`, not `bug`; a gap that is
   undocumented is `bug` until the document catches up.
