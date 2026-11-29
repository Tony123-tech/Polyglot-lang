"""Hoist loop-invariant `let` bindings out of the loop body.

A binding qualifies when its initialiser mentions neither the loop variable nor
any name the loop assigns to, and when the binding itself is declared directly
in the body of `for`, `while`, or `loop` (not nested inside an `if`). Moving it
above the loop is then behaviour-preserving: the value did not change between
iterations, and the binding stays in scope.

What this deliberately does not do: it does not hoist calls (they may have
effects or depend on hidden state), does not touch bindings that a later
iteration's assignment feeds, and does not run when the loop body assigns
through a field or index of the same base name — those count as mutations.
The rewrite is text: the `let` line is moved verbatim above the loop header
with the loop's indentation, which is why this only accepts single-line
declarations.
"""

from __future__ import annotations

from dataclasses import dataclass

from api.ast_walk import iter_nodes
from compiler.core.ast_nodes import (
    Assign,
    Binary,
    Block,
    CompoundAssign,
    Expr,
    Field,
    For,
    Ident,
    Index,
    LetStmt,
    LitBool,
    LitChar,
    LitFloat,
    LitInt,
    LitStr,
    Loop,
    PatIdent,
    Program,
    Unary,
    While,
)

LOOPS = (For, While, Loop)


@dataclass(frozen=True)
class Hoist:
    name: str
    line: int
    loop_line: int
    text: str


def _loop_vars(node: For | While | Loop) -> set[str]:
    if isinstance(node, For) and isinstance(node.pattern, PatIdent):
        return {node.pattern.name}
    return set()


def _assigned_names(body: Block) -> set[str]:
    names: set[str] = set()
    for node in iter_nodes(body):
        if isinstance(node, Assign):
            target = node.target
            while isinstance(target, (Field, Index)):
                target = target.receiver if isinstance(target, Field) else target.base
            if isinstance(target, Ident):
                names.add(target.name)
        elif isinstance(node, CompoundAssign) and isinstance(node.target, Ident):
            names.add(node.target.name)
    return names


def _expr_names(expr: Expr) -> set[str]:
    names: set[str] = set()
    for node in iter_nodes(expr):
        if isinstance(node, Ident):
            names.add(node.name)
    return names


_PURE_OPS = frozenset({"+", "-", "*", "/", "%", "<<", ">>", "&", "|", "^"})


def _is_invariant_value(expr: Expr | None) -> bool:
    """Literals and references are invariant; pure arithmetic over them too."""
    if expr is None:
        return False
    if isinstance(
        expr, (LitInt, LitFloat, LitStr, LitChar, LitBool, Ident, Field, Index)
    ):
        return True
    if isinstance(expr, Binary):
        return (
            expr.op in _PURE_OPS
            and _is_invariant_value(expr.left)
            and _is_invariant_value(expr.right)
        )
    if isinstance(expr, Unary):
        return expr.op in {"-", "!", "~"} and _is_invariant_value(expr.operand)
    return False


def find_hoists(program: Program, source: str) -> list[Hoist]:
    lines = source.split("\n")
    found: list[Hoist] = []
    for node in iter_nodes(program):
        if not isinstance(node, LOOPS):
            continue
        banned = _loop_vars(node) | _assigned_names(node.body)
        for stmt in node.body.stmts:
            if not isinstance(stmt, LetStmt) or not isinstance(stmt.pattern, PatIdent):
                continue
            if not _is_invariant_value(stmt.value):
                continue
            names = _expr_names(stmt.value) if stmt.value is not None else set()
            if names & banned:
                continue
            index = int(stmt.line) - 1
            if not (0 <= index < len(lines)):
                continue
            text = lines[index]
            if ";" not in text:
                continue
            indent = " " * int(node.col - 1) if hasattr(node, "col") else ""
            found.append(
                Hoist(
                    name=stmt.pattern.name,
                    line=int(stmt.line),
                    loop_line=int(node.line),
                    text=indent + text.strip(),
                )
            )
    return found


def apply_hoists(source: str, hoists: list[Hoist]) -> str:
    """Move each `let` line above its loop, one pass, line order preserved."""
    lines = source.split("\n")
    removals: set[int] = set()
    inserts: dict[int, list[str]] = {}
    for hoist in hoists:
        removals.add(hoist.line - 1)
        inserts.setdefault(hoist.loop_line - 1, []).append(hoist.text)
    out: list[str] = []
    for index, line in enumerate(lines):
        out.extend(inserts.get(index, []))
        if index in removals:
            continue
        out.append(line)
    return "\n".join(out)
