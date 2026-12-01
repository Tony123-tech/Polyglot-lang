"""Reconstructed type-inference walk for `polyglot why --file` (item 27).

The checker does not record unification steps. This module reconstructs one
short explanation per typed binding from the AST: which rule gave the
expression its type, what the annotation asked for, and whether they agree.

Deliberately narrow: literals, identifiers with a known declaration, arithmetic
and comparison operators, calls to declared functions, `.len()`/`.clone()`,
casts, tuple literals, `vec![...]`, indexing and struct fields. Anything else is
reported as "not reconstructed" rather than guessed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from api.ast_walk import children
from backends.move_check import render_type
from compiler.core.ast_nodes import (
    ArrayExpr,
    Binary,
    Block,
    Call,
    Cast,
    Field,
    FnDecl,
    Ident,
    Index,
    LetStmt,
    LitBool,
    LitChar,
    LitFloat,
    LitInt,
    LitStr,
    MacroCall,
    MethodCall,
    Path,
    PatIdent,
    StructDecl,
    StructLiteral,
    TupleExpr,
    Unary,
)

ARITH = {"+", "-", "*", "/", "%"}
COMPARE = {"==", "!=", "<", "<=", ">", ">="}


@dataclass
class Binding:
    name: str
    line: int
    declared: str | None
    inferred: str | None
    steps: list[str] = field(default_factory=list)
    adaptable: bool = False
    col: int = 0

    @property
    def conflict(self) -> bool:
        return (
            self.declared is not None
            and self.inferred is not None
            and self.declared != self.inferred
            and not self.adaptable
        )


def _items(program):
    for item in program.items:
        yield item
        yield from getattr(item, "items", []) or []


def _signatures(program) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    returns: dict[str, str] = {}
    fields: dict[str, dict[str, str]] = {}
    for item in _items(program):
        if isinstance(item, FnDecl):
            returns[item.name] = render_type(item.ret) or "()"
        elif isinstance(item, StructDecl):
            fields[item.name] = {
                name: render_type(ty) or "?" for name, ty, _pub in item.fields
            }
    return returns, fields


def _callee_name(func) -> str | None:
    if isinstance(func, Ident):
        return func.name
    if isinstance(func, Path):
        return func.segments[-1] if func.segments else None
    return None


class _Walker:
    def __init__(self, returns: dict[str, str], fields: dict[str, dict[str, str]]):
        self.returns = returns
        self.fields = fields
        self.bindings: list[Binding] = []
        self.skipped = 0

    def infer(self, expr, env: dict[str, str]) -> tuple[str | None, list[str]]:
        if isinstance(expr, LitInt):
            return "i64", [f"literal `{expr.raw}` defaults to `i64`"]
        if isinstance(expr, LitFloat):
            return "f64", [f"literal `{expr.raw}` is `f64`"]
        if isinstance(expr, LitStr):
            return "String", ["string literal is `String`"]
        if isinstance(expr, LitBool):
            return "bool", ["boolean literal is `bool`"]
        if isinstance(expr, LitChar):
            return "char", ["character literal is `char`"]
        if isinstance(expr, Ident):
            if expr.name in env:
                return env[expr.name], [
                    f"`{expr.name}` was bound with `{env[expr.name]}`"
                ]
            return None, [f"`{expr.name}` has no typed binding in this function"]
        if isinstance(expr, Binary):
            left, left_steps = self.infer(expr.left, env)
            right, right_steps = self.infer(expr.right, env)
            steps = left_steps + right_steps
            if expr.op in COMPARE:
                return "bool", [
                    *steps,
                    f"`{expr.op}` compares values and yields `bool`",
                ]
            if expr.op in {"&&", "||"}:
                return "bool", [*steps, f"`{expr.op}` yields `bool`"]
            if expr.op not in ARITH:
                return None, [*steps, f"operator `{expr.op}` is not reconstructed"]
            if left is None or right is None:
                return None, [*steps, f"`{expr.op}` needs both operand types"]
            if left != right:
                return left, [
                    *steps,
                    f"`{expr.op}` operands differ (`{left}` vs `{right}`); the checker rejects this",
                ]
            return left, [*steps, f"`{expr.op}` keeps the operand type `{left}`"]
        if isinstance(expr, Unary):
            inner, steps = self.infer(expr.operand, env)
            if expr.op == "!":
                return "bool", [*steps, "`!` yields `bool`"]
            if expr.op == "-":
                return inner, [*steps, f"unary `-` keeps `{inner}`"]
            return None, [*steps, f"unary `{expr.op}` is not reconstructed"]
        if isinstance(expr, Cast):
            target = render_type(expr.ty)
            return target, [f"`as` names the result type `{target}`"]
        if isinstance(expr, Call):
            name = _callee_name(expr.func)
            if name in self.returns:
                return self.returns[name], [
                    f"`{name}()` is declared to return `{self.returns[name]}`"
                ]
            return None, ["call target is not a declared function"]
        if isinstance(expr, MethodCall):
            receiver, steps = self.infer(expr.receiver, env)
            if expr.method == "clone":
                return receiver, [*steps, "`.clone()` keeps the receiver type"]
            if expr.method == "len" and (receiver or "").startswith("Vec<"):
                return "usize", [*steps, "`.len()` on a `Vec` returns `usize`"]
            if expr.method == "len" and receiver == "String":
                return "usize", [*steps, "`.len()` on a `String` returns `usize`"]
            return None, [*steps, f"method `.{expr.method}()` is not reconstructed"]
        if isinstance(expr, ArrayExpr):
            if not expr.elems:
                return None, ["empty array has no element type to infer"]
            elem, elem_steps = self.infer(expr.elems[0], env)
            if elem is None:
                return None, [*elem_steps, "array element type is not reconstructed"]
            return f"Vec<{elem}>", [
                *elem_steps,
                f"array literal with `{elem}` elements is `Vec<{elem}>`",
            ]
        if isinstance(expr, MacroCall):
            if expr.path == "vec" and isinstance(expr.args, list) and expr.args:
                elem, elem_steps = self.infer(expr.args[0], env)
                if elem:
                    return f"Vec<{elem}>", [
                        *elem_steps,
                        f"`vec![...]` with `{elem}` elements is `Vec<{elem}>`",
                    ]
            return None, ["macro invocation is not reconstructed"]
        if isinstance(expr, TupleExpr):
            parts = [self.infer(elem, env)[0] for elem in expr.elems]
            if any(part is None for part in parts):
                return None, ["tuple element type is not reconstructed"]
            return f"({', '.join(parts)})", [
                "tuple literal takes element types in order"
            ]
        if isinstance(expr, Index):
            receiver, steps = self.infer(expr.receiver, env)
            if receiver and receiver.startswith("Vec<"):
                return receiver[4:-1], [
                    *steps,
                    f"indexing a `{receiver}` yields `{receiver[4:-1]}`",
                ]
            return None, [*steps, "indexed value is not a modelled `Vec`"]
        if isinstance(expr, Field):
            receiver, steps = self.infer(expr.receiver, env)
            declared = self.fields.get(receiver or "", {})
            if expr.name in declared:
                return declared[expr.name], [
                    *steps,
                    f"field `{expr.name}` of `{receiver}` is `{declared[expr.name]}`",
                ]
            return None, [*steps, f"field `{expr.name}` is not in a modelled struct"]
        if isinstance(expr, StructLiteral):
            if expr.path in self.fields:
                return expr.path, [f"struct literal builds `{expr.path}`"]
            return None, [f"struct literal `{expr.path}` is not modelled"]
        return None, [f"`{type(expr).__name__}` is not reconstructed"]

    def visit_function(self, fn: FnDecl) -> None:
        if fn.body is None:
            return
        env: dict[str, str] = {}
        for param in fn.params:
            pattern = getattr(param, "pattern", None)
            ty = render_type(param.ty)
            if isinstance(pattern, PatIdent) and ty:
                env[pattern.name] = ty
        self._walk_block(fn.body, env)

    def _walk_block(self, block: Block, env: dict[str, str]) -> None:
        for stmt in block.stmts:
            if isinstance(stmt, LetStmt):
                typed = render_type(stmt.ty)
                if stmt.value is None:
                    inferred, steps = None, ["no initialiser"]
                else:
                    inferred, steps = self.infer(stmt.value, env)
                pattern = getattr(stmt, "pattern", None)
                if isinstance(pattern, PatIdent):
                    literal = isinstance(
                        stmt.value, (LitInt, LitFloat, LitStr, LitBool, LitChar)
                    )
                    self.bindings.append(
                        Binding(
                            pattern.name,
                            stmt.line,
                            typed,
                            inferred,
                            steps,
                            col=pattern.col,
                            adaptable=literal,
                        )
                    )
                    if typed:
                        env[pattern.name] = typed
                    elif inferred:
                        env[pattern.name] = inferred
                else:
                    self.skipped += 1
                continue
            for child in children(stmt):
                if isinstance(child, Block):
                    self._walk_block(child, dict(env))


def trace(program) -> list[Binding]:
    returns, fields = _signatures(program)
    walker = _Walker(returns, fields)
    for item in _items(program):
        if isinstance(item, FnDecl):
            walker.visit_function(item)
    return walker.bindings


def render(program, file_name: str = "") -> list[str]:
    bindings = trace(program)
    header = f"{file_name}: " if file_name else ""
    lines = [
        f"{header}reconstructed inference for {len(bindings)} typed binding(s)",
        "the checker records no unification steps; each line below is rebuilt from the AST",
        "",
    ]
    for binding in bindings:
        if binding.declared is None and binding.inferred is None:
            lines.append(f"line {binding.line}: `{binding.name}`: not reconstructed")
            continue
        declared = binding.declared or "no annotation"
        inferred = binding.inferred or "not reconstructed"
        if binding.declared is None:
            mark = "inferred only"
        elif binding.adaptable and binding.declared != binding.inferred:
            mark = "literal adapts to the annotation"
        else:
            mark = "conflict" if binding.conflict else "agrees"
        lines.append(
            f"line {binding.line}: `{binding.name}` declared {declared}, "
            f"expression gives {inferred} ({mark})"
        )
        for index, step in enumerate(binding.steps, start=1):
            lines.append(f"  step {index}: {step}")
    conflicts = [binding for binding in bindings if binding.conflict]
    if conflicts:
        lines.append("")
        lines.append(
            f"{len(conflicts)} conflict(s): "
            + ", ".join(sorted({b.name for b in conflicts}))
        )
    return lines
