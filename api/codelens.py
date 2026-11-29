"""Language-server code lenses: caller counts and test counts above functions.

A lens carries only data. The client resolves it through `codeLens/resolve`,
which fills in the title; there is no `workspace/executeCommand` handler and
therefore no clickable action, because a lens that pretends to run tests it
cannot run would be worse than a read-only one.

Counts are name-level, like the rest of the index: a call to `f` from another
function is a caller even if that `f` is a different `f` in a different scope,
and a call inside `f` itself is not a caller. Methods are counted by method
name across all `impl` blocks; two same-named methods in two impls share a
count. The limits are the same ones `api/symbols.py` and `api/lint.py` state.
"""

from __future__ import annotations

from typing import Any

from api.ast_walk import iter_nodes
from compiler.core.ast_nodes import (
    Call,
    FnDecl,
    Ident,
    ImplBlock,
    MethodCall,
    Path,
)


def _call_name(node) -> str | None:
    func = getattr(node, "func", None)
    if isinstance(func, Ident):
        return func.name
    if isinstance(func, Path):
        return func.segments[-1] if func.segments else None
    return None


def _functions(program) -> list[FnDecl]:
    out: list[FnDecl] = []
    for item in program.items:
        if isinstance(item, FnDecl):
            out.append(item)
        elif isinstance(item, ImplBlock):
            out.extend(member for member in item.items if isinstance(member, FnDecl))
    return out


def _mentions(fn: FnDecl, name: str) -> bool:
    """True when ``fn`` calls or invokes ``name`` at least once."""
    if fn.body is None:
        return False
    for node in iter_nodes(fn.body):
        if isinstance(node, Call) and _call_name(node) == name:
            return True
        if isinstance(node, MethodCall) and node.method == name:
            return True
    return False


def caller_tests_counts(program) -> dict[str, tuple[int, int]]:
    """Map function name to (callers, tests) for every function in the program."""
    functions = _functions(program)
    tests = {
        fn.name
        for fn in functions
        if any(attr.name == "test" for attr in fn.attributes)
    }
    counts: dict[str, tuple[int, int]] = {}
    for fn in functions:
        callers = 0
        test_callers = 0
        for other in functions:
            if other.name == fn.name:
                continue
            if _mentions(other, fn.name):
                callers += 1
                if other.name in tests:
                    test_callers += 1
        own_test = 1 if fn.name in tests else 0
        counts[fn.name] = (callers, test_callers + own_test)
    return counts


def lenses(text: str) -> list[dict[str, Any]]:
    """Build unresolved code lenses; titles are added by ``resolve_lens``."""
    from compiler.core.lexer import lex
    from compiler.core.parser import parse_recovering

    program, _errors = parse_recovering(lex(text))
    counts = caller_tests_counts(program)
    out: list[dict[str, Any]] = []
    for fn in _functions(program):
        callers, tests = counts.get(fn.name, (0, 0))
        base = {
            "range": {
                "start": {"line": fn.line - 1, "character": fn.col - 1},
                "end": {"line": fn.line - 1, "character": fn.col - 1 + len(fn.name)},
            }
        }
        out.append(
            {**base, "data": {"function": fn.name, "kind": "callers", "count": callers}}
        )
        if tests:
            out.append(
                {**base, "data": {"function": fn.name, "kind": "tests", "count": tests}}
            )
    return out


def title(kind: str, count: int) -> str:
    if kind == "tests":
        return f"{count} test{'s' if count != 1 else ''}"
    return f"{count} caller{'s' if count != 1 else ''}"


def resolve_lens(lens: dict[str, Any]) -> dict[str, Any]:
    data = lens.get("data") or {}
    if not data:
        return lens
    resolved = dict(lens)
    resolved.pop("data", None)
    resolved["command"] = {
        "title": title(str(data.get("kind", "")), int(data.get("count", 0))),
        "command": "",
        "arguments": [{"function": data.get("function"), "kind": data.get("kind")}],
    }
    return resolved
