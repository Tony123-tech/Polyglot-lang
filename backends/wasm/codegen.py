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
    Break,
    Call,
    CompoundAssign,
    Continue,
    Expr,
    ExprStmt,
    FnDecl,
    For,
    Ident,
    IfExpr,
    ItemStmt,
    LetStmt,
    LitBool,
    LitFloat,
    LitInt,
    LitStr,
    MacroCall,
    Paren,
    PatIdent,
    PatTuple,
    PatWildcard,
    Program,
    Return,
    TryBlock,
    TupleExpr,
    Type,
    TypeMask,
    TypeName,
    TypeTuple,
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
F64 = "f64"

_WAT_TYPE = {I64: "i64", BOOL: "i32", STR: "i32", F64: "f64"}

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
        if ty.name == "f64":
            return F64
        if ty.name == "bool":
            return BOOL
        if ty.name in {"String", "str"}:
            return STR
        if ty.name in {"Iterator", "Generator"}:
            if ty.args and (
                isinstance(ty.args[0], TypeTuple)
                or (
                    isinstance(ty.args[0], TypeName)
                    and ty.args[0].name in {"i64", "f64", "bool", "String"}
                )
            ):
                # A generator handle is an i32 frame pointer, not an element.
                return BOOL
            raise WasmUnsupportedError(
                "generators on the wasm lane yield i64, f64, bool, String or "
                "a tuple of i64",
                node,
            )
    if isinstance(ty, TypeTuple):
        if ty.elems and all(
            isinstance(elem, TypeName) and elem.name == "i64" for elem in ty.elems
        ):
            # A tuple is a pointer to consecutive eight-byte i64 fields.
            return BOOL
        raise WasmUnsupportedError(
            "wasm tuples hold i64 fields only; other tuple elements are not supported",
            node,
        )
    raise WasmUnsupportedError(
        f"type {ty!r} is not supported (only i64, f64, bool, String and i64 tuples)",
        node,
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
        self._option_cells: dict[int, int] = {}
        self._generator_fns: set[str] = set()
        self._generator = False
        self._generator_elem_ty = I64
        self._gen_elem_by_fn: dict[str, str] = {}
        self._gen_tuple_by_fn: dict[str, tuple[str, ...]] = {}
        self._tuple_cells: dict[int, int] = {}
        self._generator_local = 0
        self._gen_step_ids: dict[str, int] = {}
        self._break_labels: list[str] = []
        self._continue_labels: list[str] = []
        self._break_cleanups: list[str] = []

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

        self._gen_elem_by_fn = {}
        self._gen_tuple_by_fn = {}
        self._tuple_cells = {}
        for item in program.items:
            if (
                isinstance(item, FnDecl)
                and isinstance(item.ret, TypeName)
                and item.ret.name in {"Iterator", "Generator"}
                and len(item.ret.args) == 1
            ):
                elem = _wasm_type(item.ret.args[0], item)
                if elem is not None:
                    self._gen_elem_by_fn[item.name] = elem
                inner = item.ret.args[0]
                if isinstance(inner, TypeTuple):
                    self._gen_tuple_by_fn[item.name] = tuple(
                        _wasm_type(elem_ty, item) or I64 for elem_ty in inner.elems
                    )
        generator_names = [
            name for name in self._signatures if name in self._generator_fns
        ]
        self._gen_step_ids = {name: index for index, name in enumerate(generator_names)}

        # Emit the functions first: that is what discovers the string
        # literals, and the heap must start after the data segment.
        function_lines: list[str] = []
        for name, signature in self._signatures.items():
            function_lines.extend(self._function(name, signature))
        function_lines.extend(self._run_wrapper())

        heap_base = align(self._string_end)
        lines = ["(module"]
        lines.extend(host_imports())
        if self._generator_fns:
            lines.append("  (type $gen_step_t (func (param i32) (result i32)))")
            lines.append(f"  (table {len(generator_names)} funcref)")
            elements = " ".join(
                f"$gen_step{self._gen_step_ids[name]}" for name in generator_names
            )
            lines.append(f"  (elem (i32.const 0) func {elements})")
        lines.extend(render_runtime(heap_base, heap_pages(heap_base)))
        if self._generator_fns:
            lines.extend(self._generator_runtime())
        lines.extend(function_lines)
        lines.append(render_data_segment(self._strings, self._string_end))
        lines.append(")")
        return "\n".join(lines) + "\n"

    # ---- generators --------------------------------------------------------

    def _option_cell(self, node: Any) -> int:
        """Reserve one static sixteen-byte Option cell per call site."""
        key = id(node)
        cell = self._option_cells.get(key)
        if cell is None:
            cell = align(self._string_end, 8)
            self._option_cells[key] = cell
            self._string_end = cell + 16
        return cell

    def _tuple_cell(self, node: Any, arity: int) -> int:
        """Reserve one static buffer for a tuple literal."""
        key = id(node)
        cell = self._tuple_cells.get(key)
        if cell is None:
            cell = align(self._string_end, 8)
            self._tuple_cells[key] = cell
            self._string_end = cell + 8 * arity
        return cell

    def _generator_runtime(self) -> list[str]:
        """Generic step entry for a suspended-frame generator.

        Each generator's constructor allocates a frame: pc at 0, step-table
        index at 4, the yielded value at 8, and one eight-byte slot per WAT
        local from offset 16. Every `resume`/`send` call site owns a static
        sixteen-byte Option cell in the data segment, so calls never allocate
        and two live results from different sites do not alias. `__gen_step`
        dispatches to the generator's own step function through the table, so
        a `for` loop can advance any generator handle without knowing which
        function created it.
        """
        return [
            "  (func $__gen_option (param $cell i32) (param $tag i32) (param $value i64) (result i32)",
            "    (i32.store (local.get $cell) (local.get $tag))",
            "    (i64.store offset=8 (local.get $cell) (local.get $value))",
            "    (local.get $cell)",
            "  )",
            "  (func $__gen_resume (param $p i32) (param $cell i32) (result i32)",
            "    (if (result i32) (call $__gen_step (local.get $p))",
            "      (then (call $__gen_option (local.get $cell) (i32.const 1)",
            "        (i64.load offset=8 (local.get $p))))",
            "      (else (call $__gen_option (local.get $cell) (i32.const 0) (i64.const 0))))",
            "  )",
            "  (func $__gen_send (param $p i32) (param $value i64) (param $cell i32) (result i32)",
            "    (i64.store offset=8 (local.get $p) (local.get $value))",
            "    (if (result i32) (call $__gen_step (local.get $p))",
            "      (then (call $__gen_option (local.get $cell) (i32.const 1)",
            "        (i64.load offset=8 (local.get $p))))",
            "      (else (call $__gen_option (local.get $cell) (i32.const 0) (i64.const 0))))",
            "  )",
            "  (func $__gen_set_sent (param $p i32) (param $value i64)",
            "    (i64.store offset=8 (local.get $p) (local.get $value))",
            "  )",
            "  (func $__gen_some (param $p i32) (result i32)",
            "    (i32.ne (i32.load (local.get $p)) (i32.const 0))",
            "  )",
            "  (func $__gen_value (param $p i32) (result i64)",
            "    (i64.load offset=8 (local.get $p))",
            "  )",
            "  (func $__gen_value_str (param $p i32) (result i32)",
            "    (i32.wrap_i64 (i64.load offset=8 (local.get $p)))",
            "  )",
            "  (func $__gen_value_bool (param $p i32) (result i32)",
            "    (i32.wrap_i64 (i64.load offset=8 (local.get $p)))",
            "  )",
            "  (func $__gen_value_f64 (param $p i32) (result f64)",
            "    (f64.reinterpret_i64 (i64.load offset=8 (local.get $p)))",
            "  )",
            "  (func $__gen_to_i64 (param $value i32) (result i64)",
            "    (i64.extend_i32_u (local.get $value))",
            "  )",
            "  (func $__gen_f64_to_i64 (param $value f64) (result i64)",
            "    (i64.reinterpret_f64 (local.get $value))",
            "  )",
            "  (func $__gen_step (param $p i32) (result i32)",
            "    (call_indirect (type $gen_step_t)",
            "      (local.get $p)",
            "      (i32.load offset=4 (local.get $p)))",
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
                if stmt.value is not None:
                    self._scan_nested(stmt.value)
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

    def _gen_elem_of(self, iter_expr: Any) -> str:
        if isinstance(iter_expr, Call) and isinstance(iter_expr.func, Ident):
            elem = self._gen_elem_by_fn.get(iter_expr.func.name)
            if elem is not None:
                return elem
        return I64

    def _tuple_elems_of(self, iter_expr: Any) -> tuple[str, ...] | None:
        if isinstance(iter_expr, Call) and isinstance(iter_expr.func, Ident):
            return self._gen_tuple_by_fn.get(iter_expr.func.name)
        return None

    def _scan_for(self, expr: For) -> None:
        tuple_elems = self._tuple_elems_of(expr.iter)
        if isinstance(expr.pattern, PatTuple):
            if tuple_elems is None or len(tuple_elems) != len(expr.pattern.elems):
                raise WasmUnsupportedError(
                    "a tuple for-pattern needs a tuple generator of the same arity",
                    expr,
                )
            for sub, elem_ty in zip(expr.pattern.elems, tuple_elems):
                if not isinstance(sub, PatIdent):
                    raise WasmUnsupportedError(
                        "tuple for-patterns bind plain names only", expr
                    )
                if sub.name not in self._locals:
                    self._add_local(sub.name, elem_ty)
        elif isinstance(expr.pattern, PatIdent):
            if expr.pattern.name not in self._locals:
                self._add_local(expr.pattern.name, self._gen_elem_of(expr.iter))
        else:
            raise WasmUnsupportedError(
                "only a plain name or tuple is supported as a for-loop pattern",
                expr,
            )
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
        if isinstance(expr, LitFloat):
            return F64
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
        if isinstance(expr, TupleExpr):
            for elem in expr.elems:
                if self._infer(elem, expr) != I64:
                    raise WasmUnsupportedError("wasm tuples hold i64 fields only", expr)
            return BOOL
        if isinstance(expr, Yield):
            return self._generator_elem_ty
        if isinstance(expr, Call):
            if not isinstance(expr.func, Ident):
                raise WasmUnsupportedError("indirect calls are not supported", expr)
            builtin = self._builtin_type(expr)
            if builtin is not None:
                return builtin[1]
            runtime = {
                "__gen_resume": BOOL,
                "__gen_send": BOOL,
                "__gen_some": BOOL,
                "__gen_set_sent": None,
                "__gen_value": I64,
                "__gen_value_str": STR,
                "__gen_value_bool": BOOL,
                "__gen_value_f64": F64,
                "__gen_to_i64": I64,
                "__gen_f64_to_i64": I64,
            }.get(expr.func.name)
            if runtime is not None:
                return runtime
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

    # ---- generator state machines -----------------------------------------

    @staticmethod
    def _slot(index: int) -> int:
        return 16 + 8 * index

    def _gen_new_state(self, code: list[str]) -> int:
        self._gen_states.append(code)
        return len(self._gen_states) - 1

    def _gen_goto(self, target: int) -> list[str]:
        return [
            f"(local.set $pc (i32.const {target}))",
            "(br $dispatch)",
        ]

    def _gen_store_local(self, index: int, ty: str) -> str:
        value = f"(local.get $v{index})"
        if ty == F64:
            return (
                f"(i64.store offset={self._slot(index)} (local.get $p) "
                f"(i64.reinterpret_f64 {value}))"
            )
        op = "i64.store" if ty == I64 else "i32.store"
        return f"({op} offset={self._slot(index)} (local.get $p) {value})"

    @staticmethod
    def _gen_load_local_into(index: int, ty: str) -> str:
        load = f"(i64.load offset={WasmCodegen._slot(index)} (local.get $p))"
        if ty == F64:
            load = f"(f64.reinterpret_i64 {load})"
        elif ty != I64:
            load = f"(i32.wrap_i64 {load})"
        return f"(local.set $v{index} {load})"

    def _gen_store_locals(self) -> list[str]:
        return [self._gen_store_local(index, ty) for index, ty in self._generator_slots]

    def _gen_bits(self, value: str, ty: str, *, already_bits: bool = False) -> str:
        if already_bits or ty == I64:
            return value
        if ty == F64:
            return f"(i64.reinterpret_f64 {value})"
        return f"(i64.extend_i32_u {value})"

    @staticmethod
    def _gen_from_bits(load: str, ty: str) -> str:
        if ty == F64:
            return f"(f64.reinterpret_i64 {load})"
        if ty == I64:
            return load
        return f"(i32.wrap_i64 {load})"

    def _gen_yield_state(
        self, value: str, next_state: int, *, already_bits: bool = False
    ) -> int:
        stored = self._gen_bits(
            value, self._generator_elem_ty, already_bits=already_bits
        )
        code = [
            f"(i64.store offset=8 (local.get $p) {stored})",
            *self._gen_store_locals(),
            f"(i32.store (local.get $p) (i32.const {next_state}))",
            "(return (i32.const 1))",
        ]
        return self._gen_new_state(code)

    def _gen_condition_state(self, cond: str, then_state: int, else_state: int) -> int:
        return self._gen_new_state(
            [
                f"(if {cond}",
                f"  (then {self._gen_inline(self._gen_goto(then_state))})",
                f"  (else {self._gen_inline(self._gen_goto(else_state))}))",
            ]
        )

    @staticmethod
    def _gen_inline(lines: list[str]) -> str:
        return " ".join(lines)

    def _gen_block(self, block: Block, next_state: int) -> int:
        entry = next_state
        if block.tail is not None:
            entry = self._gen_stmt(ExprStmt(0, 0, block.tail), entry)
        for stmt in reversed(block.stmts):
            entry = self._gen_stmt(stmt, entry)
        return entry

    def _gen_branch(self, branch: Any, next_state: int) -> int:
        if branch is None:
            return next_state
        if isinstance(branch, Block):
            return self._gen_block(branch, next_state)
        if isinstance(branch, IfExpr):
            cond, _ = self._expr(branch.cond, want_value=True)
            then_state = self._gen_block(branch.then_block, next_state)
            else_state = self._gen_branch(branch.else_branch, next_state)
            return self._gen_condition_state(cond, then_state, else_state)
        raise WasmUnsupportedError(
            f"if branch {type(branch).__name__} is not supported in a generator",
            branch,
        )

    def _gen_while(self, node: While, next_state: int) -> int:
        cond_state = self._gen_new_state([])
        break_state = next_state
        self._gen_loops.append((break_state, cond_state, ""))
        try:
            body_state = self._gen_block(node.body, cond_state)
        finally:
            self._gen_loops.pop()
        cond, _ = self._expr(node.cond, want_value=True)
        self._gen_states[cond_state] = [
            f"(if {cond}",
            f"  (then {self._gen_inline(self._gen_goto(body_state))})",
            f"  (else {self._gen_inline(self._gen_goto(break_state))}))",
        ]
        return cond_state

    def _gen_for(self, node: For, next_state: int) -> int:
        tuple_elems = self._tuple_elems_of(node.iter)
        if isinstance(node.pattern, PatTuple):
            if tuple_elems is None or len(tuple_elems) != len(node.pattern.elems):
                raise WasmUnsupportedError(
                    "a tuple for-pattern needs a tuple generator of the same arity",
                    node,
                )
            for sub in node.pattern.elems:
                if not isinstance(sub, PatIdent):
                    raise WasmUnsupportedError(
                        "tuple for-patterns bind plain names only", node
                    )
        elif not isinstance(node.pattern, PatIdent):
            raise WasmUnsupportedError(
                "only a plain name or tuple is supported as a for-loop pattern",
                node,
            )
        iter_code, iter_ty = self._expr(node.iter, want_value=True)
        if iter_ty != BOOL:
            raise WasmUnsupportedError(
                "`for` in a wasm generator needs an `Iterator<i64>`", node
            )
        it_name = f"__yield_it_{node.line}_{node.col}"
        it_index = self._add_local(it_name, BOOL)
        self._generator_slots.append((it_index, BOOL))
        loop_state = self._gen_new_state([])
        break_state = next_state
        cleanup = f"(call $__poly_free (local.get $v{it_index}))"
        self._gen_loops.append((break_state, loop_state, cleanup))
        try:
            body_state = self._gen_block(node.body, loop_state)
        finally:
            self._gen_loops.pop()
        bind: list[str] = []
        if isinstance(node.pattern, PatTuple):
            pointer = f"(i32.wrap_i64 (i64.load offset=8 (local.get $v{it_index})))"
            for index, sub in enumerate(node.pattern.elems):
                assert isinstance(sub, PatIdent)
                bind.append(
                    f"(local.set $v{self._locals[sub.name][0]} "
                    f"(i64.load offset={8 * index} {pointer}))"
                )
        else:
            elem = self._gen_elem_of(node.iter)
            load = self._gen_from_bits(
                f"(i64.load offset=8 (local.get $v{it_index}))", elem
            )
            bind.append(f"(local.set $v{self._locals[node.pattern.name][0]} {load})")
        # Advance the inner iterator before reading its cell. Reading first
        # yields the previous element (or zero on the first resume) because
        # `__gen_step` is what writes offset 8.
        self._gen_states[loop_state] = [
            f"(if (i32.eqz (call $__gen_step (local.get $v{it_index})))",
            f"  (then (call $__poly_free (local.get $v{it_index}))",
            f"    {self._gen_inline(self._gen_goto(next_state))})",
            "  (else",
            *["    " + line for line in bind],
            f"    {self._gen_inline(self._gen_goto(body_state))}))",
        ]
        return self._gen_new_state(
            [
                f"(local.set $v{it_index} {iter_code})",
                *self._gen_goto(loop_state),
            ]
        )

    def _gen_yield_from(self, expr: YieldFrom, next_state: int) -> int:
        sub_index = self._add_local(f"__yield_from_{id(expr)}", BOOL)
        self._generator_slots.append((sub_index, BOOL))
        loop_state = self._gen_new_state([])
        yield_state = self._gen_yield_state(
            f"(i64.load offset=8 (local.get $v{sub_index}))",
            loop_state,
            already_bits=True,
        )
        init_state = self._gen_new_state(
            [
                f"(local.set $v{sub_index} {self._expr(expr.value, want_value=True)[0]})",
                *self._gen_goto(loop_state),
            ]
        )
        self._gen_states[loop_state] = [
            f"(call $__gen_set_sent (local.get $v{sub_index}) "
            f"(i64.load offset=8 (local.get $p)))",
            f"(if (call $__gen_step (local.get $v{sub_index}))",
            f"  (then {self._gen_inline(self._gen_goto(yield_state))})",
            "  (else",
            f"    (call $__poly_free (local.get $v{sub_index}))",
            f"    {self._gen_inline(self._gen_goto(next_state))}))",
        ]
        return init_state

    def _gen_stmt(self, stmt: Any, next_state: int) -> int:
        if isinstance(stmt, ExprStmt):
            if isinstance(stmt.expr, (Break, Continue)):
                if not self._gen_loops:
                    raise WasmUnsupportedError(
                        f"`{type(stmt.expr).__name__.lower()}` outside a loop",
                        stmt,
                    )
                if isinstance(stmt.expr, Break):
                    break_state, _continue, cleanup = self._gen_loops[-1]
                    if cleanup:
                        return self._gen_new_state(
                            [cleanup, *self._gen_goto(break_state)]
                        )
                    return break_state
                return self._gen_loops[-1][1]
            if isinstance(stmt.expr, Yield):
                if not self._generator:
                    raise WasmUnsupportedError("`yield` outside a generator", stmt)
                value, ty = self._expr(stmt.expr.value, want_value=True)
                if ty != self._generator_elem_ty:
                    raise WasmUnsupportedError(
                        f"generator yields {self._generator_elem_ty} but the "
                        f"value is {ty}",
                        stmt,
                    )
                return self._gen_yield_state(value, next_state)
            if isinstance(stmt.expr, YieldFrom):
                if not self._generator:
                    raise WasmUnsupportedError("`yield from` outside a generator", stmt)
                return self._gen_yield_from(stmt.expr, next_state)
            if isinstance(stmt.expr, While):
                return self._gen_while(stmt.expr, next_state)
            if isinstance(stmt.expr, IfExpr):
                cond, _ = self._expr(stmt.expr.cond, want_value=True)
                then_state = self._gen_block(stmt.expr.then_block, next_state)
                else_state = self._gen_branch(stmt.expr.else_branch, next_state)
                return self._gen_condition_state(cond, then_state, else_state)
            if isinstance(stmt.expr, For):
                return self._gen_for(stmt.expr, next_state)
        if isinstance(stmt, While):
            return self._gen_while(stmt, next_state)
        if isinstance(stmt, For):
            return self._gen_for(stmt, next_state)
        if isinstance(stmt, IfExpr):
            cond, _ = self._expr(stmt.cond, want_value=True)
            then_state = self._gen_block(stmt.then_block, next_state)
            else_state = self._gen_branch(stmt.else_branch, next_state)
            return self._gen_condition_state(cond, then_state, else_state)
        if isinstance(stmt, (Break, Continue)):
            if not self._gen_loops:
                raise WasmUnsupportedError(
                    f"`{type(stmt).__name__.lower()}` outside a loop", stmt
                )
            if isinstance(stmt, Break):
                break_state, _continue, cleanup = self._gen_loops[-1]
                if cleanup:
                    return self._gen_new_state([cleanup, *self._gen_goto(break_state)])
                return break_state
            return self._gen_loops[-1][1]
        if isinstance(stmt, LetStmt) and isinstance(stmt.value, Yield):
            name = self._binding_name(stmt.pattern, stmt)
            index, ty = self._locals[name]
            if ty != self._generator_elem_ty:
                raise WasmUnsupportedError(
                    f"the generator yields {self._generator_elem_ty} but "
                    f"local {name!r} is {ty}",
                    stmt,
                )
            load = self._gen_from_bits("(i64.load offset=8 (local.get $p))", ty)
            assign_state = self._gen_new_state(
                [
                    f"(local.set $v{index} {load})",
                    *self._gen_goto(next_state),
                ]
            )
            value, _ty = self._expr(stmt.value.value, want_value=True)
            return self._gen_yield_state(value, assign_state)
        if (
            isinstance(stmt, Assign)
            and isinstance(stmt.value, Yield)
            and isinstance(stmt.target, Ident)
        ):
            index, ty = self._locals[stmt.target.name]
            load = self._gen_from_bits("(i64.load offset=8 (local.get $p))", ty)
            assign_state = self._gen_new_state(
                [
                    f"(local.set $v{index} {load})",
                    *self._gen_goto(next_state),
                ]
            )
            value, _ty = self._expr(stmt.value.value, want_value=True)
            return self._gen_yield_state(value, assign_state)
        if isinstance(stmt, Return):
            return self._gen_new_state(["(return (i32.const 0))"])
        code = self._statement(stmt)
        return self._gen_new_state([f"    {code}", *self._gen_goto(next_state)])

    def _generator_function(self, name: str, signature: _Signature) -> list[str]:
        decl = signature.decl
        step_id = self._gen_step_ids[name]
        self._locals = {}
        self._local_decls = []
        self._next_local_index = 2 + len(decl.params)
        self._generator_slots = []
        for index, param in enumerate(decl.params):
            param_name = self._binding_name(param.pattern, param)
            if param_name == "_":
                param_name = f"__ignored_{index}"
            self._locals[param_name] = (index + 2, signature.params[index])
            self._generator_slots.append((index + 2, signature.params[index]))
        if (
            isinstance(decl.ret, TypeName)
            and decl.ret.name in {"Iterator", "Generator"}
            and len(decl.ret.args) == 1
        ):
            self._generator_elem_ty = _wasm_type(decl.ret.args[0], decl) or I64
        else:
            self._generator_elem_ty = I64
        self._scan_locals(decl.body)
        self._generator_slots.extend(self._local_decls)
        self._gen_states = []
        self._gen_loops = []
        self._generator = True
        self._gen_step_index = step_id
        try:
            done_state = self._gen_new_state(["(return (i32.const 0))"])
            entry_state = self._gen_block(decl.body, done_state)
        finally:
            self._generator = False

        max_index = max((index for index, _ty in self._generator_slots), default=1)
        frame_bytes = 16 + 8 * (max_index + 1)

        constructor = [
            f'  (func $fn{signature.function_id} (export "{name}")',
        ]
        for index, param in enumerate(decl.params):
            constructor.append(f"    (param $v{index} {_wat(signature.params[index])})")
        constructor.append("    (result i32)")
        constructor.append("    (local $p i32)")
        constructor.append(
            f"    (local.set $p (call $__poly_alloc (i32.const {frame_bytes})))"
        )
        constructor.append(f"    (i32.store (local.get $p) (i32.const {entry_state}))")
        constructor.append(
            f"    (i32.store offset=4 (local.get $p) (i32.const {step_id}))"
        )
        constructor.append("    (i64.store offset=8 (local.get $p) (i64.const 0))")
        constructor.append("    (i32.store offset=16 (local.get $p) (i32.const 0))")
        for index, param in enumerate(decl.params):
            param_name = self._binding_name(param.pattern, param)
            if param_name == "_":
                continue
            ty = signature.params[index]
            value = f"(local.get $v{index})"
            if ty == F64:
                constructor.append(
                    f"    (i64.store offset={self._slot(index + 2)} "
                    f"(local.get $p) (i64.reinterpret_f64 {value}))"
                )
            else:
                op = "i64.store" if ty == I64 else "i32.store"
                constructor.append(
                    f"    ({op} offset={self._slot(index + 2)} (local.get $p) {value})"
                )
        constructor.extend(["    (local.get $p)", "  )"])

        step = [
            f"  (func $gen_step{step_id} (param $p i32) (result i32)",
            "    (local $pc i32)",
        ]
        for index, ty in self._generator_slots:
            if index < 2 + len(decl.params):
                step.append(f"    (local $v{index} {_wat(ty)})")
        for index, ty in self._local_decls:
            step.append(f"    (local $v{index} {_wat(ty)})")
        step.append("    (local.set $pc (i32.load (local.get $p)))")
        step.append(f"    (if (i32.eq (local.get $pc) (i32.const {entry_state}))")
        step.append("      (then")
        for index, ty in self._generator_slots:
            if index < 2 + len(decl.params):
                step.append(f"        {self._gen_load_local_into(index, ty)}")
        step.append("      )")
        step.append("      (else")
        for index, ty in self._generator_slots:
            step.append(f"        {self._gen_load_local_into(index, ty)}")
        step.append("      ))")
        step.append("    (block $done")
        step.append("      (loop $dispatch")
        for state_id, code in enumerate(self._gen_states):
            step.append(f"        (if (i32.eq (local.get $pc) (i32.const {state_id}))")
            step.append("          (then")
            for line in code:
                step.append(f"            {line}")
            step.append("          ))")
        step.append("        (br $done))")
        step.append("    )")
        step.append("    (i32.const 0)")
        step.append("  )")
        return constructor + step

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

        if name in self._generator_fns:
            return self._generator_function(name, signature)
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
        """`for x in generator()` advances a suspended frame one step at a time."""
        tuple_elems = self._tuple_elems_of(stmt.iter)
        if isinstance(stmt.pattern, PatTuple):
            if tuple_elems is None or len(tuple_elems) != len(stmt.pattern.elems):
                raise WasmUnsupportedError(
                    "a tuple for-pattern needs a tuple generator of the same arity",
                    stmt,
                )
            for sub in stmt.pattern.elems:
                if not isinstance(sub, PatIdent):
                    raise WasmUnsupportedError(
                        "tuple for-patterns bind plain names only", stmt
                    )
        elif not isinstance(stmt.pattern, PatIdent):
            raise WasmUnsupportedError(
                "only a plain name or tuple is supported as a for-loop pattern",
                stmt,
            )
        it_index, _ = self._locals["__gen_it"]
        iter_code, iter_ty = self._expr(stmt.iter, want_value=True)
        if iter_ty != BOOL:
            raise WasmUnsupportedError(
                "`for` on the wasm lane needs an `Iterator<i64>`", stmt
            )
        bind: list[str] = []
        if isinstance(stmt.pattern, PatTuple):
            pointer = f"(i32.wrap_i64 (i64.load offset=8 (local.get $v{it_index})))"
            for index, sub in enumerate(stmt.pattern.elems):
                assert isinstance(sub, PatIdent)
                bind.append(
                    f"(local.set $v{self._locals[sub.name][0]} "
                    f"(i64.load offset={8 * index} {pointer}))"
                )
        else:
            elem = self._gen_elem_of(stmt.iter)
            load = self._gen_from_bits(
                f"(i64.load offset=8 (local.get $v{it_index}))", elem
            )
            bind.append(f"(local.set $v{self._locals[stmt.pattern.name][0]} {load})")
        self._break_labels.append(f"$exit_{id(stmt)}")
        self._continue_labels.append(f"$loop_{id(stmt)}")
        self._break_cleanups.append(f"(call $__poly_free (local.get $v{it_index}))")
        try:
            body, _ = self._block(stmt.body, want_value=False)
        finally:
            self._break_labels.pop()
            self._continue_labels.pop()
            self._break_cleanups.pop()
        return (
            f"(block $exit_{id(stmt)} "
            f"(local.set $v{it_index} {iter_code}) "
            f"(loop $loop_{id(stmt)} "
            f"(br_if $exit_{id(stmt)} "
            f"(i32.eqz (call $__gen_step (local.get $v{it_index})))) "
            f"{' '.join(bind)} "
            f"{body} "
            f"(br $loop_{id(stmt)})) "
            f"(call $__poly_free (local.get $v{it_index})))"
        )

    # ---- expressions -------------------------------------------------------

    def _expr(self, expr: Expr | None, *, want_value: bool) -> tuple[str, str | None]:
        if expr is None:
            raise WasmUnsupportedError("missing expression")
        if isinstance(expr, LitInt):
            return f"(i64.const {expr.value})", I64
        if isinstance(expr, LitBool):
            return f"(i32.const {1 if expr.value else 0})", BOOL
        if isinstance(expr, LitFloat):
            return f"(f64.const {expr.value})", F64
        if isinstance(expr, LitStr):
            return f"(i32.const {self._string_ptr(expr.value)})", STR
        if isinstance(expr, Ident):
            if expr.name not in self._locals:
                raise WasmUnsupportedError(f"unknown local {expr.name!r}", expr)
            index, ty = self._locals[expr.name]
            return f"(local.get $v{index})", ty
        if isinstance(expr, Paren):
            return self._expr(expr.inner, want_value=want_value)
        if isinstance(expr, TupleExpr):
            cell = self._tuple_cell(expr, len(expr.elems))
            stores: list[str] = []
            for index, elem in enumerate(expr.elems):
                value, ty = self._expr(elem, want_value=True)
                if ty != I64:
                    raise WasmUnsupportedError("wasm tuples hold i64 fields only", expr)
                stores.append(
                    f"(i64.store offset={8 * index} (i32.const {cell}) {value})"
                )
            return (
                f"(block (result i32) {' '.join(stores)} (i32.const {cell}))",
                BOOL,
            )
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
        if isinstance(expr, Break):
            if not self._break_labels:
                raise WasmUnsupportedError("`break` outside a loop", expr)
            cleanup = self._break_cleanups[-1]
            if cleanup:
                return f"{cleanup} (br {self._break_labels[-1]})", None
            return f"(br {self._break_labels[-1]})", None
        if isinstance(expr, Continue):
            if not self._continue_labels:
                raise WasmUnsupportedError("`continue` outside a loop", expr)
            return f"(br {self._continue_labels[-1]})", None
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
            if ty == F64:
                return f"(f64.neg {operand})", F64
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
            if left_ty == F64:
                op = {
                    "==": "eq",
                    "!=": "ne",
                    "<": "lt",
                    "<=": "le",
                    ">": "gt",
                    ">=": "ge",
                }[expr.op]
                return f"(f64.{op} {left} {right})", BOOL
            prefix = "i64" if left_ty == I64 else "i32"
            return f"({prefix}.{_COMPARISON[expr.op]} {left} {right})", BOOL

        if expr.op in _ARITHMETIC:
            if left_ty != right_ty:
                raise WasmUnsupportedError(
                    f"mismatched operand types {left_ty} and {right_ty}", expr
                )
            if left_ty == F64:
                if expr.op == "%":
                    raise WasmUnsupportedError(
                        "remainder is not supported for f64", expr
                    )
                op = {
                    "+": "add",
                    "-": "sub",
                    "*": "mul",
                    "/": "div",
                }[expr.op]
                return f"(f64.{op} {left} {right})", F64
            if left_ty not in {I64, BOOL}:
                raise WasmUnsupportedError(
                    "arithmetic needs i64, f64 or bool operands", expr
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
        if name in {"try_print", "try_eprint"}:
            raise WasmUnsupportedError(
                "fallible printing is not wired on the wasm backend; use the "
                "python or native lane for `try_print`/`try_eprint`",
                expr,
            )
        if name in {"print", "println", "print_debug"}:
            names = list(expr.arg_names) + [None] * (
                len(expr.args) - len(expr.arg_names)
            )
            for arg_name, arg in zip(names, expr.args):
                if arg_name is not None:
                    if arg_name not in {"sep", "end"} or not isinstance(arg, LitStr):
                        raise WasmUnsupportedError(
                            f"`{name}` takes literal `sep`/`end` only", expr
                        )
                    continue
                arg_ty = self._infer(arg, expr)
                if arg_ty not in {I64, BOOL, STR, F64}:
                    raise WasmUnsupportedError(
                        f"cannot print a {arg_ty} value on the wasm backend", expr
                    )
            return (name, None)
        if name in {"eprint", "eprintln"}:
            raise WasmUnsupportedError(
                "stderr is not wired on the wasm backend; print to stdout "
                "or use the native lane",
                expr,
            )
        return None

    def _builtin_call(
        self, expr: Call, kind: str, result: str | None
    ) -> tuple[str, str | None]:
        if kind == "len":
            arg_code, _arg_ty = self._expr(expr.args[0], want_value=True)
            return f"(i64.extend_i32_u (call $__str_len {arg_code}))", I64
        if kind in {"print", "println", "print_debug"}:
            names = list(expr.arg_names) + [None] * (
                len(expr.args) - len(expr.arg_names)
            )
            values: list[Expr] = []
            sep = " "
            end = "\n"
            for arg_name, arg in zip(names, expr.args):
                if arg_name is None:
                    values.append(arg)
                elif arg_name == "sep" and isinstance(arg, LitStr):
                    sep = arg.value
                elif arg_name == "end" and isinstance(arg, LitStr):
                    end = arg.value
            pieces: list[str] = []

            def write_text(text: str) -> None:
                ptr = self._string_ptr(text)
                pieces.append(
                    f"(call $__poly_print_str (i32.const {ptr}) "
                    f"(call $__str_len (i32.const {ptr})))"
                )

            def write_value(value: Expr) -> None:
                arg_code, arg_ty = self._expr(value, want_value=True)
                if arg_ty == I64:
                    pieces.append(f"(call $__poly_print_i64 {arg_code})")
                elif arg_ty == BOOL:
                    pieces.append(f"(call $__poly_print_bool {arg_code})")
                elif arg_ty == F64:
                    pieces.append(f"(call $__poly_print_f64 {arg_code})")
                else:
                    if kind == "print_debug":
                        write_text('"')
                    pieces.append(
                        f"(call $__poly_print_str {arg_code} "
                        f"(call $__str_len {arg_code}))"
                    )
                    if kind == "print_debug":
                        write_text('"')

            if getattr(expr, "inline_format", False) and isinstance(
                expr.args[0], LitStr
            ):
                chunks = expr.args[0].value.split("{}")
                write_text(chunks[0])
                for value, literal in zip(values[1:], chunks[1:]):
                    write_value(value)
                    write_text(literal)
            else:
                for index, value in enumerate(values):
                    if index:
                        write_text(sep)
                    write_value(value)
            if end == "\n":
                pieces.append("(call $__poly_print_newline)")
            elif end:
                write_text(end)
            return f"(block {' '.join(pieces)})" if pieces else "(nop)", None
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
        runtime_types = {
            "__gen_resume": (BOOL, [BOOL]),
            "__gen_send": (BOOL, [BOOL, I64]),
            "__gen_value_str": (STR, [BOOL]),
            "__gen_value_bool": (BOOL, [BOOL]),
            "__gen_value_f64": (F64, [BOOL]),
            "__gen_to_i64": (I64, [BOOL]),
            "__gen_f64_to_i64": (I64, [F64]),
            "__gen_some": (BOOL, [BOOL]),
            "__gen_value": (I64, [BOOL]),
        }
        if expr.func.name in runtime_types:
            ret, params = runtime_types[expr.func.name]
            args = []
            for arg, expected in zip(expr.args, params):
                if type(arg).__name__ == "_RuntimeOption":
                    arg = arg.handle
                if isinstance(arg, Ident) and arg.name in self._locals:
                    index, ty = self._locals[arg.name]
                    code = f"(local.get $v{index})"
                else:
                    code, ty = self._expr(arg, want_value=True)
                if ty != expected and not (
                    expr.func.name == "__gen_to_i64" and ty in {STR, BOOL}
                ):
                    raise WasmUnsupportedError(
                        f"argument type {ty} does not match {expr.func.name}", arg
                    )
                args.append(code)
            if expr.func.name in {"__gen_resume", "__gen_send"}:
                args.append(f"(i32.const {self._option_cell(expr)})")
            rendered = " ".join(args)
            return (
                f"(call $__{expr.func.name.lstrip('_')}"
                + (f" {rendered}" if rendered else "")
                + ")"
            ), ret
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
        self._break_labels.append(f"$break{cycle}")
        self._continue_labels.append(f"$continue{cycle}")
        self._break_cleanups.append("")
        try:
            body, _ty = self._block(expr.body, want_value=False)
        finally:
            self._break_labels.pop()
            self._continue_labels.pop()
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
    define(
        "__poly_print_f64",
        [wasmtime.ValType.f64()],
        [],
        lambda caller, value: output.append(
            str(int(value)) if float(value).is_integer() else repr(float(value))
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
