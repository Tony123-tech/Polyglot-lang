"""Give array lengths a meaning: resolve them and check them.

An array type carries a length expression.  Until now nothing read it, so
``let a: [i64; 4] = [1, 2, 3]`` compiled: the length was decoration.  This
pass resolves a length that names a top-level ``const`` to its integer value
and then rejects a binding whose initialiser does not have that length.

Array literals and the repeat form ``[x; n]`` are the only initialisers whose
length is known while compiling; anything else (a call, a variable) is left
alone rather than guessed at.
"""

from __future__ import annotations

import dataclasses

import compiler.core.ast_nodes as ast


class ArrayLengthError(Exception):
    """A declared array length that the initialiser does not match."""

    def __init__(self, message: str, line: int, col: int, help_text: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.col = col
        self.help_text = help_text


def _int_value(expr: ast.Expr | None) -> int | None:
    if isinstance(expr, ast.LitInt):
        return expr.value
    if isinstance(expr, ast.Unary) and expr.op == "-":
        inner = _int_value(expr.operand)
        return None if inner is None else -inner
    return None


def collect_constants(program: ast.Program) -> dict[str, int]:
    """Map top-level ``const NAME: ty = <int>`` to its value."""
    values: dict[str, int] = {}
    for item in program.items:
        if isinstance(item, ast.ConstDecl):
            value = _int_value(item.value)
            if value is not None:
                values[item.name] = value
    return values


def declared_length(ty: ast.Type | None, constants: dict[str, int]) -> int | None:
    """Return the length an array type declares, when it can be known."""
    if not isinstance(ty, ast.TypeArray):
        return None
    size = ty.size
    if isinstance(size, ast.Ident):
        return constants.get(size.name)
    return _int_value(size)


def initialiser_length(value: ast.Expr | None) -> int | None:
    """Return the length of an array literal initialiser, when it is literal."""
    if isinstance(value, ast.ArrayExpr):
        return len(value.elems)
    if isinstance(value, ast.RepeatArray):
        return _int_value(value.count)
    return None


def check_array_lengths(program: ast.Program) -> ast.Program:
    """Resolve constant array lengths in types and check literal initialisers."""
    constants = collect_constants(program)
    _resolve(program, constants)
    _check(program, constants)
    return program


def _resolve(value: object, constants: dict[str, int]) -> None:
    """Rewrite ``[T; N]`` to ``[T; 4]`` when ``N`` is a known constant."""
    if (
        isinstance(value, ast.TypeArray)
        and isinstance(value.size, ast.Ident)
        and value.size.name in constants
    ):
        number = constants[value.size.name]
        value.size = ast.LitInt(value.size.line, value.size.col, number, str(number))
    if isinstance(value, ast.Node):
        for field in dataclasses.fields(value):
            if field.name == "span":
                continue
            _resolve(getattr(value, field.name), constants)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _resolve(item, constants)


def _check(value: object, constants: dict[str, int]) -> None:
    if isinstance(value, ast.LetStmt):
        declared = declared_length(value.ty, constants)
        actual = initialiser_length(value.value)
        if declared is not None and actual is not None and declared != actual:
            raise ArrayLengthError(
                f"array length is {declared} but the initializer has {actual} element(s)",
                value.line,
                value.col,
                f"write {declared} element(s), use [x; {declared}], "
                "or change the declared length",
            )
    if isinstance(value, ast.Node):
        for field in dataclasses.fields(value):
            if field.name == "span":
                continue
            _check(getattr(value, field.name), constants)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _check(item, constants)
