"""Language-server inlay hints for inferred `let` types.

The hint is placed after a binding whose `let` has no annotation, and its text
is the type `api/inference.py` reconstructs from the initialiser under its
narrow rule set. A binding the walk cannot reconstruct gets no hint: a guessed
`: T` would be the exact kind of claim a type checker exists to avoid.
"""

from __future__ import annotations

from typing import Any

from api.inference import trace
from compiler.core.lexer import lex
from compiler.core.parser import parse_recovering


def hints(text: str) -> list[dict[str, Any]]:
    program, _errors = parse_recovering(lex(text))
    out: list[dict[str, Any]] = []
    for binding in trace(program):
        if binding.declared is not None or binding.inferred is None:
            continue
        line = max(0, binding.line - 1)
        start = max(0, binding.col - 1)
        tooltip = (
            "inferred from the initialiser; the checker records no unification steps"
        )
        if binding.steps:
            tooltip = tooltip + "\n" + "; ".join(binding.steps)
        out.append(
            {
                "position": {"line": line, "character": start + len(binding.name)},
                "label": f": {binding.inferred}",
                "kind": 1,
                "paddingLeft": True,
                "tooltip": tooltip,
            }
        )
    return out
