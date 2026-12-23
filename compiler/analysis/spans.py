"""Where a text offset lands in the tree, and which binding owns it.

The AST carries `line`/`col` on most nodes and a character `span` on some. A
refactoring edit, an LSP request and a diagnostic all arrive as a *text offset*,
so something has to answer "which node is at this offset" without re-deriving
column arithmetic per caller — and the answer has to be the innermost node, not
whichever ancestor happened to be visited last.

This module is that answer, and nothing more:

* `offset_of()` / `position_of()` convert one-based `(line, column)` pairs to a
  character offset in the source text and back;
* `spans()` lists every node that carries a `span`, sorted so a containing span
  comes before the spans it contains;
* `innermost_at()` returns the smallest node whose span holds the offset — the
  node an editor cursor is "on";
* `binding_at_offset()` maps an offset to the `Binding` that owns it, using the
  node's own span when there is one and its `(line, col)` otherwise.

It deliberately does not rebuild the tree or reparse: a caller with an edit to
apply still has to decide what the new text says. Having the offset point at the
right node is the precondition, not the edit.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any

from compiler.core import ast_nodes as ast


def line_starts(text: str) -> list[int]:
    """Offsets at which each 1-based line begins."""
    starts = [0]
    for index, char in enumerate(text):
        if char == "\n":
            starts.append(index + 1)
    return starts


def offset_of(text: str, line: int, col: int) -> int:
    """The character offset of a one-based `(line, column)`, clamped to `text`."""
    starts = line_starts(text)
    if line < 1:
        return 0
    if line > len(starts):
        return len(text)
    return min(len(text), starts[line - 1] + max(0, col - 1))


def position_of(text: str, offset: int) -> tuple[int, int]:
    """The one-based `(line, column)` of a character offset, clamped to `text`."""
    offset = max(0, min(len(text), offset))
    starts = line_starts(text)
    low, high = 0, len(starts) - 1
    while low < high:
        middle = (low + high + 1) // 2
        if starts[middle] <= offset:
            low = middle
        else:
            high = middle - 1
    return low + 1, offset - starts[low] + 1


@dataclass(frozen=True)
class Located:
    """One node that knows its character span."""

    start: int
    end: int
    node: Any

    @property
    def width(self) -> int:
        return self.end - self.start


def _walk(value: object, found: list[Located]) -> None:
    if value is None or isinstance(value, (str, bytes, int, float, bool)):
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _walk(item, found)
        return
    if isinstance(value, dict):
        for item in value.values():
            _walk(item, found)
        return
    if not isinstance(value, ast.Node):
        return
    span = getattr(value, "span", None)
    if isinstance(span, tuple) and len(span) == 2:
        start, end = span
        if isinstance(start, int) and isinstance(end, int) and end >= start:
            found.append(Located(start, end, value))
    for item in dataclasses.fields(value):
        if item.name == "span":
            continue
        _walk(getattr(value, item.name), found)


def spans(program: ast.Program) -> list[Located]:
    """Every node with a span, outermost first where two spans are equal."""
    found: list[Located] = []
    _walk(program, found)
    found.sort(key=lambda located: (located.start, -located.end))
    return found


def innermost_at(program: ast.Program, offset: int) -> Any | None:
    """The smallest node whose span holds `offset`, or `None`."""
    best: Located | None = None
    for located in spans(program):
        if located.start > offset:
            break
        if located.start <= offset <= located.end and (
            best is None or located.width < best.width
        ):
            best = located
    return None if best is None else best.node


def chain_at(program: ast.Program, offset: int) -> list[Any]:
    """Every node whose span holds `offset`, innermost first.

    This is what an "expand selection" or a scope question wants: the identifier,
    the call it is part of, the block, the function.
    """
    holding = [
        located for located in spans(program) if located.start <= offset <= located.end
    ]
    holding.sort(key=lambda located: located.width)
    return [located.node for located in holding]


def _name_span(node: object, name: str, text: str) -> tuple[int, int] | None:
    """The offsets the *name itself* occupies on `node`, when they can be found.

    A declaration node's `span` covers the whole declaration — a function's span
    runs from `fn` to its closing brace — so "the span contains this offset" is
    not the question a cursor asks. The name's extent is: the slice has to spell
    the name, and a column is only trusted when the text there agrees.
    """
    span = getattr(node, "span", None)
    if isinstance(span, tuple) and len(span) == 2:
        start, end = span
        if isinstance(start, int) and isinstance(end, int) and text[start:end] == name:
            return start, end
    line = getattr(node, "line", None)
    col = getattr(node, "col", None)
    if line is None or col is None:
        return None
    line_start = offset_of(text, line, 1)
    line_end = text.find("\n", line_start)
    if line_end < 0:
        line_end = len(text)
    look = line_start + max(0, col - 1)
    found = text.find(name, look, line_end)
    if found < 0 or not _stands_alone(text, found, len(name)):
        return None
    return found, found + len(name)


def _stands_alone(text: str, start: int, length: int) -> bool:
    before = text[start - 1] if start > 0 else " "
    after = text[start + length] if start + length < len(text) else " "
    return not (before.isalnum() or before == "_") and not (
        after.isalnum() or after == "_"
    )


def binding_at_offset(program: ast.Program, text: str, offset: int) -> Any | None:
    """The `Binding` whose declaration or use spells its name over `offset`.

    The *smallest* covering occurrence wins. A function declaration's span covers
    its whole body, so "first binding that covers this offset" answered the
    function name for a cursor sitting on a local variable — the same inside-out
    mistake `innermost_at()` exists to avoid.
    """
    from compiler.analysis.scope import bindings

    best: tuple[int, Any] | None = None
    for binding in bindings(program):
        for node in [binding.node, *binding.uses]:
            if node is None:
                continue
            found_span = _name_span(node, binding.name, text)
            if found_span is None:
                continue
            start, end = found_span
            if not start <= offset < end:
                continue
            if best is None or end - start < best[0]:
                best = (end - start, binding)
    return None if best is None else best[1]
