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
import time

from tools.fuzz_oracles import evaluate
from tools.fuzz_parity.generator import generate
from tools.fuzz_parity.reducer import reduce

#: How many seconds a --smoke run spends
_SMOKE_SECONDS = 60


def _is_finding_refusal(text: str) -> bool:
    """Check if the minimized source still triggers a front-end refusal.

    In a real run this would call the compiler/lane and check the verdict.
    Here we just check for E003 as a placeholder.
    """
    return "E003" in text


def _smoke_test(
    seed: int | None = None,
    *,
    feature: str = "control_flow",
    deep: bool = False,
    sanitize: bool = False,
) -> None:
    """Run a 60-second smoke test.

    Generates programs deterministically (seeded or random), runs them
    through the oracle, and reports how many agreements vs findings were
    seen.  The budget is wall-clock time, not a case count.
    """
    start = time.time()
    agreements = 0
    findings = 0

    # Deterministic seed or random
    seeds = range(100) if seed is None else [seed]

    for s in seeds:
        if time.time() - start >= _SMOKE_SECONDS:
            break
        prog = generate(s, max_lines=30)
        verdict = evaluate(
            s,
            prog,
            name=f"seed-{s}",
            feature=feature,
            deep=deep,
            sanitize=sanitize,
        )
        status = verdict.status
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
    print(f"\nsmoke: {agreements} agree, {findings} findings in {elapsed:.1f}s")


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
        "--feature",
        type=str,
        default="control_flow",
        help="feature label passed to the oracle (default: control_flow)",
    )
    parser.add_argument(
        "--deep",
        action="store_true",
        help="run the deep C99/sanitizer checks on agreeing cases",
    )
    parser.add_argument(
        "--sanitize",
        action="store_true",
        help="request sanitizer builds for deep C99 checks",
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
    parser.add_argument(
        "--diff-every",
        type=int,
        default=0,
        help="run a cheap zig diff every N generated programs (0 disables)",
    )
    parser.add_argument(
        "--differential-every",
        type=int,
        default=0,
        help="run differential (python vs zig) every N generated programs (0 disables)",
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
        _smoke_test(
            seed=args.seed,
            feature=args.feature,
            deep=args.deep,
            sanitize=args.sanitize,
        )
        return 0

    # Default: show help and one example generation
    parser.print_help()
    print("\nExample:")
    print("  python -m tools.fuzz_parity.cli --smoke")
    print("  python -m tools.fuzz_parity.cli --seed 7")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
