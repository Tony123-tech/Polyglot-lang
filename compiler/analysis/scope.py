"""Which identifier, at which point, resolves to which binding — a scope tree.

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

This module builds the answer twice over, from one walk:

* `unresolved()` — every `Ident` in value position that no enclosing scope, no
  module-level declaration, and no prelude name answers. It is the model the
  translator's identifier check consults node by node.
* `bindings()` — one `Binding` per declaration or binder, each carrying every
  `Ident` that resolves to it. That is the model a scope-aware definition,
  reference list and rename need, because it says *which* `w` a use means.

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
from dataclasses import dataclass, field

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


@dataclass
class Binding:
    """One name a scope introduces, and every identifier that resolves to it.

    `kind` is `"item"` for a module-level declaration, `"param"` for a function
    parameter or a closure parameter, `"generic"` for a type parameter, `"catch"`
    for a `catch e` handler name, and `"local"` for a `let`, `for`, `match` arm,
    `if let`/`while let` or `guard let` binder. The distinction is what lets a
    caller treat an item differently: an item's name is also reachable as a
    `Path` segment, which this walk never visits, so renaming one cannot rely on
    the reference list alone.
    """

    name: str
    scope: Scope
    node: object | None = None
    kind: str = "local"
    uses: list[ast.Ident] = field(default_factory=list)
    #: The declared type node, when the binding site carried one: a `let`'s
    #: `ty`, a parameter's `ty`. `None` is the honest answer for `let x = 1;`,
    #: whose type no declaration states.
    annotation: object | None = None

    @property
    def line(self) -> int | None:
        return getattr(self.node, "line", None)

    @property
    def col(self) -> int | None:
        return getattr(self.node, "col", None)

    def position(self) -> tuple[int, int] | None:
        """The 1-based `(line, column)` of the declaration name, when known."""
        line = self.line
        col = self.col
        if line is None or col is None:
            return None
        return line, col


class Scope:
    """One lexical scope: the bindings it introduces and the scope enclosing it."""

    __slots__ = ("bindings", "owner", "parent", "registry")

    def __init__(
        self, parent: Scope | None = None, registry: list[Binding] | None = None
    ) -> None:
        self.parent = parent
        #: The function this scope belongs to, for hover text like "in `main`".
        self.owner: str | None = None
        self.bindings: dict[str, Binding] = {}
        # Every `Scope` under one resolver appends to the same list, which is how
        # `bindings()` returns one flat, in-walk-order answer without a second
        # traversal. A rebound name keeps both bindings: each has its own uses.
        self.registry: list[Binding] = registry if registry is not None else []

    @property
    def names(self) -> set[str]:
        return set(self.bindings)

    def bind(
        self,
        name: str,
        node: object | None = None,
        kind: str = "local",
        annotation: object | None = None,
    ) -> Binding | None:
        if not name or name == "_":
            return None
        binding = Binding(
            name=name, scope=self, node=node, kind=kind, annotation=annotation
        )
        self.bindings[name] = binding
        self.registry.append(binding)
        return binding

    def lookup(self, name: str) -> Binding | None:
        scope: Scope | None = self
        while scope is not None:
            binding = scope.bindings.get(name)
            if binding is not None:
                return binding
            scope = scope.parent
        return None

    def resolves(self, name: str) -> bool:
        return self.lookup(name) is not None

    def child(self) -> Scope:
        return Scope(self, self.registry)


def _is_type(value: object) -> bool:
    return isinstance(value, ast.Type)


def _bind_pattern(
    pattern: object, scope: Scope, kind: str = "local", annotation: object = None
) -> None:
    """Bind every name a pattern introduces, including `x @ inner` and nesting.

    `annotation` travels down unchanged: `let (a, b): (i64, i64) = p;` states the
    tuple's type, not each name's, so attaching it to `a` and `b` would be a
    guess. It rides along for a single-name pattern, where it is exact.
    """
    if isinstance(pattern, ast.PatIdent):
        scope.bind(pattern.name, pattern, kind, annotation)
    elif isinstance(pattern, ast.PatBinding):
        scope.bind(pattern.name, pattern, kind, annotation)
        _bind_pattern(pattern.inner, scope, kind)
    elif isinstance(pattern, ast.Node):
        single = len(_children(pattern)) == 1
        for item in _children(pattern):
            _bind_pattern(item, scope, kind, annotation if single else None)
    elif isinstance(pattern, (list, tuple)):
        for item in pattern:
            _bind_pattern(item, scope, kind, annotation if len(pattern) == 1 else None)


def _pattern_names(pattern: object, names: set[str]) -> None:
    """Every name a pattern binds, for callers that only need the name set."""
    holder = Scope()
    _bind_pattern(pattern, holder)
    names.update(holder.names)


def _children(node: object) -> list[object]:
    """The values under a node that can hold a name, skipping types and text."""
    values: list[object] = []
    if not isinstance(node, ast.Node):
        return values
    for item in dataclasses.fields(node):
        if item.name == "span":
            continue
        value = getattr(node, item.name)
        if (
            _is_type(value)
            or isinstance(value, (str, int, float, bool))
            or value is None
        ):
            continue
        values.append(value)
    return values


class Resolver:
    """A scope tree over one program, its findings, and its bindings."""

    def __init__(self, program: ast.Program, allow: Iterable[str] = ()) -> None:
        self.program = program
        self.allow = frozenset(allow)
        self.module = Scope()
        self.findings: list[Unresolved] = []
        self._bind_module()

    # -- module level ----------------------------------------------------
    def _bind_module(self) -> None:
        """Everything a top-level declaration puts in the module scope."""
        scope = self.module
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
                scope.bind(item.name, item, "item")
            if isinstance(item, ast.EnumDecl):
                for variant in item.variants:
                    scope.bind(variant.name, variant, "item")
            if isinstance(item, ast.UseDecl):
                scope.bind(item.alias or item.path.rsplit("::", 1)[-1], item, "item")
            if isinstance(item, ast.ImportDecl):
                for name in self._import_names(item):
                    scope.bind(name, item, "item")

    @staticmethod
    def _import_names(item: ast.ImportDecl) -> set[str]:
        names: set[str] = set()
        for field_ in dataclasses.fields(item):
            if field_.name == "span":
                continue
            value = getattr(item, field_.name)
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

    @property
    def bindings(self) -> list[Binding]:
        """Every binding the walk created, in the order the walk created them."""
        return self.module.registry

    def _item(self, item: object, scope: Scope) -> None:
        if isinstance(item, ast.FnDecl):
            inner = scope.child()
            inner.owner = item.name
            for parameter in item.params:
                _bind_pattern(parameter.pattern, inner, "param", parameter.ty)
            for generic in item.generics:
                inner.bind(generic.name, generic, "generic")
            if item.body is not None:
                self._block(item.body, inner)
            return
        if isinstance(item, ast.ImplBlock):
            inner = scope.child()
            for generic in item.generics:
                inner.bind(generic.name, generic, "generic")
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
            _bind_pattern(statement.pattern, scope, "local", statement.ty)
            if statement.else_branch is not None:
                self._block(statement.else_branch, scope)
            return
        if isinstance(statement, ast.GuardLet):
            # `guard let Some(v) = x else { return };` binds `v` for the rest of
            # the enclosing scope, not for a child scope: that is the point of
            # the form, and it is why the else block cannot see `v`.
            self._walk(statement.value, scope)
            _bind_pattern(statement.pattern, scope, "local")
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
            for pattern, annotation in node.params:
                _bind_pattern(pattern, inner, "param", annotation)
            self._walk(node.body, inner)
            return
        if isinstance(node, ast.For):
            self._walk(node.iter, scope)
            inner = scope.child()
            _bind_pattern(node.pattern, inner, "local")
            self._block(node.body, inner)
            return
        if isinstance(node, ast.MatchArm):
            inner = scope.child()
            _bind_pattern(node.pattern, inner, "local")
            if node.guard is not None:
                self._walk(node.guard, inner)
            self._walk(node.body, inner)
            return
        if isinstance(node, ast.IfLet):
            self._walk(node.value, scope)
            inner = scope.child()
            _bind_pattern(node.pattern, inner, "local")
            self._block(node.then_block, inner)
            self._walk(node.else_branch, scope)
            return
        if isinstance(node, ast.WhileLet):
            self._walk(node.value, scope)
            inner = scope.child()
            _bind_pattern(node.pattern, inner, "local")
            self._block(node.body, inner)
            return
        if isinstance(node, ast.CatchBlock):
            self._block(node.body, scope)
            inner = scope.child()
            inner.bind(node.name, node, "catch")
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
        binding = scope.lookup(name)
        if binding is not None:
            binding.uses.append(node)
            return
        if (
            name in self.allow
            or name in PRELUDE_NAMES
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


def bindings(program: ast.Program, allow: Iterable[str] = ()) -> list[Binding]:
    """Every binding in `program`, with the identifiers each one answers."""
    resolver = Resolver(program, allow)
    resolver.run()
    return list(resolver.bindings)


def binding_at(
    program: ast.Program,
    line: int,
    col: int,
    allow: Iterable[str] = (),
) -> Binding | None:
    """The binding whose declaration or use covers the 1-based `(line, col)`.

    A column inside the identifier counts, so an editor cursor anywhere in the
    word finds it; a use is preferred over a declaration at the same position
    only when no declaration covers it, which cannot happen for a well-formed
    tree. `None` means the identifier resolves to nothing this module models —
    a prelude name, a host name, or a `Path` segment.
    """
    for binding in bindings(program, allow):
        node = binding.node
        start = getattr(node, "col", None)
        if (
            getattr(node, "line", None) == line
            and start is not None
            and start <= col < start + len(binding.name)
        ):
            return binding
        for use in binding.uses:
            if use.line == line and use.col <= col < use.col + len(binding.name):
                return binding
    return None
