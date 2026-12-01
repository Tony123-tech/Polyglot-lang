"""Byte string literals.

The language has no ``u8``: a scalar is ``i64`` and the only container is a
vec.  A byte string therefore denotes a vec of integers in 0..=255, one per
byte of the literal encoded as UTF-8, and it is lowered to the ordinary array
literal here.  That keeps every backend on machinery it already has, and
``include_bytes!`` can reuse the same value once a file is read.
"""

from __future__ import annotations

import dataclasses

import compiler.core.ast_nodes as ast


def expand_byte_strings(program: ast.Program) -> ast.Program:
    """Replace every ``b"..."`` literal with an array of its byte values."""
    _walk(program)
    return program


def _walk(value: object) -> None:
    if isinstance(value, ast.Node):
        for field in dataclasses.fields(value):
            if field.name == "span":
                continue
            child = getattr(value, field.name)
            replacement = _replacement(child)
            if replacement is not None:
                setattr(value, field.name, replacement)
                continue
            _walk(child)
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            replacement = _replacement(item)
            if replacement is not None and isinstance(value, list):
                value[index] = replacement
                continue
            _walk(item)


def _replacement(value: object) -> ast.Expr | None:
    if not isinstance(value, ast.LitBytes):
        return None
    payload = value.value.encode("utf-8")
    elems = [ast.LitInt(value.line, value.col, byte, str(byte)) for byte in payload]
    return ast.ArrayExpr(value.line, value.col, elems, span=value.span)
