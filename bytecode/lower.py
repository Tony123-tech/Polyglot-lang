"""IR -> bytecode for the bytecode backend (phase 2: closures).

The input is the *shared* lowering IR (``compiler.lowering.ir``), the same tree
the python / c99 / zig lanes consume, so this backend sees types after the type
pass without re-deriving them.

Phase 1 subset (still the base): ``i64``/``bool``/``String`` literals, ``let``
and assignment to locals, binary and unary operators, ``if``/``else``, struct
construction and field reads, enum / ``Option`` / ``Result`` construction,
calls, and ``return``.

Phase 2 adds function values:

* ``EClosure`` becomes a real function with its own frame and upvalue list;
* a plain closure captures **by reference** (a shared :class:`~bytecode.vm.Cell`),
  which is what the reference lane does: writing the outer local after the
  closure was built is visible inside it;
* ``move ||`` captures **by value**, also matching the reference lane;
* a named function used as a value (``apply(inc, 4)``) becomes a closure with no
  upvalues;
* a field holding a closure (``b.f(4)``) calls through the field.

Every other node raises :class:`BytecodeUnsupportedError` with the phase-2
message, so an unsupported program fails at lower time and never half-runs.
"""

from __future__ import annotations

from typing import Any, Iterable

from compiler.lowering import ir as irl

from .vm import (
    BytecodeCompileError,
    BytecodeUnsupportedError,
    Function,
    Instr,
    Program,
    UpvalueSpec,
)

__all__ = ["lower_module", "lower_source", "lower_program_ir", "free_names"]

PHASE = "phase 2"

#: Binary operators the VM implements directly.
_BINOPS = {
    "+",
    "-",
    "*",
    "/",
    "%",
    "==",
    "!=",
    "<",
    ">",
    "<=",
    ">=",
}

#: Node kinds with no lowering yet, and the name the error reports.
_UNSUPPORTED_EXPR: dict[type, str] = {
    irl.EMatch: "match",
    irl.ECast: "cast",
    irl.ETryOp: "the `?` operator",
    irl.EYield: "yield",
    irl.EYieldFrom: "yield from",
    irl.ELoop: "loop",
    irl.EWhile: "while loop",
    irl.EWhileLet: "while let",
    irl.EFor: "for loop",
    irl.EIndex: "index expression",
    irl.ETuple: "tuple",
    irl.EArray: "array literal",
    irl.ERaise: "raise",
    irl.EMacro: "macro",
    irl.EAwait: "await",
    irl.EOptChain: "optional chain",
    irl.EStructUpdate: "struct update syntax",
    irl.EIfLet: "if let",
    irl.ERange: "range",
    irl.EBytes: "bytes literal",
    irl.ERepeat: "array repeat",
    irl.EChar: "char literal",
    irl.EFloat: "float",
    irl.EMethodRef: "method reference",
    irl.ECompoundAssign: "compound assignment",
    irl.EUnsupported: "this expression",
}


# ---------------------------------------------------------------------------
# Free-variable analysis
# ---------------------------------------------------------------------------


def _closure_params(expr: irl.EClosure) -> list[tuple[str, bool]]:
    """``EClosure.params`` is a list of ``(PIdent, TypeText)`` pairs."""
    out = []
    for item in expr.params:
        pattern = item[0] if isinstance(item, tuple) else item
        out.append((pattern.name, bool(getattr(pattern, "mutable", False))))
    return out


def free_names(node: irl.Node, bound: Iterable[str] = ()) -> list[str]:
    """Names *read* by ``node`` that are not bound inside it, in first-use order.

    A closure body counts as part of the enclosing walk: its own parameters and
    locals are bound, and whatever leaks out is a name the closure must capture.
    This is the list the closure's upvalue specs are built from.
    """
    out: list[str] = []
    seen: set[str] = set()

    def read(name: str, bound_here: set[str]) -> None:
        if name not in bound_here and name not in seen:
            seen.add(name)
            out.append(name)

    def visit(current: Any, bound_here: set[str]) -> None:
        if isinstance(current, irl.EVar):
            read(current.name, bound_here)
            return
        if isinstance(current, irl.EPath):
            # A path is an enum variant or a function name, never a local.
            return
        if isinstance(current, irl.EClosure):
            inner = set(bound_here)
            inner.update(name for name, _mut in _closure_params(current))
            visit(current.body, inner)
            return
        if isinstance(current, irl.Block):
            scoped = set(bound_here)
            for stmt in current.stmts:
                visit(stmt, scoped)
                if isinstance(stmt, irl.SLet):
                    for name in _pattern_names(stmt.pattern):
                        scoped.add(name)
            if current.tail is not None:
                visit(current.tail, scoped)
            return
        if isinstance(current, irl.SLet):
            if current.value is not None:
                visit(current.value, bound_here)
            return
        if isinstance(current, irl.EAssign):
            # The target is a use as well: writing an outer local must make the
            # closure capture it.
            visit(current.target, bound_here)
            visit(current.value, bound_here)
            return
        if isinstance(current, irl.EField):
            visit(current.receiver, bound_here)
            return
        for child in irl.children(current):
            visit(child, bound_here)

    visit(node, set(bound))
    return out


def _pattern_names(pattern: irl.Pat) -> list[str]:
    if isinstance(pattern, irl.PIdent):
        return [pattern.name]
    return []


def _direct_closures(node: irl.Node) -> list[irl.EClosure]:
    """Closures in ``node`` that belong to *this* function (stop at each one)."""
    if isinstance(node, irl.EClosure):
        return [node]
    found: list[irl.EClosure] = []
    for child in irl.children(node):
        found.extend(_direct_closures(child))
    return found


def captured_by_reference(body: irl.Node | None) -> set[str]:
    """Local names this function must box, because a closure shares them.

    ``move`` closures copy, so they do not force boxing; a plain closure does.
    Over-boxing a shadowed name is harmless: the cell is simply never shared.
    """
    if body is None:
        return set()
    boxed: set[str] = set()
    for closure in _direct_closures(body):
        if closure.move:
            continue
        bound = {name for name, _mut in _closure_params(closure)}
        boxed.update(free_names(closure.body, bound))
    return boxed


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def lower_source(source: str) -> Program:
    """Convenience entry: parse + lower + type, then lower to bytecode.

    Mirrors ``compiler.lowering.driver.lower_text`` step for step, including
    ``expand_inline_args``: ``polyglot run`` expands ``{name}`` holes before any
    backend sees the tree, so a backend that skipped it would print braces.
    """
    from compiler.analysis.interpolation import expand_inline_args
    from compiler.core.lexer import Lexer
    from compiler.core.parser import Parser
    from compiler.lowering.lower import lower_program
    from compiler.lowering.types import annotate

    program = Parser(Lexer(source).lex()).parse_program()
    program = expand_inline_args(program)
    module = lower_program(program)
    annotate(module)
    return lower_module(module)


def lower_program_ir(program: Any) -> Program:
    """Lower an already-parsed ``Program`` (the CLI's entry point)."""
    from compiler.analysis.interpolation import expand_inline_args
    from compiler.lowering.lower import lower_program
    from compiler.lowering.types import annotate

    program = expand_inline_args(program)
    module = lower_program(program)
    annotate(module)
    return lower_module(module)


def lower_module(module: irl.Module) -> Program:
    """Lower every top-level function of ``module``."""
    functions = module.functions()
    if not functions:
        raise BytecodeUnsupportedError("a module with no functions")
    out = Program()
    out.structs = {
        struct.name: tuple(field_name for field_name, _ty, _pub in struct.fields)
        for struct in module.structs()
    }
    out.enums = {
        enum.name: {
            variant: (len(payload) if payload else 0)
            for variant, payload in enum.variants
        }
        for enum in module.enums()
    }
    # Nested items (a `fn` inside a `fn`) reach the IR as SItem; a closure is
    # `EClosure`, so an SItem still means something this backend has no model
    # for. Refuse the module up front instead of at the call site.
    for fn in functions:
        for stmt in (fn.body.stmts if fn.body is not None else []):
            if isinstance(stmt, irl.SItem):
                raise BytecodeUnsupportedError(
                    "a nested item", where=f"fn {fn.name}()"
                )
    # Register every name *before* lowering a body: a call may name a function
    # declared further down the file.
    for fn in functions:
        out.functions[fn.name] = Function(
            name=fn.name, params=[param.name for param in fn.params]
        )
        out.entries.add(fn.name)
    for fn in functions:
        out.functions[fn.name] = _FnLowerer(
            out,
            name=fn.name,
            params=[(param.name, bool(param.mutable)) for param in fn.params],
            body=fn.body,
            ret=fn.ret.text if fn.ret is not None else "",
        ).lower()
    return out


class _FnLowerer:
    """One function's (or closure body's) lowering state."""

    def __init__(
        self,
        program: Program,
        *,
        name: str,
        params: list[tuple[str, bool]],
        body: irl.Node | None,
        ret: str = "",
        captures: list[UpvalueSpec] | None = None,
        capture_mutable: dict[str, bool] | None = None,
    ) -> None:
        self.program = program
        self.name = name
        self.params_in = params
        self.body = body
        self.ret = ret
        captures = list(captures or [])
        self.captures = captures
        #: name -> (upvalue index, by_ref, mutable)
        mutable = dict(capture_mutable or {})
        self.upvalue_of: dict[str, tuple[int, bool, bool]] = {
            spec.name: (index, spec.by_ref, mutable.get(spec.name, False))
            for index, spec in enumerate(captures)
        }
        self.code: list[Instr] = []
        # name -> (slot, mutable, boxed), one dict per lexical scope
        self.scopes: list[dict[str, tuple[int, bool, bool]]] = [{}]
        self.slot_count = 0
        self.boxed = captured_by_reference(body)
        self._closure_count = 0

    # -- driver ------------------------------------------------------------

    def lower(self) -> Function:
        if self.body is None:
            raise BytecodeUnsupportedError(
                "a function without a body", where=f"fn {self.name}()"
            )
        boxed_params: list[int] = []
        for name, mutable in self.params_in:
            slot, boxed = self._declare(name, mutable=mutable)
            if boxed:
                # The frame boxes the argument on entry (``Function.boxed_params``);
                # boxing in the prologue instead would work too, but then every
                # call pays for two extra instructions.
                boxed_params.append(slot)
        if isinstance(self.body, irl.Block):
            self.block(self.body, want_value=True)
        else:
            # A closure body may be a bare expression (`|x| x + 1`).
            self.expr(self.body)
        self.emit("RETURN")
        return Function(
            name=self.name,
            params=[name for name, _mutable in self.params_in],
            code=self.code,
            slot_count=self.slot_count,
            ret=self.ret,
            upvalues=self.captures,
            boxed_params=tuple(boxed_params),
        )

    # -- slots -------------------------------------------------------------

    def _declare(self, name: str, *, mutable: bool) -> tuple[int, bool]:
        slot = self.slot_count
        self.slot_count += 1
        boxed = name in self.boxed
        self.scopes[-1][name] = (slot, mutable, boxed)
        return slot, boxed

    def _lookup(self, name: str) -> tuple[int, bool, bool] | None:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    # -- emission ----------------------------------------------------------

    def emit(self, op: str, arg: Any = None, line: int = 0) -> int:
        self.code.append(Instr(op=op, arg=arg, line=line))
        return len(self.code) - 1

    def patch(self, index: int, target: int) -> None:
        self.code[index].arg = target

    # -- statements --------------------------------------------------------

    def block(self, block: irl.Block, *, want_value: bool) -> None:
        self.scopes.append({})
        for stmt in block.stmts:
            self.stmt(stmt)
        if block.tail is not None:
            self.expr(block.tail)
            if not want_value:
                self.emit("POP")
        elif want_value:
            self.emit("LOAD_CONST", None)
        self.scopes.pop()

    def stmt(self, stmt: irl.Stmt) -> None:
        if isinstance(stmt, irl.SLet):
            self.let(stmt)
            return
        if isinstance(stmt, irl.SExpr):
            self.expr(stmt.expr)
            self.emit("POP")
            return
        if isinstance(stmt, (irl.SDefer, irl.SErrDefer)):
            raise BytecodeUnsupportedError("defer", where=self._where(stmt))
        if isinstance(stmt, irl.SCatch):
            raise BytecodeUnsupportedError("catch block", where=self._where(stmt))
        if isinstance(stmt, (irl.SGuardBind, irl.SGuardCheck)):
            raise BytecodeUnsupportedError("let-else guard", where=self._where(stmt))
        if isinstance(stmt, irl.SItem):
            raise BytecodeUnsupportedError("a nested item", where=self._where(stmt))
        if isinstance(stmt, irl.SUnsupported):
            raise BytecodeUnsupportedError(
                "this statement", where=self._where(stmt)
            )
        raise BytecodeUnsupportedError(
            f"statement {type(stmt).__name__}", where=self._where(stmt)
        )

    def let(self, stmt: irl.SLet) -> None:
        if stmt.else_block is not None:
            raise BytecodeUnsupportedError("let-else", where=self._where(stmt))
        if stmt.value is None:
            raise BytecodeUnsupportedError(
                "a `let` without a value", where=self._where(stmt)
            )
        self.expr(stmt.value)
        pattern = stmt.pattern
        if isinstance(pattern, irl.PWild):
            self.emit("POP")
            return
        if not isinstance(pattern, irl.PIdent):
            raise BytecodeUnsupportedError(
                f"pattern {type(pattern).__name__} in `let`",
                where=self._where(stmt),
            )
        slot, boxed = self._declare(pattern.name, mutable=bool(stmt.mutable))
        if boxed:
            # A closure shares this variable, so the slot holds a cell from the
            # start: boxing later would leave already-built closures pointing at
            # the old, unshared value.
            self.emit("MAKE_CELL", line=stmt.loc.line)
        self.emit("STORE_SLOT", slot)
        self.emit("POP")

    # -- expressions -------------------------------------------------------

    def expr(self, expr: irl.Expr) -> None:
        self.reject_type(expr)
        kind = type(expr)
        if kind is irl.EInt:
            self.int_literal(expr)
            return
        if kind is irl.EBool:
            self.emit("LOAD_CONST", bool(expr.value), line=expr.loc.line)
            return
        if kind is irl.EStr:
            self.emit("LOAD_CONST", expr.value, line=expr.loc.line)
            return
        if kind is irl.EVar:
            self.var(expr)
            return
        if kind is irl.EPath:
            self.path(expr)
            return
        if kind is irl.EUnary:
            self.unary(expr)
            return
        if kind is irl.EBinary:
            self.binary(expr)
            return
        if kind is irl.EAssign:
            self.assign(expr)
            return
        if kind is irl.ECall:
            self.call(expr)
            return
        if kind is irl.EMethod:
            self.method_call(expr)
            return
        if kind is irl.EClosure:
            self.closure(expr)
            return
        if kind is irl.EField:
            self.expr(expr.receiver)
            self.emit("GET_FIELD", expr.name, line=expr.loc.line)
            return
        if kind is irl.EIf:
            self.if_expr(expr)
            return
        if kind is irl.EBlock:
            self.block(expr.body, want_value=True)
            return
        if kind is irl.EReturn:
            if expr.value is None:
                self.emit("LOAD_CONST", None, line=expr.loc.line)
            else:
                self.expr(expr.value)
            self.emit("RETURN", line=expr.loc.line)
            return
        if kind is irl.ESome:
            self.expr(expr.value)
            self.emit("ALLOC_ENUM", ("Option", "Some", 1), line=expr.loc.line)
            return
        if kind is irl.ENone:
            self.emit("ALLOC_ENUM", ("Option", "None", 0), line=expr.loc.line)
            return
        if kind is irl.EOk:
            self.expr(expr.value)
            self.emit("ALLOC_ENUM", ("Result", "Ok", 1), line=expr.loc.line)
            return
        if kind is irl.EErr:
            self.expr(expr.value)
            self.emit("ALLOC_ENUM", ("Result", "Err", 1), line=expr.loc.line)
            return
        if kind is irl.EStructInit:
            self.struct_init(expr)
            return
        what = _UNSUPPORTED_EXPR.get(kind)
        if what is None:
            what = f"expression {kind.__name__}"
        raise BytecodeUnsupportedError(what, where=self._where(expr))

    def reject_type(self, expr: irl.Expr) -> None:
        """Refuse a value type the backend does not model.

        The check sits in ``expr`` rather than at each literal because a narrow
        or float type usually enters through a *parameter* and reaches the code
        as a plain ``EVar``: ``fn f(a: i8) -> i8 { a }`` has no literal at all.
        Widths other than 64 wrap in every lane that declares them, and the VM
        leaves integers at Python precision, so the honest answer here is a
        clean refusal, not a quiet disagreement.
        """
        ty = expr.ty
        if ty is None:
            return
        if ty.kind in {"f32", "f64", "char"}:
            raise BytecodeUnsupportedError(
                f"float `{ty.kind}`", where=self._where(expr)
            )
        if ty.bits is not None and ty.bits != 64:
            raise BytecodeUnsupportedError(
                f"narrow integer `{ty.int_spelling}`", where=self._where(expr)
            )

    def int_literal(self, expr: irl.EInt) -> None:
        # `i64`/`usize`/`isize` stay arbitrary precision in the reference lane,
        # so a wide integer needs no truncation here; the narrow spellings were
        # already refused by :meth:`reject_type` before dispatch.
        self.emit("LOAD_CONST", int(expr.value), line=expr.loc.line)

    def var(self, expr: irl.EVar) -> None:
        binding = self._lookup(expr.name)
        if binding is not None:
            slot, _mutable, boxed = binding
            self.emit("LOAD_SLOT", slot, line=expr.loc.line)
            if boxed:
                self.emit("DEREF", line=expr.loc.line)
            return
        upvalue = self.upvalue_of.get(expr.name)
        if upvalue is not None:
            index, by_ref, _mutable = upvalue
            self.emit("LOAD_UPVALUE", index, line=expr.loc.line)
            if by_ref:
                self.emit("DEREF", line=expr.loc.line)
            return
        if expr.name in self.program.functions:
            # `apply(inc, 4)` / `let g = inc;` — a named function used as a value
            # is a closure with no captures, same as the reference lane.
            self.emit("MAKE_CLOSURE", (expr.name, ()), line=expr.loc.line)
            return
        raise BytecodeUnsupportedError(
            f"unbound name {expr.name!r}", where=self._where(expr)
        )

    def path(self, expr: irl.EPath) -> None:
        segments = list(expr.segments)
        if len(segments) == 2 and segments[0] in self.program.enums:
            variant = segments[1]
            arity = self.program.enums[segments[0]].get(variant)
            if arity is None:
                raise BytecodeUnsupportedError(
                    f"unknown variant {variant!r} of {segments[0]}",
                    where=self._where(expr),
                )
            if arity != 0:
                raise BytecodeUnsupportedError(
                    f"{segments[0]}::{variant} needs {arity} payload value(s)",
                    where=self._where(expr),
                )
            self.emit(
                "ALLOC_ENUM", (segments[0], variant, 0), line=expr.loc.line
            )
            return
        if len(segments) == 1 and segments[0] in self.program.functions:
            # `let g = inc;` — a named function as a value is a closure with no
            # captures, same as the reference lane.
            self.emit("MAKE_CLOSURE", (segments[0], ()), line=expr.loc.line)
            return
        raise BytecodeUnsupportedError(
            f"path {'::'.join(segments)}", where=self._where(expr)
        )

    def unary(self, expr: irl.EUnary) -> None:
        self.expr(expr.operand)
        if expr.op == "-":
            self.emit("NEG", line=expr.loc.line)
            return
        if expr.op == "!":
            self.emit("NOT", line=expr.loc.line)
            return
        raise BytecodeUnsupportedError(
            f"unary operator {expr.op!r}", where=self._where(expr)
        )

    def binary(self, expr: irl.EBinary) -> None:
        opname = expr.op
        if opname in {"&&", "||"}:
            self.logical(expr, opname)
            return
        if opname not in _BINOPS:
            raise BytecodeUnsupportedError(
                f"binary operator {opname!r}", where=self._where(expr)
            )
        self.expr(expr.left)
        self.expr(expr.right)
        self.emit("BIN", opname, line=expr.loc.line)

    def logical(self, expr: irl.EBinary, opname: str) -> None:
        """``&&`` / ``||`` short-circuit, as the reference lane does."""
        self.expr(expr.left)
        self.emit("DUP", line=expr.loc.line)
        jump = self.emit(
            "JUMP_IF_FALSE" if opname == "&&" else "JUMP_IF_TRUE", None,
            line=expr.loc.line,
        )
        self.emit("POP")
        self.expr(expr.right)
        self.patch(jump, len(self.code))

    def assign(self, expr: irl.EAssign) -> None:
        if not isinstance(expr.target, irl.EVar):
            raise BytecodeUnsupportedError(
                "assignment to anything but a local", where=self._where(expr)
            )
        name = expr.target.name
        binding = self._lookup(name)
        if binding is not None:
            slot, mutable, boxed = binding
            if not mutable:
                # The reference lane refuses this with E003; answering the same
                # way keeps "the VM ran it" from meaning the language accepts it.
                raise BytecodeCompileError(
                    f"cannot assign to immutable binding `{name}`; "
                    "declare it with `let mut`"
                )
            self.expr(expr.value)
            self.emit(
                "STORE_SLOT_BOXED" if boxed else "STORE_SLOT",
                slot,
                line=expr.loc.line,
            )
            return
        upvalue = self.upvalue_of.get(name)
        if upvalue is not None:
            index, by_ref, mutable = upvalue
            if not by_ref:
                raise BytecodeCompileError(
                    f"cannot assign to `{name}` inside a `move` closure: "
                    "the capture is a copy"
                )
            if not mutable:
                raise BytecodeCompileError(
                    f"cannot assign to immutable binding `{name}`; "
                    "declare it with `let mut`"
                )
            self.expr(expr.value)
            self.emit("STORE_UPVALUE", index, line=expr.loc.line)
            return
        raise BytecodeUnsupportedError(
            f"assignment to unbound name {name!r}", where=self._where(expr)
        )

    def call(self, expr: irl.ECall) -> None:
        callee = expr.callee
        args = list(expr.args)
        if isinstance(callee, irl.EPath):
            segments = list(callee.segments)
            if len(segments) == 2 and segments[0] in self.program.enums:
                ty, variant = segments
                arity = self.program.enums[ty].get(variant)
                if arity is None:
                    raise BytecodeUnsupportedError(
                        f"unknown variant {variant!r} of {ty}",
                        where=self._where(expr),
                    )
                if arity != len(args):
                    raise BytecodeUnsupportedError(
                        f"{ty}::{variant} takes {arity} payload value(s), "
                        f"the call passes {len(args)}",
                        where=self._where(expr),
                    )
                for arg in args:
                    self.expr(arg)
                self.emit("ALLOC_ENUM", (ty, variant, arity), line=expr.loc.line)
                return
            raise BytecodeUnsupportedError(
                f"call through path {'::'.join(segments)}",
                where=self._where(expr),
            )
        if isinstance(callee, irl.EVar) and self._is_value(callee.name):
            # A local (or captured) holding a closure: the callee is a value.
            self.expr(callee)
            for arg in args:
                self.expr(arg)
            self.emit("CALL_VALUE", len(args), line=expr.loc.line)
            return
        if isinstance(callee, irl.EVar):
            name = callee.name
            if name in {"print", "println"}:
                # The reference formats `print` arguments: placeholders, width
                # specs, named holes.  A single bare value is the part this
                # backend reproduces exactly; anything else is refused instead
                # of printed wrong.
                if len(args) != 1:
                    raise BytecodeUnsupportedError(
                        f"`{name}` with {len(args)} arguments (formatting)",
                        where=self._where(expr),
                    )
                self.expr(args[0])
                self.emit("CALL", (name, 1), line=expr.loc.line)
                return
            if name == "len":
                if len(args) != 1:
                    raise BytecodeUnsupportedError(
                        "`len` with more than one argument", where=self._where(expr)
                    )
                self.expr(args[0])
                self.emit("CALL", (name, 1), line=expr.loc.line)
                return
            if name in self.program.functions:
                for arg in args:
                    self.expr(arg)
                self.emit("CALL", (name, len(args)), line=expr.loc.line)
                return
            raise BytecodeUnsupportedError(
                f"call to {name!r}", where=self._where(expr)
            )
        if isinstance(
            callee, (irl.EField, irl.ECall, irl.EClosure, irl.EIf, irl.EBlock)
        ):
            # `(mk(1))(2)`, `b.factory()(3)`, `(|x| x)(4)`: the callee is an
            # expression producing a closure.
            self.expr(callee)
            for arg in args:
                self.expr(arg)
            self.emit("CALL_VALUE", len(args), line=expr.loc.line)
            return
        raise BytecodeUnsupportedError(
            f"call through {type(callee).__name__}", where=self._where(expr)
        )

    def method_call(self, expr: irl.EMethod) -> None:
        """``b.f(4)`` where ``f`` is a struct field holding a closure.

        A real method (``v.push(x)``) needs a receiver type this backend does not
        model, so it keeps the clean refusal.  A field is recognised by the
        receiver's declared struct type.
        """
        receiver_ty = expr.receiver.ty
        owner = receiver_ty.name if receiver_ty is not None else ""
        fields = self.program.structs.get(owner) if owner else None
        if fields is not None and expr.method in fields:
            self.expr(expr.receiver)
            self.emit("GET_FIELD", expr.method, line=expr.loc.line)
            for arg in expr.args:
                self.expr(arg)
            self.emit("CALL_VALUE", len(expr.args), line=expr.loc.line)
            return
        raise BytecodeUnsupportedError("method call", where=self._where(expr))

    def _is_value(self, name: str) -> bool:
        """True when ``name`` is a local or a captured variable, not a function."""
        return self._lookup(name) is not None or name in self.upvalue_of

    def closure(self, expr: irl.EClosure) -> None:
        """Build a function value and push its captures in spec order."""
        params = _closure_params(expr)
        bound = {name for name, _mut in params}
        self._closure_count += 1
        child_name = f"{self.name}$cl{self._closure_count}"
        specs: list[UpvalueSpec] = []
        mutable: dict[str, bool] = {}
        pushes: list[tuple[str, Any]] = []
        for name in sorted(free_names(expr.body, bound)):
            source = self._lookup(name)
            if source is not None:
                slot, source_mutable, boxed = source
                by_ref = not expr.move
                if by_ref and not boxed:
                    # The analysis pass boxes every by-reference capture; a miss
                    # here is a bug in this module, not in the program.
                    raise BytecodeCompileError(
                        f"internal: `{name}` captured by reference but not boxed"
                    )
                specs.append(UpvalueSpec(False, slot, by_ref, name))
                mutable[name] = source_mutable
                if by_ref:
                    pushes.append(("LOAD_SLOT", slot))
                else:
                    pushes.append(("LOAD_SLOT", slot))
                    if boxed:
                        pushes.append(("DEREF", None))
                continue
            upvalue = self.upvalue_of.get(name)
            if upvalue is not None:
                index, outer_by_ref, outer_mutable = upvalue
                by_ref = outer_by_ref and not expr.move
                specs.append(UpvalueSpec(True, index, by_ref, name))
                mutable[name] = outer_mutable
                pushes.append(("LOAD_UPVALUE", index))
                if outer_by_ref and not by_ref:
                    pushes.append(("DEREF", None))
                continue
            if name in self.program.functions:
                # A module-level function is reached by name, not captured.
                continue
            raise BytecodeUnsupportedError(
                f"unbound name {name!r} in a closure", where=self._where(expr)
            )

        child = _FnLowerer(
            self.program,
            name=child_name,
            params=params,
            body=expr.body,
            ret=expr.ret.text if expr.ret is not None else "",
            captures=specs,
            capture_mutable=mutable,
        )
        self.program.functions[child_name] = child.lower()

        for opname, arg in pushes:
            self.emit(opname, arg, line=expr.loc.line)
        self.emit(
            "MAKE_CLOSURE",
            (child_name, tuple(specs)),
            line=expr.loc.line,
        )

    def struct_init(self, expr: irl.EStructInit) -> None:
        if expr.rest is not None:
            raise BytecodeUnsupportedError(
                "struct update syntax", where=self._where(expr)
            )
        names = [name for name, _value in expr.fields]
        declared = self.program.structs.get(expr.path)
        if declared is None:
            raise BytecodeUnsupportedError(
                f"struct {expr.path!r}", where=self._where(expr)
            )
        missing = [name for name in declared if name not in names]
        if missing:
            raise BytecodeUnsupportedError(
                f"a partial {expr.path} literal (missing {', '.join(missing)})",
                where=self._where(expr),
            )
        for name, value in expr.fields:
            del name
            self.expr(value)
        self.emit(
            "ALLOC_STRUCT", (expr.path, tuple(names)), line=expr.loc.line
        )

    def if_expr(self, expr: irl.EIf) -> None:
        self.expr(expr.cond)
        to_else = self.emit("JUMP_IF_FALSE", None, line=expr.loc.line)
        self.branch_value(expr.then)
        to_end = self.emit("JUMP", None, line=expr.loc.line)
        self.patch(to_else, len(self.code))
        if expr.els is None:
            self.emit("LOAD_CONST", None, line=expr.loc.line)
        else:
            self.branch_value(expr.els)
        self.patch(to_end, len(self.code))

    def branch_value(self, node: irl.Node) -> None:
        if isinstance(node, irl.EBlock):
            self.block(node.body, want_value=True)
            return
        if isinstance(node, irl.Block):
            self.block(node, want_value=True)
            return
        self.expr(node)

    # -- diagnostics -------------------------------------------------------

    def _where(self, node: irl.Node) -> str:
        loc = getattr(node, "loc", None)
        if loc is None or not loc.line:
            return f"fn {self.name}()"
        return f"{self.name}():{loc.line}:{loc.col}"
