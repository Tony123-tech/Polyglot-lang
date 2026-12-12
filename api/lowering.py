"""Phase 0 of the shared lowering layer: observe, never replace.

The two lanes desugar the R1 surface on their own: `backends/python/translator.py`
rewrites `?.`, `with`, guards and units into Python, and
`backends/rust/codegen.py` rewrites them into Rust text. Nothing compares the
two, so "one language, several backends" rests on two hand-written
interpretations that can drift apart silently.

This module builds one canonical IR tree from the front end's AST and names the
nodes that surface is made of — `OptionalChain`, `RecordUpdate`, `GuardBind`,
`GuardCheck`, `UnitLiteral` — next to the ordinary `Call`/`Field`/`MethodCall`/
`Index` nodes. It is an *observer*: no code path here feeds a backend, no
backend reads this tree, and `polyglot lowering` only prints it. A later phase
can diff two lanes against one record instead of two translators; until then
the snapshot test is the record.

Two contracts are written into the IR, because both lanes already honour them
and a diff that ignored them would report false drift:

- A unit literal keeps its base value and its unit (`10_ms` is value 10, unit
  `ms`). Every backend erases the unit before code generation, so the IR must
  not pretend the number 10 carries a dimension at run time.
- A guard keeps its two halves apart: `GuardBind` carries the pattern it binds,
  `GuardCheck` carries only the condition, and both carry the else block the
  guard leaves through.
"""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from typing import Any

#: Names the R1 surface, so a diff reads `OptionalChain` on both lanes instead
#: of "OptChain" here and "optional chain" there.
NODE_NAMES = {
    "OptChain": "OptionalChain",
    "StructUpdate": "RecordUpdate",
    "GuardLet": "GuardBind",
    "GuardCond": "GuardCheck",
    "StructLiteral": "RecordLiteral",
    "MethodCall": "MethodCall",
    "LetStmt": "Bind",
}


def kind_of(value: object) -> str:
    """The IR name of a node: a renamed R1 node, else its class name."""
    return NODE_NAMES.get(type(value).__name__, type(value).__name__)


def _span(value: object) -> list[int] | None:
    span = getattr(value, "span", None)
    if isinstance(span, tuple) and len(span) == 2:
        return [int(span[0]), int(span[1])]
    return None


def lower(value: Any) -> Any:
    """Turn one AST value into JSON-safe IR, recursively.

    Primitives stay as they are; a tuple becomes a list so the JSON encoding is
    stable; a dataclass becomes a `kind` object with its declared fields in
    declaration order, which keeps the output deterministic across runs.
    """
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [lower(item) for item in value]
    if isinstance(value, dict):
        return {str(key): lower(item) for key, item in value.items()}
    name = type(value).__name__
    if name in {"LitInt", "LitFloat"} and getattr(value, "unit", None):
        # The unit is an annotation the backends erase: keep the base value and
        # the unit name, and do not imply a run-time dimension.
        node = {"kind": "UnitLiteral", "value": value.value, "unit": value.unit}
        span = _span(value)
        if span is not None:
            node["span"] = span
        return node
    if is_dataclass(value):
        node: dict[str, Any] = {"kind": kind_of(value)}
        span = _span(value)
        if span is not None:
            node["span"] = span
        for field in fields(value):
            node[field.name] = lower(getattr(value, field.name))
        return node
    return repr(value)


def lower_program(program: object) -> dict[str, Any]:
    """The whole program as one IR tree, items in source order."""
    items = lower(getattr(program, "items", []))
    return {"kind": "Program", "items": items}


def summary(tree: Any) -> dict[str, int]:
    """Count every node kind in the tree, sorted, so a diff can start small."""
    counts: dict[str, int] = {}

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            kind = value.get("kind")
            if isinstance(kind, str):
                counts[kind] = counts.get(kind, 0) + 1
            for key, item in value.items():
                if key in {"kind", "span"}:
                    continue
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(tree)
    return dict(sorted(counts.items()))


def render(tree: Any, *, _depth: int = 0) -> list[str]:
    """One line per node: `Kind [start..end] {scalar fields}`, children nested."""
    lines: list[str] = []

    def walk(value: Any, depth: int) -> None:
        if isinstance(value, dict) and isinstance(value.get("kind"), str):
            scalars = {
                key: item
                for key, item in value.items()
                if key not in {"kind", "span"} and not isinstance(item, (dict, list))
            }
            span = value.get("span")
            head = f"{'  ' * depth}{value['kind']}"
            if isinstance(span, list):
                head += f" [{span[0]}..{span[1]}]"
            if scalars:
                head += " {" + ", ".join(f"{k}={v}" for k, v in scalars.items()) + "}"
            lines.append(head)
            for key, item in value.items():
                if key in {"kind", "span"} or key in scalars:
                    continue
                if isinstance(item, (dict, list)):
                    lines.append(f"{'  ' * (depth + 1)}{key}:")
                    walk(item, depth + 2)
        elif isinstance(value, list):
            for item in value:
                walk(item, depth)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item, depth)

    walk(tree, _depth)
    return lines
