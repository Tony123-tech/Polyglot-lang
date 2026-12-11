"""Region placement check for the experimental Region-GC model (E018, SPEC 16).

The model has two regions and one rule about who may point at whom: Linear may
own a Collectable value, and Collectable may not point into Linear at all. This
pass decides the rule from the syntax tree alone, with no type environment,
because the placement question is answerable without one:

* a `Gc<T>` whose `T` mentions a reference is a Collectable value parameterised
  by a borrow (`Gc<&'a i64>`, `Gc<&'a Node>`);
* a struct that is used as a `Gc` payload and declares a reference field stores
  a borrow inside the Collectable region;
* a struct literal of such a struct, or a field assignment through a `Gc`
  handle, does the same through the value instead of the type.

What this pass does not decide is listed in `_NOT_YET` and in SPEC 16.6: a
borrow that arrives from a call (`other.peek()` returning `&Gc<T>`) and one that
arrives through a closure capture both need signatures this front end does not
carry yet. They stay refused by the model and unchecked by the tree, and the
SPEC says so rather than implying coverage it does not have.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, fields, is_dataclass

from compiler.core.ast_nodes import (
    Assign,
    Call,
    EnumDecl,
    EnumVariant,
    Field,
    FnParam,
    Ident,
    Index,
    Item,
    LetStmt,
    Node,
    Path,
    StructDecl,
    StructLiteral,
    Type,
    TypeName,
    TypeRef,
    Unary,
)

__all__ = [
    "NOT_YET_ENFORCED",
    "RegionViolation",
    "check_gc_lowering",
    "check_region_gc",
    "gc_mentions",
    "region_gc_violations",
]

GC = "Gc"
BORROW_OPS = frozenset({"&", "&mut"})

#: SPEC 16.6 rows this pass cannot see yet. Kept in code so the claim in the
#: document and the behaviour of the check cannot drift apart silently.
NOT_YET_ENFORCED = {
    "N5": "a borrow returned by a method (`g.peek()` -> `&Gc<T>`) needs the "
    "callee's signature",
    "N6": "a capture stored in a Collectable object needs closure typing",
    "A1": "a type alias that hides `&T` (`type P = &'a i64`) is not resolved "
    "here, so `Gc<P>` is not refused",
}


class RegionViolation(Exception):
    """E018: a Collectable value would point into the Linear region."""

    code = "E018"

    def __init__(
        self,
        detail: str,
        *,
        line: int,
        col: int,
        help_text: str,
        site: str,
    ) -> None:
        self.detail = detail
        self.line = line
        self.col = col
        self.help_text = help_text
        self.site = site
        super().__init__(self.format())

    def format(self) -> str:
        return (
            f"error[{self.code}]: a Collectable value would borrow from Linear\n"
            f"  reason: {self.detail}\n"
            f"  help: {self.help_text}\n"
            f"  note: {self.site}; SPEC 16.3 keeps the edge one-way, so the "
            f"Collectable region owns its references instead of borrowing them\n"
            f"  at: line {self.line}, column {self.col}"
        )

    def __str__(self) -> str:
        return self.format()


# ---------------------------------------------------------------------------
# Tree helpers (self-contained: analysis must not import the front end)
# ---------------------------------------------------------------------------


def _children(node: object) -> list[Node]:
    if not is_dataclass(node):
        return []
    collected: list[Node] = []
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


def _walk(node: object) -> Iterator[Node]:
    if not isinstance(node, Node):
        return
    yield node
    for child in _children(node):
        yield from _walk(child)


def _line_col(node: object) -> tuple[int, int]:
    return int(getattr(node, "line", 0) or 0), int(getattr(node, "col", 0) or 0)


def _is_gc(ty: Type | None) -> bool:
    return isinstance(ty, TypeName) and ty.name == GC


def _is_lifetime_name(node: Node) -> bool:
    """`Node<'a>` parses `'a` as a named type; it is a lifetime, not a type."""
    return isinstance(node, TypeName) and node.name.startswith("'")


def _borrows_inside(ty: Type | None) -> list[Node]:
    """Every node in a type that borrows: a `&T` or a lifetime argument."""
    return [
        node
        for node in _walk(ty)
        if isinstance(node, TypeRef) or _is_lifetime_name(node)
    ]


def _render(ty: Type | None) -> str:
    """A short spelling for a diagnostic, not a full type printer."""
    if isinstance(ty, TypeName):
        if ty.args:
            return f"{ty.name}<{', '.join(_render(arg) for arg in ty.args)}>"
        return ty.name
    if isinstance(ty, TypeRef):
        mut = "mut " if ty.mutable else ""
        life = f"{ty.lifetime} " if ty.lifetime else ""
        return f"&{life}{mut}{_render(ty.inner)}"
    return type(ty).__name__


# ---------------------------------------------------------------------------
# Rule 1: the type argument of `Gc`
# ---------------------------------------------------------------------------


def _gc_type_arguments(node: object) -> Iterator[tuple[TypeName, Type]]:
    for child in _walk(node):
        if _is_gc(child):
            for argument in child.args:
                yield child, argument


# ---------------------------------------------------------------------------
# Rule 2: the payload of a `Gc`
# ---------------------------------------------------------------------------


def _bare_name(ty: Type | None) -> str | None:
    """The struct name a `Gc` payload refers to, if it is a plain name."""
    if isinstance(ty, TypeName) and ty.name != GC:
        return ty.name
    return None


def _payload_names(items: list[Item]) -> set[str]:
    """Names used as a `Gc` payload, from types and from `Gc::new` literals."""
    names: set[str] = set()
    for item in items:
        for node in _walk(item):
            if _is_gc(node) and node.args:
                name = _bare_name(node.args[0])
                if name is not None:
                    names.add(name)
            if isinstance(node, Call) and _is_gc_new(node) and node.args:
                literal = node.args[0]
                if isinstance(literal, StructLiteral):
                    names.add(literal.path)
                elif isinstance(literal, Call):
                    # `Gc::new(E::A(&1))`: the payload is named by the callee.
                    callee = literal.func
                    if isinstance(callee, Path) and len(callee.segments) > 1:
                        names.add(callee.segments[0])
    return names


def _is_gc_new(node: Call) -> bool:
    func = node.func
    if isinstance(func, Path):
        return func.segments[:2] == [GC, "new"]
    if isinstance(func, Ident):
        return func.name == f"{GC}::new"
    return False


def _variant_types(variant: EnumVariant) -> list[tuple[str, Type]]:
    """Payload types of one variant, named or tuple-like."""
    if not variant.fields:
        return []
    out: list[tuple[str, Type]] = []
    for position, entry in enumerate(variant.fields):
        if isinstance(entry, tuple) and len(entry) == 2:
            name, ty = entry
            out.append((str(name), ty))
        elif isinstance(entry, Node):
            out.append((f"#{position}", entry))
    return out


# ---------------------------------------------------------------------------
# Rule 3: values inside a `Gc`
# ---------------------------------------------------------------------------


def _gc_bindings(items: list[Item]) -> set[str]:
    """Names that certainly hold a `Gc` handle."""
    names: set[str] = set()
    for item in items:
        for node in _walk(item):
            if isinstance(node, LetStmt):
                pattern = node.pattern
                ident = getattr(pattern, "name", None)
                if not ident:
                    continue
                if (
                    _is_gc(node.ty)
                    or isinstance(node.value, Call)
                    and _is_gc_new(node.value)
                ):
                    names.add(str(ident))
            elif isinstance(node, FnParam):
                ident = getattr(node.pattern, "name", None)
                if ident and _is_gc(node.ty):
                    names.add(str(ident))
    return names


def _gc_receiver(expr: object, bindings: set[str]) -> bool:
    """Whether an expression is rooted at a name holding a `Gc` handle."""
    if isinstance(expr, Ident):
        return expr.name in bindings
    if isinstance(expr, (Field, Index)):
        return _gc_receiver(expr.receiver, bindings)
    return False


def _borrowing_value(expr: object) -> bool:
    """Whether the value written into a place is a borrow."""
    return isinstance(expr, Unary) and expr.op in BORROW_OPS


# ---------------------------------------------------------------------------
# The check
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Site:
    detail: str
    line: int
    col: int
    site: str


def region_gc_violations(items: list[Item]) -> list[RegionViolation]:
    """Collect every E018 the tree shows, in source order."""
    found: list[RegionViolation] = []
    payload = _payload_names(items)

    def add(site: _Site, help_text: str) -> None:
        found.append(
            RegionViolation(
                site.detail,
                line=site.line,
                col=site.col,
                help_text=help_text,
                site=site.site,
            )
        )

    # Rule 1 — a Collectable value parameterised by a borrow.
    for item in items:
        for node, argument in _gc_type_arguments(item):
            marks = _borrows_inside(argument)
            if not marks:
                continue
            line, col = _line_col(node)
            add(
                _Site(
                    detail=f"`Gc<{_render(argument)}>` holds the borrow "
                    f"`{_render(marks[0])}` as its payload",
                    line=line,
                    col=col,
                    site="type argument of `Gc`",
                ),
                help_text="The payload of `Gc<T>` must be an owned type; store "
                "an owned `Gc<T>` or a plain value instead of a reference",
            )

    # Rule 2 — a struct that is a Collectable payload with a borrow field.
    for item in items:
        if isinstance(item, StructDecl) and item.name in payload:
            for field_name, field_ty, _pub in item.fields:
                marks = _borrows_inside(field_ty)
                if not marks:
                    continue
                line, col = _line_col(marks[0])
                add(
                    _Site(
                        detail=f"struct `{item.name}` is a `Gc` payload and field "
                        f"`{field_name}` is `{_render(field_ty)}`",
                        line=line,
                        col=col,
                        site="field of a Collectable payload",
                    ),
                    help_text=f"Give `{item.name}` an owned field (an owned "
                    f"`Gc<T>` for another Collectable object) instead of a borrow",
                )
        if isinstance(item, EnumDecl) and item.name in payload:
            for variant in item.variants:
                for label, field_ty in _variant_types(variant):
                    marks = _borrows_inside(field_ty)
                    if not marks:
                        continue
                    line, col = _line_col(marks[0])
                    add(
                        _Site(
                            detail=f"enum `{item.name}` is a `Gc` payload and "
                            f"variant `{variant.name}` field `{label}` is "
                            f"`{_render(field_ty)}`",
                            line=line,
                            col=col,
                            site="variant payload of a Collectable payload",
                        ),
                        help_text=f"Give `{item.name}::{variant.name}` an owned "
                        f"payload instead of a borrow",
                    )

    # Rule 3a — a struct literal of a Collectable payload writes a borrow.
    for item in items:
        for node in _walk(item):
            if not isinstance(node, StructLiteral) or node.path not in payload:
                continue
            for field_name, value in node.fields:
                if not _borrowing_value(value):
                    continue
                line, col = _line_col(node)
                add(
                    _Site(
                        detail=f"`{node.path} {{ {field_name}: ... }}` is built "
                        f"inside a `Gc` and the field is assigned a borrow",
                        line=line,
                        col=col,
                        site="struct literal of a Collectable payload",
                    ),
                    help_text="Move the value into the field, or keep the borrow "
                    "in a local binding for the call that needs it",
                )

    # Rule 3b — a field assignment through a `Gc` handle writes a borrow.
    bindings = _gc_bindings(items)
    for item in items:
        for node in _walk(item):
            if not isinstance(node, Assign):
                continue
            if not isinstance(node.target, (Field, Index)):
                continue
            if not _gc_receiver(node.target.receiver, bindings):
                continue
            if not _borrowing_value(node.value):
                continue
            place = (
                f"field `{node.target.name}`"
                if isinstance(node.target, Field)
                else "element"
            )
            line, col = _line_col(node)
            add(
                _Site(
                    detail=f"assignment to {place} of a `Gc` value stores a borrow "
                    f"(the place lives in the Collectable region)",
                    line=line,
                    col=col,
                    site="assignment into a Collectable value",
                ),
                help_text="The field must own its referent: store an owned value "
                "or an owned `Gc<T>`, not `&... / &mut ...`",
            )

    return found


def check_region_gc(items: list[Item]) -> None:
    """Raise the first E018 the tree shows, or return with no violation."""
    violations = region_gc_violations(items)
    if violations:
        raise violations[0]


def gc_mentions(items: list[Item]) -> list[Node]:
    """Every node that names the Collectable type, in source order."""
    return [node for item in items for node in _walk(item) if _is_gc(node)]


def check_gc_lowering(items: list[Item]) -> None:
    """E003: a program that names `Gc<T>` is not runnable on any lane yet.

    The placement rules above are real, and they are checked before this
    refusal so a misplaced borrow reports `E018` rather than a generic
    unsupported-type message. A well-placed program then stops here: the
    model is SPEC 16, a design document, and `.venv` has no collector.
    """
    mentions = gc_mentions(items)
    if not mentions:
        return
    from compiler.frontend.errors import frontend_fail

    node = mentions[0]
    line, col = _line_col(node)
    frontend_fail(
        "E003",
        "`Gc<T>` is the experimental region-GC model and no lane lowers it",
        reason="the placement rules of SPEC 16 are checked, but there is no "
        "collector to run the program against",
        help_text="use an owned type today; SPEC 16.9 lists what landing the "
        "model would take",
        note="E003/region-gc",
        line=line,
        col=col,
    )
