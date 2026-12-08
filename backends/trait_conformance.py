"""Trait conformance: what an impl owes a trait, and what a call owes a bound.

Three rules, all decidable from the syntax alone, so both backends can run
them before lowering and refuse the same program with the same `E001`:

* an ``impl Trait for Type`` must define every associated type the trait
  declares, must not invent one it does not, and must give each the same number
  of lifetime parameters (``type Item<'a>;`` wants one, ``type Item = i64;``
  gives none);
* a higher-ranked bound must actually use its binders, and may not bind the
  same lifetime twice;
* a generic call whose argument type is written down in the program must
  satisfy the parameter's bound - ``fn talk<T: Speak>(t: T)`` called with a
  struct that has no ``impl Speak`` is refused here, before either backend
  lowers it to a call the trait cannot answer.

Nothing is inferred across function boundaries. An argument whose type is not
visible at the call site (a returned value, a field read, a parameter) is left
alone: a check that guesses is worse than no check.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import fields, is_dataclass
from typing import Any

from compiler.core import ast_nodes as ast

_NOTE = "trait conformance is checked before either backend lowers the program"


class TraitConformanceError(Exception):
    """An impl or a call that cannot satisfy the trait it names (``E001``)."""

    code = "E001"

    def __init__(
        self,
        headline: str,
        reason: str,
        help_text: str,
        line: int = 0,
        col: int = 0,
        span: tuple[int, int] | None = None,
        note: str = _NOTE,
    ) -> None:
        self.headline = headline
        self.reason = reason
        self.help_text = help_text
        self.line = line
        self.col = col
        self.span = span
        self.note = note
        Exception.__init__(self, self.format())

    def format(self) -> str:
        at = (
            f"at: line {self.line}, column {self.col}" if self.line else "at: <unknown>"
        )
        if self.span:
            at += f" (span {self.span[0]}..{self.span[1]})"
        return (
            f"error[{self.code}]: {self.headline}\n"
            f"  reason: {self.reason}\n"
            f"  help: {self.help_text}\n"
            f"  note: {self.note}\n"
            f"  {at}"
        )


def _items(items: Iterable[ast.Item]) -> Iterator[ast.Item]:
    """Yield items, descending into inline modules."""
    for item in items:
        yield item
        nested = getattr(item, "items", None)
        if isinstance(item, ast.ModDecl) and nested:
            yield from _items(nested)


def _lifetime_count(generics: Iterable[ast.GenericParam]) -> int:
    return sum(1 for param in generics if getattr(param, "kind", "type") == "lifetime")


def _assoc_types(trait: ast.TraitDecl) -> dict[str, int]:
    """``{name: lifetime arity}`` for the associated types a trait declares."""
    declared: dict[str, int] = {}
    for item in trait.items:
        if item.name is not None and item.fn is None:
            declared[item.name] = _lifetime_count(item.generics)
    return declared


def _has_default(trait: ast.TraitDecl, name: str) -> bool:
    for item in trait.items:
        if item.name == name and item.fn is None:
            return item.ty is not None
    return False


def _check_impl_associated_types(items: list[ast.Item]) -> None:
    traits: dict[str, ast.TraitDecl] = {
        item.name: item for item in items if isinstance(item, ast.TraitDecl)
    }
    if not traits:
        return
    for item in items:
        if not isinstance(item, ast.ImplBlock) or item.trait is None:
            continue
        if not isinstance(item.trait, ast.TypeName):
            continue
        trait = traits.get(item.trait.name)
        if trait is None:
            continue
        declared = _assoc_types(trait)
        given: dict[str, ast.TypeAlias] = {}
        for member in item.items:
            if isinstance(member, ast.TypeAlias):
                given[member.name] = member
        for name, alias in given.items():
            if name not in declared:
                known = ", ".join(f"`{each}`" for each in declared) or "none"
                raise TraitConformanceError(
                    headline=f"`{alias.name}` is not an associated type of "
                    f"`{trait.name}`",
                    reason=f"`{trait.name}` declares {known}, and an impl may "
                    f"define only those",
                    help_text=f"rename it to one of the trait's associated types, "
                    f"or add `type {alias.name};` to `{trait.name}`",
                    line=alias.line,
                    col=alias.col,
                )
            want = declared[name]
            have = _lifetime_count(alias.generics)
            if want != have:
                raise TraitConformanceError(
                    headline=f"associated type `{name}` takes {want} lifetime"
                    f"{'' if want == 1 else 's'}, but the impl gives {have}",
                    reason=f"`{trait.name}` declares `type {name}` with {want} "
                    f"lifetime parameter{'' if want == 1 else 's'}, and a "
                    f"definition must match the declaration",
                    help_text=_lifetime_help(name, want),
                    line=alias.line,
                    col=alias.col,
                )
        for name, want in declared.items():
            if name in given or _has_default(trait, name):
                continue
            raise TraitConformanceError(
                headline=f"the impl of `{trait.name}` is missing `type {name}`",
                reason=f"`{trait.name}` declares `type {name}` without a default, "
                f"so every impl has to define it",
                help_text=f"add `type {name}{_lifetime_params(want)} = ...;` to "
                f"the impl",
                line=item.line,
                col=item.col,
            )


def _lifetime_params(count: int) -> str:
    if count == 0:
        return ""
    names = ["'a", "'b", "'c", "'d"]
    return "<" + ", ".join(names[:count]) + ">"


def _lifetime_help(name: str, want: int) -> str:
    if want == 0:
        return f"write `type {name} = ...;`, with no lifetime parameters"
    return (
        f"write `type {name}{_lifetime_params(want)} = ...;` so the arity "
        f"matches `{name}`'s declaration"
    )


def _bound_lifetimes(node: Any, seen: set[int]) -> set[str]:
    found: set[str] = set()
    if isinstance(node, (list, tuple)):
        for item in node:
            found |= _bound_lifetimes(item, seen)
        return found
    if isinstance(node, ast.TypeRef) and node.lifetime:
        found.add(node.lifetime)
    if isinstance(node, ast.TypeName) and node.name.startswith("'"):
        found.add(node.name)
    if id(node) in seen or not is_dataclass(node) or isinstance(node, type):
        return found
    seen.add(id(node))
    if isinstance(node, ast.Node):
        for field in fields(node):
            if field.name in {"line", "col", "span"}:
                continue
            found |= _bound_lifetimes(getattr(node, field.name), seen)
    return found


def _check_higher_ranked_bounds(items: list[ast.Item]) -> None:
    seen: set[int] = set()
    for node in _walk(items, seen):
        if not isinstance(node, ast.TypeHigherRanked):
            continue
        binders = list(node.lifetimes)
        if len(set(binders)) != len(binders):
            duplicate = next(name for name in binders if binders.count(name) > 1)
            raise TraitConformanceError(
                headline=f"the lifetime `{duplicate}` is bound twice",
                reason=f"`for<{', '.join(binders)}>` introduces each lifetime "
                f"once, and `{duplicate}` appears more than once",
                help_text="remove the repeated lifetime from the binder",
                line=node.line,
                col=node.col,
            )
        used = _bound_lifetimes(node.inner, set())
        unused = [name for name in binders if name not in used]
        if unused:
            names = ", ".join(f"`{name}`" for name in unused)
            raise TraitConformanceError(
                headline=f"the higher-ranked binder {names} is never used",
                reason=f"`for<{', '.join(binders)}>` promises an argument for "
                f"every caller lifetime, but the bound it wraps mentions none "
                f"of them",
                help_text="drop the unused lifetime from the binder, or write it "
                "into the bound's parameters",
                line=node.line,
                col=node.col,
            )


def _walk(node: Any, seen: set[int]) -> Iterator[Any]:
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk(item, seen)
        return
    if not is_dataclass(node) or isinstance(node, type):
        return
    if id(node) in seen:
        return
    seen.add(id(node))
    yield node
    for field in fields(node):
        if field.name in {"line", "col", "span"}:
            continue
        yield from _walk(getattr(node, field.name), seen)


def _impl_targets(items: list[ast.Item]) -> dict[str, set[str]]:
    """``{type name: {trait names implemented}}`` for user types."""
    implemented: dict[str, set[str]] = {}
    for item in items:
        if (
            isinstance(item, ast.ImplBlock)
            and isinstance(item.trait, ast.TypeName)
            and isinstance(item.ty, ast.TypeName)
        ):
            implemented.setdefault(item.ty.name, set()).add(item.trait.name)
    return implemented


def _struct_literal_type(expr: ast.Expr) -> str | None:
    if isinstance(expr, ast.StructLiteral):
        return expr.path.split("::")[-1]
    return None


def _let_types(body: ast.Block) -> dict[str, str]:
    """``{name: type}`` for the ``let`` bindings whose type the program states.

    Only two shapes count: an annotated ``let x: T = ...`` with a bare type
    name, and ``let x = SomeStruct { ... }``. Anything else is left out, so the
    bound check never guesses a type it was not given.
    """
    found: dict[str, str] = {}
    for node in _walk(body, set()):
        if not isinstance(node, ast.LetStmt):
            continue
        name = getattr(node.pattern, "name", None)
        if not isinstance(name, str):
            continue
        if isinstance(node.ty, ast.TypeName) and not node.ty.args:
            found[name] = node.ty.name
        else:
            literal = _struct_literal_type(node.value)
            if literal is not None:
                found[name] = literal
    return found


def _argument_type(expr: ast.Expr, locals_: dict[str, str]) -> str | None:
    """The concrete type of an argument, when the program wrote it down.

    A struct literal names its type; an identifier is only followed back to a
    ``let`` in the same function body, which is the one place the binding is
    visible without inference.
    """
    literal = _struct_literal_type(expr)
    if literal is not None:
        return literal
    if isinstance(expr, ast.Ident):
        return locals_.get(expr.name)
    return None


def _check_call_bounds(items: list[ast.Item]) -> None:
    functions = {
        item.name: item
        for item in items
        if isinstance(item, ast.FnDecl) and item.generics
    }
    if not functions:
        return
    user_types = {
        item.name for item in items if isinstance(item, (ast.StructDecl, ast.EnumDecl))
    }
    implemented = _impl_targets(items)
    for fn in (item for item in items if isinstance(item, ast.FnDecl)):
        if fn.body is None:
            continue
        locals_ = _let_types(fn.body)
        seen: set[int] = set()
        for node in _walk(fn.body, seen):
            _check_one_call(node, functions, user_types, implemented, locals_)


def _check_one_call(
    node: Any,
    functions: dict[str, ast.FnDecl],
    user_types: set[str],
    implemented: dict[str, set[str]],
    locals_: dict[str, str],
) -> None:
    """Check one call against the bounds of the generic function it names."""
    if not isinstance(node, ast.Call):
        return
    target = functions.get(_callee_name(node.func) or "")
    if target is None:
        return
    if getattr(node.func, "generic_args", None):
        # An explicit turbofish states the type argument itself; that case asks
        # whether the written type satisfies the bound, not whether inference
        # picked one, and is left alone here.
        return
    if len(node.args) != len(target.params):
        return
    for param, argument in zip(target.params, node.args):
        if not isinstance(param.ty, ast.TypeName) or param.ty.args:
            continue
        generic = _generic_named(target, param.ty.name)
        if generic is None:
            continue
        for bound in generic.hrtb_bounds:
            _check_closure_against(target, param, generic, bound, argument)
        concrete = _argument_type(argument, locals_)
        if concrete is None or concrete not in user_types:
            continue
        for bound in generic.bounds:
            if bound.name in implemented.get(concrete, set()):
                continue
            raise TraitConformanceError(
                headline=f"the trait bound `{concrete}: {bound.name}` is not satisfied",
                reason=f"`{target.name}` requires `{param.ty.name}: "
                f"{bound.name}`, and `{concrete}` has no "
                f"`impl {bound.name} for {concrete}` in this program",
                help_text=f"implement `{bound.name}` for `{concrete}`, or "
                f"pass a type that already implements it",
                line=argument.line,
                col=argument.col,
            )


_NOT_SEND = {"Rc", "Cell", "RefCell"}


def _initialiser_type(init: ast.Expr) -> str | None:
    """The type name a `let` initialiser constructs, when it names one."""
    if isinstance(init, ast.Call) and isinstance(init.func, ast.Path):
        segments = init.func.segments
        if segments and segments[-1] == "new" and len(segments) > 1:
            return segments[-2]
        if (
            segments
            and segments[-1] in {"clone", "from", "default"}
            and len(segments) > 1
        ):
            return segments[-2]
        if segments:
            return segments[-1]
    if isinstance(init, ast.StructLiteral):
        return init.path.split("::")[-1]
    return None


def _binding_types(block: ast.Block) -> dict[str, str]:
    found: dict[str, str] = {}
    for node in _walk(block, set()):
        if not isinstance(node, ast.LetStmt):
            continue
        name = getattr(node.pattern, "name", None)
        if not isinstance(name, str):
            continue
        if isinstance(node.ty, ast.TypeName) and not node.ty.args:
            found[name] = node.ty.name
            continue
        inferred = _initialiser_type(node.value)
        if inferred is not None:
            found[name] = inferred
    return found


def _spawn_closure(call: ast.Call) -> ast.Closure | None:
    if not isinstance(call.func, ast.Path):
        return None
    if call.func.segments not in (["thread", "spawn"], ["spawn"]):
        return None
    if len(call.args) != 1 or not isinstance(call.args[0], ast.Closure):
        return None
    return call.args[0]


def _check_thread_send(items: list[ast.Item]) -> None:
    """A closure handed to `thread::spawn` may not carry a `!Send` handle.

    `Rc`, `Cell` and `RefCell` are single-threaded by construction: sharing one
    across threads is the data race their counters do not guard. The Python
    backend copies captured values, so it cannot notice; the rule has to be
    static, and it is a property of the trait, so it lives here.
    """
    for fn in (item for item in items if isinstance(item, ast.FnDecl) and item.body):
        locals_ = _binding_types(fn.body)
        for node in _walk(fn.body, set()):
            if not isinstance(node, ast.Call):
                continue
            closure = _spawn_closure(node)
            if closure is None:
                continue
            captured: dict[str, int] = {}
            for inner in _walk(closure.body, set()):
                if isinstance(inner, ast.Ident) and inner.name in locals_:
                    captured.setdefault(inner.name, inner.line)
            for name in sorted(captured):
                type_name = locals_[name]
                if type_name not in _NOT_SEND:
                    continue
                raise TraitConformanceError(
                    headline=f"`{type_name}<_>` cannot be sent between threads safely",
                    reason=f"the closure passed to `thread::spawn` captures "
                    f"`{name}`, whose type is `{type_name}`, and `{type_name}` "
                    f"is not `Send`",
                    help_text="use `Arc` for shared ownership across threads, "
                    "or keep the value on one thread",
                    line=captured[name],
                    col=0,
                )


def _callee_name(func: ast.Expr) -> str | None:
    if isinstance(func, ast.Ident):
        return func.name
    if isinstance(func, ast.Path) and func.segments:
        return func.segments[-1]
    return None


def _generic_named(fn: ast.FnDecl, name: str) -> ast.GenericParam | None:
    for generic in fn.generics:
        if generic.name == name and getattr(generic, "kind", "type") == "type":
            return generic
    return None


def _shape(ty: ast.Type | None) -> tuple[bool, str | None]:
    """``(is_reference, base name)`` for the types a closure can declare."""
    if isinstance(ty, ast.TypeRef):
        return True, _shape(ty.inner)[1]
    if isinstance(ty, ast.TypeName):
        return False, ty.name
    return False, None


def _check_closure_against(
    fn: ast.FnDecl,
    param: ast.FnParam,
    generic: ast.GenericParam,
    bound: ast.TypeHigherRanked,
    argument: ast.Expr,
) -> None:
    """A closure passed for ``for<'a> Fn(&'a T) -> R`` must take ``&T``."""
    inner = bound.inner
    if not isinstance(inner, ast.TypeBoundFn):
        return
    if not isinstance(argument, ast.Closure):
        return
    if len(argument.params) != len(inner.params):
        raise TraitConformanceError(
            headline=f"the closure takes {len(argument.params)} argument"
            f"{'' if len(argument.params) == 1 else 's'}, but "
            f"`{generic.name}: {inner.name}` takes {len(inner.params)}",
            reason=f"`{fn.name}` binds `{generic.name}` to "
            f"`{_render_bound(bound)}`, and the closure must match it",
            help_text="give the closure one parameter per argument in the bound",
            line=argument.line,
            col=argument.col,
        )
    for index, (pattern, declared, wanted) in enumerate(
        zip(
            (p for p, _ in argument.params),
            (t for _, t in argument.params),
            inner.params,
        )
    ):
        if declared is None:
            continue
        have_ref, have_base = _shape(declared)
        want_ref, want_base = _shape(wanted)
        if have_ref != want_ref or (have_base and want_base and have_base != want_base):
            name = getattr(pattern, "name", None) or f"#{index + 1}"
            raise TraitConformanceError(
                headline=f"the closure parameter `{name}` does not match "
                f"`{_render_bound(bound)}`",
                reason=f"`{fn.name}` needs `{generic.name}: "
                f"{_render_bound(bound)}`, so the closure receives "
                f"`{_render_type(wanted)}`, not `{_render_type(declared)}`",
                help_text=f"declare the parameter as "
                f"`{_render_type(_strip_lifetime(wanted))}`",
                line=getattr(pattern, "line", 0) or argument.line,
                col=getattr(pattern, "col", 0) or argument.col,
            )


def _strip_lifetime(ty: ast.Type | None) -> ast.Type | None:
    if isinstance(ty, ast.TypeRef):
        inner = _strip_lifetime(ty.inner)
        return ast.TypeRef(ty.line, ty.col, inner, ty.mutable, None)  # type: ignore[arg-type]
    return ty


def _render_bound(bound: ast.TypeHigherRanked) -> str:
    return f"for<{', '.join(bound.lifetimes)}> {_render_type(bound.inner)}"


def _render_type(ty: ast.Type | None) -> str:
    if isinstance(ty, ast.TypeRef):
        prefix = "&mut " if ty.mutable else "&"
        if ty.lifetime:
            prefix += f"{ty.lifetime} "
        return prefix + _render_type(ty.inner)
    if isinstance(ty, ast.TypeName):
        if ty.args:
            return f"{ty.name}<" + ", ".join(_render_type(a) for a in ty.args) + ">"
        return ty.name
    if isinstance(ty, ast.TypeBoundFn):
        ret = f" -> {_render_type(ty.ret)}" if ty.ret else ""
        return f"{ty.name}(" + ", ".join(_render_type(p) for p in ty.params) + f"){ret}"
    if isinstance(ty, ast.TypeUnit):
        return "()"
    return "?"


def check_trait_conformance(program: ast.Program) -> None:
    """Raise `TraitConformanceError` on the first provable trait violation."""
    items = list(_items(program.items))
    _check_impl_associated_types(items)
    _check_higher_ranked_bounds(items)
    _check_call_bounds(items)
    _check_thread_send(items)
