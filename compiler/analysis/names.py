"""Names a free call may legitimately name (R1-5, bounded).

A free call `f(x)` can name a top-level function, a `const`, an enum variant
constructor, a local binding that holds a closure, or a parameter. The front
end never collected those names, so a call to a name nothing declared —
`println("hi")` written without the `!` — passed `check` and reached the
backend, which lowered it to a bare name and failed at run time with a codeless
`NameError`.

This module answers the question the translator asks and nothing more: the set
of names any declaration or binding in the program could have introduced. It is
deliberately coarse — it cannot tell that a binding lives in a different
function, so it may allow a call the scopes would refuse. It *can* tell a name
with no binder anywhere from the rest, and that is enough to refuse `println` at
check time instead of at run time.
"""

from __future__ import annotations

import dataclasses

from compiler.core import ast_nodes as ast


def _walk(value: object):
    """Yield every AST node under `value`, skipping span tuples."""
    if isinstance(value, ast.Node):
        yield value
        for field in dataclasses.fields(value):
            if field.name == "span":
                continue
            yield from _walk(getattr(value, field.name))
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk(item)


def declared_functions(program: ast.Program) -> set[str]:
    """Every function name the program declares at the top level."""
    return {item.name for item in program.items if isinstance(item, ast.FnDecl)}


def bound_names(program: ast.Program) -> set[str]:
    """Every name a declaration, parameter or pattern could introduce."""
    names: set[str] = set()
    for node in _walk(program):
        # A few binders hold their name in a plain string field rather than a
        # `PatIdent`. Only those node types are read: `Ident` also has a
        # `name`, and reading every node would make the set contain the very
        # identifier the check is meant to reject.
        if isinstance(node, (ast.CatchBlock, ast.PatBinding)):
            name = getattr(node, "name", None)
            if isinstance(name, str) and name:
                names.add(name)
        if isinstance(node, ast.PatIdent):
            names.add(node.name)
        elif isinstance(node, ast.FnDecl):
            # A function inside an inline module is still a name the call site
            # may spell: `syntax_inner::helper()` lowers to the bare `helper`.
            names.add(node.name)
        elif isinstance(node, ast.ConstDecl):
            names.add(node.name)
        elif isinstance(node, ast.EnumDecl):
            names.update(variant.name for variant in node.variants)
    return names


def callable_candidates(program: ast.Program) -> set[str]:
    """Names a did-you-mean list may offer to an unknown callee."""
    return declared_functions(program) | bound_names(program)


def type_names(program: ast.Program) -> set[str]:
    """Every type name the program itself introduces."""
    names: set[str] = set()
    for item in program.items:
        if isinstance(
            item,
            (
                ast.StructDecl,
                ast.UnionDecl,
                ast.EnumDecl,
                ast.TraitDecl,
                ast.TypeAlias,
                ast.ExceptionDecl,
            ),
        ):
            names.add(item.name)
    for node in _walk(program):
        if isinstance(node, ast.GenericParam):
            names.add(node.name)
    return names
