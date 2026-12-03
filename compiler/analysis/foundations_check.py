"""Validate HRTB binders and GAT declarations before lowering.

The three foundations are erased by monomorphization, so the front end is
where their shape has to be checked: a binder that is never mentioned in its
bound, or a GAT with duplicate parameters, would otherwise be silently
flattened into an ordinary generic.
"""

from __future__ import annotations

from collections.abc import Iterable

from compiler.core import ast_nodes as ast
from compiler.types import foundations as found


def _walk(items: Iterable[object]) -> Iterable[object]:
    for item in items:
        yield item
        nested = getattr(item, "items", None)
        if nested:
            yield from _walk(nested)


def check_foundations(program: ast.Program) -> None:
    """Raise the first ``E001``/``E003``/``E006`` foundation error."""
    for item in _walk(program.items):
        if isinstance(item, ast.FnDecl):
            for generic in item.generics:
                for bound in generic.hrtb_bounds:
                    found.found_hrtb_validate(bound)
        elif isinstance(item, ast.TraitDecl):
            for trait_item in item.items:
                if trait_item.generics:
                    found.found_gat_signature(
                        trait_item.name,
                        trait_item.generics,
                        trait_item.ty,
                    )
        elif isinstance(item, ast.TypeAlias) and item.generics:
            found.found_gat_signature(item.name, item.generics, item.ty)
