"""AST -> shared IR lowering.

One pass over the parsed program produces the node set in
:mod:`compiler.lowering.ir`.  Nothing here knows a backend: the output is
neither Python nor C text, and no lane-specific desugaring happens at this
stage (a `?.` stays an `?.`, a `guard` stays a `guard`).

Every AST node keeps a home:

* a construct the surface models maps to a dedicated IR node;
* any node this module does not know becomes an ``Unsupported`` marker with the
  AST class name, so ``compiler.lowering.coverage`` can report the gap instead
  of the tree quietly forgetting it.

Type annotations are printed to a canonical spelling (``print_type``) with
measurement units erased, because every backend erases them before code
generation: `10_ms` is the value 10 in a unit the type system tracks, not a
run-time dimension.
"""

from __future__ import annotations

import compiler.core.ast_nodes as ast
from compiler.lowering import ir as irl
from compiler.lowering.types import parse_type

__all__ = ["lower_program", "print_type"]


def _loc(node: object) -> irl.Loc:
    return irl.Loc(
        int(getattr(node, "line", 0) or 0), int(getattr(node, "col", 0) or 0)
    )


# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------


def print_type(node: ast.Type | None) -> str:
    """Canonical spelling of a source type, units erased."""
    if node is None:
        return "()"
    if isinstance(node, ast.TypeName):
        if node.args:
            args = ", ".join(print_type(arg) for arg in node.args)
            text = f"{node.name}<{args}>"
        else:
            text = node.name
        if node.unit:
            text = f"{text}<{node.unit}>"
        return text
    if isinstance(node, ast.TypeRef):
        return f"&{'mut ' if node.mutable else ''}{print_type(node.inner)}"
    if isinstance(node, ast.TypeSlice):
        return f"[{print_type(node.inner)}]"
    if isinstance(node, ast.TypeArray):
        return f"[{print_type(node.inner)}; {_const_text(node.size)}]"
    if isinstance(node, ast.TypeVector):
        return f"Vector<{print_type(node.elem)}, {_const_text(node.size)}>"
    if isinstance(node, ast.TypeMask):
        return f"Mask<{_const_text(node.size)}>"
    if isinstance(node, ast.TypeTuple):
        return "(" + ", ".join(print_type(item) for item in node.elems) + ")"
    if isinstance(node, ast.TypeFn):
        params = ", ".join(print_type(item) for item in node.params)
        return f"fn({params}) -> {print_type(node.ret)}"
    if isinstance(node, ast.TypeHigherRanked):
        binders = ", ".join(node.lifetimes)
        return f"for<{binders}> {print_type(node.inner)}"
    if isinstance(node, ast.TypeBoundFn):
        params = ", ".join(print_type(item) for item in node.params)
        return f"{node.name}({params}) -> {print_type(node.ret)}"
    if isinstance(node, ast.TypeImplTrait):
        return "impl " + " + ".join(bound.name for bound in node.bounds)
    if isinstance(node, ast.TypeDynTrait):
        return "dyn " + " + ".join(bound.name for bound in node.bounds)
    if isinstance(node, ast.TypeUnit):
        return "()"
    return f"<{type(node).__name__}>"


def _type_text(node: ast.Type | None) -> irl.TypeText:
    text = print_type(node)
    return irl.TypeText(text=text, ty=parse_type(text))


def _const_text(node: ast.Expr | None) -> str:
    """The spelling of an array length: a literal or an identifier."""
    if isinstance(node, ast.LitInt):
        return str(node.value)
    if isinstance(node, ast.Ident):
        return node.name
    return "0"


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------


def _pattern(node: ast.Pattern | None) -> irl.Pat:
    if node is None:
        return irl.PWild(loc=irl.Loc())
    if isinstance(node, ast.PatWildcard):
        return irl.PWild(loc=_loc(node))
    if isinstance(node, ast.PatRest):
        return irl.PRest(loc=_loc(node))
    if isinstance(node, ast.PatIdent):
        return irl.PIdent(name=node.name, mutable=node.mutable, loc=_loc(node))
    if isinstance(node, ast.PatLiteral):
        return irl.PLit(value=_expr(node.value), loc=_loc(node))
    if isinstance(node, ast.PatTuple):
        return irl.PTuple(elems=[_pattern(elem) for elem in node.elems], loc=_loc(node))
    if isinstance(node, ast.PatSlice):
        return irl.PSlice(elems=[_pattern(elem) for elem in node.elems], loc=_loc(node))
    if isinstance(node, ast.PatStruct):
        return irl.PStruct(
            path=node.path,
            fields=[(name, _pattern(sub)) for name, sub in node.fields],
            rest=node.rest,
            loc=_loc(node),
        )
    if isinstance(node, ast.PatEnum):
        return irl.PEnum(
            path=node.path, args=[_pattern(arg) for arg in node.args], loc=_loc(node)
        )
    if isinstance(node, ast.PatOr):
        return irl.POr(alts=[_pattern(alt) for alt in node.alts], loc=_loc(node))
    if isinstance(node, ast.PatRange):
        return irl.PRange(
            start=None if node.start is None else _expr(node.start),
            end=None if node.end is None else _expr(node.end),
            inclusive=node.inclusive,
            loc=_loc(node),
        )
    if isinstance(node, ast.PatBinding):
        return irl.PBind(name=node.name, inner=_pattern(node.inner), loc=_loc(node))
    if isinstance(node, ast.PatRef):
        return irl.PRef(
            mutable=node.mutable, inner=_pattern(node.inner), loc=_loc(node)
        )
    if isinstance(node, ast.PatBox):
        return irl.PBox(inner=_pattern(node.inner), loc=_loc(node))
    if isinstance(node, ast.PatPath):
        return irl.PPath(path=node.path, loc=_loc(node))
    if isinstance(node, ast.PatConst):
        return irl.PPath(path=node.path, loc=_loc(node))
    if isinstance(node, ast.PatMacro):
        return irl.PMacro(text=node.tokens, loc=_loc(node))
    return irl.PWild(loc=_loc(node))


# ---------------------------------------------------------------------------
# Expressions
# ---------------------------------------------------------------------------

_OPTION_PATHS = {
    "Some": "Some",
    "Option::Some": "Some",
    "None": "None",
    "Option::None": "None",
    "Ok": "Ok",
    "Result::Ok": "Ok",
    "Err": "Err",
    "Result::Err": "Err",
}


def _callee_name(node: ast.Expr) -> str:
    if isinstance(node, ast.Ident):
        return node.name
    if isinstance(node, ast.Path):
        return "::".join(node.segments)
    return ""


def _expr(node: ast.Expr | None) -> irl.Expr:
    if node is None:
        return irl.ENone(loc=irl.Loc())
    if isinstance(node, ast.Paren):
        return _expr(node.inner)
    if isinstance(node, ast.LitInt):
        return irl.EInt(value=node.value, raw=node.raw, unit=node.unit, loc=_loc(node))
    if isinstance(node, ast.LitFloat):
        return irl.EFloat(
            value=node.value, raw=node.raw, unit=node.unit, loc=_loc(node)
        )
    if isinstance(node, ast.LitStr):
        return irl.EStr(value=node.value, loc=_loc(node))
    if isinstance(node, ast.LitBytes):
        return irl.EBytes(value=node.value, loc=_loc(node))
    if isinstance(node, ast.LitChar):
        return irl.EChar(value=node.value, loc=_loc(node))
    if isinstance(node, ast.LitBool):
        return irl.EBool(value=node.value, loc=_loc(node))
    if isinstance(node, ast.Ident):
        return irl.EVar(name=node.name, loc=_loc(node))
    if isinstance(node, ast.Path):
        return irl.EPath(
            segments=list(node.segments),
            generics=[_type_text(arg) for arg in node.generic_args],
            loc=_loc(node),
        )
    if isinstance(node, ast.Unary):
        return irl.EUnary(
            op=node.op,
            operand=_expr(node.operand),
            mutable=node.mutable,
            loc=_loc(node),
        )
    if isinstance(node, ast.Binary):
        return irl.EBinary(
            op=node.op, left=_expr(node.left), right=_expr(node.right), loc=_loc(node)
        )
    if isinstance(node, ast.Assign):
        return irl.EAssign(
            target=_expr(node.target), value=_expr(node.value), loc=_loc(node)
        )
    if isinstance(node, ast.CompoundAssign):
        return irl.ECompoundAssign(
            op=node.op,
            target=_expr(node.target),
            value=_expr(node.value),
            loc=_loc(node),
        )
    if isinstance(node, ast.MethodCall):
        return irl.EMethod(
            receiver=_expr(node.receiver),
            method=node.method,
            args=[_expr(arg) for arg in node.args],
            loc=_loc(node),
        )
    if isinstance(node, ast.Field):
        return irl.EField(receiver=_expr(node.receiver), name=node.name, loc=_loc(node))
    if isinstance(node, ast.Index):
        return irl.EIndex(
            receiver=_expr(node.receiver), index=_expr(node.index), loc=_loc(node)
        )
    if isinstance(node, ast.OptChain):
        return irl.EOptChain(
            base=_expr(node.base),
            steps=[_chain_step(step) for step in node.steps],
            loc=_loc(node),
        )
    if isinstance(node, ast.MethodRef):
        return irl.EMethodRef(name=node.name, loc=_loc(node))
    if isinstance(node, ast.StructUpdate):
        return irl.EStructUpdate(
            base=_expr(node.base),
            fields=[(name, _expr(value)) for name, value in node.fields],
            loc=_loc(node),
        )
    if isinstance(node, ast.StructLiteral):
        return irl.EStructInit(
            path=node.path,
            fields=[(name, _expr(value)) for name, value in node.fields],
            rest=None if node.rest is None else _expr(node.rest),
            generics=[_type_text(arg) for arg in node.generic_args],
            loc=_loc(node),
        )
    if isinstance(node, ast.TupleExpr):
        return irl.ETuple(elems=[_expr(elem) for elem in node.elems], loc=_loc(node))
    if isinstance(node, ast.ArrayExpr):
        return irl.EArray(elems=[_expr(elem) for elem in node.elems], loc=_loc(node))
    if isinstance(node, ast.RepeatArray):
        return irl.ERepeat(
            elem=_expr(node.elem), count=_expr(node.count), loc=_loc(node)
        )
    if isinstance(node, ast.Range):
        return irl.ERange(
            start=None if node.start is None else _expr(node.start),
            end=None if node.end is None else _expr(node.end),
            inclusive=node.inclusive,
            loc=_loc(node),
        )
    if isinstance(node, ast.Cast):
        return irl.ECast(
            expr=_expr(node.expr), target=_type_text(node.ty), loc=_loc(node)
        )
    if isinstance(node, ast.Closure):
        return irl.EClosure(
            params=[
                (_pattern(pattern), None if ty is None else _type_text(ty))
                for pattern, ty in node.params
            ],
            body=_expr(node.body),
            ret=None if node.ret is None else _type_text(node.ret),
            move=node.is_move,
            loc=_loc(node),
        )
    if isinstance(node, ast.IfExpr):
        return irl.EIf(
            cond=_expr(node.cond),
            then=_block(node.then_block),
            els=_else_branch(node.else_branch),
            loc=_loc(node),
        )
    if isinstance(node, ast.IfLet):
        return irl.EIfLet(
            pattern=_pattern(node.pattern),
            value=_expr(node.value),
            then=_block(node.then_block),
            els=_else_branch(node.else_branch),
            loc=_loc(node),
        )
    if isinstance(node, ast.MatchExpr):
        return irl.EMatch(
            scrutinee=_expr(node.scrutinee),
            arms=[
                irl.Arm(
                    pattern=_pattern(arm.pattern),
                    guard=None if arm.guard is None else _expr(arm.guard),
                    body=_expr(arm.body),
                    loc=_loc(arm),
                )
                for arm in node.arms
            ],
            loc=_loc(node),
        )
    if isinstance(node, ast.Block):
        return irl.EBlock(body=_block(node), loc=_loc(node))
    if isinstance(node, ast.Loop):
        return irl.ELoop(body=_block(node.body), label=node.label, loc=_loc(node))
    if isinstance(node, ast.While):
        return irl.EWhile(
            cond=_expr(node.cond),
            body=_block(node.body),
            label=node.label,
            loc=_loc(node),
        )
    if isinstance(node, ast.WhileLet):
        return irl.EWhileLet(
            pattern=_pattern(node.pattern),
            value=_expr(node.value),
            body=_block(node.body),
            guard=None if node.guard is None else _expr(node.guard),
            label=node.label,
            loc=_loc(node),
        )
    if isinstance(node, ast.For):
        return irl.EFor(
            pattern=_pattern(node.pattern),
            iter=_expr(node.iter),
            body=_block(node.body),
            label=node.label,
            loc=_loc(node),
        )
    if isinstance(node, ast.Return):
        return irl.EReturn(
            value=None if node.value is None else _expr(node.value),
            bang=node.bang,
            loc=_loc(node),
        )
    if isinstance(node, ast.Break):
        return irl.EBreak(
            value=None if node.value is None else _expr(node.value),
            label=node.label,
            loc=_loc(node),
        )
    if isinstance(node, ast.Continue):
        return irl.EContinue(label=node.label, loc=_loc(node))
    if isinstance(node, ast.MacroCall):
        args = [] if isinstance(node.args, str) else [_expr(arg) for arg in node.args]
        raw = (
            node.raw
            if node.raw is not None
            else (node.args if isinstance(node.args, str) else None)
        )
        return irl.EMacro(path=node.path, args=args, raw=raw, loc=_loc(node))
    if isinstance(node, ast.Await):
        return irl.EAwait(expr=_expr(node.expr), loc=_loc(node))
    if isinstance(node, ast.Try):
        return irl.ETryOp(expr=_expr(node.expr), loc=_loc(node))
    if isinstance(node, ast.Raise):
        return irl.ERaise(value=_expr(node.value), loc=_loc(node))
    if isinstance(node, ast.OptionSome):
        return irl.ESome(value=_expr(node.value), loc=_loc(node))
    if isinstance(node, ast.OptionNone):
        return irl.ENone(loc=_loc(node))
    if isinstance(node, ast.ResultOk):
        return irl.EOk(value=_expr(node.value), loc=_loc(node))
    if isinstance(node, ast.ResultErr):
        return irl.EErr(value=_expr(node.value), loc=_loc(node))
    if isinstance(node, ast.TupleExpr):  # pragma: no cover - handled above
        return irl.ETuple(elems=[_expr(elem) for elem in node.elems], loc=_loc(node))
    if isinstance(node, ast.Call):
        return _call(node)
    if isinstance(node, ast.Yield):
        return irl.EYield(
            value=None if node.value is None else _expr(node.value), loc=_loc(node)
        )
    if isinstance(node, ast.YieldFrom):
        return irl.EYieldFrom(value=_expr(node.value), loc=_loc(node))
    return irl.EUnsupported(node=type(node).__name__, loc=_loc(node))


def _call(node: ast.Call) -> irl.Expr:
    """A call, with `Some`/`None`/`Ok`/`Err` promoted to their own nodes."""
    name = _callee_name(node.func)
    args = [_expr(arg) for arg in node.args]
    variant = _OPTION_PATHS.get(name)
    if variant == "Some" and len(args) == 1:
        return irl.ESome(value=args[0], loc=_loc(node))
    if variant == "None" and not args:
        return irl.ENone(loc=_loc(node))
    if variant == "Ok" and len(args) == 1:
        return irl.EOk(value=args[0], loc=_loc(node))
    if variant == "Err" and len(args) == 1:
        return irl.EErr(value=args[0], loc=_loc(node))
    return irl.ECall(callee=_expr(node.func), args=args, loc=_loc(node))


def _chain_step(step: tuple[str, object]) -> tuple[str, object]:
    kind, payload = step
    if kind == "field":
        return ("field", str(payload))
    if kind == "index":
        return ("index", _expr(payload))  # type: ignore[arg-type]
    if kind == "call":
        name, args = payload  # type: ignore[misc]
        return ("call", (str(name), [_expr(arg) for arg in args]))
    return (kind, payload)


def _else_branch(node: object) -> irl.Block | irl.Expr | None:
    if node is None:
        return None
    if isinstance(node, ast.Block):
        return _block(node)
    return _expr(node)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Statements and blocks
# ---------------------------------------------------------------------------


def _block(node: ast.Block | None) -> irl.Block:
    if node is None:
        return irl.Block(stmts=[], tail=None)
    return irl.Block(
        stmts=[_stmt(stmt) for stmt in node.stmts],
        tail=None if node.tail is None else _expr(node.tail),
        loc=_loc(node),
    )


def _stmt(node: ast.Stmt) -> irl.Stmt:
    if isinstance(node, ast.LetStmt):
        return irl.SLet(
            pattern=_pattern(node.pattern),
            ty=None if node.ty is None else _type_text(node.ty),
            value=None if node.value is None else _expr(node.value),
            mutable=node.mutable,
            else_block=None if node.else_branch is None else _block(node.else_branch),
            bang=node.bang,
            loc=_loc(node),
        )
    if isinstance(node, ast.ExprStmt):
        return irl.SExpr(expr=_expr(node.expr), loc=_loc(node))
    if isinstance(node, ast.GuardLet):
        return irl.SGuardBind(
            pattern=_pattern(node.pattern),
            value=_expr(node.value),
            else_block=_block(node.else_block),
            loc=_loc(node),
        )
    if isinstance(node, ast.GuardCond):
        return irl.SGuardCheck(
            cond=_expr(node.cond), else_block=_block(node.else_block), loc=_loc(node)
        )
    if isinstance(node, ast.DeferStmt):
        body = node.body
        return irl.SDefer(
            body=_block(body) if isinstance(body, ast.Block) else _expr(body),
            loc=_loc(node),
        )
    if isinstance(node, ast.ErrDeferStmt):
        body = node.body
        return irl.SErrDefer(
            body=_block(body) if isinstance(body, ast.Block) else _expr(body),
            loc=_loc(node),
        )
    if isinstance(node, ast.CatchBlock):
        return irl.SCatch(
            body=_block(node.body),
            name=node.name,
            ty=_type_text(node.ty),
            handler=_block(node.handler),
            loc=_loc(node),
        )
    if isinstance(node, ast.ItemStmt):
        return irl.SItem(item=_item(node.item), loc=_loc(node))
    return irl.SUnsupported(node=type(node).__name__, loc=_loc(node))


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------


def _fn(node: ast.FnDecl) -> irl.IFn:
    params = []
    for param in node.params:
        names = _pattern_names(param.pattern) or ("_arg",)
        for name in names:
            params.append(
                irl.Param(
                    name=name,
                    ty=_type_text(param.ty),
                    owned=param.is_owned,
                    mutable=getattr(param.pattern, "mutable", False),
                    loc=_loc(param),
                )
            )
    return irl.IFn(
        name=node.name,
        params=params,
        ret=_type_text(node.ret),
        body=None if node.body is None else _block(node.body),
        attrs=[getattr(attr, "name", "") for attr in node.attributes],
        public=node.is_pub,
        is_const=node.is_const,
        is_async=node.is_async,
        abi=node.abi,
        loc=_loc(node),
    )


def _pattern_names(pattern: ast.Pattern | None) -> tuple[str, ...]:
    if pattern is None:
        return ()
    if isinstance(pattern, ast.PatIdent):
        return (pattern.name,)
    if isinstance(pattern, ast.PatBinding):
        return (pattern.name,)
    if isinstance(pattern, (ast.PatRef, ast.PatBox)):
        return _pattern_names(pattern.inner)
    return ()


def _item(node: ast.Item) -> irl.Item:
    if isinstance(node, ast.FnDecl):
        return _fn(node)
    if isinstance(node, ast.StructDecl):
        return irl.IStruct(
            name=node.name,
            fields=[(name, _type_text(ty), is_pub) for name, ty, is_pub in node.fields],
            generics=[param.name for param in node.generics],
            attrs=[getattr(attr, "name", "") for attr in node.attributes],
            loc=_loc(node),
        )
    if isinstance(node, ast.ExceptionDecl):
        return irl.IError(
            name=node.name,
            fields=[(name, _type_text(ty), is_pub) for name, ty, is_pub in node.fields],
            loc=_loc(node),
        )
    if isinstance(node, ast.UnionDecl):
        return irl.IUnion(
            name=node.name,
            fields=[(name, _type_text(ty), is_pub) for name, ty, is_pub in node.fields],
            loc=_loc(node),
        )
    if isinstance(node, ast.EnumDecl):
        return irl.IEnum(
            name=node.name,
            variants=[
                (
                    variant.name,
                    None
                    if variant.fields is None
                    else [_type_text(ty) for ty in variant.fields],
                )
                for variant in node.variants
            ],
            loc=_loc(node),
        )
    if isinstance(node, ast.TraitDecl):
        methods = []
        for entry in node.items:
            if isinstance(entry, ast.TraitItem) and entry.fn is not None:
                methods.append(_fn(entry.fn))
        return irl.ITrait(name=node.name, methods=methods, loc=_loc(node))
    if isinstance(node, ast.ImplBlock):
        methods = [_fn(entry) for entry in node.items if isinstance(entry, ast.FnDecl)]
        return irl.IImpl(
            ty=_type_text(node.ty),
            trait=None if node.trait is None else _type_text(node.trait),
            methods=methods,
            extend=any(
                getattr(attr, "name", "") == "extend"
                for attr in getattr(node, "attributes", ())
            ),
            loc=_loc(node),
        )
    if isinstance(node, ast.ConstDecl):
        return irl.IConst(
            name=node.name,
            ty=None if node.ty is None else _type_text(node.ty),
            value=_expr(node.value),
            static=node.is_static,
            mutable=node.is_mut,
            loc=_loc(node),
        )
    if isinstance(node, ast.TypeAlias):
        return irl.ITypeAlias(name=node.name, ty=_type_text(node.ty), loc=_loc(node))
    if isinstance(node, ast.UseDecl):
        return irl.IUse(path=node.path, alias=node.alias, loc=_loc(node))
    if isinstance(node, ast.ImportDecl):
        return irl.IImport(
            name=node.name, explicit_file=node.explicit_file, loc=_loc(node)
        )
    if isinstance(node, ast.IncludeDecl):
        return irl.IInclude(path=node.path, loc=_loc(node))
    if isinstance(node, ast.UnitDecl):
        return irl.IUnit(
            name=node.name,
            scale=None if node.scale is None else _expr(node.scale),
            base=node.base,
            loc=_loc(node),
        )
    if isinstance(node, ast.ModDecl):
        return irl.IMod(
            name=node.name,
            items=None
            if node.items is None
            else [_item(entry) for entry in node.items],
            loc=_loc(node),
        )
    return irl.IUnsupported(node=type(node).__name__, loc=_loc(node))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _reject_non_bool_conditions(program: ast.Program) -> None:
    """Refuse a condition that is a unit the way `polyglot check` already does.

    `compiler.types.framework` is the pass that knows an `if ()` is not a
    decision, and `check` runs it; a lane reached through the lowering did not,
    so it lowered the unit to a falsy host value and `if () { .. } else { .. }`
    took the wrong arm silently. The rule runs here, above the lanes, so every
    backend answers the same diagnostic.
    """
    from compiler.types.framework import typecheck_infer_expressions
    from runtime.diagnostics import PillarError

    for diagnostic in typecheck_infer_expressions(program).diagnostics:
        # The origin is the stable identity: the sentence behind it says what
        # the value is (`must be bool, found ()`) and has been reworded once
        # already, which is how a message match let a unit through to a lane.
        if diagnostic.origin != "condition":
            continue
        raise PillarError(
            diagnostic.code,
            diagnostic.message,
            line=diagnostic.line,
            col=diagnostic.col,
        )


def lower_program(program: ast.Program) -> irl.Module:
    """Lower a parsed program into the shared IR.

    Units are validated first: they are a front-end rule that every backend
    erases, so a lane must never be handed a program the reference would reject
    for an unknown unit, a missing scale or a dimension mismatch.
    """
    from compiler.units import check_units

    check_units(program)
    _reject_non_bool_conditions(program)
    module = irl.Module(
        items=[_item(item) for item in program.items],
        source=getattr(program, "source_lines", None) and "" or "",
    )
    _check_extend_methods(module)
    return module


def _check_extend_methods(module: object) -> None:
    """Two `#[extend]` blocks may not declare the same method on one type.

    The reference reports E016 for it and only the first block would ever be
    reachable, so the check belongs above the lanes: a program the reference
    rejects must not reach an emitter.
    """
    from backends.errors import UpdateExtensionError

    seen: dict[tuple[str, str], object] = {}
    for item in module.items:  # type: ignore[attr-defined]
        if not isinstance(item, irl.IImpl) or not item.extend:
            continue
        target = item.ty.text
        for method in item.methods:
            key = (target, method.name)
            if key in seen:
                raise UpdateExtensionError(
                    f"two `#\x5bextend\x5d` blocks declare `{method.name}` on {target}",
                    getattr(method, "loc", None) and method.loc.line or 0,
                    getattr(method, "loc", None) and method.loc.col or 0,
                )
            seen[key] = method
