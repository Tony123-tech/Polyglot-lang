"""Inline arguments in format strings.

``println!("n = {n}")`` used to print the three characters ``{n}`` literally,
because the format string reached the backend verbatim and a hole only became
an argument when it was passed separately.  This pass rewrites a ``{name}`` or
``{name:spec}`` hole into a positional one (``{}`` / ``{:spec}``) and appends
the name as an extra argument, so the existing formatting of every backend
sees exactly what it already understands.

Only the format family is affected (``println!``, ``print!``, ``eprintln!``,
``eprint!``, ``format!``) and only the first argument, which is the format
string.  ``{{`` and ``}}`` escapes are kept as they are, positional holes
(``{}``, ``{0}``) are untouched, and a brace that does not contain an
identifier is left alone rather than guessed at.
"""

from __future__ import annotations

import dataclasses

import compiler.core.ast_nodes as ast

_FORMAT_MACROS = {"println", "print", "eprintln", "eprint", "format"}
_PRINT_CALLS = {"println", "print", "eprintln", "eprint"}


def _is_identifier(text: str) -> bool:
    if not text:
        return False
    if not (text[0].isalpha() or text[0] == "_"):
        return False
    return all(ch.isalnum() or ch == "_" for ch in text[1:])


def rewrite_format(value: str) -> tuple[str, list[str]]:
    """Return the positional format string and the names it now takes."""
    parts: list[str] = []
    names: list[str] = []
    index = 0
    length = len(value)
    while index < length:
        char = value[index]
        if char == "{":
            if index + 1 < length and value[index + 1] == "{":
                parts.append("{{")
                index += 2
                continue
            close = value.find("}", index + 1)
            if close == -1:
                parts.append(value[index:])
                break
            body = value[index + 1 : close]
            name, sep, spec = body.partition(":")
            if _is_identifier(name):
                names.append(name)
                parts.append("{" + (sep + spec if sep else "") + "}")
            else:
                parts.append(value[index : close + 1])
            index = close + 1
            continue
        if char == "}" and index + 1 < length and value[index + 1] == "}":
            parts.append("}}")
            index += 2
            continue
        parts.append(char)
        index += 1
    return "".join(parts), names


def expand_inline_args(program: ast.Program) -> ast.Program:
    """Rewrite inline format holes on the format macros in place."""
    _walk(program)
    return program


def _walk(value: object) -> None:
    if (
        isinstance(value, ast.MacroCall)
        and value.path in _FORMAT_MACROS
        and isinstance(value.args, list)
        and value.args
        and isinstance(value.args[0], ast.LitStr)
    ):
        fmt = value.args[0]
        text, names = rewrite_format(fmt.value)
        if names:
            fmt.value = text
            for name in names:
                value.args.append(ast.Ident(fmt.line, fmt.col, name))
    if (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Ident)
        and value.func.name in _PRINT_CALLS
        and len(value.args) == 1
        and isinstance(value.args[0], ast.LitStr)
    ):
        fmt = value.args[0]
        text, names = rewrite_format(fmt.value)
        if names:
            fmt.value = text
            for name in names:
                value.args.append(ast.Ident(fmt.line, fmt.col, name))
            value.arg_names = list(value.arg_names) + [None] * len(names)
            value.inline_format = True
    if isinstance(value, ast.Node):
        for field in dataclasses.fields(value):
            if field.name == "span":
                continue
            _walk(getattr(value, field.name))
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _walk(item)
