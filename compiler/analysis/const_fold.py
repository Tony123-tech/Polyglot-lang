"""Fold integer arithmetic over constants while compiling.

A binary ``+``, ``-`` or ``*`` whose operands are both integer constants is
evaluated here, where a constant may be a literal or a ``const`` declared in
this program whose value is a literal.  The expression is so a constant that does not fit in ``i64`` becomes a compile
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

#: Integer types whose range starts at zero. A negative literal bound to one of
#: these has no spelling in any lane, so it is caught here rather than left for
#: each backend to round, wrap or reject on its own.
UNSIGNED = frozenset({"u8", "u16", "u32", "u64", "u128", "usize"})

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


def _constant(expr: ast.Expr, constants: dict[str, int]) -> int | None:
    if isinstance(expr, ast.LitInt):
        return expr.value
    if isinstance(expr, ast.Ident):
        return constants.get(expr.name)
    return None


def _fold_binary(node: ast.Binary, constants: dict[str, int]) -> ast.Expr:
    left = _constant(node.left, constants)
    right = _constant(node.right, constants)
    if left is None or right is None:
        return node
    if node.op not in _FOLDED:
        return node
    value = {"+": left + right, "-": left - right, "*": left * right}[node.op]
    if not _fits(value):
        left_text = getattr(node.left, "raw", None) or str(left)
        right_text = getattr(node.right, "raw", None) or str(right)
        raise ConstFoldError(
            f"constant expression overflows i64: {left_text} {node.op} {right_text} = {value}",
            node.line,
            node.col,
            "the arithmetic happens while compiling, so it cannot wrap; "
            "compute it at run time or use a smaller constant",
        )
    return ast.LitInt(node.line, node.col, value, str(value))


def _negative_value(expr: ast.Expr, constants: dict[str, int]) -> int | None:
    """The value of an expression that is a negative integer constant."""
    if isinstance(expr, ast.Unary) and getattr(expr, "op", None) == "-":
        value = _constant(expr.operand, constants)
        return None if value is None else -value
    value = _constant(expr, constants)
    return value if value is not None and value < 0 else None


def _check_unsigned_binding(node: ast.Node, constants: dict[str, int]) -> None:
    """Reject a negative constant bound to an unsigned type.

    ``let i: usize = -3`` has no value in any lane: the reference is the only
    one that noticed, and it noticed at run time, after the program had already
    been accepted. The rule belongs to the front end, where every lane sees the
    same refusal, and the check is the same one that refuses an overflowing
    ``i64`` sum -- the constant does not fit the type it was written against.
    """
    ty = getattr(node, "ty", None)
    name = getattr(ty, "name", None)
    if name not in UNSIGNED:
        return
    value = getattr(node, "value", None)
    if value is None:
        return
    number = _negative_value(value, constants)
    if number is None:
        return
    raise ConstFoldError(
        f"{number} does not fit in {name}",
        getattr(node, "line", None) or 0,
        getattr(node, "col", None) or 0,
        f"{name} starts at zero, so a negative constant has no value in it; "
        "use a signed type or a positive constant",
    )


def program_constants(program: ast.Program) -> dict[str, int]:
    """Map top-level integer ``const`` declarations to their values.

    A ``static`` is storage, not a compile-time constant: it is read at the
    point of use, and a ``static mut`` changes while the program runs, so
    folding its initial value into an expression would freeze the first one.
    """
    values: dict[str, int] = {}
    for item in program.items:
        if (
            isinstance(item, ast.ConstDecl)
            and not item.is_static
            and isinstance(item.value, ast.LitInt)
        ):
            values[item.name] = item.value.value
    return values


def fold_constants(program: ast.Program) -> ast.Program:
    """Fold integer arithmetic over literals and integer consts."""
    return _rewrite(program, program_constants(program))  # type: ignore[return-value]


def _rewrite(value: object, constants: dict[str, int]) -> object:
    if isinstance(value, ast.Binary):
        value.left = _rewrite(value.left, constants)  # type: ignore[assignment]
        value.right = _rewrite(value.right, constants)  # type: ignore[assignment]
        return _fold_binary(value, constants)
    if isinstance(value, (ast.Unary, ast.Paren)):
        # A fold inside `-(1 + 1)` still has to run; the unary node stays.
        for field in dataclasses.fields(value):
            if field.name == "span":
                continue
            setattr(value, field.name, _rewrite(getattr(value, field.name), constants))
        return value
    if isinstance(value, ast.Node):
        _check_unsigned_binding(value, constants)
        for field in dataclasses.fields(value):
            if field.name == "span":
                continue
            setattr(value, field.name, _rewrite(getattr(value, field.name), constants))
        return value
    if isinstance(value, list):
        return [_rewrite(item, constants) for item in value]
    if isinstance(value, tuple):
        return tuple(_rewrite(item, constants) for item in value)
    return value
