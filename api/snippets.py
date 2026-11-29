"""Type-aware completion snippets for the language server (item 22).

`vpush` on a `Vec<i64>` receiver expands to `v.push($1)`. The receiver list is
built from typed `let` bindings and `vec![...]` initialisers only; a receiver
whose type is not visible in the same function gets no snippet, because guessing
its type would produce an edit the checker rejects.
"""

from __future__ import annotations

from dataclasses import dataclass

from api.ast_walk import iter_nodes
from backends.move_check import render_type
from compiler.core.ast_nodes import ArrayExpr, LetStmt, LitInt, PatIdent

SNIPPET = 15  # LSP CompletionItemKind.Snippet


@dataclass(frozen=True)
class Snippet:
    label: str
    insert_text: str
    detail: str

    def as_lsp(self) -> dict[str, object]:
        return {
            "label": self.label,
            "kind": SNIPPET,
            "detail": self.detail,
            "insertText": self.insert_text,
            "insertTextFormat": 2,
        }


def receivers(program) -> dict[str, str]:
    """Map visible binding name -> rendered type, for `Vec` and `String` only."""
    found: dict[str, str] = {}
    for node in iter_nodes(program):
        if not isinstance(node, LetStmt):
            continue
        pattern = getattr(node, "pattern", None)
        if not isinstance(pattern, PatIdent):
            continue
        ty = render_type(node.ty)
        if ty is None and isinstance(node.value, ArrayExpr) and node.value.elems:
            first = node.value.elems[0]
            if isinstance(first, LitInt):
                ty = "Vec<i64>"
        if ty and (ty.startswith("Vec<") or ty == "String"):
            found[pattern.name] = ty
    return found


def snippets(program, prefix: str) -> list[Snippet]:
    table = receivers(program)
    results: list[Snippet] = []
    if len(prefix) <= 4:
        return results
    receiver = prefix[:-4]
    ty = table.get(receiver)
    if ty is None:
        return results
    if prefix.endswith("push") and ty.startswith("Vec<"):
        element = ty[4:-1]
        results.append(
            Snippet(
                f"{receiver}.push(...)",
                f"{receiver}.push($1)",
                f"append a `{element}` to `{receiver}` ({ty})",
            )
        )
    if prefix.endswith("len"):
        results.append(
            Snippet(
                f"{receiver}.len()",
                f"{receiver}.len()",
                f"length of `{receiver}` ({ty})",
            )
        )
    return results
