PYTHON ?= python3

.PHONY: help test golden bench syntax all clean

help:
	@echo "make test     run the 223-case suite, diff IR against tests/golden, check diagnostics"
	@echo "make golden   rewrite the golden IR snapshots from the current compiler"
	@echo "make bench    generate and run the 200-function throughput benchmark"
	@echo "make syntax   generate and run the 200-function syntax mix program"
	@echo "make clean    remove build output and caches"

# The gate: exits non-zero if any case fails, any IR snapshot drifted, or any
# diagnostic changed wording or position.
test:
	$(PYTHON) tests/run_suite.py -q --check-golden
	$(PYTHON) tests/check_messages.py

golden:
	$(PYTHON) tests/run_suite.py --update-golden -q

bench:
	$(PYTHON) bench_fns.py 200

syntax:
	$(PYTHON) gen_syntax_200.py 200

all: test bench syntax

clean:
	rm -rf build tests/__pycache__ __pycache__ tests/.tmp_case.ll tests/.tmp_case.bc
