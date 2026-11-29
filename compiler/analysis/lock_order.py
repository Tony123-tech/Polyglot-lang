"""Lock-order ranks across the call graph (E010).

`#[lock(rank = N)]` gives a function (or a struct's methods) a fixed rank. A
function may call functions of the same or a lower rank, never a higher one:
calling a higher rank while a lower-rank lock is held is the classic
lock-order inversion. This pass is static — it needs no runtime support.
"""

from __future__ import annotations

import re
from dataclasses import fields, is_dataclass

from compiler.core.ast_nodes import (
    Call,
    FnDecl,
    Ident,
    ImplBlock,
    MethodCall,
    Node,
    StructDecl,
)

_RANK = re.compile(r"rank\s*=\s*(\d+)")


class LockOrderError(Exception):
    """E010: a lower-rank function calls a higher-rank one."""

    code = "E010"

    def __init__(self, path: list[tuple[str, int]], line: int, col: int) -> None:
        self.path = path
        self.line = line
        self.col = col
        super().__init__(self.format())

    def format(self) -> str:
        chain = " -> ".join(f"{name} (rank {rank})" for name, rank in self.path)
        return (
            f"error[{self.code}]: lock-order inversion\n"
            f"  reason: `{self.path[-2][0]}` has rank {self.path[-2][1]} and calls "
            f"`{self.path[-1][0]}` with rank {self.path[-1][1]}\n"
            f"  help: call same-or-lower ranks, or give both functions the same "
            f"rank\n"
            f"  note: ranks are declared with `#[lock(rank = N)]`\n"
            f"  witness: {chain}\n"
            f"  at: line {self.line}, column {self.col}"
        )

    def __str__(self) -> str:
        return self.format()


def _rank_of(attributes) -> int | None:
    for attr in attributes or []:
        if getattr(attr, "name", "") != "lock":
            continue
        match = _RANK.search(attr.args or "")
        if match is not None:
            return int(match.group(1))
    return None


def _children(node) -> list:
    if not is_dataclass(node):
        return []
    collected: list = []
    for info in fields(node):
        value = getattr(node, info.name, None)
        if isinstance(value, Node):
            collected.append(value)
        elif isinstance(value, list):
            for entry in value:
                if isinstance(entry, Node):
                    collected.append(entry)
                elif isinstance(entry, tuple):
                    collected.extend(part for part in entry if isinstance(part, Node))
    return collected


def _walk(node):
    yield node
    for child in _children(node):
        yield from _walk(child)


def _ranks(items) -> dict[str, tuple[int, FnDecl]]:
    ranks: dict[str, tuple[int, FnDecl]] = {}
    struct_rank: dict[str, int] = {}
    for item in items:
        if isinstance(item, StructDecl):
            rank = _rank_of(item.attributes)
            if rank is not None:
                struct_rank[item.name] = rank
        elif isinstance(item, FnDecl):
            rank = _rank_of(item.attributes)
            if rank is not None:
                ranks[item.name] = (rank, item)
    for item in items:
        if not isinstance(item, ImplBlock):
            continue
        owner = getattr(item.ty, "name", None)
        inherited = struct_rank.get(owner) if owner else None
        for inner in item.items:
            if not isinstance(inner, FnDecl):
                continue
            rank = _rank_of(inner.attributes)
            if rank is None:
                rank = inherited
            if rank is not None:
                ranks.setdefault(inner.name, (rank, inner))
    return ranks


def _calls(fn: FnDecl) -> list[tuple[str, int, int]]:
    found: list[tuple[str, int, int]] = []
    for node in _walk(fn):
        if isinstance(node, Call) and isinstance(node.func, Ident):
            found.append((node.func.name, node.func.line, node.func.col))
        elif isinstance(node, MethodCall):
            found.append((node.method, node.line, node.col))
    return found


def _witness(
    caller: str, callee: str, ranks: dict[str, int], edges: dict[str, list[str]]
) -> list[tuple[str, int]]:
    """Walk back from the caller through non-decreasing ranks."""
    chain = [(caller, ranks[caller]), (callee, ranks[callee])]
    seen = {caller}
    current = caller
    while True:
        parent = next(
            (
                candidate
                for candidate, targets in edges.items()
                if current in targets
                and candidate not in seen
                and ranks.get(candidate, -1) <= ranks[current]
            ),
            None,
        )
        if parent is None:
            break
        seen.add(parent)
        chain.insert(0, (parent, ranks[parent]))
        current = parent
    return chain


def check_lock_order(items) -> None:
    """Raise on the first call from a lower rank to a higher rank."""
    ranks = _ranks(items)
    if not ranks:
        return
    rank_values = {name: rank for name, (rank, _decl) in ranks.items()}
    edges: dict[str, list[str]] = {}
    violations: list[tuple[str, str, int, int]] = []
    for name, (_rank, decl) in ranks.items():
        for callee, line, col in _calls(decl):
            if callee not in rank_values:
                continue
            edges.setdefault(name, []).append(callee)
            if rank_values[callee] > rank_values[name]:
                violations.append((name, callee, line, col))
    if not violations:
        return
    caller, callee, line, col = violations[0]
    raise LockOrderError(_witness(caller, callee, rank_values, edges), line, col)
