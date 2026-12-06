"""Shared compile-time error types."""

from __future__ import annotations


def where(line: int, col: int) -> str:
    """Render a ` (line L, col C)` suffix, or nothing when unknown."""
    if not line:
        return ""
    return f" (line {line}, col {col})"


class SemanticError(Exception):
    """Raised when a program parses but violates a language rule.

    `line` and `col` are 1-based and optional; nodes built by hand rather than
    by the parser leave them at 0 and the message then stands alone.
    """

    def __init__(self, message: str, line: int = 0, col: int = 0):
        self.message = message
        self.line = line
        self.col = col
        super().__init__(message + where(line, col))
