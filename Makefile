# Every tool runs inside the project environment, so `make` never picks up a
# system-wide pytest or ruff of a different version. A checkout that already
# has `.venv` uses it directly: `uv run --frozen` re-resolves the whole lock
# on some hosts, which turns a five-second smoke loop into a twenty-minute
# rebuild. A fresh clone without `.venv` still goes through uv, and
# `--frozen` refuses to rewrite uv.lock mid-run: a gate that silently
# upgrades a dependency is not a gate. Refresh the lock with `uv lock`.
UV ?= uv
UV_RUN ?= $(UV) run --frozen
# Every artifact a make target creates lives under build/, including the
# native and Zig caches that otherwise default to ~/.cache.
export POLYGLOT_CACHE_DIR := $(abspath $(BUILD))/cache
ifeq ($(wildcard .venv/bin/python),)
PYTHON ?= $(UV_RUN) python
PYTEST ?= $(UV_RUN) pytest
RUFF ?= $(UV_RUN) ruff
PYLINT ?= $(UV_RUN) pylint
else
PYTHON ?= .venv/bin/python
PYTEST ?= .venv/bin/python -m pytest
RUFF ?= .venv/bin/python -m ruff
PYLINT ?= .venv/bin/python -m pylint
endif

# Everything the build writes lands here; `make clean` is one rm.
BUILD ?= build
ARTIFACTS ?= .artifacts

.PHONY: help setup core test test-fast test-slow docs-serve release lint lint-errors lint-comments format \
        format-check matrix docs-sync skip-check cross-consistency check check-fast finish \
        clean clean-all distclean list-skipped bench antibug bug-index boundaries \
        corner-cases corner-cases-check lowering-diff check-lowering check-shared-lowering \
        smoke fuzz fuzz-sanity fuzz-fast fuzz-deep fuzz-deep-layered fuzz-diff fuzz-campaign \
        fuzz-explore fuzz-baseline fuzz-state fuzz-check fuzz-triage ffi-export \
        fuzz-backends fuzz-backends-list \
        bugfix-lint audit

help:
	@echo "make core         front end + analysis only (no Rust, no Zig)"
	@echo "make test         the default lane (excludes slow, jit, integration)"
	@echo "make test-slow    the slow lane (native and toolchain tests)"
	@echo "make check        the gate: format, lint, docs, parity, skips"
	@echo "make check-fast   the static half of the gate: no test run"
	@echo "make smoke        a short loop: lint, FFI gate, R1 and export tests"
	@echo "make cross-consistency  both backends on the same bad source"
	@echo "make list-skipped  every skip on this host, with reason and lane"
	@echo "make bench        the micro benchmark set, JSON under build/bench"
	@echo "make antibug      the mechanical half of docs/antibug/rules.md"
	@echo "make bug-index    validate the BUG blocks in NOTES.md, JSON under build/reports"
	@echo "make boundaries    fail when core code imports an experiment"
	@echo "make corner-cases expand those records into tests/cases/bug"
	@echo "make lowering-diff  three-way report: reference tree vs both lane seams"
	@echo "make check-lowering  that report plus its tests, as a gate"
	@echo "make check-shared-lowering  the emitting half: three lanes vs the reference stdout (compiles C and Zig)"
	@echo "make fuzz          50 000 cases through the layered driver (state-aware;"
	@echo "                   every 5th run targets the hot labels, FUZZ_HOT_EVERY=0 off)"
	@echo "make fuzz-sanity   every seed once: a smoke test for a lowering change"
	@echo "make fuzz-fast     the 50 000-case sweep through the older single-funnel driver"
	@echo "make fuzz-deep     the C lane on every sampled case (needs cc)"
	@echo "make fuzz-deep-layered sampled C lane plus ASan/UBSan through the layered driver"
	@echo "make fuzz-diff     every Nth clean case also builds Zig and C -O2 (needs zig, cc)"
	@echo "make fuzz-campaign one worker pool, several rounds against the same store"
	@echo "make fuzz-explore no differential lane; refusals count as front-end coverage"
	@echo "make fuzz-baseline every seed once, with a parity table"
	@echo "make fuzz-state    what the store remembers: states, coverage, hot labels"
	@echo "make fuzz-triage   re-prove and reduce a run's candidates after the fact"
	@echo "make fuzz-backends the five optional fuzz backends, each within its budget"
	@echo "make fuzz-backends-list  which of them can run on this machine"
	@echo "make ffi-check     every pub fn in examples/ffi against the FFI contract"
	@echo "make ffi-export    write math.py / math.c / math.h / math.zig into build/ffi"
	@echo "make finish       the gate plus a verdict line and head commit"
	@echo "make clean        remove build output"
	@echo "make clean-all    also remove caches, test temp trees, artifacts"
	@echo "make distclean    also remove .venv (rebuild with 'uv sync')"

# Front end, analysis, diagnostics and CLI: no Rust or Zig toolchain needed.
core:
	$(PYTEST) -q -m core_only

test:
	$(PYTEST) -q

# The loop to run while editing, not the gate: lint, the FFI contract, and the
# modules a change to the front end or the exporter touches. `make check` is
# still the thing that must pass before a commit.
SMOKE_TESTS = tests/test_r1_units.py tests/test_r1_did_you_mean.py \
	tests/test_r1_free_call_names.py tests/test_r1_guard_optional_chain.py \
	tests/test_ffi_export.py tests/test_ffi_export_fuzz.py tests/test_ffi_surface.py \
	tests/test_fuzz_triage.py tests/test_function_arguments.py \
	tests/test_ffi_export_run.py tests/test_ffi_export_structs.py

smoke:
	$(PYTHON) -m ruff check .
	$(PYTHON) tools/ffi_check.py --quiet
	$(PYTEST) -q $(SMOKE_TESTS)

test-slow:
	$(PYTEST) -q -m "slow and not jit and not integration"

skip-check:
	$(PYTHON) tools/check_skips.py

# Not part of `check`: it re-runs the default lane just to inventory the skips,
# which is a reviewer's question rather than a gate.
list-skipped:
	$(PYTHON) tools/list_skipped.py --json $(BUILD)/reports/skips.json

# The `auto` rules of docs/antibug/rules.md: cheap, static, no toolchain.
antibug:
	$(PYTHON) tools/antibug.py

# The BUG blocks in NOTES.md: one per defect that reached a commit. The
# corner-case generator reads the same file, so a malformed record is a gate
# failure rather than a generator surprise later.
bug-index:
	$(PYTHON) tools/bug_index.py --json $(BUILD)/reports/bugs.json

# The export surface: every `pub fn` in examples/ffi must be callable from
# Python, C99 or Zig under the contract in docs/ffi.md.
ffi-check:
	$(PYTHON) tools/ffi_check.py --quiet

# Write the artifacts docs/ffi.md promises. A backend that cannot carry a file
# refuses it and this target fails, so a broken export cannot look green.
ffi-export:
	$(PYTHON) -m tools.ffi_export examples/ffi/math.poly --out-dir $(BUILD)/ffi

boundaries:
	$(PYTHON) tools/boundaries.py --json $(BUILD)/reports/boundaries.json

# The fuzzer reads the repo in place, so it prefers the checkout's interpreter:
# a `uv run --frozen` there can rebuild the editable package, which is minutes
# before a single case has run.
FUZZ_PY ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,$(PYTHON))
FUZZ_CASES ?= 50000
FUZZ_SECONDS ?= 300
FUZZ_JOBS ?= $(shell getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)
# Every Nth run spends its budget on the labels that cleared the hot gate.
FUZZ_HOT_EVERY ?= 5
FUZZ_TRIAGE_PATH ?= $(BUILD)/fuzz/c99_1m/artifacts
# How many clean cases pay for the second and third emitter.
FUZZ_DIFF_EVERY ?= 4
# How many times the persistent campaign reschedules inside one pool.
FUZZ_ROUNDS ?= 4

# The five-minute pass: the shared Python lane against the reference, thousands
# of cases per second, coverage merged back into build/fuzz/coverage.json.
fuzz-fast:
	$(FUZZ_PY) tools/fast_fuzz.py --cases $(FUZZ_CASES) --seconds $(FUZZ_SECONDS) \
		--workers $(FUZZ_JOBS) --artifacts $(BUILD)/fuzz/fast

# The C-lane oracle costs a `cc` build per case, so it is sampled, not swept.
fuzz-deep:
	$(FUZZ_PY) tools/fast_fuzz.py --cases 3000 --seconds 240 --workers $(FUZZ_JOBS) \
		--c99-every 1 --artifacts $(BUILD)/fuzz/deep

fuzz-baseline:
	$(FUZZ_PY) tools/fast_fuzz.py --baseline --artifacts $(BUILD)/fuzz/baseline

# The layered driver: state-aware schedule, three-layer oracle, executable
# artifacts. `--minimize` is off by default because a reduction re-runs the
# oracle and would eat into the five-minute budget.
fuzz:
	$(FUZZ_PY) tools/fuzz_driver.py --cases $(FUZZ_CASES) --seconds $(FUZZ_SECONDS) \
		--workers $(FUZZ_JOBS) --mode fast --hot-every $(FUZZ_HOT_EVERY) \
		--artifacts $(BUILD)/fuzz/ultimate

fuzz-sanity:
	$(FUZZ_PY) tools/fuzz_driver.py --mode sanity --workers $(FUZZ_JOBS) \
		--artifacts $(BUILD)/fuzz/sanity

# Deep mode pays a `cc` build (and optionally sanitizers) on every Nth clean
# case; N defaults to 8 so the pass stays near the fast one in wall time.
fuzz-deep-layered:
	$(FUZZ_PY) tools/fuzz_driver.py --cases 3000 --seconds 240 --workers $(FUZZ_JOBS) \
		--mode deep --every 8 --sanitize --artifacts $(BUILD)/fuzz/deep-layered

# The differential lane: the same source through Zig and through C at -O2.
# The C build in deep mode is switched off with a sample rate nothing reaches,
# because the point of this target is the other two emitters, not layer three.
fuzz-diff:
	$(FUZZ_PY) tools/fuzz_driver.py --cases 400 --seconds 240 --workers $(FUZZ_JOBS) \
		--mode deep --every 100000 --diff-every $(FUZZ_DIFF_EVERY) \
		--artifacts $(BUILD)/fuzz/diff

# Coverage first: the differential lane stays off, so a case that reaches a new
# label still earns credit when its emitter refuses the node. This is the pass to
# run when the backlog table is long, because every refusal it converts to a
# reached label is one less owed verification afterwards.
fuzz-explore:
	$(FUZZ_PY) tools/fuzz_driver.py --cases $(FUZZ_CASES) --seconds $(FUZZ_SECONDS) \
		--workers $(FUZZ_JOBS) --mode explore --rounds $(FUZZ_ROUNDS) \
		--artifacts $(BUILD)/fuzz/explore

# One pool, many rounds. A round is a reschedule: newly harvested seeds join the
# corpus, hot labels move, energy is recomputed. Restarting the drinker used to
# pay the import cost again every few hundred cases.
fuzz-campaign:
	$(FUZZ_PY) tools/fuzz_driver.py --cases $(FUZZ_CASES) --seconds $(FUZZ_SECONDS) \
		--workers $(FUZZ_JOBS) --mode fast --rounds $(FUZZ_ROUNDS) \
		--hot-every $(FUZZ_HOT_EVERY) --artifacts $(BUILD)/fuzz/campaign

fuzz-state:
	$(FUZZ_PY) -c "from pathlib import Path; from tools import fuzz_state as s; \
	c = s.load(Path('$(BUILD)/fuzz/state.json'), repo=Path('.')); \
	print(c.counts()); print(f'{c.coverage():.0%} of {len(c.targets)} labels, runs={c.runs}, cases={c.cases}'); print('hot:', c.hot())"

fuzz-triage:
	$(FUZZ_PY) tools/fuzz_triage.py $(FUZZ_TRIAGE_PATH) --attempts 200

fuzz-check:
	$(PYTEST) -q tests/test_fast_fuzz.py tests/test_fuzz_state.py \
		tests/test_fuzz_oracles.py tests/test_fuzz_artifacts.py tests/test_fuzz_driver.py \
		tests/test_fuzz_grammar.py tests/test_fuzz_triage.py tests/test_lane_gaps.py \
		tests/test_lane_yield.py tests/test_generator_delegate.py \
		tests/test_suspend_frame.py \
		tests/test_condition_typing.py tests/test_block_scoping.py \
		tests/test_pattern_scoping.py tests/test_std_iter_stdlib.py \
		tests/test_empty_suite.py tests/test_return_context.py \
		tests/test_function_arguments.py tests/test_ffi_export_run.py

# The Phase 2 observer: for each R1 feature, `match` means both lanes still
# desugar through the same named seam; a missing seam is a drift, and a drift
# not listed in lowering_allowlist.toml fails the target. It compares seams
# rather than trees because the lanes are free to lower differently, and only
# the seam and the erased unit are contractual.
lowering-diff:
	$(PYTHON) tools/lowering_report.py

check-lowering:
	$(PYTEST) -q tests/test_lowering.py tests/test_lowering_diff.py \
		tests/test_lowering_adapter.py tests/test_lowering_golden.py \
		tests/test_lowering_coverage.py
	$(PYTHON) tools/lowering_report.py

# Slow on purpose: every corpus case is compiled with cc and zig and its
# stdout compared to the reference backend. Not part of `make check`.
check-shared-lowering:
	$(PYTEST) -q tests/test_shared_lowering.py
	$(PYTHON) tools/lowering_golden.py
	$(PYTHON) tools/lowering_coverage.py --check

# Version pins against the files that use them: the python floor the linter
# parses, one floor per project, and CI literals that must equal the toolchain
# file. Notes (a bare dev requirement) are printed but do not fail; --strict
# refuses them for a caller who wants a reproducible install.
audit-deps:
	$(PYTHON) tools/audit_deps.py


corner-cases-check:
	$(PYTHON) tools/corner_cases.py --check

# Translated README/CONTRIBUTING pages: stale fingerprints, a heading or link
# that the English has and the translation lost, a switcher listing a page
# nobody wrote. A missing translation is coverage, not a failure.
md-i18n-check:
	$(PYTHON) tools/md_i18n.py --check

# Regenerate the corner cases from the records. `--check` in the gate compares
# the manifest instead of writing it, so a record edited without regenerating
# fails here rather than silently losing its cases.
corner-cases:
	$(PYTHON) tools/corner_cases.py

# The ledger as a table: which record still has no generated case, and why.
corner-cases-report:
	$(PYTHON) tools/corner_cases.py --report

bench:
	$(PYTHON) bench/run_bench.py --json $(BUILD)/reports/bench.json

lint:
	$(RUFF) check .

lint-errors:
	$(PYLINT) -E .

# Comments stay English; CJK is only allowed when a comment quotes a CJK
# string that really ships (write it inside backticks).
lint-comments:
	$(PYTHON) tools/audit_comments.py

format:
	$(RUFF) format .

format-check:
	$(RUFF) format --check .

docs-sync:
	$(PYTHON) tools/check_docs_sync.py
	$(PYTHON) -m tools.spec_order --check

# What the scope walk refuses over the checked-in programs. `examples` is a
# corpus, not a test: a finding here is a name no scope binds, which `check`
# now refuses too, so the gate and the compiler agree.
name-resolution:
	$(PYTHON) -m tools.name_resolution --check examples stdlib

cross-consistency:
	$(PYTHON) tools/cross_consistency.py

# The cross-backend value matrix. Kept out of `check` on purpose: it builds
# c99/zig artifacts, which is seconds-to-minutes depending on the host's
# toolchains. `--strict` means a lane that cannot express a case must own an
# EX id in matrix/exclusions.json instead of quietly skipping.
matrix:
	$(PYTHON) tools/matrix_runner.py --strict

# Ordered cheapest first, so a formatting slip fails in a second instead of
# after pylint and the full fast suite. skip-check is last because it re-runs
# every default-lane test to record the skips; cross-consistency sits before
# it because it is ten compiles, not four thousand.
check: antibug bug-index ffi-check boundaries audit-deps corner-cases-check check-lowering md-i18n-check format-check lint lint-comments docs-sync cross-consistency lint-errors bugfix-lint skip-check

# The static half of `check`, without the two steps that run the suite
# (`skip-check` re-runs the default lane to inventory skips). Seconds, not
# minutes, so it can run on every edit; `check`/`make finish` stay the gate a
# commit has to pass.
check-fast: antibug bug-index ffi-check boundaries audit-deps corner-cases-check format-check lint lint-comments docs-sync cross-consistency lint-errors

bugfix-lint:
	$(PYTHON) tools/bugfix_bot.py lint-audit

# Everything a tranche has to pass, plus a verdict line and the head commit.
finish:
	$(PYTHON) tools/finish.py

# Build output only. Safe to run at any time: nothing here is source.
audit:
	$(PYTHON) tools/auto_audit_fix.py --dry-run

clean:
	rm -rf $(BUILD)

# Build output plus every cache and test tree this repo can create.
clean-all:
	rm -rf $(BUILD) $(ARTIFACTS) .pytest_cache .ruff_cache .mypy_cache .cache
	find . -name "__pycache__" -type d -prune -exec rm -rf {} +

# Adds the virtualenv and the editable-install metadata. `uv sync` rebuilds.
distclean: clean-all
	rm -rf .venv *.egg-info

# ---------------------------------------------------------------------------
# The optional backends.  Each is a different search over the same oracle, and
# each is optional: `make fuzz-backends-list` says which of them this machine
# can run, and `make fuzz-backends` runs the ones it can and skips the rest with
# a reason.  A backend that is not installed is never an error.
# ---------------------------------------------------------------------------
FUZZ_BACKEND_SECONDS ?= 120
FUZZ_HARVEST ?= 100

fuzz-backends-list:
	$(FUZZ_PY) tools/fuzz_engines.py --list

fuzz-backends:
	@for backend in hypothesis atheris grammarinator schemathesis; do \
		echo "--- $$backend"; \
		$(FUZZ_PY) tools/fuzz_engines.py $$backend --seconds $(FUZZ_BACKEND_SECONDS) \
			--harvest $(FUZZ_HARVEST) || exit $$?; \
	done
	@echo "--- hypofuzz (long run, off by default; make fuzz-hypofuzz)"

# HypoFuzz never returns on its own, so it is a separate target with its own
# budget rather than part of the loop above.
fuzz-hypofuzz:
	$(FUZZ_PY) tools/fuzz_engines.py hypofuzz --seconds $(FUZZ_BACKEND_SECONDS)

setup:
	$(UV) sync --extra dev

.PHONY: test-fast docs-serve release mutation

test-fast:
	$(PYTEST) -q -m "not slow"

docs-serve:
	$(PYTHON) -m api.cli docs --serve

release:
	$(UV) build

mutation:
	$(PYTHON) -m mutmut run --paths-to-mutate api/diag_tools.py
