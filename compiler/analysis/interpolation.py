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
_PRINT_CALLS = {
    "println",
    "print",
    "eprintln",
    "eprint",
    "try_print",
    "try_eprint",
}


def _parse_hole(text: str) -> ast.Expr | None:
    """Parse one `{...}` hole body as an expression, or return None.

    A hole that is not an expression is left in the string verbatim, so an
    unrelated brace pair in prose never turns into a parse error.  The hole
    text has no position of its own; nodes are anchored at the format string
    and diagnostics point at the enclosing call.
    """
    from compiler.core.lexer import lex
    from compiler.core.parser import Parser

    try:
        parser = Parser(lex(text))
        node = parser.parse_expr()
    except Exception:
        return None
    if not parser.at_end():
        return None
    if not isinstance(node, ast.Expr):
        return None
    return node


def rewrite_format(value: str) -> tuple[str, list[ast.Expr]]:
    """Return the positional format string and the expressions it takes."""
    parts: list[str] = []
    holes: list[ast.Expr] = []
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
            expression = _parse_hole(name)
            if expression is not None:
                holes.append(expression)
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
    return "".join(parts), holes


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
        text, holes = rewrite_format(fmt.value)
        if holes:
            fmt.value = text
            value.args.extend(holes)
    if (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Ident)
        and value.func.name in _PRINT_CALLS
        and value.args
        and isinstance(value.args[0], ast.LitStr)
    ):
        fmt = value.args[0]
        text, holes = rewrite_format(fmt.value)
        if holes:
            fmt.value = text
            names = list(value.arg_names) + [None] * (
                len(value.args) - len(value.arg_names)
            )
            split = next(
                (index for index, name in enumerate(names) if name is not None),
                len(value.args),
            )
            value.args[split:split] = holes
            names[split:split] = [None] * len(holes)
            value.arg_names = names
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
