"""Fold integer arithmetic over literals while compiling.

A binary ``+``, ``-`` or ``*`` whose operands are both integer literals is
evaluated here, so a constant that does not fit in ``i64`` becomes a compile
error instead of a value that each backend rounds or wraps differently.  The
folded node is an ordinary ``LitInt``, so every backend sees the same tree and
the parity guarantee is unchanged.

Only integers are folded.  Division is left alone because ``/`` on integers
produces a float in the Python lowering, and folding it would silently change
the type of the expression.
"""

from __future__ import annotations

import dataclasses

from compiler.core import ast_nodes as ast

I64_MIN = -(2**63)
I64_MAX = 2**63 - 1

_FOLDED = {"+", "-", "*"}


class ConstFoldError(Exception):
    """A constant expression that cannot be evaluated."""

    def __init__(self, message: str, line: int, col: int, help_text: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.col = col
        self.help_text = help_text


def _fits(value: int) -> bool:
    return I64_MIN <= value <= I64_MAX


def _fold_binary(node: ast.Binary) -> ast.Expr:
    left = node.left
    right = node.right
    if not (isinstance(left, ast.LitInt) and isinstance(right, ast.LitInt)):
        return node
    if node.op not in _FOLDED:
        return node
    value = {
        "+": left.value + right.value,
        "-": left.value - right.value,
        "*": left.value * right.value,
    }[node.op]
    if not _fits(value):
        raise ConstFoldError(
            f"constant expression overflows i64: {left.raw} {node.op} {right.raw} = {value}",
            node.line,
            node.col,
            "the arithmetic happens while compiling, so it cannot wrap; "
            "compute it at run time or use a smaller constant",
        )
    return ast.LitInt(node.line, node.col, value, str(value))


def fold_constants(program: ast.Program) -> ast.Program:
    """Fold literal integer arithmetic, rejecting values outside i64."""
    return _rewrite(program)  # type: ignore[return-value]


def _rewrite(value: object) -> object:
    if isinstance(value, ast.Binary):
        value.left = _rewrite(value.left)  # type: ignore[assignment]
        value.right = _rewrite(value.right)  # type: ignore[assignment]
        return _fold_binary(value)
    if isinstance(value, (ast.Unary, ast.Paren)):
        # A fold inside `-(1 + 1)` still has to run; the unary node stays.
        for field in dataclasses.fields(value):
            if field.name == "span":
                continue
            setattr(value, field.name, _rewrite(getattr(value, field.name)))
        return value
    if isinstance(value, ast.Node):
        for field in dataclasses.fields(value):
            if field.name == "span":
                continue
            setattr(value, field.name, _rewrite(getattr(value, field.name)))
        return value
    if isinstance(value, list):
        return [_rewrite(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_rewrite(item) for item in value)
    return value
