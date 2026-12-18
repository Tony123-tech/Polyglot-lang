"""WASM text-format code generator for a compute-only Polyglot subset.

The generator lowers top-level functions to WebAssembly text format (``.wat``)
and the backend instantiates the module through ``wasmtime``. Values are
``i64``, ``bool`` and ``String``; strings live in linear memory as
``[i32 len][utf-8 bytes]`` behind a first-fit allocator, and ``print``/
``println`` are host imports under ``env``. Vectors, aggregates and host I/O
outside printing raise :class:`WasmUnsupportedError` (or
:class:`WasmUnavailableError`, ``E013``) with the source position instead of
silently producing an invalid module.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backends.base import BackendBase
from backends.wasm.aggregates import lower_wasm_aggregates
from backends.wasm.memory import (
    align,
    heap_pages,
    host_imports,
    render_data_segment,
    render_runtime,
)
from backends.wasm.validation import wasm_preflight_validate
from compiler.core.ast_nodes import (
    Assign,
    Binary,
    Block,
    Call,
    CompoundAssign,
    Expr,
    ExprStmt,
    FnDecl,
    For,
    Ident,
    IfExpr,
    ItemStmt,
    LetStmt,
    LitBool,
    LitInt,
    LitStr,
    MacroCall,
    Paren,
    PatIdent,
    PatWildcard,
    Program,
    Return,
    TryBlock,
    Type,
    TypeMask,
    TypeName,
    TypeVector,
    Unary,
    UnionDecl,
    While,
    Yield,
    YieldFrom,
)

I64 = "i64"
BOOL = "bool"
STR = "str"

_WAT_TYPE = {I64: "i64", BOOL: "i32", STR: "i32"}

_UNAVAILABLE_BUILTINS = {
    "input",
    "read",
    "write",
    "eprint",
    "eprintln",
    "panic",
    "rand",
    "now",
}
_UNAVAILABLE_NAMESPACES = {"fs", "io", "net", "env", "process", "thread", "time"}

_ARITHMETIC = {
    "+": "add",
    "-": "sub",
    "*": "mul",
    "/": "div_s",
    "%": "rem_s",
}
_COMPARISON = {
    "==": "eq",
    "!=": "ne",
    "<": "lt_s",
    "<=": "le_s",
    ">": "gt_s",
    ">=": "ge_s",
}


class WasmUnsupportedError(RuntimeError):
    """Raised when a node cannot be lowered by the WASM subset backend.

    E003 is the construct-level code; a capability the module cannot provide
    answers E013 instead (see `WasmUnavailableError` below).
    """

    code = "E003"

    def __init__(self, message: str, node: Any | None = None) -> None:
        self.node = node
        self.line = getattr(node, "line", None)
        self.col = getattr(node, "col", None)
        location = (
            f" at line {self.line}, column {self.col}"
            if self.line is not None and self.col is not None
            else ""
        )
        super().__init__(f"wasm backend: {message}{location}")


class WasmUnavailableError(WasmUnsupportedError):
    """Raised when a capability the module cannot provide is requested (E013).

    ``E013`` is the stable code for "this construct needs a host the WASM
    module does not have" - file systems, sockets, process state, clocks,
    randomness and the interactive ``input``/``eprint`` builtins. The class
    carries the code, so the message no longer repeats it: `api/cli.py` prints
    `error[E013]` and `_error_payload` reports `code: "E013"` for a host that
    branches on the payload rather than on prose.
    """

    code = "E013"

    def __init__(self, message: str, node: Any | None = None) -> None:
        super().__init__(f"{message} (not available on the wasm backend)", node)


class WasmRuntimeUnavailableError(RuntimeError):
    """Raised when wasmtime is not installed."""


class WasmCompileError(RuntimeError):
    """Raised when the generated WAT cannot be compiled."""


@dataclass(frozen=True)
class _Signature:
    params: tuple[str, ...]
    ret: str | None
    function_id: int
    decl: FnDecl


def _wasm_type(ty: Type | None, node: Any | None = None) -> str | None:
    if ty is None:
        return None
    if isinstance(ty, TypeName):
        if ty.name == "i64":
            return I64
        if ty.name == "bool":
            return BOOL
        if ty.name in {"String", "str"}:
            return STR
        if ty.name in {"Iterator", "Generator"}:
            if (
                ty.args
                and isinstance(ty.args[0], TypeName)
                and ty.args[0].name == "i64"
            ):
                # A generator value is a pointer to the eager buffer, not an
                # element, so it travels as an i32 handle.
                return BOOL
            raise WasmUnsupportedError(
                "generators on the wasm lane yield i64 only", node
            )
    raise WasmUnsupportedError(
        f"type {ty!r} is not supported (only i64, bool and String)", node
    )


def _wat(ty: str) -> str:
    return _WAT_TYPE[ty]


def _is_value(ty: str | None) -> bool:
    return ty is not None


def _nodes_of(node: Any):
    """Yield *node* and its dataclass children (pre-order)."""
    stack = [node]
    while stack:
        current = stack.pop()
        if current is None or isinstance(current, (str, bytes, bool, int, float)):
            continue
        if isinstance(current, (list, tuple)):
            stack.extend(reversed(current))
            continue
        if not hasattr(type(current), "__dataclass_fields__"):
            continue
        yield current
        for name in type(current).__dataclass_fields__:
            if name in {"line", "col", "span"}:
                continue
            stack.append(getattr(current, name, None))


class WasmCodegen:
    """Lower a Polyglot program to a WAT module string."""

    def __init__(self) -> None:
        self._signatures: dict[str, _Signature] = {}
        self.exported_fns: list[str] = []
        self._locals: dict[str, tuple[int, str]] = {}
        self._local_decls: list[tuple[int, str]] = []
        self._next_local_index = 0
        self._label = 0
        self._strings: dict[str, int] = {}
        self._string_end = 8
        self.source_map: dict[str, dict[str, int]] = {}
        self._generator_fns: set[str] = set()
        self._generator = False
        self._generator_local = 0

    # ---- public ------------------------------------------------------------

    def generate(self, program: Program) -> str:
        # Diagnostics are a frontend concern and must match the Python/native
        # E-code + normalized message before any backend-specific lowering.
        wasm_preflight_validate(program)
        self._reject_unsupported_items(program)

        # Generic containers are instantiated once, then aggregate shapes are
        # specialized into the scalar expressions the WAT emitter understands.
        from compiler.analysis.monomorph import monomorphize

        program = lower_wasm_aggregates(monomorphize(program))

        self._signatures = {}
        self.exported_fns = []
        self._strings = {}
        self._string_end = 8
        self.source_map = {}
        self._collect_signatures(program)
        self.exported_fns = list(self._signatures)

        # Emit the functions first: that is what discovers the string
        # literals, and the heap must start after the data segment.
        function_lines: list[str] = []
        for name, signature in self._signatures.items():
            function_lines.extend(self._function(name, signature))
        function_lines.extend(self._run_wrapper())

        heap_base = align(self._string_end)
        lines = ["(module"]
        lines.extend(host_imports())
        lines.extend(render_runtime(heap_base, heap_pages(heap_base)))
        if self._generator_fns:
            lines.extend(self._generator_runtime())
        lines.extend(function_lines)
        lines.append(render_data_segment(self._strings, self._string_end))
        lines.append(")")
        return "\n".join(lines) + "\n"

    # ---- generators --------------------------------------------------------

    def _generator_runtime(self) -> list[str]:
        """Eager `Iterator<i64>` storage for the compute-only lane.

        The wasm subset has no stack switching and no host coroutine hook, so a
        generator function runs to completion when it is called, appending each
        `yield` value to a fixed-capacity buffer. A `for` loop then walks that
        buffer. This preserves the observable sequence for finite generators;
        it does not preserve laziness or an infinite generator, which the lane
        cannot represent without a suspended frame.
        """
        return [
            "  (func $__gen_new (result i32)",
            "    (local $p i32)",
            "    (local.set $p (call $__poly_alloc (i32.const 2064)))",
            "    (i32.store (local.get $p) (i32.const 0))",
            "    (local.get $p)",
            "  )",
            "  (func $__gen_push (param $p i32) (param $v i64)",
            "    (local $len i32)",
            "    (local.set $len (i32.load (local.get $p)))",
            "    (if (i32.ge_u (local.get $len) (i32.const 256)) (then (unreachable)))",
            "    (i64.store",
            "      (i32.add (i32.add (local.get $p) (i32.const 8))",
            "        (i32.mul (local.get $len) (i32.const 8)))",
            "      (local.get $v))",
            "    (i32.store (local.get $p) (i32.add (local.get $len) (i32.const 1)))",
            "  )",
            "  (func $__gen_extend (param $dst i32) (param $src i32)",
            "    (local $len i32) (local $i i32)",
            "    (local.set $len (i32.load (local.get $src)))",
            "    (local.set $i (i32.const 0))",
            "    (block $done (loop $copy",
            "      (br_if $done (i32.ge_u (local.get $i) (local.get $len)))",
            "      (call $__gen_push (local.get $dst)",
            "        (i64.load (i32.add (i32.add (local.get $src) (i32.const 8))",
            "          (i32.mul (local.get $i) (i32.const 8)))))",
            "      (local.set $i (i32.add (local.get $i) (i32.const 1)))",
            "      (br $copy)))",
            "  )",
        ]

    # ---- memory ------------------------------------------------------------

    def _string_ptr(self, text: str) -> int:
        offset = self._strings.get(text)
        if offset is not None:
            return offset
        offset = align(self._string_end, 4)
        self._strings[text] = offset
        self._string_end = offset + 4 + len(text.encode("utf-8"))
        return offset

    def _run_wrapper(self) -> list[str]:
        """Export ``polyglot_run`` when a zero-argument ``main`` exists."""
        main = self._signatures.get("main")
        if main is None or main.params:
            return []
        result = f" (result {_wat(main.ret)})" if main.ret else ""
        return [
            f'  (func (export "polyglot_run"){result}',
            f"    (call $fn{main.function_id})",
            "  )",
        ]

    # ---- signatures --------------------------------------------------------

    def _reject_unsupported_items(self, program: Program) -> None:
        """Refuse what this backend cannot model, before any lowering guesses.

        Aggregate lowering rewrites struct declarations into scalar shapes, so a
        union reaching the expression emitter would be read as the wrong field
        offsets instead of failing. Refuse it here, where the diagnosis is still
        attached to the declaration the user wrote.
        """
        for item in program.items:
            if isinstance(item, FnDecl) and item.body is None:
                raise WasmUnsupportedError(
                    f"foreign declaration {item.name!r} needs a linker, which the "
                    "wasm backend does not have",
                    item,
                )
            if isinstance(item, UnionDecl):
                raise WasmUnsupportedError(
                    f"union {item.name!r} is not supported: the wasm backend has "
                    "no byte-addressable storage model for overlapping fields",
                    item,
                )
            for node in _nodes_of(item):
                if isinstance(node, (TypeVector, TypeMask)):
                    raise WasmUnsupportedError(
                        "`Vector<T, N>`/`Mask<N>` need one register per lane, and "
                        "the wasm stack machine exposes no registers to address",
                        node,
                    )
                if isinstance(node, MacroCall) and node.path == "asm":
                    raise WasmUnsupportedError(
                        "`asm!` needs a host CPU and a register file; wasm has "
                        "neither, so the template has nowhere to run",
                        node,
                    )

    def _collect_signatures(self, program: Program) -> None:
        for item in program.items:
            if isinstance(item, FnDecl):
                if item.generics:
                    raise WasmUnsupportedError(
                        "generic functions are not supported", item
                    )
                if item.is_async:
                    raise WasmUnsupportedError(
                        "async functions are not supported", item
                    )
                if item.body is None:
                    raise WasmUnsupportedError(
                        "functions without a body are not supported", item
                    )
                if item.abi is not None or any(
                    attr.name == "no_mangle" for attr in item.attributes
                ):
                    raise WasmUnsupportedError(
                        "C-ABI exports and `#[no_mangle]` need a native linker, "
                        "which the wasm backend does not have",
                        item,
                    )
                if item.name in self._signatures:
                    raise WasmUnsupportedError(
                        f"duplicate function {item.name!r}", item
                    )
                params = tuple(self._param_type(param, item) for param in item.params)
                if item.body is not None and any(
                    isinstance(node, (Yield, YieldFrom))
                    for node in _nodes_of(item.body)
                ):
                    self._generator_fns.add(item.name)
                ret = _wasm_type(item.ret, item)
                self._signatures[item.name] = _Signature(
                    params=params,
                    ret=ret,
                    function_id=len(self._signatures),
                    decl=item,
                )
                self.source_map[item.name] = {
                    "line": getattr(item, "line", 0) or 0,
                    "col": getattr(item, "col", 0) or 0,
                }
            else:
                raise WasmUnsupportedError(
                    f"top-level {type(item).__name__} is not supported", item
                )

    def _param_type(self, param: Any, owner: FnDecl) -> str:
        name = self._binding_name(param.pattern, owner)
        ty = _wasm_type(param.ty, param)
        if ty is None:
            raise WasmUnsupportedError(
                f"parameter {name!r} needs an explicit type", param
            )
        return ty

    # ---- locals ------------------------------------------------------------

    def _binding_name(self, pattern: Any, owner: Any) -> str:
        if isinstance(pattern, PatIdent):
            return pattern.name
        if isinstance(pattern, PatWildcard):
            return "_"
        raise WasmUnsupportedError(
            f"pattern {type(pattern).__name__} is not supported", owner
        )

    def _scan_locals(self, block: Block) -> None:
        for stmt in block.stmts:
            if isinstance(stmt, LetStmt):
                name = self._binding_name(stmt.pattern, stmt)
                if name == "_":
                    continue
                if name in self._locals:
                    raise WasmUnsupportedError(
                        f"local {name!r} is declared more than once", stmt
                    )
                declared = _wasm_type(stmt.ty, stmt)
                inferred = (
                    self._infer(stmt.value, stmt) if stmt.value is not None else None
                )
                ty = declared or inferred
                if ty is None:
                    raise WasmUnsupportedError(
                        f"cannot infer the type of local {name!r}", stmt
                    )
                if (
                    declared is not None
                    and inferred is not None
                    and declared != inferred
                ):
                    raise WasmUnsupportedError(
                        f"local {name!r} is {declared} but its value is {inferred}",
                        stmt,
                    )
                index = self._next_local_index
                self._next_local_index += 1
                self._locals[name] = (index, ty)
                self._local_decls.append((index, ty))
            elif isinstance(stmt, For):
                self._scan_for(stmt)
            elif isinstance(stmt, ExprStmt):
                self._scan_nested(stmt.expr)
            elif isinstance(stmt, ItemStmt):
                raise WasmUnsupportedError(
                    "items inside function bodies are not supported", stmt
                )
        if block.tail is not None:
            self._scan_nested(block.tail)

    def _scan_nested(self, expr: Expr) -> None:
        if isinstance(expr, IfExpr):
            self._scan_locals(expr.then_block)
            self._scan_branch(expr.else_branch)
        elif isinstance(expr, While):
            self._scan_locals(expr.body)
        elif isinstance(expr, For):
            self._scan_for(expr)
        elif isinstance(expr, Block):
            self._scan_locals(expr)
        elif isinstance(expr, Paren):
            self._scan_nested(expr.inner)
        elif isinstance(expr, Return) and isinstance(expr.value, Block):
            self._scan_locals(expr.value)

    def _add_local(self, name: str, ty: str) -> int:
        index = self._next_local_index
        self._next_local_index += 1
        self._locals[name] = (index, ty)
        self._local_decls.append((index, ty))
        return index

    @staticmethod
    def _for_key(expr: For) -> str:
        # The aggregate pass rebuilds nodes, so identity is not stable across
        # the scan and emit walks; the source position is.
        return f"{getattr(expr, 'line', 0)}_{getattr(expr, 'col', 0)}"

    def _scan_for(self, expr: For) -> None:
        if not isinstance(expr.pattern, PatIdent):
            raise WasmUnsupportedError(
                "only a plain name is supported as a for-loop pattern", expr
            )
        if expr.pattern.name not in self._locals:
            self._add_local(expr.pattern.name, I64)
        self._scan_locals(expr.body)

    def _scan_branch(self, branch: Any) -> None:
        if isinstance(branch, Block):
            self._scan_locals(branch)
        elif isinstance(branch, (IfExpr, Paren)):
            self._scan_nested(branch)

    # ---- type inference ----------------------------------------------------

    def _infer(self, expr: Expr | None, node: Any | None = None) -> str | None:
        if expr is None:
            return None
        if isinstance(expr, LitInt):
            return I64
        if isinstance(expr, LitBool):
            return BOOL
        if isinstance(expr, LitStr):
            return STR
        if isinstance(expr, Ident):
            if expr.name not in self._locals:
                raise WasmUnsupportedError(f"unknown local {expr.name!r}", expr)
            return self._locals[expr.name][1]
        if isinstance(expr, Paren):
            return self._infer(expr.inner, expr)
        if isinstance(expr, Unary):
            if expr.op == "!":
                return BOOL
            if expr.op == "-":
                return self._infer(expr.operand, expr)
            raise WasmUnsupportedError(
                f"unary operator {expr.op!r} is not supported", expr
            )
        if isinstance(expr, Binary):
            left = self._infer(expr.left, expr)
            right = self._infer(expr.right, expr)
            if expr.op in {"==", "!="} and STR in {left, right}:
                if left != right:
                    raise WasmUnsupportedError(
                        f"cannot compare {left} with {right}", expr
                    )
                return BOOL
            if expr.op == "+" and STR in {left, right}:
                if left != STR or right != STR:
                    raise WasmUnsupportedError(
                        "string concatenation needs two String operands", expr
                    )
                return STR
            if expr.op in _COMPARISON or expr.op in {"&&", "||"}:
                return BOOL
            if expr.op in _ARITHMETIC:
                left = self._infer(expr.left, expr)
                right = self._infer(expr.right, expr)
                if left != right:
                    raise WasmUnsupportedError(
                        f"mismatched operand types {left} and {right} for {expr.op!r}",
                        expr,
                    )
                return left
            raise WasmUnsupportedError(
                f"binary operator {expr.op!r} is not supported", expr
            )
        if isinstance(expr, Call):
            if not isinstance(expr.func, Ident):
                raise WasmUnsupportedError("indirect calls are not supported", expr)
            builtin = self._builtin_type(expr)
            if builtin is not None:
                return builtin[1]
            signature = self._signatures.get(expr.func.name)
            if signature is None:
                raise WasmUnsupportedError(f"unknown function {expr.func.name!r}", expr)
            if len(expr.args) != len(signature.params):
                raise WasmUnsupportedError(
                    f"{expr.func.name!r} expects {len(signature.params)} arguments, "
                    f"got {len(expr.args)}",
                    expr,
                )
            return signature.ret
        if isinstance(expr, IfExpr):
            then_ty = self._infer_block(expr.then_block, expr)
            else_ty = self._infer_branch(expr.else_branch)
            if expr.else_branch is None:
                return None
            if then_ty != else_ty:
                raise WasmUnsupportedError(
                    f"if branches have different types {then_ty} and {else_ty}",
                    expr,
                )
            return then_ty
        if isinstance(expr, Block):
            return self._infer_block(expr, expr)
        if isinstance(expr, (Assign, CompoundAssign)):
            if not isinstance(expr.target, Ident):
                raise WasmUnsupportedError("only local assignments are supported", expr)
            if expr.target.name not in self._locals:
                raise WasmUnsupportedError(f"unknown local {expr.target.name!r}", expr)
            return self._locals[expr.target.name][1]
        if isinstance(expr, Return):
            return None
        if isinstance(expr, While):
            return None
        if isinstance(expr, TryBlock):
            raise WasmUnsupportedError(
                "`try { .. }` is lowered on the python lane only; the wasm "
                "subset has no `Result`-carrying block",
                expr,
            )
        raise WasmUnsupportedError(
            f"expression {type(expr).__name__} is not supported", expr
        )

    def _infer_block(self, block: Block, node: Any | None = None) -> str | None:
        return self._infer(block.tail, node or block)

    def _infer_branch(self, branch: Any) -> str | None:
        if branch is None:
            return None
        if isinstance(branch, Block):
            return self._infer_block(branch, branch)
        return self._infer(branch, branch)

    # ---- functions ---------------------------------------------------------

    def _function(self, name: str, signature: _Signature) -> list[str]:
        self._locals = {}
        self._local_decls = []
        self._next_local_index = len(signature.decl.params)
        for index, param in enumerate(signature.decl.params):
            param_name = self._binding_name(param.pattern, param)
            if param_name == "_":
                param_name = f"__ignored_{index}"
            if param_name in self._locals:
                raise WasmUnsupportedError(f"duplicate parameter {param_name!r}", param)
            ty = signature.params[index]
            self._locals[param_name] = (index, ty)

        self._scan_locals(signature.decl.body)
        # A single pair of scratch locals serves the `for` loops of this
        # function; nested `for` over generators is refused by the frontend.
        self._add_local("__gen_it", BOOL)
        self._add_local("__gen_idx", BOOL)
        header = [f'  (func $fn{signature.function_id} (export "{name}")']
        for index, param in enumerate(signature.decl.params):
            param_name = self._binding_name(param.pattern, param)
            wat_name = f"$v{index}"
            header.append(f"    (param {wat_name} {_wat(signature.params[index])})")
            if param_name != "_":
                self._locals[param_name] = (index, signature.params[index])
        if signature.ret is not None:
            header.append(f"    (result {_wat(signature.ret)})")
        for index, ty in self._local_decls:
            header.append(f"    (local $v{index} {_wat(ty)})")

        want_value = signature.ret is not None
        if name in self._generator_fns:
            self._generator_local = self._next_local_index
            self._next_local_index += 1
            header.append(f"    (local $v{self._generator_local} i32)")
            self._generator = True
            try:
                body, _body_ty = self._block(signature.decl.body, want_value=False)
            finally:
                self._generator = False
            body = (
                f"(block (result i32) "
                f"(local.set $v{self._generator_local} (call $__gen_new)) "
                f"{body} (local.get $v{self._generator_local}))"
            )
            return header + [f"    {body}", "  )"]
        if want_value and signature.decl.body.tail is None:
            body, _body_ty = self._block(signature.decl.body, want_value=False)
            body = f"{body} (unreachable)"
            body_ty = signature.ret
        else:
            body, body_ty = self._block(signature.decl.body, want_value=want_value)
        if want_value:
            if body_ty != signature.ret:
                raise WasmUnsupportedError(
                    f"function {name!r} returns {body_ty or '()'} "
                    f"but declares {signature.ret}",
                    signature.decl,
                )
        elif _is_value(body_ty):
            body = f"(drop {body})"

        lines = header + [f"    {body}", "  )"]
        return lines

    # ---- blocks and statements --------------------------------------------

    def _block(self, block: Block, *, want_value: bool) -> tuple[str, str | None]:
        parts: list[str] = []
        for stmt in block.stmts:
            parts.append(self._statement(stmt))
        tail_ty: str | None = None
        if block.tail is not None:
            tail_code, tail_ty = self._expr(block.tail, want_value=want_value)
            if want_value:
                parts.append(tail_code)
            elif _is_value(tail_ty):
                parts.append(f"(drop {tail_code})")
                tail_ty = None
        if want_value:
            if tail_ty is None:
                raise WasmUnsupportedError(
                    "block is used as a value but has no tail expression", block
                )
            return (
                f"(block (result {_wat(tail_ty)}) " + " ".join(parts) + ")",
                tail_ty,
            )
        return "(block " + " ".join(parts) + ")", None

    def _statement(self, stmt: Any) -> str:
        if isinstance(stmt, LetStmt):
            name = self._binding_name(stmt.pattern, stmt)
            if name == "_":
                value, ty = self._expr(stmt.value, want_value=False)
                return f"(drop {value})" if _is_value(ty) else value
            if stmt.value is None:
                raise WasmUnsupportedError(f"local {name!r} has no initializer", stmt)
            index, ty = self._locals[name]
            value, value_ty = self._expr(stmt.value, want_value=True)
            if value_ty != ty:
                raise WasmUnsupportedError(
                    f"local {name!r} is {ty} but its value is {value_ty}", stmt
                )
            return f"(local.set $v{index} {value})"
        if isinstance(stmt, For):
            return self._for_statement(stmt)
        if isinstance(stmt, ExprStmt):
            if isinstance(stmt.expr, For):
                return self._for_statement(stmt.expr)
            value, ty = self._expr(stmt.expr, want_value=False)
            return f"(drop {value})" if _is_value(ty) else value
        if isinstance(stmt, ItemStmt):
            raise WasmUnsupportedError(
                "items inside function bodies are not supported", stmt
            )
        raise WasmUnsupportedError(
            f"statement {type(stmt).__name__} is not supported", stmt
        )

    def _for_statement(self, stmt: For) -> str:
        """`for x in generator()` over the eager i64 buffer."""
        if not isinstance(stmt.pattern, PatIdent):
            raise WasmUnsupportedError(
                "only a plain name is supported as a for-loop pattern", stmt
            )
        name = stmt.pattern.name
        it_index, _ = self._locals["__gen_it"]
        idx_index, _ = self._locals["__gen_idx"]
        var_index, _ = self._locals[name]
        iter_code, iter_ty = self._expr(stmt.iter, want_value=True)
        if iter_ty != BOOL:
            raise WasmUnsupportedError(
                "`for` on the wasm lane needs an `Iterator<i64>`", stmt
            )
        body, _ = self._block(stmt.body, want_value=False)
        return (
            f"(block $exit_{id(stmt)} "
            f"(local.set $v{it_index} {iter_code}) "
            f"(local.set $v{idx_index} (i32.const 0)) "
            f"(loop $loop_{id(stmt)} "
            f"(br_if $exit_{id(stmt)} "
            f"(i32.ge_u (local.get $v{idx_index}) "
            f"(i32.load (local.get $v{it_index})))) "
            f"(local.set $v{var_index} "
            f"(i64.load (i32.add "
            f"(i32.add (local.get $v{it_index}) (i32.const 8)) "
            f"(i32.mul (local.get $v{idx_index}) (i32.const 8))))) "
            f"{body} "
            f"(local.set $v{idx_index} "
            f"(i32.add (local.get $v{idx_index}) (i32.const 1))) "
            f"(br $loop_{id(stmt)})))"
        )

    # ---- expressions -------------------------------------------------------

    def _expr(self, expr: Expr | None, *, want_value: bool) -> tuple[str, str | None]:
        if expr is None:
            raise WasmUnsupportedError("missing expression")
        if isinstance(expr, LitInt):
            return f"(i64.const {expr.value})", I64
        if isinstance(expr, LitBool):
            return f"(i32.const {1 if expr.value else 0})", BOOL
        if isinstance(expr, LitStr):
            return f"(i32.const {self._string_ptr(expr.value)})", STR
        if isinstance(expr, Ident):
            if expr.name not in self._locals:
                raise WasmUnsupportedError(f"unknown local {expr.name!r}", expr)
            index, ty = self._locals[expr.name]
            return f"(local.get $v{index})", ty
        if isinstance(expr, Paren):
            return self._expr(expr.inner, want_value=want_value)
        if isinstance(expr, Unary):
            return self._unary(expr)
        if isinstance(expr, Binary):
            return self._binary(expr)
        if isinstance(expr, Call):
            return self._call(expr)
        if isinstance(expr, IfExpr):
            return self._if(expr, want_value=want_value)
        if isinstance(expr, Block):
            return self._block(expr, want_value=want_value)
        if isinstance(expr, Assign):
            return self._assign(expr)
        if isinstance(expr, CompoundAssign):
            return self._compound_assign(expr)
        if isinstance(expr, Yield):
            if not self._generator:
                raise WasmUnsupportedError("`yield` outside a generator", expr)
            value, value_ty = self._expr(expr.value, want_value=True)
            if value_ty != I64:
                raise WasmUnsupportedError(
                    "generators on the wasm lane yield i64 values only", expr
                )
            return (
                f"(call $__gen_push (local.get $v{self._generator_local}) {value})",
                None,
            )
        if isinstance(expr, YieldFrom):
            if not self._generator:
                raise WasmUnsupportedError("`yield from` outside a generator", expr)
            inner, inner_ty = self._expr(expr.value, want_value=True)
            if inner_ty != BOOL:
                raise WasmUnsupportedError(
                    "`yield from` on the wasm lane needs an `Iterator<i64>`", expr
                )
            return (
                f"(call $__gen_extend (local.get $v{self._generator_local}) {inner})",
                None,
            )
        if isinstance(expr, Return):
            if self._generator:
                return f"(return (local.get $v{self._generator_local}))", None
            if expr.value is None:
                return "(return)", None
            value, _ty = self._expr(expr.value, want_value=True)
            return f"(return {value})", None
        if isinstance(expr, While):
            return self._while(expr), None
        if isinstance(expr, TryBlock):
            raise WasmUnsupportedError(
                "`try { .. }` is lowered on the python lane only; the wasm "
                "subset has no `Result`-carrying block",
                expr,
            )
        raise WasmUnsupportedError(
            f"expression {type(expr).__name__} is not supported", expr
        )

    def _unary(self, expr: Unary) -> tuple[str, str | None]:
        operand, ty = self._expr(expr.operand, want_value=True)
        if expr.op == "!":
            if ty != BOOL:
                raise WasmUnsupportedError("'!' expects a bool operand", expr)
            return f"(i32.eqz {operand})", BOOL
        if expr.op == "-":
            if ty != I64:
                raise WasmUnsupportedError("unary '-' expects an i64 operand", expr)
            return f"(i64.sub (i64.const 0) {operand})", I64
        raise WasmUnsupportedError(f"unary operator {expr.op!r} is not supported", expr)

    def _binary(self, expr: Binary) -> tuple[str, str | None]:
        left, left_ty = self._expr(expr.left, want_value=True)
        right, right_ty = self._expr(expr.right, want_value=True)

        if expr.op in {"&&", "||"}:
            if left_ty != BOOL or right_ty != BOOL:
                raise WasmUnsupportedError(f"{expr.op!r} expects bool operands", expr)
            if expr.op == "&&":
                code = f"(if (result i32) {left} (then {right}) (else (i32.const 0)))"
            else:
                code = f"(if (result i32) {left} (then (i32.const 1)) (else {right}))"
            return code, BOOL

        if left_ty == STR or right_ty == STR:
            if expr.op == "+" and left_ty == right_ty == STR:
                return f"(call $__str_concat {left} {right})", STR
            if expr.op in {"==", "!="} and left_ty == right_ty == STR:
                comparison = f"(call $__str_eq {left} {right})"
                if expr.op == "!=":
                    return f"(i32.eqz {comparison})", BOOL
                return comparison, BOOL
            raise WasmUnsupportedError(
                f"operator {expr.op!r} is not supported for String", expr
            )

        if expr.op in _COMPARISON:
            if left_ty != right_ty:
                raise WasmUnsupportedError(
                    f"mismatched operand types {left_ty} and {right_ty}", expr
                )
            prefix = "i64" if left_ty == I64 else "i32"
            return f"({prefix}.{_COMPARISON[expr.op]} {left} {right})", BOOL

        if expr.op in _ARITHMETIC:
            if left_ty != right_ty or left_ty not in {I64, BOOL}:
                raise WasmUnsupportedError(
                    f"mismatched operand types {left_ty} and {right_ty}", expr
                )
            prefix = "i64" if left_ty == I64 else "i32"
            return f"({prefix}.{_ARITHMETIC[expr.op]} {left} {right})", left_ty

        raise WasmUnsupportedError(
            f"binary operator {expr.op!r} is not supported", expr
        )

    def _builtin_type(self, expr: Call) -> tuple[str, str | None] | None:
        """Classify a builtin call: ``(kind, result type)``, or ``None``."""
        if not isinstance(expr.func, Ident):
            return None
        name = expr.func.name
        if name in _UNAVAILABLE_BUILTINS:
            raise WasmUnavailableError(f"`{name}`", expr)
        if name == "len":
            if len(expr.args) != 1:
                raise WasmUnsupportedError("len expects exactly one argument", expr)
            arg_ty = self._infer(expr.args[0], expr)
            if arg_ty != STR:
                raise WasmUnsupportedError(
                    "len on the wasm backend is only supported for String", expr
                )
            return ("len", I64)
        if name in {"print", "println"}:
            if len(expr.args) != 1:
                raise WasmUnsupportedError(
                    f"{name} expects exactly one argument on the wasm backend", expr
                )
            arg_ty = self._infer(expr.args[0], expr)
            if arg_ty not in {I64, BOOL, STR}:
                raise WasmUnsupportedError(
                    f"cannot print a {arg_ty} value on the wasm backend", expr
                )
            return (name, None)
        return None

    def _builtin_call(
        self, expr: Call, kind: str, result: str | None
    ) -> tuple[str, str | None]:
        arg_code, arg_ty = self._expr(expr.args[0], want_value=True)
        if kind == "len":
            return f"(i64.extend_i32_u (call $__str_len {arg_code}))", I64
        if kind in {"print", "println"}:
            if arg_ty == I64:
                call = f"(call $__poly_print_i64 {arg_code})"
            elif arg_ty == BOOL:
                call = f"(call $__poly_print_bool {arg_code})"
            else:
                call = (
                    f"(call $__poly_print_str {arg_code} (call $__str_len {arg_code}))"
                )
            if expr.func.name == "println":
                return f"(block {call} (call $__poly_print_newline))", None
            return call, None
        raise WasmUnsupportedError(f"unknown builtin {kind!r}", expr)

    def _call(self, expr: Call) -> tuple[str, str | None]:
        builtin = self._builtin_type(expr)
        if builtin is not None:
            return self._builtin_call(expr, builtin[0], builtin[1])
        if not isinstance(expr.func, Ident):
            segments = getattr(expr.func, "segments", None)
            if segments and segments[0] in _UNAVAILABLE_NAMESPACES:
                raise WasmUnavailableError(
                    f"`{'::'.join(segments)}` needs host I/O", expr.func
                )
            raise WasmUnsupportedError("indirect calls are not supported", expr)
        signature = self._signatures.get(expr.func.name)
        if signature is None:
            raise WasmUnsupportedError(f"unknown function {expr.func.name!r}", expr)
        if len(expr.args) != len(signature.params):
            raise WasmUnsupportedError(
                f"{expr.func.name!r} expects {len(signature.params)} arguments, "
                f"got {len(expr.args)}",
                expr,
            )
        args = []
        for arg, expected in zip(expr.args, signature.params):
            code, ty = self._expr(arg, want_value=True)
            if ty != expected:
                raise WasmUnsupportedError(
                    f"argument type {ty} does not match parameter type {expected}",
                    arg,
                )
            args.append(code)
        rendered = " ".join(args)
        call = f"(call $fn{signature.function_id}" + (
            f" {rendered}" if rendered else ""
        )
        call += ")"
        return call, signature.ret

    def _if(self, expr: IfExpr, *, want_value: bool) -> tuple[str, str | None]:
        cond, cond_ty = self._expr(expr.cond, want_value=True)
        if cond_ty != BOOL:
            raise WasmUnsupportedError("if condition must be a bool", expr)
        then_code, then_ty = self._block(expr.then_block, want_value=want_value)
        if not want_value:
            if expr.else_branch is None:
                return f"(if {cond} (then {then_code}))", None
            else_code = self._branch_statement(expr.else_branch)
            return f"(if {cond} (then {then_code}) (else {else_code}))", None
        if expr.else_branch is None:
            raise WasmUnsupportedError("an if expression needs an else branch", expr)
        else_code, else_ty = self._branch_value(expr.else_branch)
        if then_ty != else_ty:
            raise WasmUnsupportedError(
                f"if branches have different types {then_ty} and {else_ty}", expr
            )
        return (
            (
                f"(if (result {_wat(then_ty)}) {cond} (then {then_code}) (else {else_code}))"
            ),
            then_ty,
        )

    def _branch_value(self, branch: Any) -> tuple[str, str]:
        if isinstance(branch, Block):
            code, ty = self._block(branch, want_value=True)
        else:
            code, ty = self._expr(branch, want_value=True)
        if ty is None:
            raise WasmUnsupportedError("if branch does not produce a value", branch)
        return code, ty

    def _branch_statement(self, branch: Any) -> str:
        if isinstance(branch, Block):
            code, ty = self._block(branch, want_value=False)
            return code
        code, ty = self._expr(branch, want_value=False)
        return f"(drop {code})" if _is_value(ty) else code

    def _assign(self, expr: Assign) -> tuple[str, str | None]:
        if not isinstance(expr.target, Ident):
            raise WasmUnsupportedError("only local assignments are supported", expr)
        if expr.target.name not in self._locals:
            raise WasmUnsupportedError(f"unknown local {expr.target.name!r}", expr)
        index, ty = self._locals[expr.target.name]
        value, value_ty = self._expr(expr.value, want_value=True)
        if value_ty != ty:
            raise WasmUnsupportedError(
                f"local {expr.target.name!r} is {ty} but its value is {value_ty}",
                expr,
            )
        return f"(local.set $v{index} {value})", None

    def _compound_assign(self, expr: CompoundAssign) -> tuple[str, str | None]:
        if not isinstance(expr.target, Ident):
            raise WasmUnsupportedError("only local assignments are supported", expr)
        if expr.target.name not in self._locals:
            raise WasmUnsupportedError(f"unknown local {expr.target.name!r}", expr)
        index, ty = self._locals[expr.target.name]
        if ty != I64:
            raise WasmUnsupportedError(
                "compound assignment is supported only for i64", expr
            )
        op = expr.op[:-1]
        if op not in _ARITHMETIC:
            raise WasmUnsupportedError(
                f"compound operator {expr.op!r} is not supported", expr
            )
        value, value_ty = self._expr(expr.value, want_value=True)
        if value_ty != I64:
            raise WasmUnsupportedError(
                f"compound assignment expects i64, got {value_ty}", expr
            )
        code = (
            f"(local.set $v{index} "
            f"(i64.{_ARITHMETIC[op]} (local.get $v{index}) {value}))"
        )
        return code, None

    def _while(self, expr: While) -> str:
        cycle = self._label
        self._label += 1
        cond, cond_ty = self._expr(expr.cond, want_value=True)
        if cond_ty != BOOL:
            raise WasmUnsupportedError("while condition must be a bool", expr)
        body, _ty = self._block(expr.body, want_value=False)
        return (
            f"(block $break{cycle} "
            f"(loop $continue{cycle} "
            f"(br_if $break{cycle} (i32.eqz {cond})) "
            f"{body} "
            f"(br $continue{cycle})))"
        )


def create_host_linker(
    wasmtime: Any, engine: Any, store: Any, output: list[str]
) -> Any:
    """Build a ``env`` host with the four printing imports the module needs.

    The module always imports these four; a host that only wants to call
    exported functions can pass a throwaway list for ``output``.
    """

    linker = wasmtime.Linker(engine)

    def define(name: str, params: list[Any], results: list[Any], fn: Any) -> None:
        ty = wasmtime.FuncType(params, results)
        linker.define(
            store, "env", name, wasmtime.Func(store, ty, fn, access_caller=True)
        )

    def read_bytes(caller: Any, pointer: int, length: int) -> bytes:
        memory = caller.get("memory")
        return bytes(memory.read(caller, pointer + 4, pointer + 4 + length))

    define(
        "__poly_print_i64",
        [wasmtime.ValType.i64()],
        [],
        lambda caller, value: output.append(str(int(value))),
    )
    define(
        "__poly_print_bool",
        [wasmtime.ValType.i32()],
        [],
        lambda caller, value: output.append("true" if value else "false"),
    )
    define(
        "__poly_print_str",
        [wasmtime.ValType.i32(), wasmtime.ValType.i32()],
        [],
        lambda caller, pointer, length: output.append(
            read_bytes(caller, pointer, length).decode("utf-8", "replace")
        ),
    )
    define("__poly_print_newline", [], [], lambda caller: output.append("\n"))
    return linker


class WasmBackend(BackendBase):
    """Compile a program to WAT and instantiate it with wasmtime.

    ``optimization`` picks the engine's Cranelift settings: ``"speed"``
    (default), ``"size"`` (``speed_and_size``) or ``"none"`` which disables
    optimisation for debugging. The generated module exports every top-level
    function, ``memory``, ``polyglot_alloc``/``polyglot_free``/
    ``polyglot_reset`` and, when a zero-argument ``main`` exists,
    ``polyglot_run``.
    """

    name = "wasm"

    def __init__(self, *, trusted: bool = True, optimization: str = "speed") -> None:
        super().__init__(trusted=trusted)
        if optimization not in {"speed", "size", "none"}:
            raise ValueError(
                f"optimization must be 'speed', 'size' or 'none', got {optimization!r}"
            )
        self.optimization = optimization

    def _engine(self) -> Any:
        import wasmtime

        config = wasmtime.Config()
        config.wasm_bulk_memory = True
        if self.optimization == "none":
            config.optimization_level = 0
        else:
            config.optimization_level = 2
            config.cranelift_opt_level = (
                "speed_and_size" if self.optimization == "size" else "speed"
            )
        return wasmtime.Engine(config)

    def compile(
        self,
        program: Program,
        module_name: str = "polyglot_wasm",
        *,
        capture_output: bool = True,
    ) -> dict[str, Any]:
        self._check_trust()
        codegen = WasmCodegen()
        wat = codegen.generate(program)
        try:
            import wasmtime
        except ImportError as error:  # pragma: no cover - depends on env
            raise WasmRuntimeUnavailableError(
                "the wasm backend needs wasmtime; install polyglot-lang[wasm]"
            ) from error

        engine = self._engine()
        store = wasmtime.Store(engine)
        output: list[str] = []
        linker = create_host_linker(wasmtime, engine, store, output)

        try:
            module = wasmtime.Module(engine, wat)
            instance = linker.instantiate(store, module)
        except Exception as error:
            raise WasmCompileError(
                f"failed to instantiate the generated WASM module: {error}"
            ) from error

        exports = instance.exports(store)
        memory = exports["memory"]

        def make_function(name: str, signature: _Signature) -> Any:
            return _wrap_export(
                exports[name], store, memory, exports, signature.params, signature.ret
            )

        namespace: dict[str, Any] = {}
        for name in codegen.exported_fns:
            namespace[name] = make_function(name, codegen._signatures[name])
        if "polyglot_run" in exports:
            signature = codegen._signatures["main"]
            namespace["polyglot_run"] = _wrap_export(
                exports["polyglot_run"],
                store,
                memory,
                exports,
                (),
                signature.ret,
            )
        namespace["memory"] = memory
        namespace["polyglot_alloc"] = lambda size: exports["polyglot_alloc"](
            store, size
        )
        namespace["polyglot_free"] = lambda pointer: exports["polyglot_free"](
            store, pointer
        )
        namespace["polyglot_reset"] = lambda: exports["polyglot_reset"](store)
        namespace["__wat"] = wat
        namespace["__source_map"] = dict(codegen.source_map)
        namespace["__stdout"] = output
        namespace["__capture_output"] = capture_output
        return namespace


def _write_string(store: Any, memory: Any, alloc: Any, value: str) -> int:
    encoded = value.encode("utf-8")
    pointer = alloc(len(encoded) + 5)
    memory.write(store, bytearray(len(encoded).to_bytes(4, "little")), pointer)
    memory.write(store, bytearray(encoded), pointer + 4)
    return pointer


def _read_string(store: Any, memory: Any, pointer: int) -> str:
    header = bytearray(memory.read(store, pointer, pointer + 4))
    length = int.from_bytes(header, "little")
    return bytes(memory.read(store, pointer + 4, pointer + 4 + length)).decode(
        "utf-8", "replace"
    )


def _wrap_export(
    function: Any,
    store: Any,
    memory: Any,
    exports: Any,
    params: tuple[str, ...],
    ret: str | None,
) -> Any:
    def wrapper(*args: Any) -> Any:
        if len(args) != len(params):
            raise TypeError(f"expected {len(params)} arguments, got {len(args)}")
        converted = []
        owns: list[int] = []
        for value, param_type in zip(args, params):
            if param_type == BOOL:
                if not isinstance(value, (bool, int)):
                    raise TypeError("bool parameters expect bool or int")
                converted.append(int(bool(value)))
            elif param_type == STR:
                if not isinstance(value, str):
                    raise TypeError("String parameters expect str")
                pointer = _write_string(
                    store,
                    memory,
                    lambda size: exports["polyglot_alloc"](store, size),
                    value,
                )
                owns.append(pointer)
                converted.append(pointer)
            else:
                if not isinstance(value, int) or isinstance(value, bool):
                    raise TypeError("i64 parameters expect int")
                converted.append(value)
        try:
            result = function(store, *converted)
        finally:
            for pointer in owns:
                exports["polyglot_free"](store, pointer)
        if ret == BOOL:
            return bool(result)
        if ret == STR:
            return _read_string(store, memory, int(result))
        return result

    return wrapper


__all__ = [
    "WasmBackend",
    "WasmCodegen",
    "WasmCompileError",
    "WasmRuntimeUnavailableError",
    "WasmUnavailableError",
    "WasmUnsupportedError",
]
