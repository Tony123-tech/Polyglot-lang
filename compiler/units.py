"""Units of measure (R1-4): declaration table, dimension algebra, checking.

Units live entirely in the front end. A unit type is `f64<m>` / `i64<ms>` /
`f64<m/s>`; the checker proves that `+`, `-`, `%`, comparison and `as` only
combine compatible dimensions, and code generation then erases the unit so
every backend sees a plain `f64` or `i64`.

The checks here are deliberately conservative. They fire only when both
operands carry a known unit (a suffixed literal, a `let`/parameter annotation,
or a previously checked expression). An unknown operand never causes a false
error; it simply stops the check for that expression. That trade is recorded
as a limitation in `docs/round1/r1-4-units-of-measure.md`.
"""

from __future__ import annotations

import difflib
from dataclasses import fields, is_dataclass

from backends.errors import UnitMismatchError
from compiler.core.ast_nodes import (
    Assign,
    Binary,
    Block,
    Cast,
    FnDecl,
    GuardCond,
    GuardLet,
    Ident,
    ItemStmt,
    LetStmt,
    LitFloat,
    LitInt,
    Paren,
    PatIdent,
    Program,
    Return,
    TypeName,
    UnitDecl,
)

_BINARY_OPS = frozenset({"+", "-", "*", "/", "%"})
_COMPARISON_OPS = frozenset({"<", "<=", ">", ">=", "==", "!="})


class _Unit:
    """One declared unit: its dimension vector and its scale to that base."""

    __slots__ = ("dimension", "name", "scale")

    def __init__(self, name: str, dimension: tuple[tuple[str, int], ...], scale: float):
        self.name = name
        self.dimension = dimension
        self.scale = scale


def _literal_factor(expr: object) -> float | None:
    if isinstance(expr, LitInt):
        return float(expr.value)
    if isinstance(expr, LitFloat):
        return expr.value
    return None


def build_unit_table(program: Program) -> dict[str, _Unit]:
    """Resolve every `unit` declaration, rejecting duplicates and cycles."""
    declarations: dict[str, UnitDecl] = {}
    for item in program.items:
        if not isinstance(item, UnitDecl):
            continue
        if item.name in declarations:
            raise UnitMismatchError(
                f"unit `{item.name}` is declared twice",
                item.line,
                item.col,
                getattr(item, "span", None),
            )
        declarations[item.name] = item

    resolved: dict[str, _Unit] = {}
    in_progress: set[str] = set()

    def resolve(name: str, line: int, col: int, span=None) -> _Unit:
        if name in resolved:
            return resolved[name]
        decl = declarations.get(name)
        if decl is None:
            raise UnitMismatchError(
                f"unknown unit `{name}`",
                line,
                col,
                span,
            )
        if name in in_progress:
            raise UnitMismatchError(
                f"unit `{name}` is defined in terms of itself",
                line,
                col,
                span,
            )
        in_progress.add(name)
        if decl.base is None:
            unit = _Unit(name, ((name, 1),), 1.0)
        else:
            base = resolve(decl.base, decl.line, decl.col, getattr(decl, "span", None))
            factor = _literal_factor(decl.scale)
            if factor is None:
                raise UnitMismatchError(
                    f"unit `{name}` needs a numeric scale",
                    decl.line,
                    decl.col,
                    getattr(decl, "span", None),
                )
            if factor <= 0.0:
                raise UnitMismatchError(
                    f"unit `{name}` needs a positive scale",
                    decl.line,
                    decl.col,
                    getattr(decl, "span", None),
                )
            unit = _Unit(name, base.dimension, base.scale * factor)
        in_progress.discard(name)
        resolved[name] = unit
        return unit

    for name, decl in declarations.items():
        resolve(name, decl.line, decl.col, getattr(decl, "span", None))
    return resolved


def _split_unit(text: str) -> list[str]:
    """Split `m/s` into `["m", "/", "s"]` without touching `::` paths."""
    pieces: list[str] = []
    token: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in "*/":
            if token:
                pieces.append("".join(token))
                token = []
            pieces.append(ch)
        else:
            token.append(ch)
        i += 1
    if token:
        pieces.append("".join(token))
    return pieces


def unit_signature(
    text: str | None,
    table: dict[str, _Unit],
    line: int,
    col: int,
    span=None,
) -> tuple[tuple[tuple[str, int], ...], float] | None:
    """Return `(dimension, scale)` for a unit text, or None for dimensionless."""
    if not text:
        return None
    pieces = _split_unit(text)
    if not pieces:
        return None
    dimension: dict[str, int] = {}
    scale = 1.0
    sign = 1
    expect_unit = True
    for piece in pieces:
        if piece in {"*", "/"}:
            sign = 1 if piece == "*" else -1
            expect_unit = True
            continue
        if not expect_unit:
            # `a b` is not a unit expression; treat it as an unknown unit.
            raise UnitMismatchError(
                f"malformed unit `{text}`",
                line,
                col,
                span,
            )
        if piece not in table:
            raise UnitMismatchError(
                f"unknown unit `{piece}`{_suggestion(piece, table)}",
                line,
                col,
                span,
            )
        info = table[piece]
        for base, exponent in info.dimension:
            dimension[base] = dimension.get(base, 0) + exponent * sign
        scale = scale * (info.scale**sign)
        expect_unit = False
    return (
        tuple(sorted((base, exp) for base, exp in dimension.items() if exp)),
        scale,
    )


def _suggestion(piece: str, table: dict[str, _Unit]) -> str:
    """A `did you mean` tail for a near miss, or an empty string for a far one."""
    close = difflib.get_close_matches(piece, sorted(table), n=1, cutoff=0.6)
    return f"; did you mean `{close[0]}`?" if close else ""


def _require_known_unit(
    text: str | None,
    table: dict[str, _Unit],
    line: int,
    col: int,
    span=None,
) -> None:
    """Validate a unit written in an annotation, even if no value is compared.

    `let t: mss = 5;` used to pass because the checker only resolved the
    annotation when the initialiser carried a unit of its own; a lone annotation
    is still a claim, and an unknown name in it is E017.
    """
    if text:
        unit_signature(text, table, line, col, span)


def _type_unit(ty: object) -> str | None:
    return ty.unit if isinstance(ty, TypeName) else None


def _unit_text(expr: object, env: dict[str, str | None]) -> str | None:
    """Best-effort unit of an expression; None means unknown or dimensionless."""
    if isinstance(expr, LitInt):
        return expr.unit
    if isinstance(expr, LitFloat):
        return expr.unit
    if isinstance(expr, Ident):
        return env.get(expr.name)
    if isinstance(expr, Paren):
        return _unit_text(expr.expr, env)
    if isinstance(expr, Cast):
        return _type_unit(expr.ty)
    return None


def _raise_mismatch(
    left: str,
    right: str,
    line: int,
    col: int,
    span=None,
    *,
    detail: str | None = None,
) -> None:
    message = detail or f"`{left}` and `{right}` are different units"
    raise UnitMismatchError(message, line, col, span)


def _check_expr(
    expr: object, env: dict[str, str | None], table: dict[str, _Unit]
) -> None:
    if expr is None:
        return
    if isinstance(expr, Binary) and expr.op in _BINARY_OPS | _COMPARISON_OPS:
        left = _unit_text(expr.left, env)
        right = _unit_text(expr.right, env)
        if expr.op in {"+", "-", "%"} | _COMPARISON_OPS and left and right:
            left_sig = unit_signature(left, table, expr.line, expr.col)
            right_sig = unit_signature(right, table, expr.line, expr.col)
            if left_sig != right_sig:
                _raise_mismatch(
                    left,
                    right,
                    expr.line,
                    expr.col,
                    getattr(expr, "span", None),
                )
    if isinstance(expr, Cast):
        target = _type_unit(expr.ty)
        source = _unit_text(expr.expr, env)
        if target and source:
            target_sig = unit_signature(target, table, expr.line, expr.col)
            source_sig = unit_signature(source, table, expr.line, expr.col)
            if (
                target_sig is None
                or source_sig is None
                or target_sig[0] != source_sig[0]
            ):
                _raise_mismatch(
                    source,
                    target,
                    expr.line,
                    expr.col,
                    getattr(expr, "span", None),
                    detail=(
                        f"`{source}` cannot be converted to `{target}`; a "
                        "derived unit needs a declared scale, e.g. "
                        "`unit km = 1000 m;`"
                    ),
                )
    if isinstance(expr, Assign):
        target_unit = _unit_text(expr.target, env)
        value_unit = _unit_text(expr.value, env)
        if target_unit and value_unit:
            target_sig = unit_signature(target_unit, table, expr.line, expr.col)
            value_sig = unit_signature(value_unit, table, expr.line, expr.col)
            if target_sig != value_sig:
                _raise_mismatch(
                    target_unit,
                    value_unit,
                    expr.line,
                    expr.col,
                    getattr(expr, "span", None),
                    detail="assigning across units needs an explicit `as`",
                )
    for child in _children(expr):
        _check_expr(child, env, table)


def _children(node: object):
    if not is_dataclass(node):
        return
    for info in fields(node):
        value = getattr(node, info.name)
        if isinstance(value, list):
            for entry in value:
                if isinstance(entry, tuple):
                    for part in entry:
                        if is_dataclass(part):
                            yield part
                elif is_dataclass(entry):
                    yield entry
        elif isinstance(value, tuple):
            for part in value:
                if is_dataclass(part):
                    yield part
        elif is_dataclass(value):
            yield value


def _bind(stmt: LetStmt, env: dict[str, str | None], table: dict[str, _Unit]) -> None:
    unit = _type_unit(stmt.ty)
    _require_known_unit(unit, table, stmt.line, stmt.col, getattr(stmt, "span", None))
    if isinstance(stmt.pattern, PatIdent):
        env[stmt.pattern.name] = unit
    if unit and stmt.value is not None:
        value_unit = _unit_text(stmt.value, env)
        if value_unit:
            sig_ann = unit_signature(unit, table, stmt.line, stmt.col)
            sig_val = unit_signature(value_unit, table, stmt.line, stmt.col)
            if sig_ann != sig_val:
                _raise_mismatch(
                    value_unit,
                    unit,
                    stmt.line,
                    stmt.col,
                    getattr(stmt, "span", None),
                    detail=f"`{value_unit}` does not fit `{unit}`; convert with `as`",
                )


def _check_return(
    expr: object,
    env: dict[str, str | None],
    table: dict[str, _Unit],
    ret_unit: str | None,
) -> None:
    """A `return value` must match the declared result unit."""
    if ret_unit is None:
        return
    value = getattr(expr, "value", None)
    if value is None:
        return
    value_unit = _unit_text(value, env)
    if not value_unit:
        return
    ret_sig = unit_signature(ret_unit, table, expr.line, expr.col)
    value_sig = unit_signature(value_unit, table, expr.line, expr.col)
    if ret_sig != value_sig:
        _raise_mismatch(
            value_unit,
            ret_unit,
            expr.line,
            expr.col,
            getattr(expr, "span", None),
            detail="the return value and the result type differ in unit",
        )


def _check_tail(
    value: object,
    env: dict[str, str | None],
    table: dict[str, _Unit],
    ret_unit: str | None,
) -> None:
    """The block's trailing expression is the implicit return value."""
    if ret_unit is None or value is None or isinstance(value, Return):
        return
    tail_unit = _unit_text(value, env)
    if not tail_unit:
        return
    ret_sig = unit_signature(ret_unit, table, value.line, value.col)
    tail_sig = unit_signature(tail_unit, table, value.line, value.col)
    if ret_sig != tail_sig:
        _raise_mismatch(
            tail_unit,
            ret_unit,
            value.line,
            value.col,
            getattr(value, "span", None),
            detail="the tail expression and the result type differ in unit",
        )


def _check_block(
    block: Block | None,
    env: dict[str, str | None],
    table: dict[str, _Unit],
    ret_unit: str | None = None,
) -> None:
    if block is None:
        return
    for stmt in block.stmts:
        if isinstance(stmt, LetStmt):
            _check_expr(stmt.value, env, table)
            _bind(stmt, env, table)
            continue
        if isinstance(stmt, GuardLet):
            _check_expr(stmt.value, env, table)
            if isinstance(stmt.pattern, PatIdent):
                env[stmt.pattern.name] = None
            _check_block(stmt.else_block, env, table, ret_unit)
            continue
        if isinstance(stmt, GuardCond):
            _check_expr(stmt.cond, env, table)
            _check_block(stmt.else_block, env, table, ret_unit)
            continue
        if isinstance(stmt, ItemStmt):
            continue
        # Everything else is an expression statement: the generic walk below
        # reaches nested blocks, `return` nodes and inner expressions from it.
        _check_expr(stmt, env, table, ret_unit)
    if block.tail is not None:
        _check_tail(block.tail, env, table, ret_unit)
        _check_expr(block.tail, env, table, ret_unit)


def _check_expr(
    expr: object,
    env: dict[str, str | None],
    table: dict[str, _Unit],
    ret_unit: str | None = None,
) -> None:
    if expr is None:
        return
    if isinstance(expr, Return):
        _check_return(expr, env, table, ret_unit)
    if isinstance(expr, Binary) and expr.op in _BINARY_OPS | _COMPARISON_OPS:
        left = _unit_text(expr.left, env)
        right = _unit_text(expr.right, env)
        if expr.op in {"+", "-", "%"} | _COMPARISON_OPS and left and right:
            left_sig = unit_signature(left, table, expr.line, expr.col)
            right_sig = unit_signature(right, table, expr.line, expr.col)
            if left_sig != right_sig:
                _raise_mismatch(
                    left,
                    right,
                    expr.line,
                    expr.col,
                    getattr(expr, "span", None),
                )
    if isinstance(expr, Cast):
        target = _type_unit(expr.ty)
        source = _unit_text(expr.expr, env)
        if target and source:
            target_sig = unit_signature(target, table, expr.line, expr.col)
            source_sig = unit_signature(source, table, expr.line, expr.col)
            if (
                target_sig is None
                or source_sig is None
                or target_sig[0] != source_sig[0]
            ):
                _raise_mismatch(
                    source,
                    target,
                    expr.line,
                    expr.col,
                    getattr(expr, "span", None),
                    detail=(
                        f"`{source}` cannot be converted to `{target}`; a "
                        "derived unit needs a declared scale, e.g. "
                        "`unit km = 1000 m;`"
                    ),
                )
    if isinstance(expr, Assign):
        target_unit = _unit_text(expr.target, env)
        value_unit = _unit_text(expr.value, env)
        if target_unit and value_unit:
            target_sig = unit_signature(target_unit, table, expr.line, expr.col)
            value_sig = unit_signature(value_unit, table, expr.line, expr.col)
            if target_sig != value_sig:
                _raise_mismatch(
                    target_unit,
                    value_unit,
                    expr.line,
                    expr.col,
                    getattr(expr, "span", None),
                    detail="assigning across units needs an explicit `as`",
                )
    for child in _children(expr):
        if isinstance(child, Block):
            _check_block(child, env, table, ret_unit)
        else:
            _check_expr(child, env, table, ret_unit)


def _children(node: object):
    if not is_dataclass(node):
        return
    for info in fields(node):
        value = getattr(node, info.name)
        if isinstance(value, list):
            for entry in value:
                if isinstance(entry, tuple):
                    for part in entry:
                        if is_dataclass(part):
                            yield part
                elif is_dataclass(entry):
                    yield entry
        elif isinstance(value, tuple):
            for part in value:
                if is_dataclass(part):
                    yield part
        elif is_dataclass(value):
            yield value


def _bind(stmt: LetStmt, env: dict[str, str | None], table: dict[str, _Unit]) -> None:
    unit = _type_unit(stmt.ty)
    _require_known_unit(unit, table, stmt.line, stmt.col, getattr(stmt, "span", None))
    if isinstance(stmt.pattern, PatIdent):
        env[stmt.pattern.name] = unit
    if unit and stmt.value is not None:
        value_unit = _unit_text(stmt.value, env)
        if value_unit:
            sig_ann = unit_signature(unit, table, stmt.line, stmt.col)
            sig_val = unit_signature(value_unit, table, stmt.line, stmt.col)
            if sig_ann != sig_val:
                _raise_mismatch(
                    value_unit,
                    unit,
                    stmt.line,
                    stmt.col,
                    getattr(stmt, "span", None),
                    detail=f"`{value_unit}` does not fit `{unit}`; convert with `as`",
                )


def check_units(program: Program) -> None:
    """Check every function body; raise E017 on a unit mismatch."""
    table = build_unit_table(program)
    if not table and not _program_mentions_units(program):
        # A program with no unit at all pays one walk and nothing else.
        return
    for item in program.items:
        if not isinstance(item, FnDecl) or item.body is None:
            continue
        env: dict[str, str | None] = {}
        for param in item.params:
            param_unit = _type_unit(param.ty)
            _require_known_unit(
                param_unit,
                table,
                item.line,
                item.col,
                getattr(param, "span", None),
            )
            if isinstance(param.pattern, PatIdent):
                env[param.pattern.name] = param_unit
        _require_known_unit(
            _type_unit(item.ret),
            table,
            item.line,
            item.col,
            getattr(item, "span", None),
        )
        _check_block(item.body, env, table, _type_unit(item.ret))


def _program_mentions_units(program: Program):
    """Report whether any node carries a unit, so empty tables stay cheap."""
    stack: list[object] = [program]
    while stack:
        node = stack.pop()
        if isinstance(node, (LitInt, LitFloat)) and node.unit:
            return True
        if isinstance(node, TypeName) and node.unit:
            return True
        stack.extend(_children(node))
    return False
