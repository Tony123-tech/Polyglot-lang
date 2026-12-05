.PHONY: core test test-slow lint lint-errors format format-check docs-sync check finish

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

format:
	ruff format .

format-check:
	ruff format --check .

docs-sync:
	python3 tools/check_docs_sync.py

check: lint lint-errors format-check docs-sync skip-check

# Everything a tranche has to pass, plus a verdict line and the head commit.
finish:
	python3 tools/finish.py
