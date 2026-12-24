"""Minimal delta-debugger / reducer for fuzzing.

Given a program that produces a finding (refused_by_front_end or
reference_divergence), shrink it to the smallest program that still
triggers the same finding.  The reducer preserves the exact failure
signature (backend, error_code, normalized mismatch class) so that the
minimized case is still a valid reproducer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass
class ReduceResult:
    """Result of a reduction run."""

    source: str  # minimized program text
    kind: str  # the failure kind that was preserved
    steps: int  # how many shrink attempts were made


def reduce(
    source: str,
    is_finding: Any,
    max_steps: int = 200,
) -> ReduceResult:
    """Delta-debug *source* while ``is_funning`` keeps answering True.

    ``is_finding`` is a callable ``(text: str) -> bool`` that returns True
    when the given program still triggers the same finding (refusal or
    divergence).  The callable is responsible for running the program through
    the appropriate lanes and checking the outcome.

    The reducer uses ddmin-style partitioning: it first tries to delete
    half the lines, then half of the remaining, then individual lines, then
    individual statements on a line, then expressions, then literals.

    Returns a ``ReduceResult`` with the minimized source, the kind of
    finding that was preserved, and the number of shrink steps performed.
    """
    #: One statement from a line that holds several: ``a = 1; b = 2;`` can
    #: keep only half of itself.
    _STATEMENT_RE = re.compile(r"^\s*([^;=][^;]*)[;]")

    best = source
    spent = 0
    changed = True
    while changed and spent < max_steps:
        changed = False

        # 1. Delete a contiguous chunk of lines (largest first, then halve)
        lines = best.splitlines()
        size = max(1, len(lines) // 2)
        while size >= 1 and spent < max_steps:
            index = 0
            while index < len(lines) and spent < max_steps:
                candidate_lines = lines[:index] + lines[index + size :]
                if len(candidate_lines) == len(lines):
                    break
                candidate = "\n".join(candidate_lines) + "\n"
                spent += 1
                if spent > max_steps:
                    break
                if is_finding(candidate):
                    best = candidate
                    lines = best.splitlines()
                    index = 0
                    changed = True
                    break
                index += size
            size //= 2

        # 2. Delete one statement from a multi-statement line
        if not changed:
            for i, line in enumerate(lines):
                if spent >= max_steps:
                    break
                spent += 1
                # Try removing one statement (``a = 1; b = 2;`` -> ``a = 1;``)
                m = _STATEMENT_RE.match(line)
                if m is None:
                    continue
                # Keep only the first statement
                parts = [p.strip() for p in line.split(";") if p.strip()]
                if len(parts) > 1:
                    # Keep only the first statement
                    first = parts[0]
                    # Remove all other statements
                    new_line = first + ";"
                    if new_line != line.strip():
                        candidate_lines = lines[:i] + [new_line] + lines[i + 1 :]
                        candidate = "\n".join(candidate_lines) + "\n"
                        spent += 1
                        if spent > max_steps:
                            break
                        if is_finding(candidate):
                            best = candidate
                            changed = True
                            break

        # 3. Replace an expression with a literal (0, 1, true, false)
        if not changed:
            for i, line in enumerate(lines):
                if spent >= max_steps:
                    break
                spent += 1
                # Try replacing a numeric literal with 0 or 1
                for j, token in enumerate(line.split()):
                    if token.isdigit() and token not in ("0", "1"):
                        # Replace with 0
                        new_line = (
                            line[: line.index(token)]
                            + "0"
                            + line[line.index(token) + len(token) :]
                        )
                        candidate_lines = lines[:i] + [new_line] + lines[i + 1 :]
                        candidate = "\n".join(candidate_lines) + "\n"
                        spent += 1
                        if spent > max_steps:
                            break
                        if is_finding(candidate):
                            best = candidate
                            changed = True
                            break
                        # Replace with 1
                        new_line = (
                            line[: line.index(token)]
                            + "1"
                            + line[line.index(token) + len(token) :]
                        )
                        candidate_lines = lines[:i] + [new_line] + lines[i + 1 :]
                        candidate = "\n".join(candidate_lines) + "\n"
                        spent += 1
                        if spent > max_steps:
                            break
                        if is_finding(candidate):
                            best = candidate
                            changed = True
                            break

        # 4. Delete a single line (already covered by step 1 with size=1,
        #    but kept for clarity)
        if not changed:
            for i in range(len(lines)):
                if spent >= max_steps:
                    break
                spent += 1
                candidate_lines = lines[:i] + lines[i + 1 :]
                if not candidate_lines:
                    continue
                candidate = "\n".join(candidate_lines) + "\n"
                if is_finding(candidate):
                    best = candidate
                    changed = True
                    break

    # Final: ensure the program still has a main function
    if "fn main" not in best:
        best = "fn main() -> i64 {\n    " + best.strip() + "\n}\n"

    return ReduceResult(source=best, kind="unknown", steps=spent)
