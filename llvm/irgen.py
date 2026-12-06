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

ARITH_OPS = {"+": "add", "-": "sub", "*": "mul", "/": "sdiv"}
CMP_OPS = {"==": "eq", "!=": "ne", "<": "slt", "<=": "sle", ">": "sgt", ">=": "sge"}


@dataclass
class IRGen:
    """Textual LLVM IR generator for the polyglot AST."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.value_counter: int = 0
        self.label_counter: int = 0
        # struct name -> ordered list of (field name, declared type)
        self.struct_defs: dict[str, list[tuple[str, str]]] = {}
        # function name -> ([param types], return type)
        self.fn_sigs: dict[str, tuple[list[str], str]] = {}
        # local variable name -> stack slot (%vN)
        self.local_vars: dict[str, str] = {}
        # local variable name -> declared type name
        self.var_types: dict[str, str] = {}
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
        """Append one IR line; optionally mark the block as terminated."""
        self.lines.append(text)
        if terminates:
            self.terminated = True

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

    def field_index(self, struct_name: str, field_name: str) -> int:
        for idx, (name, _) in enumerate(self.struct_defs[struct_name]):
            if name == field_name:
                return idx
        raise KeyError(f"struct {struct_name} has no field {field_name}")

    def type_of(self, expr: Expr) -> str:
        """Best-effort static type of an expression."""
        if isinstance(expr, Var):
            return self.var_types[expr.name]
        if isinstance(expr, StructInit):
            return expr.struct_name
        if isinstance(expr, FieldAccess):
            base = self.type_of(expr.target)
            for name, ty in self.struct_defs[base]:
                if name == expr.field:
                    return ty
            raise KeyError(f"struct {base} has no field {expr.field}")
        return "i64"

    # ------------------------------------------------------------------
    # addressing (lvalues)
    # ------------------------------------------------------------------
    def addr_of(self, expr: Expr) -> str:
        """Return an LLVM pointer to the storage of an lvalue expression."""
        if isinstance(expr, Var):
            return self.local_vars[expr.name]
        if isinstance(expr, FieldAccess):
            base_ptr = self.addr_of(expr.target)
            base_ty = self.type_of(expr.target)
            idx = self.field_index(base_ty, expr.field)
            ptr = self.fresh()
            self.emit(
                f"  {ptr} = getelementptr inbounds %{base_ty}, ptr {base_ptr}, "
                f"i32 0, i32 {idx}"
            )
            return ptr
        raise ValueError(f"expression is not addressable: {type(expr).__name__}")

    # ------------------------------------------------------------------
    # expressions
    # ------------------------------------------------------------------
    def gen_expr(self, expr: Expr) -> str:
        """Emit IR for an expression and return the value name / literal."""
        if isinstance(expr, IntLit):
            return str(expr.value)

        if isinstance(expr, Var):
            ty = self.var_types[expr.name]
            ptr = self.local_vars[expr.name]
            if self.is_struct(ty):
                # aggregate values travel as their pointer
                return ptr
            out = self.fresh()
            self.emit(f"  {out} = load i64, ptr {ptr}")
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
            raise NotImplementedError(f"operator {expr.op}")

        if isinstance(expr, StructInit):
            # build the aggregate on the stack and hand back its address
            sty = f"%{expr.struct_name}"
            ptr = self.fresh()
            self.emit(f"  {ptr} = alloca {sty}")
            for fname, fexpr in expr.fields:
                idx = self.field_index(expr.struct_name, fname)
                fty = self.struct_defs[expr.struct_name][idx][1]
                val = self.gen_expr(fexpr)
                fptr = self.fresh()
                self.emit(
                    f"  {fptr} = getelementptr inbounds {sty}, ptr {ptr}, "
                    f"i32 0, i32 {idx}"
                )
                self.emit(f"  store {self.llvm_type(fty)} {val}, ptr {fptr}")
            return ptr

        if isinstance(expr, Call):
            param_tys, ret_ty = self.fn_sigs.get(expr.callee, ([], "i64"))
            args: list[str] = []
            for i, a in enumerate(expr.args):
                want = param_tys[i] if i < len(param_tys) else "i64"
                val = self.gen_expr(a)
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

        raise NotImplementedError(f"expression {type(expr).__name__}")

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
        """Emit statements, stopping once the block is terminated."""
        for stmt in stmts:
            if self.terminated:
                break
            self.gen_stmt(stmt)

    def gen_stmt(self, stmt) -> None:
        if isinstance(stmt, Let):
            declared = stmt.type_name
            if isinstance(stmt.init, StructInit) and not self.is_struct(declared):
                declared = stmt.init.struct_name
            if self.is_struct(declared):
                # the aggregate already lives on the stack, reuse its address
                ptr = self.gen_expr(stmt.init)
                self.local_vars[stmt.name] = ptr
                self.var_types[stmt.name] = declared
                return
            val = self.gen_expr(stmt.init)
            ptr = self.fresh()
            self.emit(f"  {ptr} = alloca i64")
            self.emit(f"  store i64 {val}, ptr {ptr}")
            self.local_vars[stmt.name] = ptr
            self.var_types[stmt.name] = "i64"

        elif isinstance(stmt, Assign):
            ty = self.var_types[stmt.name]
            val = self.gen_expr(stmt.value)
            ptr = self.local_vars[stmt.name]
            if self.is_struct(ty):
                loaded = self.fresh()
                self.emit(f"  {loaded} = load %{ty}, ptr {val}")
                self.emit(f"  store %{ty} {loaded}, ptr {ptr}")
            else:
                self.emit(f"  store i64 {val}, ptr {ptr}")

        elif isinstance(stmt, FieldAssign):
            base_ty = self.var_types[stmt.var_name]
            idx = self.field_index(base_ty, stmt.field_name)
            fty = self.struct_defs[base_ty][idx][1]
            fptr = self.fresh()
            self.emit(
                f"  {fptr} = getelementptr inbounds %{base_ty}, "
                f"ptr {self.local_vars[stmt.var_name]}, i32 0, i32 {idx}"
            )
            val = self.gen_expr(stmt.value)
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
            raise NotImplementedError(f"statement {type(stmt).__name__}")

    # ------------------------------------------------------------------
    # functions / module
    # ------------------------------------------------------------------
    def gen_fn(self, fn: FnDef) -> None:
        """Emit one function definition."""
        self.local_vars.clear()
        self.var_types.clear()
        self.value_counter = 0
        self.label_counter = 0
        self.terminated = False

        params = ", ".join(
            f"{self.llvm_type(t)} %arg{i}" for i, (_, t) in enumerate(fn.params)
        )
        self.emit(f"define {self.llvm_type(fn.ret_type)} @{fn.name}({params}) {{")

        for i, (name, t) in enumerate(fn.params):
            ty = self.llvm_type(t)
            ptr = self.fresh()
            self.emit(f"  {ptr} = alloca {ty}")
            self.emit(f"  store {ty} %arg{i}, ptr {ptr}")
            self.local_vars[name] = ptr
            self.var_types[name] = t

        self.gen_block(fn.body)
        if not self.terminated:
            self.emit("  ret i64 0", terminates=True)
        self.emit("}")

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
