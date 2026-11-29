"""Function-level change plan for the language server (item 56).

What this does: hash the normalised shape of every function, compare two
versions of a document, and report the changed functions plus every caller that
depends on them. The language server uses it to skip re-publishing diagnostics
when nothing changed.

What this does not do: re-typecheck only the affected functions. The translator
and the checker take a whole `Program`; splitting them into independently
checkable units is the architectural rewrite this item would need, so the plan
is advisory and the server still compiles the whole document on a real change.
The module documents that limit in its output rather than implying a speedup it
cannot deliver.
"""

from __future__ import annotations

import hashlib

from api.ast_walk import children
from compiler.core.ast_nodes import FnDecl, ImplBlock

SKIP_FIELDS = {"line", "col", "span", "end_line", "source_lines"}


def _shape(node, depth: int = 0) -> str:
    if depth > 12:
        return "…"
    name = type(node).__name__
    parts: list[str] = [name]
    for field_name in getattr(node, "__dataclass_fields__", {}):
        if field_name in SKIP_FIELDS:
            continue
        value = getattr(node, field_name, None)
        if isinstance(value, (str, int, float, bool)) or value is None:
            parts.append(f"{field_name}={value!r}")
        elif isinstance(value, list):
            parts.append(
                f"{field_name}=[{','.join(_shape(item, depth + 1) for item in value)}]"
            )
    for child in children(node):
        if isinstance(child, (FnDecl,)):
            continue
        parts.append(_shape(child, depth + 1))
    return (
        "(".join([parts[0], "|".join(parts[1:]) + ")"]) if len(parts) > 1 else parts[0]
    )


def _functions(program) -> list[FnDecl]:
    found: list[FnDecl] = []
    for item in program.items:
        if isinstance(item, FnDecl):
            found.append(item)
        elif isinstance(item, ImplBlock):
            found.extend(member for member in item.items if isinstance(member, FnDecl))
    return found


def hashes(program) -> dict[str, str]:
    table: dict[str, str] = {}
    for fn in _functions(program):
        digest = hashlib.sha256(_shape(fn).encode("utf-8")).hexdigest()[:16]
        table[fn.name] = digest
    return table


def _callers(program) -> dict[str, set[str]]:
    callers: dict[str, set[str]] = {}
    for fn in _functions(program):
        for name in _calls(fn):
            callers.setdefault(name, set()).add(fn.name)
    return callers


def _calls(fn: FnDecl) -> list[str]:
    from compiler.core.ast_nodes import Call, Ident, Path

    names: list[str] = []

    def walk(node):
        if isinstance(node, Call):
            func = node.func
            if isinstance(func, Ident):
                names.append(func.name)
            elif isinstance(func, Path) and func.segments:
                names.append(func.segments[-1])
        for child in children(node):
            walk(child)

    if fn.body is not None:
        walk(fn.body)
    return names


def plan(old_program, new_program) -> dict[str, object]:
    before = hashes(old_program)
    after = hashes(new_program)
    changed = sorted(
        name for name in set(before) | set(after) if before.get(name) != after.get(name)
    )
    callers = _callers(new_program)
    affected = set(changed)
    frontier = list(changed)
    while frontier:
        node = frontier.pop()
        for caller in callers.get(node, set()):
            if caller not in affected:
                affected.add(caller)
                frontier.append(caller)
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    return {
        "changed": changed,
        "affected": sorted(affected),
        "added": added,
        "removed": removed,
        "unchanged": sorted(set(before) & set(after) - set(changed)),
    }


def render(result: dict[str, object]) -> list[str]:
    lines = [
        f"changed: {', '.join(result['changed']) or 'none'}",
        f"affected (changed plus transitive callers): {', '.join(result['affected']) or 'none'}",
    ]
    if result["added"]:
        lines.append(f"added: {', '.join(result['added'])}")
    if result["removed"]:
        lines.append(f"removed: {', '.join(result['removed'])}")
    lines.append(
        "note: the plan is advisory; checking still runs over the whole program, "
        "because the checker has no per-function entry point"
    )
    return lines
