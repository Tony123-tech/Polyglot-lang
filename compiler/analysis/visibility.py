"""`pub` visibility across imported modules.

The program is still one flat item list, so this pass cannot hide a name; it can
only reject a cross-module reference to a declaration the owner did not mark
`pub`. That is the part users actually notice: a private helper called from
another file fails with a message that names the declaring module.
"""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from pathlib import Path as FsPath

from compiler.core.ast_nodes import (
    ConstDecl,
    EnumDecl,
    FnDecl,
    FnParam,
    Ident,
    Node,
    Path,
    PatIdent,
    PatStruct,
    StructDecl,
    StructLiteral,
    TraitDecl,
    TypeAlias,
    TypeName,
)


class VisibilityError(Exception):
    """E011: a name resolved to a declaration that is private to its module."""

    code = "E011"

    def __init__(
        self,
        name: str,
        module: str,
        referrer: str,
        line: int,
        col: int,
        span: tuple[int, int] | None = None,
        field: bool = False,
    ) -> None:
        self.name = name
        self.module = module
        self.referrer = referrer
        self.line = line
        self.col = col
        self.span = span
        self.field = field
        super().__init__(self.format())

    def format(self) -> str:
        loc = f"at: line {self.line}, column {self.col}"
        if self.span is not None:
            loc += f" (span {self.span[0]}..{self.span[1]})"
        return (
            f"error[{self.code}]: `{self.name}` is private to `{self.module}`\n"
            f"  reason: `{self.referrer}` uses a declaration its module did not "
            f"export\n"
            f"  help: mark the {'field' if self.field else 'declaration'} `pub` "
            f"in `{self.module}` or use it from inside that module\n"
            f"  note: visibility is enforced across imports, not namespaced\n"
            f"  {loc}"
        )

    def __str__(self) -> str:
        return self.format()


def _declared_name(item) -> tuple[str, bool] | None:
    """Return (name, is_pub) for a top-level declaration with visibility."""
    kinds = (FnDecl, StructDecl, EnumDecl, ConstDecl, TypeAlias, TraitDecl)
    if not isinstance(item, kinds):
        return None
    return item.name, bool(getattr(item, "is_pub", False))


def _children(node) -> list:
    if not is_dataclass(node):
        return []
    collected: list = []
    for info in fields(node):
        value = getattr(node, info.name, None)
        if isinstance(value, Node):
            collected.append(value)
        elif isinstance(value, list):
            collected.extend(entry for entry in value if isinstance(entry, Node))
    return collected


def _walk(node):
    yield node
    for child in _children(node):
        yield from _walk(child)


def _bound_names(node) -> set[str]:
    """Every name bound anywhere in the subtree, used to skip shadowing hits.

    Conservative on purpose: a local of the same name suppresses the check for
    that item, because a false "private" error is worse than a missed one.
    """
    names: set[str] = set()
    for current in _walk(node):
        if isinstance(current, FnParam) and isinstance(current.pattern, PatIdent):
            names.add(current.pattern.name)
        pattern = getattr(current, "pattern", None)
        if isinstance(pattern, PatIdent):
            names.add(pattern.name)
    return names


def _references(node) -> list[tuple[str, int, int, tuple[int, int] | None]]:
    refs: list[tuple[str, int, int, tuple[int, int] | None]] = []
    for current in _walk(node):
        if isinstance(current, Ident):
            refs.append((current.name, current.line, current.col, current.span))
        elif isinstance(current, Path) and current.segments:
            refs.append((current.segments[0], current.line, current.col, current.span))
        elif isinstance(current, TypeName):
            refs.append((current.name, current.line, current.col, current.span))
    return refs


def check_visibility(items, modules: dict[int, str]) -> None:
    """Raise on a cross-module reference to a non-`pub` top-level declaration."""
    module_of = {id(item): modules.get(id(item), "<program>") for item in items}
    if len(set(module_of.values())) < 2:
        return
    private: dict[str, tuple[str, object]] = {}
    for item in items:
        declared = _declared_name(item)
        if declared is None:
            continue
        name, is_pub = declared
        if not is_pub:
            private[name] = (module_of[id(item)], item)
    if not private:
        return
    for item in items:
        origin = module_of[id(item)]
        own = _declared_name(item)
        own_name = own[0] if own else None
        local = _bound_names(item)
        local.discard(own_name)
        for name, line, col, span in _references(item):
            if name == own_name or name in local:
                continue
            owner = private.get(name)
            if owner is None or owner[0] == origin:
                continue
            raise VisibilityError(name, owner[0], origin, line, col, span)


def _struct_target(items, modules, path: str, origin: str):
    """Find the struct a literal or pattern names, if it lives elsewhere."""
    if "::" in path:
        alias, name = path.split("::", 1)[0], path.split("::")[-1]
        for other_origin in {modules.get(id(item), "<program>") for item in items}:
            if FsPath(other_origin).stem != alias:
                continue
            for item in items:
                if (
                    isinstance(item, StructDecl)
                    and item.name == name
                    and modules.get(id(item)) == other_origin
                ):
                    return item, other_origin
        return None
    matches = [
        (item, modules.get(id(item)))
        for item in items
        if isinstance(item, StructDecl)
        and item.name == path
        and modules.get(id(item)) != origin
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def check_struct_fields(items, modules: dict[int, str]) -> None:
    """Reject cross-module construction of a private struct or field (E011).

    Scope: only `StructLiteral` and `PatStruct`, where the struct name is written
    in the source. Field access on a value needs inference and is not checked.
    """
    if len({modules.get(id(item), "<program>") for item in items}) < 2:
        return
    for item in items:
        origin = modules.get(id(item), "<program>")
        for node in _walk(item):
            if isinstance(node, (StructLiteral, PatStruct)):
                path = node.path
                fields = [name for name, _ in node.fields]
            else:
                continue
            target = _struct_target(items, modules, path, origin)
            if target is None:
                continue
            decl, owner = target
            if owner == origin:
                continue
            if not decl.is_pub:
                raise VisibilityError(decl.name, owner, origin, node.line, node.col)
            allowed = {name for name, _ty, is_pub in decl.fields if is_pub}
            for field in fields:
                if field not in allowed:
                    raise VisibilityError(
                        f"{decl.name}.{field}",
                        owner,
                        origin,
                        node.line,
                        node.col,
                        field=True,
                    )
