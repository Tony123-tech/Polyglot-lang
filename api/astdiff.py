"""Structural AST diff between two Polyglot programs (item 28).

The contract is semantic: declarations are compared by name and by shape
(parameter types, return type, modifiers, attributes, struct fields, enum
variants, constant values), and a body is compared by size only. Formatting,
comments, and line numbers are never part of the output, because a line diff
answers a question nobody asked when the change is "this function now returns
`f64`".

A body-size delta is a weak signal and the output says so: 5 -> 6 nodes does not
mean the change is harmless, only that the body changed and the tool is not
going to pretend it can summarise a rewrite.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field

from api.ast_walk import iter_nodes
from backends.move_check import render_type
from compiler.core.ast_nodes import (
    ConstDecl,
    EnumDecl,
    FnDecl,
    ImplBlock,
    ModDecl,
    StructDecl,
    TraitDecl,
    TypeAlias,
)

GROUPS = ("function", "type", "constant", "module")


def _type_name(ty) -> str:
    return render_type(ty) or "?"


POSITION_FIELDS = frozenset({"line", "col", "span", "end_line", "source_lines"})


def _shape(node):
    """A position-free structure key, so equal-size edits still compare unequal."""
    if dataclasses.is_dataclass(node):
        values = []
        for f in dataclasses.fields(node):
            if f.name in POSITION_FIELDS:
                continue
            values.append((f.name, _shape(getattr(node, f.name))))
        return (type(node).__name__, tuple(values))
    if isinstance(node, (list, tuple)):
        return tuple(_shape(item) for item in node)
    if isinstance(node, dict):
        return tuple(sorted((key, _shape(value)) for key, value in node.items()))
    return node


def _brief(node) -> str:
    """A literal rendered without its line/column fields."""
    raw = getattr(node, "raw", None)
    if raw is not None:
        return str(raw)
    value = getattr(node, "value", None)
    return repr(value) if value is not None else type(node).__name__


def _params(fn: FnDecl) -> list[str]:
    return [_type_name(param.ty) for param in fn.params]


def _flags(fn: FnDecl) -> dict[str, bool]:
    return {
        "pub": fn.is_pub,
        "async": fn.is_async,
        "unsafe": fn.is_unsafe,
        "terminates": fn.terminates,
    }


def _attrs(fn: FnDecl) -> list[str]:
    return [attr.name for attr in fn.attributes]


@dataclass
class Decl:
    kind: str
    name: str
    params: list[str] = field(default_factory=list)
    ret: str | None = None
    flags: dict[str, bool] = field(default_factory=dict)
    attrs: list[str] = field(default_factory=list)
    fields: dict[str, str] = field(
        default_factory=dict
    )  # struct fields / enum variants
    body_size: int | None = None
    body_shape: object = None
    extra: str | None = None


def _fn_decl(fn: FnDecl, name: str | None = None) -> Decl:
    return Decl(
        kind="function",
        name=name or fn.name,
        params=_params(fn),
        ret=_type_name(fn.ret) if fn.ret is not None else "()",
        flags=_flags(fn),
        attrs=_attrs(fn),
        body_size=len(list(iter_nodes(fn.body))) if fn.body is not None else 0,
        body_shape=_shape(fn.body),
    )


def declarations(program) -> dict[tuple[str, str], Decl]:
    """Flatten the program into a name-keyed declaration table."""
    table: dict[tuple[str, str], Decl] = {}

    def add(decl: Decl) -> None:
        table[(decl.kind, decl.name)] = decl

    for item in program.items:
        if isinstance(item, FnDecl):
            add(_fn_decl(item))
        elif isinstance(item, StructDecl):
            fields = {fname: _type_name(fty) for fname, fty, _pub in item.fields}
            add(
                Decl(
                    kind="type",
                    name=f"struct {item.name}",
                    fields=fields,
                    flags={"pub": item.is_pub},
                )
            )
        elif isinstance(item, EnumDecl):
            variants = {}
            for variant in item.variants:
                variants[variant.name] = (
                    "unit"
                    if variant.fields is None
                    else ", ".join(_type_name(t) for t in variant.fields)
                )
            add(
                Decl(
                    kind="type",
                    name=f"enum {item.name}",
                    fields=variants,
                    flags={"pub": item.is_pub},
                )
            )
        elif isinstance(item, ConstDecl):
            add(
                Decl(
                    kind="constant",
                    name=item.name,
                    ret=_type_name(item.ty) if item.ty is not None else None,
                    extra=_brief(item.value),
                )
            )
        elif isinstance(item, TypeAlias):
            add(Decl(kind="type", name=f"alias {item.name}", ret=_type_name(item.ty)))
        elif isinstance(item, ImplBlock):
            ty = _type_name(item.ty)
            trait = _type_name(item.trait) if item.trait is not None else "inherent"
            add(Decl(kind="type", name=f"impl {ty}", extra=trait))
            for member in item.items:
                if isinstance(member, FnDecl):
                    add(_fn_decl(member, name=f"{ty}::{member.name}"))
        elif isinstance(item, TraitDecl):
            add(Decl(kind="type", name=f"trait {item.name}"))
            for member in item.items:
                if member.fn is not None:
                    add(
                        _fn_decl(member.fn, name=f"trait {item.name}::{member.fn.name}")
                    )
        elif isinstance(item, ModDecl):
            add(
                Decl(
                    kind="module",
                    name=item.name,
                    extra="inline" if item.items is not None else "external",
                )
            )

    return table


@dataclass(frozen=True)
class Change:
    group: str
    name: str
    detail: str

    def render(self) -> str:
        return f"{self.group} `{self.name}`: {self.detail}"


def _compare_same(before: Decl, after: Decl) -> list[Change]:
    changes: list[Change] = []
    group = before.kind

    if before.params != after.params:
        for index, (old, new) in enumerate(
            zip(before.params, after.params, strict=False), start=1
        ):
            if old != new:
                changes.append(
                    Change(group, before.name, f"parameter {index} type {old} -> {new}")
                )
        if len(after.params) > len(before.params):
            changes.append(
                Change(
                    group,
                    before.name,
                    f"parameters added: {', '.join(after.params[len(before.params) :])}",
                )
            )
        elif len(after.params) < len(before.params):
            changes.append(
                Change(
                    group,
                    before.name,
                    f"parameters removed: {', '.join(before.params[len(after.params) :])}",
                )
            )

    if before.ret != after.ret:
        changes.append(
            Change(group, before.name, f"return type {before.ret} -> {after.ret}")
        )

    for flag, old in before.flags.items():
        new = after.flags.get(flag)
        if old != new:
            changes.append(
                Change(group, before.name, f"`{flag}` {bool(old)} -> {bool(new)}")
            )

    for attr in before.attrs:
        if attr not in after.attrs:
            changes.append(Change(group, before.name, f"attribute `#[{attr}]` removed"))
    for attr in after.attrs:
        if attr not in before.attrs:
            changes.append(Change(group, before.name, f"attribute `#[{attr}]` added"))

    if before.fields or after.fields:
        for key in sorted(set(before.fields) | set(after.fields)):
            old = before.fields.get(key)
            new = after.fields.get(key)
            if old == new:
                continue
            if old is None:
                changes.append(
                    Change(group, before.name, f"field/variant `{key}` added (`{new}`)")
                )
            elif new is None:
                changes.append(
                    Change(group, before.name, f"field/variant `{key}` removed")
                )
            else:
                changes.append(
                    Change(group, before.name, f"field/variant `{key}` {old} -> {new}")
                )

    if before.extra != after.extra:
        changes.append(Change(group, before.name, f"{before.extra} -> {after.extra}"))

    if (
        before.body_size is not None
        and after.body_size is not None
        and before.body_shape != after.body_shape
    ):
        if before.body_size == after.body_size:
            detail = f"body changed ({before.body_size} AST nodes, different structure)"
        else:
            detail = f"body changed ({before.body_size} -> {after.body_size} AST nodes)"
        changes.append(Change(group, before.name, detail))
    return changes


def diff_programs(before, after) -> list[Change]:
    """Return semantic changes from ``before`` to ``after``, grouped and sorted."""
    old = declarations(before)
    new = declarations(after)
    changes: list[Change] = []

    for key in sorted(old):
        if key not in new:
            changes.append(Change(old[key].kind, old[key].name, "removed"))
    for key in sorted(old):
        if key in new:
            changes.extend(_compare_same(old[key], new[key]))
    for key in sorted(new):
        if key not in old:
            changes.append(Change(new[key].kind, new[key].name, "added"))

    order = {group: index for index, group in enumerate(GROUPS)}
    return sorted(
        changes,
        key=lambda change: (
            order.get(change.group, len(GROUPS)),
            change.name,
            change.detail,
        ),
    )


def render(
    changes: list[Change], before_name: str = "before", after_name: str = "after"
) -> list[str]:
    if not changes:
        return [f"{before_name} -> {after_name}: no semantic changes"]
    lines = [f"{before_name} -> {after_name}: {len(changes)} semantic change(s)"]
    lines += [f"  {change.render()}" for change in changes]
    lines += [
        "",
        "comments, whitespace and formatting are not compared; a body change is reported",
        "as a node-count delta (or the same count with a different structure) because the",
        "tool does not describe what the body now does.",
    ]
    return lines
