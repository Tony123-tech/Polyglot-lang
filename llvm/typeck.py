"""Static type checker for the polyglot AST.

Runs before IR generation so that a program which cannot be lowered cleanly is
rejected with a language-level message instead of an LLVM verifier dump.

The language has exactly two kinds of type: `i64`, and a struct declared with
`struct`. Structs are passed and assigned by value; struct return values are
not supported yet.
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
        self.scopes: list[dict[str, str]] = []
        self.ret_type: str = INT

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
                raise SemanticError(f"duplicate struct '{struct.name}'")
            self.structs[struct.name] = {}

        for struct in structs:
            layout: dict[str, str] = {}
            for field_name, field_type in struct.fields:
                if field_name in layout:
                    raise SemanticError(
                        f"duplicate field '{field_name}' in struct "
                        f"'{struct.name}'"
                    )
                if not (field_type == INT or self.is_struct(field_type)):
                    raise SemanticError(
                        f"unknown type '{field_type}' in field "
                        f"'{field_name}' of struct '{struct.name}'"
                    )
                layout[field_name] = field_type
            self.structs[struct.name] = layout

    def collect_functions(self, fns: list[FnDef]) -> None:
        for fn in fns:
            if fn.name in self.fns:
                raise SemanticError(f"duplicate function '{fn.name}'")
            self.require_known_type(
                fn.ret_type,
                allowed=self.structs.keys() | {INT},
                where=f"return type of '{fn.name}'",
            )
            if self.is_struct(fn.ret_type):
                raise SemanticError(
                    f"'{fn.name}' returns struct '{fn.ret_type}'; "
                    f"struct return values are not supported yet"
                )
            params: list[str] = []
            seen: set[str] = set()
            for pname, ptype in fn.params:
                if pname in seen:
                    raise SemanticError(
                        f"duplicate parameter '{pname}' in '{fn.name}'")
                seen.add(pname)
                self.require_known_type(
                    ptype,
                    allowed=self.structs.keys() | {INT},
                    where=f"parameter '{pname}' of '{fn.name}'",
                )
                params.append(ptype)
            self.fns[fn.name] = (params, fn.ret_type)

    def check_entry_point(self) -> None:
        if "main" not in self.fns:
            raise SemanticError("no 'main' function; the program has no entry")
        params, ret = self.fns["main"]
        if params:
            raise SemanticError("'main' must not take parameters")
        if ret != INT:
            raise SemanticError(f"'main' must return i64, not '{ret}'")

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def is_struct(self, type_name: str) -> bool:
        return type_name in self.structs

    @staticmethod
    def require_known_type(type_name: str, allowed, where: str) -> None:
        if type_name not in allowed:
            raise SemanticError(f"unknown type '{type_name}' in {where}")

    def push_scope(self) -> None:
        self.scopes.append({})

    def pop_scope(self) -> None:
        self.scopes.pop()

    def declare(self, name: str, type_name: str) -> None:
        self.scopes[-1][name] = type_name

    def lookup(self, name: str) -> str:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        raise SemanticError(f"undeclared variable '{name}'")

    def field_type(self, struct_name: str, field_name: str) -> str:
        layout = self.structs.get(struct_name)
        if layout is None:
            raise SemanticError(f"unknown struct '{struct_name}'")
        if field_name not in layout:
            raise SemanticError(
                f"struct '{struct_name}' has no field '{field_name}'")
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
            )
            actual = self.expr_type(stmt.init)
            if actual != stmt.type_name:
                raise SemanticError(
                    f"let '{stmt.name}': declared '{stmt.type_name}' "
                    f"but initialised with '{actual}'"
                )
            self.declare(stmt.name, stmt.type_name)

        elif isinstance(stmt, Assign):
            declared = self.lookup(stmt.name)
            actual = self.expr_type(stmt.value)
            if actual != declared:
                raise SemanticError(
                    f"assign to '{stmt.name}': expected '{declared}', "
                    f"got '{actual}'"
                )

        elif isinstance(stmt, FieldAssign):
            base = self.lookup(stmt.var_name)
            if not self.is_struct(base):
                raise SemanticError(
                    f"'{stmt.var_name}' is of type '{base}', not a struct; "
                    f"cannot assign field '{stmt.field_name}'"
                )
            expected = self.field_type(base, stmt.field_name)
            actual = self.expr_type(stmt.value)
            if actual != expected:
                raise SemanticError(
                    f"assign to '{stmt.var_name}.{stmt.field_name}': "
                    f"expected '{expected}', got '{actual}'"
                )

        elif isinstance(stmt, Return):
            actual = self.expr_type(stmt.expr)
            if actual != self.ret_type:
                raise SemanticError(
                    f"return: expected '{self.ret_type}', got '{actual}'"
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
            raise SemanticError(f"statement {type(stmt).__name__}")

    def check_condition(self, cond: Expr, where: str) -> None:
        actual = self.expr_type(cond)
        if actual != INT:
            raise SemanticError(
                f"{where} condition: expected 'i64', got '{actual}'")

    # ------------------------------------------------------------------
    # expressions
    # ------------------------------------------------------------------
    def expr_type(self, expr: Expr) -> str:
        if isinstance(expr, IntLit):
            return INT

        if isinstance(expr, Var):
            return self.lookup(expr.name)

        if isinstance(expr, BinOp):
            left = self.expr_type(expr.left)
            right = self.expr_type(expr.right)
            for side, ty in (("left", left), ("right", right)):
                if ty != INT:
                    raise SemanticError(
                        f"operator '{expr.op}': {side} operand is '{ty}', "
                        f"expected 'i64'"
                    )
            if expr.op == "/" and isinstance(expr.right, IntLit) \
                    and expr.right.value == 0:
                raise SemanticError("division by a literal zero")
            return INT

        if isinstance(expr, Call):
            if expr.callee not in self.fns:
                raise SemanticError(
                    f"call to undefined function '{expr.callee}'")
            params, ret = self.fns[expr.callee]
            if len(expr.args) != len(params):
                raise SemanticError(
                    f"'{expr.callee}' expects {len(params)} argument(s), "
                    f"got {len(expr.args)}"
                )
            for index, (arg, want) in enumerate(zip(expr.args, params), 1):
                got = self.expr_type(arg)
                if got != want:
                    raise SemanticError(
                        f"argument {index} of '{expr.callee}': "
                        f"expected '{want}', got '{got}'"
                    )
            return ret

        if isinstance(expr, StructInit):
            layout = self.structs.get(expr.struct_name)
            if layout is None:
                raise SemanticError(f"unknown struct '{expr.struct_name}'")
            provided: dict[str, str] = {}
            for field_name, value in expr.fields:
                if field_name in provided:
                    raise SemanticError(
                        f"field '{field_name}' initialised twice in "
                        f"'{expr.struct_name}'"
                    )
                want = self.field_type(expr.struct_name, field_name)
                got = self.expr_type(value)
                if got != want:
                    raise SemanticError(
                        f"field '{field_name}' of '{expr.struct_name}': "
                        f"expected '{want}', got '{got}'"
                    )
                provided[field_name] = got
            missing = [name for name in layout if name not in provided]
            if missing:
                raise SemanticError(
                    f"'{expr.struct_name}' is missing field(s): "
                    + ", ".join(missing)
                )
            return expr.struct_name

        if isinstance(expr, FieldAccess):
            base = self.expr_type(expr.target)
            if not self.is_struct(base):
                raise SemanticError(
                    f"cannot read field '{expr.field}' from type '{base}'")
            return self.field_type(base, expr.field)

        raise SemanticError(f"expression {type(expr).__name__}")
