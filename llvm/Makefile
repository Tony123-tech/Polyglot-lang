PYTHON ?= python3

.PHONY: help test golden bench syntax all clean

help:
	@echo "make test     run all 200 syntax cases and diff IR against tests/golden"
	@echo "make golden   rewrite the golden IR snapshots from the current compiler"
	@echo "make bench    generate and run the 200-function throughput benchmark"
	@echo "make syntax   generate and run the 200-function syntax mix program"
	@echo "make clean    remove build output and caches"

# The gate: exits non-zero if any case fails or any IR snapshot drifted.
test:
	$(PYTHON) tests/run_suite.py -q --check-golden

golden:
	$(PYTHON) tests/run_suite.py --update-golden -q

bench:
	$(PYTHON) bench_fns.py 200

syntax:
	$(PYTHON) gen_syntax_200.py 200

all: test bench syntax

clean:
	rm -rf build tests/__pycache__ __pycache__ tests/.tmp_case.ll tests/.tmp_case.bc
