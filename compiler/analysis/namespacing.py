"""Give imported modules their own name space.

`include!` splices text, so its items join the includer. An `import` is a
module boundary, which means two libraries may both define `parse` without one
silently replacing the other. This pass mangles the declarations of every
imported module (file stem + `__`), rewrites the references that point at them,
and reports `E012` when an unqualified name is exported by more than one
module. `utils::parse` resolves through the alias and bypasses the ambiguity.

The shipped stdlib is namespaced like any other module: its declarations are
`pub` and its stems are unique, so nothing needs a special case (SPEC 10.109).
"""

from __future__ import annotations

import re
from dataclasses import fields, is_dataclass, replace
from pathlib import Path

from compiler.analysis.visibility import VisibilityError
from compiler.core.ast_nodes import (
    ConstDecl,
    EnumDecl,
    FnDecl,
    Ident,
    Node,
    PatIdent,
    PatStruct,
    StructDecl,
    StructLiteral,
    TraitDecl,
    TypeAlias,
    TypeName,
    UseDecl,
)
from compiler.core.ast_nodes import (
    Path as PathExpr,
)

_DECLS = (FnDecl, StructDecl, EnumDecl, ConstDecl, TypeAlias, TraitDecl)


class NamespaceError(Exception):
    """E012: an unqualified name is exported by more than one module."""

    code = "E012"

    def __init__(self, name: str, modules: list[str], line: int, col: int) -> None:
        self.name = name
        self.modules = modules
        self.line = line
        self.col = col
        super().__init__(self.format())

    def format(self) -> str:
        exports = ", ".join(f"`{Path(module).stem}`" for module in self.modules)
        return (
            f"error[{self.code}]: `{self.name}` is ambiguous across imports\n"
            f"  reason: it is exported `pub` by {exports}\n"
            f"  help: qualify the use, for example `{Path(self.modules[0]).stem}::{self.name}`\n"
            f"  note: each imported file has its own name space\n"
            f"  at: line {self.line}, column {self.col}"
        )

    def __str__(self) -> str:
        return self.format()


def _sanitize(text: str) -> str:
    return re.sub(r"\W", "_", text)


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
            for entry in value:
                if isinstance(entry, tuple):
                    collected.extend(part for part in entry if isinstance(part, Node))
    return collected


def _bound_names(node) -> set[str]:
    names: set[str] = set()
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, PatIdent):
            names.add(current.name)
        pattern = getattr(current, "pattern", None)
        if pattern is not None and isinstance(getattr(pattern, "name", None), str):
            names.add(pattern.name)
        stack.extend(_children(current))
    return names


class _Table:
    def __init__(self, items, modules: dict[int, str], entry: Path) -> None:
        self.entry = str(entry)
        self.origins: dict[str, list] = {}
        for item in items:
            self.origins.setdefault(modules.get(id(item), self.entry), []).append(item)
        self.prefix: dict[str, str] = {}
        used: dict[str, int] = {}
        for origin in sorted(self.origins):
            if origin == self.entry:
                continue
            stem = _sanitize(Path(origin).stem)
            count = used.get(stem, 0)
            used[stem] = count + 1
            self.prefix[origin] = f"{stem}__" if count == 0 else f"{stem}{count}__"
        self.display: dict[str, str] = {}
        for origin in self.prefix:
            self.display[origin] = Path(origin).stem
        self.symbols: dict[str, str] = {}
        self.alias = {
            _sanitize(Path(origin).stem): origin
            for origin in self.origins
            if origin != self.entry
        }
        self.declared: dict[str, dict[str, object]] = {}
        self.exported: dict[str, list[str]] = {}
        # (module origin, name) -> (defining origin, defined name) for
        # `pub use other::Name;` (Tier 2.7).
        self.reexports: dict[tuple[str, str], tuple[str, str]] = {}
        for origin, group in self.origins.items():
            names = {}
            for item in group:
                if isinstance(item, _DECLS):
                    names[item.name] = item
                    if getattr(item, "is_pub", False):
                        self.exported.setdefault(item.name, []).append(origin)
            self.declared[origin] = names

    def collect_uses(self) -> None:
        """Resolve `use module::name [as alias];` into the mangled symbol."""
        self.uses: dict[tuple[str, str], str] = {}
        for origin, group in self.origins.items():
            for item in group:
                if not isinstance(item, UseDecl):
                    continue
                segments = item.path.split("::")
                if len(segments) < 2:
                    continue
                if segments[0] == "self":
                    # `use self::helper;` names a sibling in the same module.
                    target = origin
                elif segments[0] == "super":
                    # The flattened module tree has no separate namespace for
                    # `super`; a parent-relative path resolves against this
                    # module's own declarations first, then the imported
                    # modules, which is the useful subset.
                    target = origin
                else:
                    target = self.alias.get(segments[0])
                if target is None:
                    continue
                name = segments[-1]
                declaration = self.declared.get(target, {}).get(name)
                if declaration is None:
                    reexport = self.reexports.get((target, name))
                    if reexport is None:
                        continue
                    target, name = reexport
                    declaration = self.declared.get(target, {}).get(name)
                    if declaration is None:
                        continue
                if target != origin and not getattr(declaration, "is_pub", False):
                    continue
                key = (origin, item.alias or name)
                self.uses[key] = self.mangle(target, name)
                if item.is_pub:
                    self.reexports[(origin, item.alias or name)] = (target, name)
                    self.exported.setdefault(item.alias or name, []).append(origin)

    def mangle(self, origin: str, name: str) -> str:
        prefix = self.prefix.get(origin)
        if prefix is None:
            return name
        mangled = prefix + name
        self.symbols[mangled] = f"{self.display[origin]}::{name}"
        return mangled

    def candidates(self, name: str, origin: str) -> list[str]:
        """Modules exporting `name`, collapsing a facade and its source.

        `pub use inner::answer;` makes both `inner` and `facade` export
        `answer`. They name one declaration, so they are one candidate, not an
        ambiguity.
        """
        seen: set[tuple[str, str]] = set()
        result: list[str] = []
        for candidate in self.exported.get(name, []):
            if candidate == origin:
                continue
            target, target_name = self.reexports.get(
                (candidate, name), (candidate, name)
            )
            if (target, target_name) in seen:
                continue
            seen.add((target, target_name))
            result.append(candidate)
        return result

    def resolve(self, name: str, origin: str) -> str | None:
        if name in self.declared.get(origin, {}):
            return self.mangle(origin, name)
        candidates = self.candidates(name, origin)
        if len(candidates) == 1:
            origin_of_name = candidates[0]
            if name not in self.declared.get(origin_of_name, {}):
                reexport = self.reexports.get((origin_of_name, name))
                if reexport is not None:
                    origin_of_name, name = reexport
            return self.mangle(origin_of_name, name)
        return None


def _resolve_qualified(table: _Table, segments: list[str], origin: str) -> str | None:
    alias, name = segments[0], segments[1]
    if alias in {"self", "super"}:
        target = origin
    else:
        target = table.alias.get(alias)
    if target is None:
        return None
    declaration = table.declared.get(target, {}).get(name)
    if declaration is None:
        reexport = table.reexports.get((target, name))
        if reexport is None:
            return None
        target, name = reexport
        declaration = table.declared.get(target, {}).get(name)
        if declaration is None:
            return None
    if target != origin and not getattr(declaration, "is_pub", False):
        raise VisibilityError(name, target, origin, 0, 0)
    return table.mangle(target, name)


def _rewrite(node, table: _Table, origin: str, local: set[str]):
    if isinstance(node, Ident):
        if node.name in local:
            return node
        bound = table.uses.get((origin, node.name))
        if bound is not None:
            return replace(node, name=bound)
        candidates = table.candidates(node.name, origin)
        if len(candidates) > 1:
            raise NamespaceError(node.name, candidates, node.line, node.col)
        resolved = table.resolve(node.name, origin)
        if resolved is not None and resolved != node.name:
            return replace(node, name=resolved)
        return node
    if isinstance(node, TypeName):
        bound = table.uses.get((origin, node.name))
        if bound is not None:
            return replace(node, name=bound)
        candidates = table.candidates(node.name, origin)
        if len(candidates) > 1:
            raise NamespaceError(node.name, candidates, node.line, node.col)
        resolved = table.resolve(node.name, origin)
        if resolved is not None and resolved != node.name:
            return replace(node, name=resolved)
        return node
    if isinstance(node, PathExpr):
        if len(node.segments) >= 2:
            qualified = _resolve_qualified(table, node.segments, origin)
            if qualified is not None:
                return Ident(node.line, node.col, qualified, span=node.span)
            head = table.resolve(node.segments[0], origin)
            if head is not None and head != node.segments[0]:
                return replace(node, segments=[head, *node.segments[1:]])
        return node
    if isinstance(node, StructLiteral):
        target = node.path.split("::")[-1]
        bound = table.uses.get((origin, target))
        if bound is not None:
            return replace(node, path=bound)
        resolved = table.resolve(target, origin)
        if resolved is not None and resolved != target:
            return replace(node, path=resolved)
        return node
    if isinstance(node, PatStruct):
        target = node.path.split("::")[-1]
        resolved = table.resolve(target, origin)
        patched = replace(node, path=resolved) if resolved is not None else node
        return _rewrite_children(patched, table, origin, local)
    if not is_dataclass(node):
        return node
    return _rewrite_children(node, table, origin, local)


def _rewrite_children(node, table: _Table, origin: str, local: set[str]):
    changes = {}
    for info in fields(node):
        value = getattr(node, info.name, None)
        if isinstance(value, Node):
            changes[info.name] = _rewrite(value, table, origin, local)
        elif isinstance(value, list):
            new_items = []
            for entry in value:
                if isinstance(entry, Node):
                    new_items.append(_rewrite(entry, table, origin, local))
                elif isinstance(entry, tuple):
                    new_items.append(
                        tuple(
                            _rewrite(part, table, origin, local)
                            if isinstance(part, Node)
                            else part
                            for part in entry
                        )
                    )
                else:
                    new_items.append(entry)
            changes[info.name] = new_items
    return replace(node, **changes) if changes else node


def apply_namespaces(items, modules: dict[int, str], entry_path: str | Path):
    """Return (items, modules, symbols) with imported declarations mangled."""
    entry = Path(entry_path).expanduser().resolve()
    if len(set(modules.values())) < 2:
        return items, modules, {}
    table = _Table(items, modules, entry)
    if not table.prefix:
        return items, modules, {}
    table.collect_uses()
    rebuilt = []
    new_modules: dict[int, str] = {}
    for item in items:
        origin = modules.get(id(item), str(entry))
        local = _bound_names(item)
        if isinstance(item, _DECLS):
            local.add(item.name)
        new_item = item
        if isinstance(item, _DECLS) and origin != str(entry):
            new_item = replace(item, name=table.mangle(origin, item.name))
            local.discard(item.name)
        new_item = _rewrite(new_item, table, origin, local)
        rebuilt.append(new_item)
        new_modules[id(new_item)] = origin
    return rebuilt, new_modules, table.symbols
