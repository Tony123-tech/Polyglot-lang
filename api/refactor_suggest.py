"""Read-only refactoring suggestions for `polyglot refactor --suggest` (item 59).

Two suggestions, both decided from the AST and both conservative:

- loop-to-for: a `while i < n` whose body increments `i` once at the end and
  indexes a collection with `i` becomes a `for` over a range.
- extract-function: two identical statement sequences of at least two
  statements in the same function become one candidate for extraction.

The command never edits the file. Extraction needs free-variable analysis and a
scope-aware splice; offering a location is useful, guessing a new function is
not.
"""

from __future__ import annotations

from dataclasses import dataclass

from api.ast_walk import children, iter_nodes
from compiler.core.ast_nodes import (
    Assign,
    Binary,
    Block,
    ExprStmt,
    FnDecl,
    Ident,
    Index,
    While,
)

MIN_SEQUENCE = 2


@dataclass(frozen=True)
class Suggestion:
    kind: str
    line: int
    message: str
    # For extract-function: (first line, statement count) for every occurrence,
    # in source order.  The apply path needs both ends of each block; the line
    # alone cannot say how much text a candidate covers.
    occurrences: tuple[tuple[int, int], ...] = ()


def _shape(node) -> str:
    keys = {"line", "col", "span", "end_line", "source_lines"}
    parts = [type(node).__name__]
    for field_name in getattr(node, "__dataclass_fields__", {}):
        if field_name in keys:
            continue
        value = getattr(node, field_name, None)
        if isinstance(value, (str, int, bool)) or value is None:
            parts.append(repr(value))
        elif isinstance(value, list):
            parts.append("[" + ",".join(_shape(item) for item in value) + "]")
    for child in children(node):
        parts.append(_shape(child))
    return "|".join(parts)


def _loop_to_for(fn: FnDecl) -> list[Suggestion]:
    out: list[Suggestion] = []
    for node in iter_nodes(fn.body):
        if not isinstance(node, While):
            continue
        cond = node.cond
        if not isinstance(cond, Binary) or cond.op != "<":
            continue
        if not isinstance(cond.left, Ident):
            continue
        index = cond.left.name
        body = node.body.stmts
        last = _unwrap(body[-1]) if body else None
        if not isinstance(last, Assign):
            continue
        if not isinstance(last.target, Ident) or last.target.name != index:
            continue
        step = last.value
        if not _increments_by_one(step, index):
            continue
        if not _indexes_collection(body[:-1], index):
            continue
        out.append(
            Suggestion(
                "loop-to-for",
                node.line,
                f"`while {index} < …` with a single `{index} = {index} + 1` at the end "
                f"can be a `for` over a range; the body indexes with `{index}`",
            )
        )
    return out


def _increments_by_one(expr, name: str) -> bool:
    return (
        isinstance(expr, Binary)
        and expr.op == "+"
        and isinstance(expr.left, Ident)
        and expr.left.name == name
        and _is_one(expr.right)
    )


def _is_one(expr) -> bool:
    from compiler.core.ast_nodes import LitInt

    return isinstance(expr, LitInt) and expr.value == 1


def _indexes_collection(stmts, name: str) -> bool:
    for stmt in stmts:
        for node in iter_nodes(stmt):
            if isinstance(node, Index) and _is_index_name(node.index, name):
                return True
    return False


def _unwrap(stmt):
    if isinstance(stmt, ExprStmt):
        return stmt.expr
    return stmt


def _is_index_name(expr, name: str) -> bool:
    from compiler.core.ast_nodes import Cast

    if isinstance(expr, Ident):
        return expr.name == name
    if isinstance(expr, Cast):
        return _is_index_name(expr.expr, name)
    return False


def _walk(block: Block | object) -> list:
    if block is None:
        return []
    return [node for node in children(block)]


def _bare_call(stmt) -> bool:
    """True for `name();` with no arguments: extracting it extracts a call."""

    from compiler.core.ast_nodes import Call

    expr = stmt.expr if isinstance(stmt, ExprStmt) else stmt
    return (
        isinstance(expr, Call)
        and isinstance(expr.func, Ident)
        and not expr.args
    )


def _extract_candidates(fn: FnDecl) -> list[Suggestion]:
    out: list[Suggestion] = []
    seen: dict[str, list] = {}
    for node in iter_nodes(fn.body):
        if isinstance(node, Block) and node.stmts:
            shapes = [_shape(stmt) for stmt in node.stmts]
            for start in range(len(shapes) - MIN_SEQUENCE + 1):
                window = node.stmts[start : start + MIN_SEQUENCE]
                # Two identical bare calls are what an applied extraction creates.
                # Suggesting them again would offer to wrap a call in a function
                # that only calls it, and an --apply loop would never settle.
                if all(_bare_call(stmt) for stmt in window):
                    continue
                key = ";".join(shapes[start : start + MIN_SEQUENCE])
                first = node.stmts[start]
                seen.setdefault(key, []).append(
                    (first, len(shapes[start : start + MIN_SEQUENCE]))
                )
    for hits in seen.values():
        if len(hits) < 2:
            continue
        lines = [hit[0].line for hit in hits]
        out.append(
            Suggestion(
                "extract-function",
                lines[0],
                f"{MIN_SEQUENCE}+ identical statements at lines {', '.join(str(line) for line in lines)} "
                "in the same block: candidate for an extracted function",
                occurrences=tuple((hit[0].line, hit[1]) for hit in hits),
            )
        )
    return out


def suggest(program) -> list[Suggestion]:
    results: list[Suggestion] = []
    for item in program.items:
        if not isinstance(item, FnDecl) or item.body is None:
            continue
        results.extend(_loop_to_for(item))
        results.extend(_extract_candidates(item))
    return results


def render(suggestions: list[Suggestion]) -> list[str]:
    if not suggestions:
        return ["no refactoring suggestions"]
    lines = [f"{len(suggestions)} suggestion(s); nothing was rewritten"]
    for suggestion in suggestions:
        lines.append(f"line {suggestion.line}: {suggestion.kind}: {suggestion.message}")
    return lines
