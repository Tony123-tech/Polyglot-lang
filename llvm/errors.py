"""Shared compile-time error types."""

from __future__ import annotations


class SemanticError(Exception):
    """Raised when a program parses but violates a language rule."""
