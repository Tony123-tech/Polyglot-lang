"""Divergence analysis shared by both backends.

`guard` requires that its `else` block leaves the enclosing scope. Both the
Python translator and the Rust generator consult this module, so a program
that compiles on one backend is not a compile error on the other for a
different reason (SPEC 1.7).
"""

from __future__ import annotations

from compiler.core.ast_nodes import (
    Block,
    Break,
    Continue,
    ExprStmt,
    IfExpr,
    MacroCall,
    MatchExpr,
    Raise,
    Return,
)

#: Macros that always leave the enclosing scope.
DIVERGING_MACROS = frozenset(
    {
        "panic",
        "panic!",
        "unreachable",
        "unreachable!",
        "todo",
        "todo!",
        "assert",
        "assert!",
        "assert_eq",
        "assert_eq!",
        "assert_ne",
        "assert_ne!",
        "exit",
        "exit!",
    }
)


def expr_diverges(expr: object) -> bool:
    """True when evaluating ``expr`` never produces a value."""
    if expr is None:
        return False
    if isinstance(expr, (Return, Break, Continue, Raise)):
        return True
    if isinstance(expr, MacroCall):
        return expr.path in DIVERGING_MACROS
    if isinstance(expr, Block):
        return block_diverges(expr)
    if isinstance(expr, IfExpr):
        if expr.else_branch is None:
            return False
        return block_diverges(expr.then_block) and expr_diverges(expr.else_branch)
    if isinstance(expr, MatchExpr):
        if not expr.arms:
            return False
        return all(expr_diverges(arm.body) for arm in expr.arms)
    return False


def block_diverges(block: Block | None) -> bool:
    """True when the block has no normal exit."""
    if block is None:
        return False
    if block.tail is not None and expr_diverges(block.tail):
        return True
    for stmt in block.stmts:
        if isinstance(stmt, ExprStmt) and expr_diverges(stmt.expr):
            return True
        if isinstance(stmt, Return):
            return True
        if isinstance(stmt, (Break, Continue)):
            return True
        if isinstance(stmt, Raise):
            return True
    return False
