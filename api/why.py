"""Explain how a type error was reached, as far as the payload allows.

The compiler does not record an inference trace, so this module reconstructs
one from what the diagnostic carries (`source_type`, `expected_type`, line) and
from the AST around that line. The reconstruction is labelled as such in the
output: it says where each side came from, and it does not invent a unification
sequence it did not observe.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from api.ast_walk import iter_nodes
from backends.move_check import render_type
from compiler.core.ast_nodes import (
    Call,
    Cast,
    FnDecl,
    Ident,
    LetStmt,
    LitBool,
    LitChar,
    LitFloat,
    LitInt,
    LitStr,
    PatIdent,
    Program,
)


@dataclass(frozen=True)
class Trace:
    code: str
    line: int
    col: int
    found: str | None
    expected: str | None
    steps: list[str]


def _value_shape(expr) -> str:
    if isinstance(expr, LitInt):
        return "an integer literal"
    if isinstance(expr, LitFloat):
        return "a float literal"
    if isinstance(expr, LitStr):
        return "a string literal"
    if isinstance(expr, LitChar):
        return "a char literal"
    if isinstance(expr, LitBool):
        return "a bool literal"
    if isinstance(expr, Cast):
        target = render_type(expr.ty) or "?"
        return f"an `as` cast to `{target}`"
    if isinstance(expr, Call) and isinstance(expr.func, Ident):
        return f"a call to `{expr.func.name}`"
    if isinstance(expr, Ident):
        return f"the binding `{expr.name}`"
    return "an expression"


def _enclosing(items: list, line: int) -> tuple[FnDecl | None, LetStmt | None]:
    function: FnDecl | None = None
    binding: LetStmt | None = None
    for item in items:
        if not isinstance(item, FnDecl) or item.body is None:
            continue
        body_lines = [int(node.line) for node in iter_nodes(item.body)]
        if body_lines and min(body_lines) <= line <= max(body_lines):
            function = item
            for node in iter_nodes(item.body):
                if isinstance(node, LetStmt) and int(node.line) == line:
                    binding = node
    return function, binding


def _parse_pair(message: str) -> tuple[str | None, str | None]:
    found = re.search(r"found[: ]+([^\s,]+)", message)
    expected = re.search(r"expected[: ]+([^\s,]+)", message)
    return (
        found.group(1) if found else None,
        expected.group(1) if expected else None,
    )


def build_trace(program: Program, error) -> Trace:
    code = str(getattr(error, "code", "E000"))
    line = int(getattr(error, "line", 0) or 0)
    col = int(getattr(error, "col", 0) or 0)
    found = getattr(error, "source_type", None)
    expected = getattr(error, "expected_type", None)
    if found is None or expected is None:
        parsed = _parse_pair(str(error))
        found = found or parsed[0]
        expected = expected or parsed[1]

    steps: list[str] = []
    function, binding = _enclosing(list(program.items), line)
    if binding is not None and isinstance(binding.pattern, PatIdent):
        name = binding.pattern.name
        annotation = render_type(binding.ty)
        if annotation:
            steps.append(
                f"`{name}` is declared `{annotation}` on line {int(binding.line)}, "
                "so an `" + annotation + "` is expected there"
            )
        elif function is not None:
            ret = render_type(function.ret)
            if ret:
                steps.append(
                    f"`{name}` has no annotation, so it would be inferred from the "
                    f"initialiser; the enclosing function returns `{ret}`"
                )
        if binding.value is not None:
            steps.append(
                f"the initialiser is {_value_shape(binding.value)}, "
                f"which produces `{found or '?'}`"
            )
    elif function is not None:
        ret = render_type(function.ret)
        if ret:
            steps.append(
                f"`{function.name}` returns `{ret}`, so its tail expression must "
                f"produce `{ret}`"
            )
        steps.append(f"the expression here produces `{found or '?'}`")
    else:
        steps.append(f"the checker expected `{expected or '?'}` at this point")

    if found and expected and found != expected:
        steps.append(
            f"`{found}` and `{expected}` do not unify: Polyglot converts integer "
            "types only through an explicit `as`"
        )

    return Trace(
        code=code, line=line, col=col, found=found, expected=expected, steps=steps
    )


def render(trace: Trace) -> list[str]:
    lines = [
        f"trace for error[{trace.code}] at line {trace.line}, column {trace.col}",
        "  reconstructed from the diagnostic and the AST; the checker does not",
        "  record its unification steps, so this is the shortest honest explanation",
    ]
    for index, step in enumerate(trace.steps, start=1):
        lines.append(f"  {index}. {step}")
    return lines
