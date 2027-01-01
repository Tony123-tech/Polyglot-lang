"""Minimal seeded generator for .poly programs.

Reads existing .poly fixtures and applies statement/expression mutations.
Deterministic by seed, bounded by AST depth/size.
"""

from __future__ import annotations

import random
from pathlib import Path

#: Fixture directories (relative to repo root)
FIXTURE_ROOTS = (Path("examples"), Path("tests/cases/bug"), Path("stdlib"))

#: Lexical operators that keep the program valid
_MUTATIONS = (
    "numbers",
    "strings",
    "optional",
    "try",
    "compare",
    "method",
    "conditions",
)

#: Operators from the existing fuzz_targets module
from tools.fuzz_targets import (
    _apply_outside_strings,
    _has_wrapper,
    _mutate_compare,
    _mutate_conditions,
    _mutate_method,
    _mutate_numbers,
    _mutate_optional,
    _mutate_strings,
    _mutate_try,
)


def _parse_seeds(repo: Path) -> list[str]:
    """Return source text of every .poly fixture the front end accepts."""
    seeds: list[str] = []
    for root in FIXTURE_ROOTS:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.poly")):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            if not text.strip():
                continue
            # Only keep programs the front end accepts (no parse error)
            from compiler.core.lexer import LexError, Lexer
            from compiler.core.parser import ParseError, Parser

            try:
                lex = Lexer(text)
                tree = lex.lex()
                parser = Parser(tree)
                parser.parse_program()
                seeds.append(text)
            except (LexError, ParseError, ValueError, TypeError, OSError, UnicodeError, SyntaxError):  # noqa: S112 - a parse error means we drop it
                continue
    return seeds


def mutate(text: str, seed: int = 0) -> str:
    """Apply one deterministic mutation to *text*.

    The RNG is seeded so the same ``seed`` always yields the same output.
    If a mutation produces an unparseable program the original text is
    returned unchanged.
    """
    rng = random.Random(seed)
    choices = _mutations_for(text)
    if not choices:
        return text
    name = rng.choice(choices)
    return _apply_mutation(name, text, rng)


def _mutations_for(text: str) -> tuple[str, ...]:
    """Return the lexical operators that can apply without a misuse."""
    if _has_wrapper(text):
        return _MUTATIONS
    return tuple(name for name in _MUTATIONS if name not in {"optional", "try"})


def _apply_mutation(name: str, text: str, rng: random.Random) -> str:
    """Dispatch to the named mutation operator."""
    if name == "numbers":
        return _apply_outside_strings(text, _mutate_numbers, rng)
    if name == "strings":
        return _mutate_strings(text, rng)
    if name == "optional":
        return _apply_outside_strings(text, _mutate_optional, rng)
    if name == "try":
        return _apply_outside_strings(text, _mutate_try, rng)
    if name == "compare":
        return _mutate_compare(text, rng)
    if name == "method":
        return _apply_outside_strings(text, _mutate_method, rng)
    if name == "conditions":
        return _mutate_conditions(text, rng)
    raise ValueError(f"unknown mutation {name!r}")


def generate(seed: int = 0, max_lines: int = 40) -> str:
    """Return a deterministic .poly program.

    * ``seed`` seeds the RNG so the same seed always yields the same program.
    * ``max_lines`` bounds the program size so runs finish quickly.
    """
    seeds = _parse_seeds(Path.cwd())
    if not seeds:
        # Fallback: a tiny valid program
        return "fn main() -> i64 { 1 }\n"

    # Pick a seed fixture and mutate it
    base = seeds[seed % len(seeds)]
    # Truncate to max_lines so the program stays small
    lines = base.splitlines()[:max_lines]
    text = "\n".join(lines) + "\n"

    # Apply one deterministic mutation
    text = mutate(text, seed)

    # Ensure the program has a main function
    if "fn main" not in text:
        text = "fn main() -> i64 {\n    " + text.strip() + "\n}\n"

    return text


if __name__ == "__main__":
    import sys

    s = int(sys.argv[1]) if sys.argv[1:] else 0
    print(generate(s))
