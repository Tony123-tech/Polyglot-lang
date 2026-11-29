"""Iterate the AST without knowing every node type.

Every analyzer in this repository walks the dataclass tree the same way: read
each field, recurse into nodes, ignore strings and scalars. One generator keeps
that rule in one place, so a new node type joins every analyzer at once.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import fields, is_dataclass
from typing import Any


def children(node: Any) -> Iterator[Any]:
    if not is_dataclass(node):
        return
    for field in fields(node):
        value = getattr(node, field.name)
        if isinstance(value, (list, tuple)):
            for item in value:
                if is_dataclass(item):
                    yield item
        elif is_dataclass(value):
            yield value


def iter_nodes(node: Any) -> Iterator[Any]:
    """Depth-first pre-order over every AST node reachable from ``node``."""
    if not is_dataclass(node):
        return
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(list(children(current))))
