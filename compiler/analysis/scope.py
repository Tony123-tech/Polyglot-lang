"""Which identifier, at which point, never resolves — a scope-aware answer.

`compiler/analysis/names.py` answers a coarser question: the set of names *any*
declaration or binding in the program could have introduced. That is enough to
refuse `totl` when nothing is called `total`, and the translator has used it
since R1-5 to refuse an unknown callee or an unknown identifier at check time.

It cannot answer the question a reader asks when they see two functions:

    fn width() -> i64 { let w = 4; w }
    fn main() -> i64 { println!("{}", w); 0 }

`w` is a name some binding introduces, so the coarse set says yes, and the
program passes `check` and dies at run time with `NameError`. The same coarseness
is why the LSP's rename has to be lexical: nothing in the compiler knows which
binding a use refers to.

This module builds the answer: a lexical scope tree over the parsed program, and
`unresolved()` — every `Ident` in value position that no enclosing scope, no
module-level declaration, and no prelude name answers. It is the model the
translator's identifier check can consult node by node, and the model a
scope-aware rename needs.

What it deliberately does not do, because the answer would be a guess:

* a braced macro's payload arrives as raw token text (`MacroCall.args` is a
  `str`), so identifiers inside `inner!(...)` in braces are not resolved here;
* `Path` nodes (`A::B`, `std::fs::read`) are opaque: a path is resolved by the
  namespace pass, not by the scope chain;
* type positions are a different namespace and are not read at all.
"""

from __future__ import annotations

import builtins
import dataclasses
from collections.abc import Iterable
from dataclasses import dataclass

from compiler.core import ast_nodes as ast

#: Names the language's own prelude answers without a declaration.
PRELUDE_NAMES = frozenset({"self", "Some", "None", "Ok", "Err", "drop"})

#: Spellings of a scalar type. They are not values, but a macro like
#: `bitcast!(x, u32)` takes one in an argument position, and a macro's arguments
#: arrive as parsed expressions, so the two are indistinguishable here.
PRIMITIVE_NAMES = frozenset(
    {
        "i8",
        "i16",
        "i32",
        "i64",
        "i128",
        "isize",
        "u8",
        "u16",
        "u32",
        "u64",
        "u128",
        "usize",
        "f32",
        "f64",
        "bool",
        "char",
        "str",
        "String",
    }
)

#: Synthetic receiver names the translator invents for method references.
_SYNTHETIC_PREFIXES = ("_method_ref", "_member_ref")


@dataclass(frozen=True)
class Unresolved:
    """One identifier that resolves to nothing, at the position that uses it."""

    name: str
    line: int | None
    col: int | None
    span: tuple[int, int, int, int] | None = None
    #: The `Ident` node itself, so a caller that walks the same tree can ask
    #: "is this node one of them" by identity instead of by position.
    node: object | None = None


class Scope:
    """One lexical scope: a set of names and the scope that encloses it."""

    __slots__ = ("names", "parent")

    def __init__(self, parent: Scope | None = None) -> None:
        self.parent = parent
        self.names: set[str] = set()

    def bind(self, name: str) -> None:
        if name and name != "_":
            self.names.add(name)

    def resolves(self, name: str) -> bool:
        scope: Scope | None = self
        while scope is not None:
            if name in scope.names:
                return True
            scope = scope.parent
        return False

    def child(self) -> Scope:
        return Scope(self)


def _is_type(value: object) -> bool:
    return isinstance(value, ast.Type)


def _pattern_names(pattern: object, names: set[str]) -> None:
    """Every name a pattern binds, including `x @ inner` and nested patterns."""
    if isinstance(pattern, ast.PatIdent):
        names.add(pattern.name)
    elif isinstance(pattern, ast.PatBinding):
        names.add(pattern.name)
        _pattern_names(pattern.inner, names)
    elif isinstance(pattern, ast.Node):
        for item in _children(pattern):
            _pattern_names(item, names)
    elif isinstance(pattern, (list, tuple)):
        for item in pattern:
            _pattern_names(item, names)


def _children(node: object) -> list[object]:
    """The values under a node that can hold a name, skipping types and text."""
    values: list[object] = []
    if not isinstance(node, ast.Node):
        return values
    for field in dataclasses.fields(node):
        if field.name == "span":
            continue
        value = getattr(node, field.name)
        if (
            _is_type(value)
            or isinstance(value, (str, int, float, bool))
            or value is None
        ):
            continue
        values.append(value)
    return values


class Resolver:
    """A scope tree over one program, and the identifiers it cannot answer."""

    def __init__(self, program: ast.Program, allow: Iterable[str] = ()) -> None:
        self.program = program
        self.allow = frozenset(allow)
        self.module = Scope()
        self.findings: list[Unresolved] = []
        for name in self._module_names():
            self.module.bind(name)

    # -- module level ----------------------------------------------------
    def _module_names(self) -> set[str]:
        """Everything a top-level declaration puts in the module scope."""
        names: set[str] = set(PRELUDE_NAMES)
        for item in self.program.items:
            if isinstance(
                item,
                (
                    ast.FnDecl,
                    ast.StructDecl,
                    ast.EnumDecl,
                    ast.UnionDecl,
                    ast.TraitDecl,
                    ast.TypeAlias,
                    ast.ConstDecl,
                    ast.ExceptionDecl,
                    ast.ModDecl,
                    ast.UnitDecl,
                ),
            ):
                names.add(item.name)
            if isinstance(item, ast.EnumDecl):
                names.update(variant.name for variant in item.variants)
            if isinstance(item, ast.UseDecl):
                names.add(item.alias or item.path.rsplit("::", 1)[-1])
            if isinstance(item, ast.ImportDecl):
                names.update(self._import_names(item))
        return names

    @staticmethod
    def _import_names(item: ast.ImportDecl) -> set[str]:
        names: set[str] = set()
        for field in dataclasses.fields(item):
            if field.name == "span":
                continue
            value = getattr(item, field.name)
            if isinstance(value, str) and value:
                names.add(value.rsplit("::", 1)[-1].rsplit(".", 1)[-1])
            elif isinstance(value, (list, tuple)):
                for entry in value:
                    if isinstance(entry, str) and entry:
                        names.add(entry.rsplit("::", 1)[-1].rsplit(".", 1)[-1])
        return names

    # -- the walk --------------------------------------------------------
    def run(self) -> list[Unresolved]:
        for item in self.program.items:
            self._item(item, self.module)
        return self.findings

    def _item(self, item: object, scope: Scope) -> None:
        if isinstance(item, ast.FnDecl):
            inner = scope.child()
            for parameter in item.params:
                _pattern_names(parameter.pattern, inner.names)
            for generic in item.generics:
                inner.bind(generic.name)
            if item.body is not None:
                self._block(item.body, inner)
            return
        if isinstance(item, ast.ImplBlock):
            inner = scope.child()
            for generic in item.generics:
                inner.bind(generic.name)
            for member in item.items:
                self._item(member, inner)
            return
        if isinstance(item, ast.TraitDecl):
            for member in item.items:
                self._item(member, scope)
            return
        if isinstance(item, ast.ModDecl):
            for member in item.items or ():
                self._item(member, scope)
            return
        if isinstance(item, ast.ConstDecl):
            self._walk(item.value, scope)
            return
        self._walk(item, scope)

    def _block(self, block: ast.Block, scope: Scope) -> None:
        inner = scope.child()
        for statement in block.stmts:
            self._statement(statement, inner)
        if block.tail is not None:
            self._walk(block.tail, inner)

    def _statement(self, statement: object, scope: Scope) -> None:
        if isinstance(statement, ast.LetStmt):
            # The initialiser reads the scope *before* the binding exists, so
            # `let x = x;` is the shadowing Rust refuses, not a silent alias.
            if statement.value is not None:
                self._walk(statement.value, scope)
            _pattern_names(statement.pattern, scope.names)
            if statement.else_branch is not None:
                self._block(statement.else_branch, scope)
            return
        if isinstance(statement, ast.GuardLet):
            # `guard let Some(v) = x else { return };` binds `v` for the rest of
            # the enclosing scope, not for a child scope: that is the point of
            # the form, and it is why the else block cannot see `v`.
            self._walk(statement.value, scope)
            _pattern_names(statement.pattern, scope.names)
            self._block(statement.else_block, scope)
            return
        if isinstance(statement, ast.GuardCond):
            self._walk(statement.cond, scope)
            self._block(statement.else_block, scope)
            return
        if isinstance(statement, ast.ItemStmt):
            self._item(statement.item, scope)
            return
        self._walk(statement, scope)

    def _walk(self, node: object, scope: Scope) -> None:
        """Visit one node, opening a scope where the language opens one."""
        if node is None or isinstance(node, (str, int, float, bool)):
            return
        if isinstance(node, (list, tuple)):
            for item in node:
                self._walk(item, scope)
            return
        if isinstance(node, ast.Type):
            return
        if isinstance(node, ast.Ident):
            self._ident(node, scope)
            return
        if isinstance(node, ast.Path):
            return
        if isinstance(node, ast.Block):
            self._block(node, scope)
            return
        if isinstance(node, ast.FnDecl):
            self._item(node, scope)
            return
        if isinstance(node, ast.Closure):
            inner = scope.child()
            for pattern, _annotation in node.params:
                _pattern_names(pattern, inner.names)
            self._walk(node.body, inner)
            return
        if isinstance(node, ast.For):
            self._walk(node.iter, scope)
            inner = scope.child()
            _pattern_names(node.pattern, inner.names)
            self._block(node.body, inner)
            return
        if isinstance(node, ast.MatchArm):
            inner = scope.child()
            _pattern_names(node.pattern, inner.names)
            if node.guard is not None:
                self._walk(node.guard, inner)
            self._walk(node.body, inner)
            return
        if isinstance(node, ast.IfLet):
            self._walk(node.value, scope)
            inner = scope.child()
            _pattern_names(node.pattern, inner.names)
            self._block(node.then_block, inner)
            self._walk(node.else_branch, scope)
            return
        if isinstance(node, ast.WhileLet):
            self._walk(node.value, scope)
            inner = scope.child()
            _pattern_names(node.pattern, inner.names)
            self._block(node.body, inner)
            return
        if isinstance(node, ast.CatchBlock):
            self._block(node.body, scope)
            inner = scope.child()
            inner.bind(node.name)
            self._block(node.handler, inner)
            return
        if isinstance(node, ast.MacroCall):
            # A braced macro's payload is token text, not a parsed expression.
            if isinstance(node.args, list):
                self._walk(node.args, scope)
            return
        for child in _children(node):
            self._walk(child, scope)

    def _ident(self, node: ast.Ident, scope: Scope) -> None:
        name = node.name
        if name.startswith(_SYNTHETIC_PREFIXES):
            return
        if (
            scope.resolves(name)
            or name in self.allow
            or name in PRIMITIVE_NAMES
            or hasattr(builtins, name)
        ):
            return
        self.findings.append(
            Unresolved(
                name=name,
                line=getattr(node, "line", None),
                col=getattr(node, "col", None),
                span=getattr(node, "span", None),
                node=node,
            )
        )


def unresolved(program: ast.Program, allow: Iterable[str] = ()) -> list[Unresolved]:
    """Every identifier in `program` that no scope, declaration or prelude answers.

    `allow` carries the names the *host* answers — the Python lane spells part of
    the language as a bare host name (`split`, `trim`, `write_text`), and those
    are declarations the front end never sees. A caller that has the runtime
    namespace passes its keys; a caller that does not gets the strict answer.
    """
    return Resolver(program, allow).run()
