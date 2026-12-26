# Copilot instructions for this repository

- Write every commit message in English. Describe the reason for the change,
  not only the files touched. Use one or two sentences.
- Keep code comments and documentation in English, even when an issue or chat
  that started the change was written in another language.
- Before committing, run the checks named in `docs/test-guide.md`. Run
  `ruff format --check .` and `ruff check .` so formatting drift does not turn
  a green commit into a red one.
- Do not commit generated build output, caches, or test-count changes without
  updating the matching translations and `SPECIFICATION.md` (see
  `tools/check_docs_sync.py`).
- Never use `pull_request_target` in GitHub workflows.
