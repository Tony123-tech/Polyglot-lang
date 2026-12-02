"""`?` needs the same carrier on both sides: Option or Result, not mixed."""

from __future__ import annotations

from compiler.core.ast_nodes import (
    Expr,
    FnDecl,
    Ident,
    LetStmt,
    MethodCall,
    OptionNone,
    OptionSome,
    Program,
    ResultErr,
    ResultOk,
    Try,
    TypeName,
)
from runtime.diagnostics import PillarError

_OPTION_METHODS = frozenset({"pop", "first", "last", "next"})
_RESULT_METHODS = frozenset({"parse"})


def _annotation_kind(ty) -> str | None:
    if isinstance(ty, TypeName) and ty.name in {"Option", "Result"}:
        return ty.name
    return None


def _expr_kind(expr: Expr | None, bindings: dict[str, str]) -> str | None:
    if isinstance(expr, (OptionSome, OptionNone)):
        return "Option"
    if isinstance(expr, (ResultOk, ResultErr)):
        return "Result"
    if isinstance(expr, Ident):
        return bindings.get(expr.name)
    if isinstance(expr, MethodCall):
        if expr.method in _OPTION_METHODS:
            return "Option"
        if expr.method in _RESULT_METHODS:
            return "Result"
        if isinstance(expr.receiver, Ident):
            receiver = bindings.get(expr.receiver.name)
            if receiver is not None and expr.method in {
                "map",
                "and_then",
                "or_else",
                "filter",
                "ok_or",
            }:
                return receiver
    return None


def _bindings(fn: FnDecl) -> dict[str, str]:
    names: dict[str, str] = {}
    for param in fn.params:
        kind = _annotation_kind(param.ty)
        if kind is not None and hasattr(param.pattern, "name"):
            names[param.pattern.name] = kind
    for node in _walk(fn.body):
        if isinstance(node, LetStmt):
            kind = _annotation_kind(node.ty)
            if kind is not None and hasattr(node.pattern, "name"):
                names[node.pattern.name] = kind
    return names


def _walk(value: object) -> list:
    seen: set[int] = set()
    stack = [value]
    nodes: list = []
    while stack:
        node = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        nodes.append(node)
        if hasattr(node, "__dataclass_fields__"):
            for name in node.__dataclass_fields__:
                if name in {"line", "col", "span", "source_lines"}:
                    continue
                field = getattr(node, name)
                if isinstance(field, (list, tuple)):
                    stack.extend(field)
                elif field is not None and hasattr(field, "__dataclass_fields__"):
                    stack.append(field)
    return nodes


def check_question_marks(program: Program) -> None:
    """Reject `?` when the operand and the function return different carriers."""
    for item in program.items:
        if not isinstance(item, FnDecl):
            continue
        return_kind = _annotation_kind(item.ret)
        if return_kind is None:
            continue
        bindings = _bindings(item)
        for node in _walk(item.body):
            if not isinstance(node, Try):
                continue
            operand_kind = _expr_kind(node.expr, bindings)
            if operand_kind is None or operand_kind == return_kind:
                continue
            raise PillarError(
                "E003",
                "`?` needs the same carrier on both sides",
                reason=(
                    f"this function returns `{return_kind}` and the operand is "
                    f"`{operand_kind}`"
                ),
                help_text=(
                    f"convert the operand first (for `Option` use `ok_or(..)`), "
                    f"or return `{operand_kind}` from this function"
                ),
                note="MixedQuestionMark",
                line=node.line,
                col=node.col,
                span=node.span,
            )


__all__ = ["check_question_marks"]
