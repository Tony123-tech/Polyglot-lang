"""Static type checker for the polyglot AST.

Runs before IR generation so that a program which cannot be lowered cleanly is
rejected with a language-level message instead of an LLVM verifier dump.

The language has exactly two kinds of type: `i64`, and a struct declared with
`struct`. Structs are passed and assigned by value; struct return values are
not supported yet.

Every diagnostic carries the `line:col` of the node that caused it, so the
message can be read next to the source.
"""

from __future__ import annotations

from ast_nodes import (
    Assign,
    BinOp,
    Call,
    Expr,
    FieldAccess,
    FieldAssign,
    FnDef,
    If,
    IntLit,
    Let,
    Program,
    Return,
    StructDef,
    StructInit,
    Var,
    While,
)
from errors import SemanticError

INT = "i64"


class TypeChecker:
    """Walks the program once and rejects type errors."""

    def __init__(self) -> None:
        self.structs: dict[str, dict[str, str]] = {}
        self.fns: dict[str, tuple[list[str], str]] = {}
        self.fn_nodes: dict[str, FnDef] = {}
        self.scopes: list[dict[str, str]] = []
        self.ret_type: str = INT

    # ------------------------------------------------------------------
    # diagnostics
    # ------------------------------------------------------------------
    @staticmethod
    def err(message: str, node=None) -> SemanticError:
        """Build a SemanticError pointing at the node being checked."""
        return SemanticError(
            message,
            getattr(node, "line", 0),
            getattr(node, "col", 0),
        )

    # ------------------------------------------------------------------
    # entry point
    # ------------------------------------------------------------------
    def check(self, program: Program) -> None:
        self.collect_structs(program.structs)
        self.collect_functions(program.functions)
        self.check_entry_point()

        for fn in program.functions:
            self.check_fn(fn)

    # ------------------------------------------------------------------
    # declarations
    # ------------------------------------------------------------------
    def collect_structs(self, structs: list[StructDef]) -> None:
        # Two passes so a field may name a struct declared further down.
        for struct in structs:
            if struct.name in self.structs:
                raise self.err(f"duplicate struct '{struct.name}'", struct)
            self.structs[struct.name] = {}

        for struct in structs:
            layout: dict[str, str] = {}
            for field_name, field_type in struct.fields:
                if field_name in layout:
                    raise self.err(
                        f"duplicate field '{field_name}' in struct "
                        f"'{struct.name}'",
                        struct,
                    )
                if not (field_type == INT or self.is_struct(field_type)):
                    raise self.err(
                        f"unknown type '{field_type}' in field "
                        f"'{field_name}' of struct '{struct.name}'",
                        struct,
                    )
                layout[field_name] = field_type
            self.structs[struct.name] = layout

    def collect_functions(self, fns: list[FnDef]) -> None:
        for fn in fns:
            if fn.name in self.fns:
                raise self.err(f"duplicate function '{fn.name}'", fn)
            self.require_known_type(
                fn.ret_type,
                allowed=self.structs.keys() | {INT},
                where=f"return type of '{fn.name}'",
                node=fn,
            )
            if self.is_struct(fn.ret_type):
                raise self.err(
                    f"'{fn.name}' returns struct '{fn.ret_type}'; "
                    f"struct return values are not supported yet",
                    fn,
                )
            params: list[str] = []
            seen: set[str] = set()
            for pname, ptype in fn.params:
                if pname in seen:
                    raise self.err(
                        f"duplicate parameter '{pname}' in '{fn.name}'", fn)
                seen.add(pname)
                self.require_known_type(
                    ptype,
                    allowed=self.structs.keys() | {INT},
                    where=f"parameter '{pname}' of '{fn.name}'",
                    node=fn,
                )
                params.append(ptype)
            self.fns[fn.name] = (params, fn.ret_type)
            self.fn_nodes[fn.name] = fn

    def check_entry_point(self) -> None:
        if "main" not in self.fns:
            raise self.err("no 'main' function; the program has no entry")
        node = self.fn_nodes.get("main")
        params, ret = self.fns["main"]
        if params:
            raise self.err("'main' must not take parameters", node)
        if ret != INT:
            raise self.err(f"'main' must return i64, not '{ret}'", node)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def is_struct(self, type_name: str) -> bool:
        return type_name in self.structs

    def require_known_type(self, type_name: str, allowed, where: str,
                           node=None) -> None:
        if type_name not in allowed:
            raise self.err(f"unknown type '{type_name}' in {where}", node)

    def push_scope(self) -> None:
        self.scopes.append({})

    def pop_scope(self) -> None:
        self.scopes.pop()

    def declare(self, name: str, type_name: str) -> None:
        self.scopes[-1][name] = type_name

    def lookup(self, name: str, node=None) -> str:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        raise self.err(f"undeclared variable '{name}'", node)

    def field_type(self, struct_name: str, field_name: str, node=None) -> str:
        layout = self.structs.get(struct_name)
        if layout is None:
            raise self.err(f"unknown struct '{struct_name}'", node)
        if field_name not in layout:
            raise self.err(
                f"struct '{struct_name}' has no field '{field_name}'", node)
        return layout[field_name]

    # ------------------------------------------------------------------
    # functions and blocks
    # ------------------------------------------------------------------
    def check_fn(self, fn: FnDef) -> None:
        self.scopes = [{}]
        self.ret_type = fn.ret_type
        for pname, ptype in fn.params:
            self.declare(pname, ptype)
        self.check_block(fn.body, new_scope=False)

    def check_block(self, stmts: list, new_scope: bool = True) -> None:
        if new_scope:
            self.push_scope()
        for stmt in stmts:
            self.check_stmt(stmt)
        if new_scope:
            self.pop_scope()

    # ------------------------------------------------------------------
    # statements
    # ------------------------------------------------------------------
    def check_stmt(self, stmt) -> None:
        if isinstance(stmt, Let):
            self.require_known_type(
                stmt.type_name,
                allowed=self.structs.keys() | {INT},
                where=f"let '{stmt.name}'",
                node=stmt,
            )
            actual = self.expr_type(stmt.init)
            if actual != stmt.type_name:
                raise self.err(
                    f"let '{stmt.name}': declared '{stmt.type_name}' "
                    f"but initialised with '{actual}'",
                    stmt,
                )
            self.declare(stmt.name, stmt.type_name)

        elif isinstance(stmt, Assign):
            declared = self.lookup(stmt.name, stmt)
            actual = self.expr_type(stmt.value)
            if actual != declared:
                raise self.err(
                    f"assign to '{stmt.name}': expected '{declared}', "
                    f"got '{actual}'",
                    stmt,
                )

        elif isinstance(stmt, FieldAssign):
            base = self.lookup(stmt.var_name, stmt)
            if not self.is_struct(base):
                raise self.err(
                    f"'{stmt.var_name}' is of type '{base}', not a struct; "
                    f"cannot assign field '{stmt.field_name}'",
                    stmt,
                )
            expected = self.field_type(base, stmt.field_name, stmt)
            actual = self.expr_type(stmt.value)
            if actual != expected:
                raise self.err(
                    f"assign to '{stmt.var_name}.{stmt.field_name}': "
                    f"expected '{expected}', got '{actual}'",
                    stmt,
                )

        elif isinstance(stmt, Return):
            actual = self.expr_type(stmt.expr)
            if actual != self.ret_type:
                raise self.err(
                    f"return: expected '{self.ret_type}', got '{actual}'",
                    stmt,
                )

        elif isinstance(stmt, If):
            self.check_condition(stmt.cond, "if")
            self.check_block(stmt.then_body)
            if stmt.else_body is not None:
                self.check_block(stmt.else_body)

        elif isinstance(stmt, While):
            self.check_condition(stmt.cond, "while")
            self.check_block(stmt.body)

        else:
            raise self.err(f"statement {type(stmt).__name__}", stmt)

    def check_condition(self, cond: Expr, where: str) -> None:
        actual = self.expr_type(cond)
        if actual != INT:
            raise self.err(
                f"{where} condition: expected 'i64', got '{actual}'", cond)

    # ------------------------------------------------------------------
    # expressions
    # ------------------------------------------------------------------
    def expr_type(self, expr: Expr) -> str:
        if isinstance(expr, IntLit):
            return INT

        if isinstance(expr, Var):
            return self.lookup(expr.name, expr)

        if isinstance(expr, BinOp):
            left = self.expr_type(expr.left)
            right = self.expr_type(expr.right)
            for side, ty in (("left", left), ("right", right)):
                if ty != INT:
                    raise self.err(
                        f"operator '{expr.op}': {side} operand is '{ty}', "
                        f"expected 'i64'",
                        expr,
                    )
            if expr.op == "/" and isinstance(expr.right, IntLit) \
                    and expr.right.value == 0:
                raise self.err("division by a literal zero", expr)
            return INT

        if isinstance(expr, Call):
            if expr.callee not in self.fns:
                raise self.err(
                    f"call to undefined function '{expr.callee}'", expr)
            params, ret = self.fns[expr.callee]
            if len(expr.args) != len(params):
                raise self.err(
                    f"'{expr.callee}' expects {len(params)} argument(s), "
                    f"got {len(expr.args)}",
                    expr,
                )
            for index, (arg, want) in enumerate(zip(expr.args, params), 1):
                got = self.expr_type(arg)
                if got != want:
                    raise self.err(
                        f"argument {index} of '{expr.callee}': "
                        f"expected '{want}', got '{got}'",
                        expr,
                    )
            return ret

        if isinstance(expr, StructInit):
            layout = self.structs.get(expr.struct_name)
            if layout is None:
                raise self.err(
                    f"unknown struct '{expr.struct_name}'", expr)
            provided: dict[str, str] = {}
            for field_name, value in expr.fields:
                if field_name in provided:
                    raise self.err(
                        f"field '{field_name}' initialised twice in "
                        f"'{expr.struct_name}'",
                        expr,
                    )
                want = self.field_type(expr.struct_name, field_name, expr)
                got = self.expr_type(value)
                if got != want:
                    raise self.err(
                        f"field '{field_name}' of '{expr.struct_name}': "
                        f"expected '{want}', got '{got}'",
                        expr,
                    )
                provided[field_name] = got
            missing = [name for name in layout if name not in provided]
            if missing:
                raise self.err(
                    f"'{expr.struct_name}' is missing field(s): "
                    + ", ".join(missing),
                    expr,
                )
            return expr.struct_name

        if isinstance(expr, FieldAccess):
            base = self.expr_type(expr.target)
            if not self.is_struct(base):
                raise self.err(
                    f"cannot read field '{expr.field}' from type '{base}'",
                    expr,
                )
            return self.field_type(base, expr.field, expr)

        raise self.err(f"expression {type(expr).__name__}", expr)
