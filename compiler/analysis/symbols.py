"""Mangled names and how to print the name the author wrote."""

from __future__ import annotations

import re


def demangle(text: str, symbols: dict[str, str]) -> str:
    """Replace mangled identifiers in `text` with their `file::name` form."""
    if not symbols:
        return text
    for mangled in sorted(symbols, key=len, reverse=True):
        text = re.sub(
            rf"\b{re.escape(mangled)}\b",
            lambda match, value=symbols[mangled]: value,
            text,
        )
    return text
