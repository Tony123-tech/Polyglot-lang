.PHONY: core test test-slow lint lint-comments format format-check docs-sync check finish

# Front end, analysis, diagnostics and CLI: no Rust or Zig toolchain needed.
core:
	pytest -q -m core_only

test:
	pytest -q

test-slow:
	pytest -q -m "slow and not jit and not integration"

skip-check:
	python3 tools/check_skips.py

lint:
	ruff check .

lint-errors:
	pylint -E .

# Comments stay English; CJK is only allowed when a comment quotes a CJK
# string that really ships (write it inside backticks).
lint-comments:
	python3 tools/audit_comments.py

format:
	ruff format .

format-check:
	ruff format --check .

docs-sync:
	python3 tools/check_docs_sync.py

check: lint lint-errors lint-comments format-check docs-sync skip-check

# Everything a tranche has to pass, plus a verdict line and the head commit.
finish:
	python3 tools/finish.py
