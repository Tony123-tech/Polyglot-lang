from __future__ import annotations

from dataclasses import dataclass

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

ARITH_OPS = {"+": "add", "-": "sub", "*": "mul", "/": "sdiv"}
CMP_OPS = {"==": "eq", "!=": "ne", "<": "slt", "<=": "sle", ">": "sgt", ">=": "sge"}


@dataclass
class IRGen:
    """Textual LLVM IR generator for the polyglot AST.

    Two rules keep the emitted module valid:

    * Every local lives in a scope stack, so a `let` inside a block disappears
      when the block ends and may shadow an outer name without clobbering it.
    * Every `alloca` is hoisted to the function's entry block. LLVM requires a
      static allocation to dominate all of its uses, which a block-local alloca
      would not do once control flow merges.
    """

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.value_counter: int = 0
        self.label_counter: int = 0
        # struct name -> ordered list of (field name, declared type)
        self.struct_defs: dict[str, list[tuple[str, str]]] = {}
        # function name -> ([param types], return type)
        self.fn_sigs: dict[str, tuple[list[str], str]] = {}
        # scope stack: innermost scope last, each maps name -> (slot, type)
        self.scopes: list[dict[str, tuple[str, str]]] = []
        # allocation lines waiting to be placed in the entry block
        self.entry: list[str] = []
        # whether the current basic block already has a terminator
        self.terminated: bool = False

    # ------------------------------------------------------------------
    # naming helpers
    # ------------------------------------------------------------------
    def fresh(self) -> str:
        """Return a new SSA value name, unique inside the current function."""
        self.value_counter += 1
        return f"%v{self.value_counter}"

    def fresh_label(self, prefix: str) -> str:
        """Return a new basic-block label, unique inside the current function."""
        self.label_counter += 1
        return f"{prefix}{self.label_counter}"

    def emit(self, text: str, terminates: bool = False) -> None:
        """Append one body line; optionally mark the block as terminated."""
        self.lines.append(text)
        if terminates:
            self.terminated = True

    def alloca(self, ty: str) -> str:
        """Reserve a stack slot and queue its alloca for the entry block."""
        ptr = self.fresh()
        self.entry.append(f"  {ptr} = alloca {ty}")
        return ptr

    # ------------------------------------------------------------------
    # scopes
    # ------------------------------------------------------------------
    def push_scope(self) -> None:
        self.scopes.append({})

    def pop_scope(self) -> None:
        self.scopes.pop()

    @staticmethod
    def err(message: str, node=None) -> SemanticError:
        """Build a SemanticError pointing at the node being lowered."""
        return SemanticError(
            message,
            getattr(node, "line", 0),
            getattr(node, "col", 0),
        )

    def declare(self, name: str, slot: str, type_name: str) -> None:
        """Bind a name in the innermost scope, shadowing outer bindings."""
        self.scopes[-1][name] = (slot, type_name)

    def lookup(self, expr: Var) -> tuple[str, str]:
        """Resolve a variable through the scope stack."""
        for scope in reversed(self.scopes):
            if expr.name in scope:
                return scope[expr.name]
        raise self.err(f"undeclared variable '{expr.name}'", expr)

    # ------------------------------------------------------------------
    # type helpers
    # ------------------------------------------------------------------
    def is_struct(self, type_name: str) -> bool:
        return type_name in self.struct_defs

    def llvm_type(self, type_name: str) -> str:
        """Map a source type name to its LLVM spelling."""
        if self.is_struct(type_name):
            return f"%{type_name}"
        return "i64"

    def define_struct(self, struct: StructDef) -> None:
        """Register a struct layout and emit its LLVM type definition."""
        self.struct_defs[struct.name] = list(struct.fields)
        fields = ", ".join(self.llvm_type(t) for _, t in struct.fields)
        self.emit(f"%{struct.name} = type {{ {fields} }}")

    def field_index(self, struct_name: str, field_name: str,
                    node=None) -> int:
        for idx, (name, _) in enumerate(self.struct_defs[struct_name]):
            if name == field_name:
                return idx
        raise self.err(
            f"struct {struct_name} has no field '{field_name}'", node)

    def type_of(self, expr: Expr) -> str:
        """Best-effort static type of an expression."""
        if isinstance(expr, Var):
            return self.lookup(expr)[1]
        if isinstance(expr, StructInit):
            return expr.struct_name
        if isinstance(expr, FieldAccess):
            base = self.type_of(expr.target)
            for name, ty in self.struct_defs[base]:
                if name == expr.field:
                    return ty
            raise self.err(
                f"struct {base} has no field '{expr.field}'", expr)
        return "i64"

    # ------------------------------------------------------------------
    # addressing (lvalues)
    # ------------------------------------------------------------------
    def addr_of(self, expr: Expr) -> str:
        """Return an LLVM pointer to the storage of an lvalue expression."""
        if isinstance(expr, Var):
            return self.lookup(expr)[0]
        if isinstance(expr, FieldAccess):
            base_ptr = self.addr_of(expr.target)
            base_ty = self.type_of(expr.target)
            idx = self.field_index(base_ty, expr.field, expr)
            ptr = self.fresh()
            self.emit(
                f"  {ptr} = getelementptr inbounds %{base_ty}, ptr {base_ptr}, "
                f"i32 0, i32 {idx}"
            )
            return ptr
        raise self.err(
            f"expression is not addressable: {type(expr).__name__}", expr)

    # ------------------------------------------------------------------
    # expressions
    # ------------------------------------------------------------------
    def gen_expr(self, expr: Expr) -> str:
        """Emit IR for an expression and return the value name / literal."""
        if isinstance(expr, IntLit):
            return str(expr.value)

        if isinstance(expr, Var):
            slot, ty = self.lookup(expr)
            if self.is_struct(ty):
                # aggregate values travel as their pointer
                return slot
            out = self.fresh()
            self.emit(f"  {out} = load i64, ptr {slot}")
            return out

        if isinstance(expr, FieldAccess):
            ty = self.type_of(expr)
            ptr = self.addr_of(expr)
            if self.is_struct(ty):
                return ptr
            out = self.fresh()
            self.emit(f"  {out} = load i64, ptr {ptr}")
            return out

        if isinstance(expr, BinOp):
            lhs = self.gen_expr(expr.left)
            rhs = self.gen_expr(expr.right)
            if expr.op in CMP_OPS:
                raw = self.fresh()
                self.emit(f"  {raw} = icmp {CMP_OPS[expr.op]} i64 {lhs}, {rhs}")
                out = self.fresh()
                self.emit(f"  {out} = zext i1 {raw} to i64")
                return out
            if expr.op in ARITH_OPS:
                out = self.fresh()
                self.emit(f"  {out} = {ARITH_OPS[expr.op]} i64 {lhs}, {rhs}")
                return out
            raise self.err(f"unsupported operator '{expr.op}'", expr)

        if isinstance(expr, StructInit):
            # build the aggregate where it is written; only the slot is hoisted
            sty = f"%{expr.struct_name}"
            ptr = self.alloca(sty)
            for fname, fexpr in expr.fields:
                idx = self.field_index(expr.struct_name, fname)
                fty = self.struct_defs[expr.struct_name][idx][1]
                val = self.gen_expr(fexpr)
                if self.is_struct(fty):
                    # aggregates are represented by their address; store the value
                    loaded = self.fresh()
                    self.emit(f"  {loaded} = load %{fty}, ptr {val}")
                    val = loaded
                fptr = self.fresh()
                self.emit(
                    f"  {fptr} = getelementptr inbounds {sty}, ptr {ptr}, "
                    f"i32 0, i32 {idx}"
                )
                self.emit(f"  store {self.llvm_type(fty)} {val}, ptr {fptr}")
            return ptr

        if isinstance(expr, Call):
            if expr.callee not in self.fn_sigs:
                raise self.err(
                    f"call to undefined function '{expr.callee}'", expr)
            param_tys, ret_ty = self.fn_sigs[expr.callee]
            if len(expr.args) != len(param_tys):
                raise self.err(
                    f"'{expr.callee}' expects {len(param_tys)} argument(s), "
                    f"got {len(expr.args)}",
                    expr,
                )
            args: list[str] = []
            for want, arg in zip(param_tys, expr.args):
                val = self.gen_expr(arg)
                if self.is_struct(want):
                    loaded = self.fresh()
                    self.emit(f"  {loaded} = load %{want}, ptr {val}")
                    args.append(f"%{want} {loaded}")
                else:
                    args.append(f"i64 {val}")
            out = self.fresh()
            self.emit(
                f"  {out} = call {self.llvm_type(ret_ty)} @{expr.callee}"
                f"({', '.join(args)})"
            )
            return out

        raise self.err(f"expression {type(expr).__name__}", expr)

    def gen_cond(self, expr: Expr) -> str:
        """Evaluate an expression and reduce it to an i1 for branching."""
        val = self.gen_expr(expr)
        out = self.fresh()
        self.emit(f"  {out} = icmp ne i64 {val}, 0")
        return out

    # ------------------------------------------------------------------
    # statements
    # ------------------------------------------------------------------
    def gen_block(self, stmts: list) -> None:
        """Emit statements in a fresh scope, stopping once the block ends."""
        self.push_scope()
        for stmt in stmts:
            if self.terminated:
                break
            self.gen_stmt(stmt)
        self.pop_scope()

    def gen_stmt(self, stmt) -> None:
        if isinstance(stmt, Let):
            declared = stmt.type_name
            if isinstance(stmt.init, StructInit) and not self.is_struct(declared):
                declared = stmt.init.struct_name
            if self.is_struct(declared):
                # the aggregate already lives on the stack, reuse its address
                slot = self.gen_expr(stmt.init)
                self.declare(stmt.name, slot, declared)
                return
            val = self.gen_expr(stmt.init)
            slot = self.alloca("i64")
            self.emit(f"  store i64 {val}, ptr {slot}")
            self.declare(stmt.name, slot, "i64")

        elif isinstance(stmt, Assign):
            slot, ty = self.lookup(Var(stmt.name))
            val = self.gen_expr(stmt.value)
            if self.is_struct(ty):
                loaded = self.fresh()
                self.emit(f"  {loaded} = load %{ty}, ptr {val}")
                self.emit(f"  store %{ty} {loaded}, ptr {slot}")
            else:
                self.emit(f"  store i64 {val}, ptr {slot}")

        elif isinstance(stmt, FieldAssign):
            slot, base_ty = self.lookup(Var(stmt.var_name))
            if not self.is_struct(base_ty):
                raise self.err(
                    f"'{stmt.var_name}' is not a struct, cannot assign a field",
                    stmt,
                )
            idx = self.field_index(base_ty, stmt.field_name, stmt)
            fty = self.struct_defs[base_ty][idx][1]
            fptr = self.fresh()
            self.emit(
                f"  {fptr} = getelementptr inbounds %{base_ty}, "
                f"ptr {slot}, i32 0, i32 {idx}"
            )
            val = self.gen_expr(stmt.value)
            if self.is_struct(fty):
                loaded = self.fresh()
                self.emit(f"  {loaded} = load %{fty}, ptr {val}")
                val = loaded
            self.emit(f"  store {self.llvm_type(fty)} {val}, ptr {fptr}")

        elif isinstance(stmt, Return):
            val = self.gen_expr(stmt.expr)
            self.emit(f"  ret i64 {val}", terminates=True)

        elif isinstance(stmt, If):
            cond = self.gen_cond(stmt.cond)
            then_lbl = self.fresh_label("then")
            else_lbl = self.fresh_label("else")
            merge_lbl = self.fresh_label("merge")
            self.emit(
                f"  br i1 {cond}, label %{then_lbl}, label %{else_lbl}",
                terminates=True,
            )

            self.emit(f"{then_lbl}:")
            self.terminated = False
            self.gen_block(stmt.then_body)
            then_falls = not self.terminated
            if then_falls:
                self.emit(f"  br label %{merge_lbl}", terminates=True)

            self.emit(f"{else_lbl}:")
            self.terminated = False
            self.gen_block(stmt.else_body or [])
            else_falls = not self.terminated
            if else_falls:
                self.emit(f"  br label %{merge_lbl}", terminates=True)

            self.emit(f"{merge_lbl}:")
            self.terminated = False
            if not then_falls and not else_falls:
                # no path reaches the merge block; close it for the verifier
                self.emit("  unreachable", terminates=True)

        elif isinstance(stmt, While):
            cond_lbl = self.fresh_label("while.cond")
            body_lbl = self.fresh_label("while.body")
            exit_lbl = self.fresh_label("while.end")
            self.emit(f"  br label %{cond_lbl}", terminates=True)

            self.emit(f"{cond_lbl}:")
            self.terminated = False
            cond = self.gen_cond(stmt.cond)
            self.emit(
                f"  br i1 {cond}, label %{body_lbl}, label %{exit_lbl}",
                terminates=True,
            )

            self.emit(f"{body_lbl}:")
            self.terminated = False
            self.gen_block(stmt.body)
            if not self.terminated:
                self.emit(f"  br label %{cond_lbl}", terminates=True)

            self.emit(f"{exit_lbl}:")
            self.terminated = False

        else:
            raise self.err(f"statement {type(stmt).__name__}", stmt)

    # ------------------------------------------------------------------
    # functions / module
    # ------------------------------------------------------------------
    def gen_fn(self, fn: FnDef) -> None:
        """Emit one function definition."""
        self.scopes = [{}]
        self.entry = []
        self.value_counter = 0
        self.label_counter = 0
        self.terminated = False

        params = ", ".join(
            f"{self.llvm_type(t)} %arg{i}" for i, (_, t) in enumerate(fn.params)
        )
        self.emit(f"define {self.llvm_type(fn.ret_type)} @{fn.name}({params}) {{")
        entry_insert_at = len(self.lines)

        for i, (name, t) in enumerate(fn.params):
            ty = self.llvm_type(t)
            slot = self.alloca(ty)
            self.entry.append(f"  store {ty} %arg{i}, ptr {slot}")
            self.declare(name, slot, t)

        self.gen_block(fn.body)
        if not self.terminated:
            self.emit("  ret i64 0", terminates=True)
        self.emit("}")

        # place every alloca at the top of the entry block
        self.lines[entry_insert_at:entry_insert_at] = self.entry

    def generate(self, program: Program) -> str:
        """Generate the full IR module for a parsed program."""
        self.lines.clear()
        self.struct_defs.clear()
        self.fn_sigs.clear()

        for struct in program.structs:
            self.define_struct(struct)
        for fn in program.functions:
            self.fn_sigs[fn.name] = ([t for _, t in fn.params], fn.ret_type)

        for fn in program.functions:
            self.gen_fn(fn)

        return "\n".join(self.lines) + "\n"
