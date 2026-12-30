"""IR -> bytecode for phase 1 of the bytecode backend.

The input is the *shared* lowering IR (``compiler.lowering.ir``), the same tree
the python / c99 / zig lanes consume, so this backend sees types after the type
pass without re-deriving them.

The subset is exactly the phase-1 scope: ``i64``/``bool``/``String`` literals,
``let`` and assignment to locals, binary and unary operators, ``if``/``else``,
struct construction and field reads, enum / ``Option`` / ``Result``
construction, calls, and ``return``.  Every other node raises
:class:`BytecodeUnsupportedError` with the phase-1 message, so an unsupported
program fails at lower time and never half-runs.

What is deliberately absent: closures, ``defer``, ``yield``, loops, ``match``,
``?``, method calls, casts, host calls.  Each is a later phase; refusing them
by name is what keeps this commit reviewable.
"""

from __future__ import annotations

from typing import Any

from compiler.lowering import ir as irl

from .vm import (
    BytecodeCompileError,
    BytecodeUnsupportedError,
    Function,
    Instr,
    Program,
)

__all__ = ["lower_module", "lower_source", "lower_program_ir"]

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

#: Node kinds with no phase-1 lowering, and the name the error reports.
_UNSUPPORTED_EXPR: dict[type, str] = {
    irl.EMatch: "match",
    irl.EClosure: "closure",
    irl.EMethod: "method call",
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
    # Nested items (a `fn` inside a `fn`) reach the IR as SItem; phase 1 has no
    # closure, so refuse the whole module up front instead of at the call site:
    # the message then names the real cause.
    for fn in functions:
        for stmt in (fn.body.stmts if fn.body is not None else []):
            if isinstance(stmt, irl.SItem):
                raise BytecodeUnsupportedError(
                    "a nested item", where=f"fn {fn.name}()"
                )
    # Register every name *before* lowering a body: a call may name a function
    # declared further down the file, and `lower.py` decides between "call" and
    # "closure" by looking the name up in this table.
    for fn in functions:
        out.functions[fn.name] = Function(
            name=fn.name, params=[param.name for param in fn.params]
        )
    for fn in functions:
        out.functions[fn.name] = _FnLowerer(out, fn).lower()
    return out


class _FnLowerer:
    """One function's worth of lowering state: code, slots, scopes."""

    def __init__(self, program: Program, fn: irl.IFn) -> None:
        self.program = program
        self.fn = fn
        self.code: list[Instr] = []
        # name -> (slot, mutable), one dict per lexical scope
        self.scopes: list[dict[str, tuple[int, bool]]] = [{}]
        self.slot_count = 0

    # -- driver ------------------------------------------------------------

    def lower(self) -> Function:
        params = []
        for param in self.fn.params:
            self._declare(param.name, mutable=bool(param.mutable))
            params.append(param.name)
        body = self.fn.body
        if body is None:
            raise BytecodeUnsupportedError(
                "a function without a body", where=f"fn {self.fn.name}()"
            )
        self.block(body, want_value=True)
        self.emit("RETURN")
        ret = self.fn.ret.text if self.fn.ret is not None else ""
        return Function(
            name=self.fn.name,
            params=params,
            code=self.code,
            slot_count=self.slot_count,
            ret=ret,
        )

    # -- slots -------------------------------------------------------------

    def _declare(self, name: str, *, mutable: bool) -> int:
        slot = self.slot_count
        self.slot_count += 1
        self.scopes[-1][name] = (slot, mutable)
        return slot

    def _lookup(self, name: str) -> tuple[int, bool] | None:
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
        slot = self._declare(pattern.name, mutable=bool(stmt.mutable))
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
        """Refuse a value type phase 1 does not model.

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
        slot = binding[0] if binding is not None else None
        if binding is None:
            if expr.name in self.program.functions:
                raise BytecodeUnsupportedError(
                    "a function used as a value (closure)", where=self._where(expr)
                )
            raise BytecodeUnsupportedError(
                f"unbound name {expr.name!r}", where=self._where(expr)
            )
        self.emit("LOAD_SLOT", slot, line=expr.loc.line)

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
            raise BytecodeUnsupportedError(
                "a function used as a value (closure)", where=self._where(expr)
            )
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
        binding = self._lookup(expr.target.name)
        if binding is None:
            raise BytecodeUnsupportedError(
                f"assignment to unbound name {expr.target.name!r}",
                where=self._where(expr),
            )
        slot, mutable = binding
        if not mutable:
            # The reference lane refuses this with E003; answering the same way
            # keeps "the VM ran it" from meaning "the language accepts it".
            raise BytecodeCompileError(
                f"cannot assign to immutable binding `{expr.target.name}`; "
                "declare it with `let mut`"
            )
        self.expr(expr.value)
        self.emit("STORE_SLOT", slot, line=expr.loc.line)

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
        if not isinstance(callee, irl.EVar):
            raise BytecodeUnsupportedError(
                f"call through {type(callee).__name__}", where=self._where(expr)
            )
        name = callee.name
        if name in {"print", "println"}:
            # The reference formats `print` arguments: placeholders, width
            # specs, named holes.  A single bare value is the part phase 1 can
            # reproduce exactly; anything else is refused instead of printed
            # wrong.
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
            return f"fn {self.fn.name}()"
        return f"{self.fn.name}():{loc.line}:{loc.col}"
