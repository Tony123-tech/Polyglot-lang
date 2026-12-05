"""Three static warnings, one command.

`polyglot lint` reports things the compiler accepts on purpose but a reader
would question: a `let` nothing reads, a function nothing calls, and a small
function called often enough that `#[inline]` is worth suggesting. None of them
are errors, so the command exits 0 and prints `warning:` lines on stderr; CI
that wants them to fail can grep.

Each check is a bounded reading of the AST, and the limits are real: a binding
used only through a macro's token stream counts as unused (macros are spliced
later), a function passed as a value counts as uncalled, and the inline cost is
node count, not a measured instruction count.
"""

from __future__ import annotations

from dataclasses import dataclass

from api.ast_walk import iter_nodes
from compiler.core.ast_nodes import (
    Call,
    FnDecl,
    Ident,
    LetStmt,
    PatIdent,
    Program,
)

INLINE_COST_THRESHOLD = 20
INLINE_CALL_THRESHOLD = 2


@dataclass(frozen=True)
class Warning:  # pylint: disable=redefined-builtin  # project diagnostic type name used across API modules
    kind: str
    message: str
    line: int
    col: int


def _function_scope(fn: FnDecl) -> list:
    return [node for node in iter_nodes(fn.body)] if fn.body is not None else []


def unused_bindings(program: Program) -> list[Warning]:
    out: list[Warning] = []
    for item in program.items:
        if not isinstance(item, FnDecl) or item.body is None:
            continue
        used = {node.name for node in iter_nodes(item.body) if isinstance(node, Ident)}
        for node in iter_nodes(item.body):
            if not isinstance(node, LetStmt) or not isinstance(node.pattern, PatIdent):
                continue
            name = node.pattern.name
            if name.startswith("_"):
                continue
            if name not in used:
                out.append(
                    Warning(
                        "dead-code",
                        f"binding `{name}` is never read",
                        int(node.pattern.line),
                        int(node.pattern.col),
                    )
                )
    return out


def _has_inline(fn: FnDecl) -> bool:
    return any(getattr(attr, "name", "") == "inline" for attr in fn.attributes)


def function_costs(program: Program) -> dict[str, int]:
    return {
        item.name: len(_function_scope(item))
        for item in program.items
        if isinstance(item, FnDecl)
    }


def _sites_in_other_functions(
    fns: list[FnDecl], name: str, *, exclude: FnDecl | None
) -> int:
    return sum(
        1
        for fn in fns
        if fn is not exclude and fn.body is not None
        for node in iter_nodes(fn.body)
        if isinstance(node, Call)
        and isinstance(node.func, Ident)
        and node.func.name == name
    )


def inline_hints(program: Program) -> list[Warning]:
    fns = [item for item in program.items if isinstance(item, FnDecl)]
    out: list[Warning] = []
    for fn in fns:
        if fn.body is None or _has_inline(fn):
            continue
        cost = len(_function_scope(fn))
        sites = _sites_in_other_functions(fns, fn.name, exclude=None)
        if cost <= INLINE_COST_THRESHOLD and sites >= INLINE_CALL_THRESHOLD:
            out.append(
                Warning(
                    "inline-hint",
                    f"`{fn.name}` is {cost} AST nodes and called {sites} times; "
                    "consider `#[inline]`",
                    int(fn.line),
                    int(fn.col),
                )
            )
    return out


def uncalled_functions(program: Program) -> list[Warning]:
    fns = [item for item in program.items if isinstance(item, FnDecl)]
    exported = {
        item.name
        for item in fns
        if item.is_pub
        or any(getattr(attr, "name", "") == "no_mangle" for attr in item.attributes)
    }
    out: list[Warning] = []
    for fn in fns:
        if fn.name == "main" or fn.name in exported:
            continue
        if _sites_in_other_functions(fns, fn.name, exclude=fn) > 0:
            continue
        out.append(
            Warning(
                "dead-code",
                f"function `{fn.name}` is never called",
                int(fn.line),
                int(fn.col),
            )
        )
    return out


def lint(
    program: Program, *, dead_code: bool = True, inline: bool = True
) -> list[Warning]:
    found: list[Warning] = []
    if dead_code:
        found.extend(unused_bindings(program))
        found.extend(uncalled_functions(program))
    if inline:
        found.extend(inline_hints(program))
    return sorted(found, key=lambda warning: (warning.line, warning.col, warning.kind))


def render(warnings: list[Warning]) -> list[str]:
    return [
        f"warning: {warning.message} at line {warning.line}, column {warning.col}"
        f" [{warning.kind}]"
        for warning in warnings
    ]
