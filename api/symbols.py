"""One symbol index, shared by hover, definition, and document symbols.

The three requests used to answer from three different ad-hoc walks. This
module builds one table from the parsed program: every item, every struct
field, every variant, every parameter, and every `let` binding, each with the
name's own line and column and the source text to show on hover.

Limits, stated rather than hidden: it is not a scope-resolution engine. A
declaration is recorded with the enclosing function's line range, and
`resolve()` prefers a declaration inside the range containing the request,
then the nearest one before it; a forward reference is found only when the name
is declared exactly once. That resolves shadowed `let`s in ordinary code and
does not pretend to resolve a name used in a branch of a different function.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, fields, is_dataclass
from typing import Any

from backends.move_check import render_type
from compiler.core.ast_nodes import (
    Block,
    Call,
    Closure,
    ConstDecl,
    EnumDecl,
    FnDecl,
    ImplBlock,
    LetStmt,
    PatIdent,
    Program,
    StructDecl,
    TypeAlias,
    Yield,
    YieldFrom,
)

FUNCTION = "function"
METHOD = "method"
PARAMETER = "parameter"
BINDING = "let"
STRUCT = "struct"
ENUM = "enum"
CONSTANT = "constant"
TYPE = "type"
FIELD = "field"
VARIANT = "variant"
CLOSURE_PARAMETER = "closure parameter"


@dataclass(frozen=True)
class Symbol:
    name: str
    kind: str
    detail: str
    line: int
    col: int
    end_line: int
    owner: str | None = None


def _contains_yield(node: Any) -> bool:
    if isinstance(node, (Yield, YieldFrom)):
        return True
    for field in fields(node):
        value = getattr(node, field.name)
        children = value if isinstance(value, (list, tuple)) else [value]
        for child in children:
            if is_dataclass(child) and _contains_yield(child):
                return True
    return False


def _yield_points(node: Any) -> list[Any]:
    points: list[Any] = []
    if isinstance(node, (Yield, YieldFrom)):
        points.append(node)
    for field in fields(node):
        value = getattr(node, field.name)
        children = value if isinstance(value, (list, tuple)) else [value]
        for child in children:
            if is_dataclass(child):
                points.extend(_yield_points(child))
    return points


def _signature(fn: FnDecl) -> str:
    params = ", ".join(
        _pattern_name(param.pattern)
        if _pattern_name(param.pattern) in {"self", "&self", "&mut self"}
        else f"{_pattern_name(param.pattern)}: {render_type(param.ty) or '?'}"
        for param in fn.params
    )
    ret = render_type(fn.ret) or "()"
    prefix = "async fn" if getattr(fn, "is_async", False) else "fn"
    signature = f"{prefix} {fn.name}({params}) -> {ret}"
    if _contains_yield(fn.body):
        kind = "async generator" if getattr(fn, "is_async", False) else "generator"
        points = _yield_points(fn.body)
        lines = ", ".join(str(getattr(point, "line", "?")) for point in points)
        signature += (
            f"\n({kind}: drive with resume()/send(); {len(points)} suspension "
            f"point(s) at line(s) {lines}; yield suspends the frame)"
        )
    return signature


def _pattern_name(pattern: Any) -> str:
    if isinstance(pattern, PatIdent):
        return ("mut " if pattern.mutable else "") + pattern.name
    return "_"


def _max_line(node: Any) -> int:
    """The last line any node in this subtree starts on."""
    best = int(getattr(node, "line", 1))
    for field in fields(node):
        value = getattr(node, field.name)
        if isinstance(value, list):
            children = value
        elif isinstance(value, tuple):
            children = [item for item in value if not isinstance(item, str)]
        else:
            children = [value]
        for child in children:
            if is_dataclass(child) and hasattr(child, "line"):
                best = max(best, _max_line(child))
    return best


def _call_return_type(value: Any, returning: dict[str, str] | None) -> str:
    """The declared return type of the function a `let` initialiser calls.

    `let g = ticker();` carries no annotation, and hovering `g` used to answer
    the bare name: a generator's element type was nowhere in the hover. Only a
    direct call to a locally declared function is answered, since that is the
    one type the file itself settles.
    """
    if not returning or not isinstance(value, Call):
        return ""
    callee = value.func
    name = getattr(callee, "name", None)
    if not isinstance(name, str):
        return ""
    return returning.get(name, "")


def _walk_bindings(
    node: Any,
    owner: str,
    out: list[Symbol],
    returning: dict[str, str] | None = None,
) -> None:
    if isinstance(node, LetStmt) and isinstance(node.pattern, PatIdent):
        ty = render_type(node.ty) or _call_return_type(node.value, returning)
        prefix = "let mut" if node.mutable else "let"
        detail = f"{prefix} {node.pattern.name}" + (f": {ty}" if ty else "")
        out.append(
            Symbol(
                name=node.pattern.name,
                kind=BINDING,
                detail=detail,
                line=int(node.pattern.line),
                col=int(node.pattern.col),
                end_line=int(node.pattern.line),
                owner=owner,
            )
        )
    if isinstance(node, Closure):
        for pattern, ty in node.params:
            if isinstance(pattern, PatIdent):
                text = render_type(ty)
                out.append(
                    Symbol(
                        name=pattern.name,
                        kind=CLOSURE_PARAMETER,
                        detail=f"{pattern.name}" + (f": {text}" if text else ""),
                        line=int(pattern.line),
                        col=int(pattern.col),
                        end_line=int(pattern.line),
                        owner=owner,
                    )
                )
    for field in fields(node):
        value = getattr(node, field.name)
        if isinstance(value, list):
            children = value
        elif isinstance(value, tuple):
            children = [item for item in value if not isinstance(item, str)]
        else:
            children = [value]
        for child in children:
            if is_dataclass(child) and hasattr(child, "line"):
                _walk_bindings(child, owner, out, returning)


def _fn_symbol(
    fn: FnDecl,
    kind: str,
    owner: str | None,
    returning: dict[str, str] | None = None,
) -> list[Symbol]:
    start = int(fn.line)
    end = _max_line(fn.body) if fn.body is not None else start
    out = [Symbol(fn.name, kind, _signature(fn), start, int(fn.col), end, owner)]
    for param in fn.params:
        if isinstance(param.pattern, PatIdent):
            ty = render_type(param.ty)
            out.append(
                Symbol(
                    name=param.pattern.name,
                    kind=PARAMETER,
                    detail=f"{param.pattern.name}" + (f": {ty}" if ty else ""),
                    line=int(param.pattern.line),
                    col=int(param.pattern.col),
                    end_line=int(param.pattern.line),
                    owner=fn.name,
                )
            )
    if fn.body is not None:
        _walk_bindings(fn.body, fn.name, out, returning)
    return out


def _declared_returns(program: Program) -> dict[str, str]:
    """The declared return type of every top-level function, as text."""
    types: dict[str, str] = {}
    for item in program.items:
        if isinstance(item, FnDecl):
            text = render_type(item.ret)
            if text:
                types[item.name] = text
    return types


def index_program(program: Program) -> list[Symbol]:
    """Index every name the program declares, in source order."""
    symbols: list[Symbol] = []
    returning = _declared_returns(program)
    for item in program.items:
        if isinstance(item, FnDecl):
            symbols.extend(_fn_symbol(item, FUNCTION, None, returning))
        elif isinstance(item, StructDecl):
            end = _max_line(item)
            symbols.append(
                Symbol(
                    item.name,
                    STRUCT,
                    f"struct {item.name}"
                    + (f" ({len(item.fields)} fields)" if item.fields else ""),
                    int(item.line),
                    int(item.col),
                    end,
                )
            )
            # ``fields`` is (name, type, is_pub) with no position of its own;
            # the declaration line is the only honest place to point at.
            for field_name, field_ty, _public in item.fields:
                symbols.append(
                    Symbol(
                        field_name,
                        FIELD,
                        f"{field_name}: {render_type(field_ty) or '?'}",
                        int(item.line),
                        int(item.col),
                        int(item.line),
                        owner=item.name,
                    )
                )
        elif isinstance(item, EnumDecl):
            end = _max_line(item)
            symbols.append(
                Symbol(
                    item.name,
                    ENUM,
                    f"enum {item.name} ({len(item.variants)} variants)",
                    int(item.line),
                    int(item.col),
                    end,
                )
            )
            for variant in item.variants:
                payload = (
                    "unit"
                    if not variant.fields
                    else "("
                    + ", ".join(render_type(t) or "?" for t in variant.fields)
                    + ")"
                )
                symbols.append(
                    Symbol(
                        variant.name,
                        VARIANT,
                        f"{variant.name}{payload}",
                        int(variant.line),
                        int(variant.col),
                        int(variant.line),
                        owner=item.name,
                    )
                )
        elif isinstance(item, ImplBlock):
            owner = render_type(item.ty) or "impl"
            for member in item.items:
                if isinstance(member, FnDecl):
                    symbols.extend(_fn_symbol(member, METHOD, owner))
        elif isinstance(item, ConstDecl):
            ty = render_type(item.ty)
            symbols.append(
                Symbol(
                    item.name,
                    CONSTANT,
                    f"{'static' if item.is_static else 'const'} {item.name}"
                    + (f": {ty}" if ty else ""),
                    int(item.line),
                    int(item.col),
                    int(item.line),
                )
            )
        elif isinstance(item, TypeAlias):
            symbols.append(
                Symbol(
                    item.name,
                    TYPE,
                    f"type {item.name} = {render_type(item.ty) or '?'}",
                    int(item.line),
                    int(item.col),
                    int(item.line),
                )
            )
        elif isinstance(item, Block):
            _walk_bindings(item, "", symbols, returning)
    return symbols


LOCAL_KINDS = frozenset({PARAMETER, BINDING, CLOSURE_PARAMETER})
ITEM_KINDS = frozenset({FUNCTION, METHOD, STRUCT, ENUM, CONSTANT, TYPE})


def _before(symbols: list[Symbol], line: int, col: int) -> Symbol | None:
    """The nearest declaration a use at ``line`` can see.

    A declaration on an earlier line always wins: `let x = x + 1` rebinds, and
    the `x` on the right-hand side is the previous binding, not the one being
    declared on the same line. A same-line declaration counts only when nothing
    earlier exists, which covers a use written after its `let` on one line.
    """
    strict = [symbol for symbol in symbols if symbol.line < line]
    if strict:
        return max(strict, key=lambda symbol: (symbol.line, symbol.col))
    same = [symbol for symbol in symbols if symbol.line == line and symbol.col <= col]
    return max(same, key=lambda symbol: symbol.col) if same else None


def resolve(symbols: list[Symbol], name: str, line: int, col: int) -> Symbol | None:
    """Pick the declaration a use at ``line``/``col`` refers to.

    The rule is stated rather than guessed: the cursor's own declaration wins;
    then the nearest preceding declaration inside the containing function;
    then the nearest preceding item; then the only remaining candidate, which
    is a forward reference. Anything else is ambiguous, and ambiguity returns
    None instead of a plausible wrong answer.
    """
    candidates = [symbol for symbol in symbols if symbol.name == name]
    if not candidates:
        return None
    for symbol in candidates:
        if symbol.line == line and symbol.col <= col < symbol.col + len(name):
            return symbol
    scope = [
        symbol
        for symbol in symbols
        if symbol.kind in {FUNCTION, METHOD} and symbol.line <= line <= symbol.end_line
    ]
    owner = max(scope, key=lambda symbol: symbol.line) if scope else None
    if owner is not None:
        local = [
            symbol
            for symbol in candidates
            if symbol.owner == owner.name and symbol.kind in LOCAL_KINDS
        ]
        if local:
            earlier = _before(local, line, col)
            return (
                earlier
                if earlier is not None
                else (local[0] if len(local) == 1 else None)
            )
    items = [symbol for symbol in candidates if symbol.kind in ITEM_KINDS]
    if items:
        earlier = _before(items, line, col)
        return (
            earlier if earlier is not None else (items[0] if len(items) == 1 else None)
        )
    return candidates[0] if len(candidates) == 1 else None


_GENERATOR = re.compile(r"\b(?:gen|Iterator|Generator)<(.+)>")


def _generator_element(text: str) -> str:
    """The `T` in a `gen<T>` / `Iterator<T>` spelling, or an empty string."""
    match = _GENERATOR.search(text)
    return match.group(1).strip() if match else ""


def hover_markdown(symbol: Symbol) -> str:
    """The hover card: the declaration, then what a generator yields.

    A generator's element type is the one thing the declaration line does not
    always show — `let g = ticker();` has no annotation at all — so the hover
    answers it explicitly rather than leaving it to be read off the callee.
    """
    text = (
        "```polyglot\n"
        f"{symbol.detail}\n"
        "```\n"
        f"`{symbol.name}` ({symbol.kind}), declared at line {symbol.line}, "
        f"column {symbol.col}"
    )
    element = _generator_element(symbol.detail)
    if element and symbol.kind != FUNCTION:
        text += f"\n\nyields `{element}`"
    return text
