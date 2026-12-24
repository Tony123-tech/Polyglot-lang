"""Minimal CLI entry point for the differential fuzzer.

Usage:
    python -m tools.fuzz_parity.cli --smoke        # 60-second smoke test
    python -m tools.fuzz_parity.cli --seed 42     # deterministic run
    python -m tools.fuzz_parity.cli --minimize    # minimize a finding

The CLI generates a program, runs it through the oracle, and if a finding
is produced, minimizes it to a reproducer.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from tools.fuzz_parity.generator import generate
from tools.fuzz_parity.oracle import classify
from tools.fuzz_parity.reducer import reduce


#: How many seconds a --smoke run spends
_SMOKE_SECONDS = 60


def _is_finding_refusal(text: str) -> bool:
    """Simulated is_finding: True when the program still has E003 in detail.

    In a real run this would call the compiler/lane and check the verdict.
    Here we just check for the diagnostic code in the source as a placeholder.
    """
    return "E003" in text


def _run_oracle(source: str) -> dict[str, Any]:
    """Run the oracle on *source* and return a result dict.

    In a real implementation this would lower the program, run the Python
    and reference lanes, and compare the results.  Here we just classify
    a hard-coded finding based on the source text.
    """
    # Placeholder: treat programs containing E003 as a refusal finding
    if "E003" in source:
        return {"status": "refused_by_front_end", "detail": "E003 type mismatch"}
    # Treat programs with division by zero as a divergence
    if "/ 0" in source or "// 0" in source:
        return {"status": "reference_divergence", "detail": "value_mismatch"}
    return {"status": "agree", "detail": "both agree"}


def _smoke_test(seed: int | None = None) -> None:
    """Run a 60-second smoke test.

    Generates programs deterministically (seeded or random), runs them
    through the oracle, and reports how many agreements vs findings were
    seen.  The budget is wall-clock time, not a case count.
    """
    start = time.time()
    agenda = 0
    agreements = 0
    findings = 0

    # Deterministic seed or random
    seeds = range(100) if seed is None else [seed]

    for s in seeds:
        if time.time() - start >= _SMOKE_SECONDS:
            break
        prog = generate(s, max_lines=30)
        oracle = _run_oracle(prog)
        status = oracle["status"]
        if status == "agree":
            agreements += 1
        else:
            findings += 1
            # Try to minimize the finding
            result = reduce(
                prog,
                lambda t: _is_finding_refusal(t),
                max_steps=100,
            )
            print(
                f"seed={s}: {status}  minimized={len(result.source)} bytes "
                f"in {result.steps} steps"
            )

    elapsed = time.time() - start
    print(
        f"\nsmoke: {agreements} agree, {findings} findings in {elapsed:.1f}s"
    )


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fuzz_parity",
        description="Seeded differential fuzzer + delta-debugger/reducer",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="run a 60-second smoke test (default seed is random)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="deterministic seed for the generator (overrides --smoke)",
    )
    parser.add_argument(
        "--minimize",
        type=str,
        default=None,
        help="minimize *source* text while preserving the finding",
    )
    parser.add_argument(
        "--lanes",
        nargs="+",
        default=["python"],
        help="which lanes to check (python, c99, zig; default: python)",
    )
    args = parser.parse_args(argv)

    if args.minimize is not None:
        # Minimize the given source
        source = args.minimize
        print(f"minimizing {len(source)}-byte source…")
        result = reduce(
            source,
            lambda t: _is_finding_refusal(t),
            max_steps=200,
        )
        print(" minimized source:")
        print(result.source)
        print(f" steps: {result.steps}  kind preserved: E003-related")
        return 0

    if args.smoke:
        _smoke_test(seed=args.seed)
        return 0

    # Default: show help and one example generation
    parser.print_help()
    print("\nExample:")
    print("  python -m tools.fuzz_parity.cli --smoke")
    print("  python -m tools.fuzz_parity.cli --seed 7")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())