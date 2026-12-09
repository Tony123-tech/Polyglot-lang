"""Did-you-mean suggestions for unknown names (R1-5).

The engine is deliberately small and deterministic: a banded Levenshtein
distance with an early exit, a threshold that scales with the length of the
name, and a fixed ordering. The same rules run in the Python translator and
in the Rust generator, so both lanes print the same candidate list for the
same program.
"""

from __future__ import annotations

#: Suggestions shown at most, in `docs/round1/r1-5-did-you-mean.md`.
MAX_SUGGESTIONS = 3


def banded_distance(a: str, b: str, limit: int) -> int:
    """Levenshtein distance, or ``limit + 1`` as soon as it cannot be <= limit."""
    if a == b:
        return 0
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    if len(a) > len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ch_a in enumerate(a, start=1):
        current = [i] + [0] * len(b)
        best = current[0]
        for j, ch_b in enumerate(b, start=1):
            cost = 0 if ch_a == ch_b else 1
            current[j] = min(
                previous[j] + 1,  # deletion
                current[j - 1] + 1,  # insertion
                previous[j - 1] + cost,  # substitution
            )
            best = min(best, current[j])
        if best > limit:
            return limit + 1
        previous = current
    return previous[len(b)]


def suggestion_limit(name: str) -> int:
    """How far a candidate may be and still be offered."""
    length = len(name)
    if length <= 3:
        return 1
    if length <= 6:
        return 2
    return 3


def did_you_mean(
    name: str,
    candidates: list[str] | set[str] | frozenset[str],
    *,
    limit: int = MAX_SUGGESTIONS,
) -> list[str]:
    """Return the candidates closest to ``name``, best first.

    Ordering is total: distance, then length difference, then the name itself,
    so the list never depends on set iteration order.
    """
    if not name or not candidates:
        return []
    lowered = name.lower()
    max_distance = suggestion_limit(name)
    scored: list[tuple[int, int, str]] = []
    for candidate in candidates:
        if not candidate or candidate == name:
            continue
        # A pure case difference (`lenght` vs `Lenght`) is the cheapest fix,
        # so compare folded names for the distance and keep the original text.
        distance = banded_distance(lowered, candidate.lower(), max_distance)
        if distance > max_distance:
            continue
        scored.append((distance, abs(len(candidate) - len(name)), candidate))
    scored.sort()
    return [candidate for _distance, _length, candidate in scored[:limit]]


def suggestion_text(
    name: str, candidates: list[str] | set[str] | frozenset[str]
) -> str:
    """Render the help line body: `did you mean `x`?` or an empty string."""
    options = did_you_mean(name, candidates)
    if not options:
        return ""
    if len(options) == 1:
        return f"did you mean `{options[0]}`?"
    joined = ", ".join(f"`{option}`" for option in options[:-1])
    return f"did you mean {joined} or `{options[-1]}`?"
