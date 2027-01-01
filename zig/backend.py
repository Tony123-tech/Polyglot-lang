"""Zig backend for polyglot-lang, supporting Zig-exclusive semantics.

The emitter targets idiomatic Zig: ``comptime`` generic declarations, tagged
unions, optionals, slices, error unions, explicit allocators, ``defer`` /
``errdefer`` cleanup and C interop through ``@cImport`` / ``extern fn``.

A compact C ABI shim is generated for functions whose parameters and result can
cross ``ctypes`` safely.  Functions using slices, strings, optionals or error
unions remain callable from Zig but are intentionally not exposed through the
C ABI instead of being silently truncated.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any, NoReturn

from backends.base import BackendBase
from compiler.core.asm_spec import (
    AsmError,
    parse_asm,
    require_assembler,
    zig_template,
)
from compiler.core.ast_nodes import (
    ArrayExpr,
    Assign,
    Await,
    Binary,
    Block,
    Break,
    Call,
    Cast,
    CatchBlock,
    Closure,
    CompoundAssign,
    ConstDecl,
    Continue,
    DeferStmt,
    EnumDecl,
    ErrDeferStmt,
    ExceptionDecl,
    ExprStmt,
    Field,
    FnDecl,
    For,
    Ident,
    IfExpr,
    IfLet,
    ImplBlock,
    Index,
    ItemStmt,
    LetStmt,
    LitBool,
    LitChar,
    LitFloat,
    LitInt,
    LitStr,
    Loop,
    MacroCall,
    MatchExpr,
    MethodCall,
    OptionNone,
    OptionSome,
    Paren,
    PatBinding,
    PatConst,
    PatEnum,
    PatIdent,
    PatLiteral,
    PatOr,
    PatPath,
    PatRange,
    PatRef,
    PatRest,
    PatSlice,
    PatStruct,
    PatTuple,
    PatWildcard,
    Program,
    Raise,
    Range,
    RepeatArray,
    ResultErr,
    ResultOk,
    Return,
    StructDecl,
    StructLiteral,
    Try,
    TryBlock,
    TupleExpr,
    TypeAlias,
    TypeArray,
    TypeDynTrait,
    TypeFn,
    TypeImplTrait,
    TypeMask,
    TypeName,
    TypeRef,
    TypeSlice,
    TypeTuple,
    TypeUnit,
    TypeVector,
    Unary,
    UnionDecl,
    UseDecl,
    While,
    WhileLet,
    Yield,
    YieldFrom,
)
from compiler.core.ast_nodes import (
    Path as AstPath,
)
from compiler.frontend.errors import PolyglotError
from runtime.feature_gates import check_dyn_bound_ambiguity
from zig.build import (
    ZigBuildError,
    build_dynamic_library,
    build_dynamic_library_direct,
    normalize_optimize,
    zig_available,
)
from zig.intrinsics import (
    CONVERSION_INTRINSICS,
    MEMORY_INTRINSICS,
    OVERFLOW_INTRINSICS,
    ROTATE_INTRINSICS,
    TYPE_INTRINSICS,
    WRAPPING_INTRINSICS,
    IntrinsicError,
    bit_width,
    is_float,
    require_arithmetic_operand,
    require_float_operand,
    require_matching_operands,
    require_type_operand,
    require_value_operand,
    shape_for,
)


class ZigUnsupportedError(RuntimeError):
    """A construct the zig backend will not lower, reported before zigc runs.

    The expression emitter falls back to ``0`` for anything it does not know,
    which is a miscompile rather than a failure. Constructs that would land
    there are named here instead, with the source position attached.
    """

    def __init__(self, message: str, node: Any | None = None) -> None:
        self.node = node
        self.line = getattr(node, "line", None)
        self.col = getattr(node, "col", None)
        location = (
            f" at line {self.line}, column {self.col}"
            if self.line is not None and self.col is not None
            else ""
        )
        super().__init__(f"zig backend: {message}{location}")


class ZigCompileError(RuntimeError):
    pass


def _walk_ast(node: Any) -> Iterable[Any]:
    """Yield every AST node under *node* (pre-order, dataclass fields only)."""
    yield node
    if node is None or isinstance(node, (str, bytes, int, float, bool)):
        return
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk_ast(item)
        return
    fields_ = getattr(type(node), "__dataclass_fields__", None)
    if not fields_:
        return
    for name in fields_:
        if name in {"line", "col", "span"}:
            continue
        yield from _walk_ast(getattr(node, name, None))


def _fail(
    code: str,
    message: str,
    *,
    reason: str | None = None,
    help_text: str | None = None,
    line: int = 0,
) -> NoReturn:
    """Raise a structured Zig-backend diagnostic (E001–E008)."""
    raise PolyglotError(
        code,
        message,
        reason=reason,
        help_text=help_text,
        line=line,
        phase="zig-backend",
    )


_VECTOR_RE = re.compile(r"^@Vector\((\d+), (f32|f64|[iu]\d+)\)$")
_VECTOR_ABI_CACHE: dict[str, type[ctypes.Structure]] = {}
_PILLAR_ERRORS = tuple(f"E{index:03d}" for index in range(1, 10))
_INT_RE = re.compile(r"^[iu]\d+$")


def _vector_shape(ztype: str) -> tuple[int, str] | None:
    match = _VECTOR_RE.fullmatch(ztype)
    if match is None:
        return None
    return int(match.group(1)), match.group(2)


def _vector_struct_name(ztype: str) -> str:
    count, scalar = _vector_shape(ztype) or (0, "")
    return f"__cabi_vector_{count}_{scalar}".replace(".", "_")


def _ctypes_for(ztype: str) -> Any:
    if ztype == "[]const u8":
        # A String crosses as a NUL-terminated byte pointer, the same spelling
        # the c99 lane uses, so one ctypes call shape serves both lanes.
        return ctypes.c_char_p
    shape = _vector_shape(ztype)
    if shape is not None:
        count, scalar = shape
        cached = _VECTOR_ABI_CACHE.get(ztype)
        if cached is None:
            element = _ctypes_for(scalar)
            cached = type(
                _vector_struct_name(ztype),
                (ctypes.Structure,),
                {"_fields_": [("v", element * count)]},
            )
            _VECTOR_ABI_CACHE[ztype] = cached
        return cached
    if ztype.startswith("[*]") or ztype in {"*anyopaque", "*const anyopaque"}:
        return ctypes.c_void_p
    if ztype == "f64":
        return ctypes.c_double
    if ztype == "f32":
        return ctypes.c_float
    if ztype == "bool":
        return ctypes.c_bool
    if ztype == "void":
        return None
    return (
        ctypes.c_uint64
        if ztype in {"usize", "isize"} or ztype.startswith("u")
        else ctypes.c_int64
    )


def _cabi_type(ztype: str) -> str | None:
    """Return the C-ABI spelling of *ztype*, or ``None`` when unsupported."""
    if _vector_shape(ztype) is not None:
        return _vector_struct_name(ztype)
    if ztype == "[]const u8":
        return "[*:0]const u8"
    if ztype.startswith("[*]") and "anyopaque" not in ztype:
        return ztype
    if ztype in {"f32", "f64", "bool", "void"}:
        return ztype
    if ztype in {"usize", "isize"} or _INT_RE.fullmatch(ztype):
        return "u64" if ztype.startswith("u") or ztype == "usize" else "i64"
    return None


def _cabi_arg(name: str, ztype: str) -> str:
    if ztype == "[]const u8":
        return f"std.mem.span({name})"
    if _vector_shape(ztype) is not None:
        return f"@bitCast({name}.v)"
    if ztype.startswith("[*]") or ztype in {"f32", "f64", "bool", "u64", "i64"}:
        return name
    if ztype in {"usize", "isize"}:
        return f"@as({ztype}, @intCast({name}))"
    return f"@as({ztype}, @truncate({name}))"


def _cabi_return(ztype: str, cabi: str) -> str:
    if ztype == "[]const u8":
        # The slice has no terminator; hand the caller an owned copy that does.
        return "return _poly_dupz(res);"
    if _vector_shape(ztype) is not None:
        return "return .{ .v = @bitCast(res) };"
    if ztype in {"f32", "f64", "bool", "u64", "i64"}:
        return "return res;"
    if _INT_RE.fullmatch(ztype) or ztype in {"usize", "isize"}:
        return f"return @as({cabi}, @intCast(res));"
    return "return res;"


def _quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


#: A character literal has to survive Zig's lexer, so the five characters that
#: end or escape a literal are written as escapes. A bare `'\'` is not a
#: character literal in Zig; it opens an escape the lexer never closes.
_CHAR_ESCAPES = {
    "\\": "\\\\",
    "'": "\\'",
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
    "\0": "\\x00",
}


def _quote_char(value: str) -> str:
    """Render one character as a Zig character literal."""
    if value in _CHAR_ESCAPES:
        return "'" + _CHAR_ESCAPES[value] + "'"
    code = ord(value)
    if code < 0x20 or code == 0x7f:
        return "'\\x%02x'" % code
    return "'" + value + "'"


#: The Zig specifier that prints each lane type the way the language does:
#: `{}` is `{d}` for a number and `{s}` for a string, because Zig's own `{}`
#: prints a slice as a pointer pair unless the specifier says otherwise.
_ZIG_SPECS = {
    "i8": "{d}",
    "i16": "{d}",
    "i32": "{d}",
    "i64": "{d}",
    "isize": "{d}",
    "u8": "{d}",
    "u16": "{d}",
    "u32": "{d}",
    "u64": "{d}",
    "usize": "{d}",
    "f32": "{d}",
    "f64": "{d}",
    "bool": "{}",
    "[]const u8": "{s}",
}


def _zig_format(template: str, types: list) -> str:
    """Rewrite a `{}` format string into Zig's own spelling.

    `{}` becomes `{d}`/`{s}`/`{}`/`{any}` according to the argument's type,
    `{:?}` becomes `{any}`, and literal braces are doubled the way Zig's
    printer expects them. An unknown specifier is left for the caller to
    refuse rather than silently printing something else.
    """
    out: list[str] = []
    pending = iter(types)
    index = 0
    while index < len(template):
        char = template[index]
        if char == "{" and template.startswith("{{", index):
            out.append("{{")
            index += 2
            continue
        if char == "}" and template.startswith("}}", index):
            out.append("}}")
            index += 2
            continue
        if char == "{":
            close = template.find("}", index)
            if close == -1:
                out.append("{{")
                index += 1
                continue
            spec = template[index + 1 : close]
            index = close + 1
            if spec not in {"", "?"}:
                # Polyglot zero-padded width specs (`{:04X}`, `{:02x}`) map to
                # Zig's alignment/width spelling (`{X:0>4}`, `{x:0>2}`).
                m = re.fullmatch(r":?0(\d+)([xXd])", spec)
                if m:
                    out.append(f"{{{m.group(2)}:0>{m.group(1)}}}")
                else:
                    out.append("{" + spec + "}")
                continue
            kind = next(pending, "i64")
            out.append("{any}" if spec == "?" else _ZIG_SPECS.get(kind, "{any}"))
            continue
        if char == "}":
            out.append("}}")
            index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _attr_arg(fn: FnDecl, *names: str) -> str | None:
    for attr in fn.attributes:
        if attr.name in names and attr.args:
            return attr.args.strip().strip('"')
    return None


def _has_repr(decl: Any, name: str) -> bool:
    return any(
        attr.name == "repr"
        and name in {part.strip() for part in (attr.args or "").split(",")}
        for attr in getattr(decl, "attributes", [])
    )


def _has_attr(fn: FnDecl, *names: str) -> bool:
    return any(attr.name in names for attr in fn.attributes)


def _error_expr(value: Any, emit: Any) -> str:
    if isinstance(value, AstPath) and value.segments[-1] in _PILLAR_ERRORS:
        return f"error.{value.segments[-1]}"
    if isinstance(value, Ident) and value.name in _PILLAR_ERRORS:
        return f"error.{value.name}"
    """Map an ``Err(n)`` payload to a structured ``PillarError`` member."""
    if isinstance(value, LitInt) and 1 <= value.value <= 8:
        return f"error.E{value.value:03d}"
    return f"error.{_PILLAR_ERRORS[3]}"


def _referenced_names(body: object) -> set[str]:
    """Names an AST subtree mentions, for deciding whether a parameter is read."""
    names: set[str] = set()
    stack: list[object] = [body]
    seen: set[int] = set()
    while stack:
        node = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        name = getattr(node, "name", None)
        if isinstance(name, str):
            names.add(name)
        inner = getattr(node, "inner", None)
        if inner is not None and getattr(inner, "name", None):
            names.add(inner.name)
        for value in getattr(node, "__dict__", {}).values():
            _collect_children(value, stack, seen)
    return names


def _mutated_names(body: object) -> set[str]:
    """Names that are assigned to anywhere inside *body*."""
    names: set[str] = set()
    stack: list[object] = [body]
    seen: set[int] = set()
    while stack:
        node = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, (Assign, CompoundAssign)):
            target = getattr(node, "target", None)
            while isinstance(target, (Index, Field)):
                target = getattr(target, "receiver", None)
            if isinstance(target, Ident):
                names.add(target.name)
        for value in getattr(node, "__dict__", {}).values():
            _collect_children(value, stack, seen)
    return names


def _collect_children(value: object, stack: list[object], seen: set[int]) -> None:
    if isinstance(value, list):
        for item in value:
            _collect_children(item, stack, seen)
        return
    if isinstance(value, tuple):
        for item in value:
            _collect_children(item, stack, seen)
        return
    if isinstance(value, dict):
        for item in value.values():
            _collect_children(item, stack, seen)
        return
    if hasattr(value, "__dict__") and type(value).__module__.startswith("compiler"):
        stack.append(value)


class ZigCodegen:
    """Emit one deterministic Zig module from a Polyglot program."""

    def __init__(self, module_name: str = "polyglot_zig") -> None:
        self.module_name = module_name
        self.lines: list[str] = []
        self.indent = 0
        self.exported_fns: list[tuple[str, list[tuple[str, str]], str, bool]] = []
        self._helpers: list[str] = []
        self._locals: dict[str, str] = {}
        self._name_aliases: dict[str, str] = {}
        self._vector_abi_types: dict[str, str] = {}
        self._generic_fns: set[str] = set()
        self._generic_params: dict[str, list[str]] = {}
        self._struct_names: set[str] = set()
        self._union_names: set[str] = set()
        self._foreign_decls: set[tuple] = set()
        self._enum_names: set[str] = set()
        self._method_names: dict[tuple[str, str], str] = {}
        self._method_returns: dict[tuple[str, str], str] = {}
        self._method_self_pointer: dict[tuple[str, str], bool] = {}
        self._method_self_mut: dict[tuple[str, str], bool] = {}
        self._exported_names: set[str] = set()
        self._fn_returns: dict[str, str] = {}
        self._fn_params: dict[str, list[str]] = {}
        self._struct_fields: dict[str, dict[str, str]] = {}
        self._enum_variants: dict[str, dict[str, int]] = {}
        self._enum_variant_payload_types: dict[tuple[str, str], list[str]] = {}
        self._self_type: str | None = None
        self._current_ret = "void"
        self._label = 0
        self._cimports: list[str] = []
        self._extern_fns: list[FnDecl] = []
        self._impl_fns: list[tuple[str, FnDecl]] = []
        self._link_libs: list[str] = []
        self._uses_defer = False
        self._parallel_fallback = False
        self._allocator_name: str | None = None
        self._block_labels: list[str] = []
        self._fn_body: Any = None
        self._closure_fns: list[tuple[str, Any]] = []
        self._closure_types: dict[str, str] = {}
        self._impls: list[tuple[str, str, list[Any]]] = []
        #: Functions that suspend on `yield`; their result is `*PgGen`.
        self._generator_fns: set[str] = set()
        self._gen_elem_by_fn: dict[str, str] = {}
        self._gen_elem_vars: dict[str, str] = {}
        self._gen_fn_vars: dict[str, str] = {}
        self._generator_elem: str = "i64"
        #: True while the body of one of those functions is being emitted.
        self._generator = False
        self._generator_name = "g"
        #: The state machine currently lowering a generator body, if any.
        self._sm_machine: _GeneratorMachine | None = None
        #: Error payloads are stored in module globals keyed by their Zig type.
        self._err_globals: dict[str, str] = {}
        self._err_global_order: list[str] = []
        self._current_err_type: str | None = None
        self._local_result_err: dict[str, str] = {}
        self._fn_result_err_types: dict[str, str] = {}
        self._method_result_err_types: dict[tuple[str, str], str] = {}
        self._fn_used_names: set[str] = set()

    # ------------------------------------------------------------------
    # Low-level emission
    # ------------------------------------------------------------------

    def emit(self, text: str = "") -> None:
        self.lines.append("    " * self.indent + text)

    def _sm_field(self, name: str) -> str | None:
        """The frame field a generator local lives in, if the machine owns it."""
        if self._sm_machine is None:
            return None
        return self._sm_machine.lookup(name)

    def _next_label(self, prefix: str = "blk") -> str:
        self._label += 1
        return f"{prefix}_{self._label}"

    def _capture(self) -> tuple[list[str], int]:
        saved = self.lines
        width = self.indent
        self.lines = []
        self.indent = 0
        return saved, width

    def _restore(self, saved: tuple[list[str], int]) -> list[str]:
        body = self.lines
        self.lines, self.indent = saved
        return body

    # ------------------------------------------------------------------
    # Types
    # ------------------------------------------------------------------

    def _zig_type(self, ty: Any) -> str:
        if ty is None:
            return "void"
        if isinstance(ty, TypeUnit):
            return "void"
        if isinstance(ty, TypeRef):
            if isinstance(ty.inner, TypeSlice):
                qualifier = "" if ty.mutable else "const "
                return f"[*]{qualifier}{self._zig_type(ty.inner.inner)}"
            if isinstance(ty.inner, TypeArray):
                return f"*{self._zig_type(ty.inner)}"
            return f"*{'const ' if not ty.mutable else ''}{self._zig_type(ty.inner)}"
        if isinstance(ty, TypeSlice):
            return f"[]{self._zig_type(ty.inner)}"
        if isinstance(ty, TypeArray):
            size = self._emit_expr(ty.size)
            return f"[{size}]{self._zig_type(ty.inner)}"
        if isinstance(ty, TypeTuple):
            if not ty.elems:
                return "void"
            return "struct { " + ", ".join(self._zig_type(t) for t in ty.elems) + " }"
        if isinstance(ty, TypeFn):
            params = ", ".join(self._zig_type(t) for t in ty.params)
            ret = self._zig_type(ty.ret)
            # A Polyglot `fn` value is an ordinary Zig `fn`, not an `extern` one:
            # `callconv(.c)` here would refuse `fold(digits(), 0, add)` with
            # "expected type '*const fn (i64, i64) callconv(.c) i64', found
            # '*const fn (i64, i64) i64'".
            return f"*const fn({params}) {ret}"
        if isinstance(ty, (TypeImplTrait, TypeDynTrait)):
            return "*anyopaque"
        if not isinstance(ty, TypeName):
            return "i64"

        name = ty.name
        if name in {"f32", "f64", "bool", "usize", "isize", "void"}:
            return name
        if name == "char":
            return "u21"
        if _INT_RE.fullmatch(name):
            return name
        if name == "String":
            return "[]const u8"
        if name == "Allocator":
            return "std.mem.Allocator"
        if name == "PillarError":
            return "PillarError"
        if name == "Self":
            return self._self_type or "Self"
        if name == "Simd" and ty.args:
            return self._zig_type(ty.args[0])
        if name.startswith("Simd") and name[4:].isdigit() and ty.args:
            return f"@Vector({name[4:]}, {self._zig_type(ty.args[0])})"
        if name == "Option" and ty.args:
            return f"?{self._zig_type(ty.args[0])}"
        if name in {"Iterator", "Generator", "AsyncIterator", "AsyncGenerator"}:
            if ty.args and self._zig_type(ty.args[0]) in {
                "i64",
                "bool",
                "f64",
                "[]const u8",
            }:
                return "*PgGen"
            raise ZigUnsupportedError(
                "generators on the zig lane yield i64, f64, bool or String",
                getattr(ty, "line", 0) or 0,
            )
        if name == "Result" and ty.args:
            return f"PillarError!{self._zig_type(ty.args[0])}"
        if name == "Vec" and ty.args:
            return f"PolyVec({self._zig_type(ty.args[0])})"
        if name in {"Box", "Rc", "Arc"} and ty.args:
            inner = ty.args[0]
            if isinstance(inner, TypeDynTrait) and inner.bounds:
                names = sorted(self._trait_name(bound) for bound in inner.bounds)
                return "Dyn" + "__".join(names)
            return f"*{self._zig_type(inner)}"
        if name == "HashMap" and len(ty.args) == 2:
            return f"std.AutoHashMap({self._zig_type(ty.args[0])}, {self._zig_type(ty.args[1])})"
        if ty.args:
            args = ", ".join(self._zig_type(arg) for arg in ty.args)
            return f"{name}({args})"
        return name

    def _params(self, fn: FnDecl) -> list[tuple[str, str]]:
        rows: list[tuple[str, str]] = []
        for index, param in enumerate(fn.params):
            pattern = param.pattern
            if isinstance(pattern, PatRef) and isinstance(pattern.inner, PatIdent):
                name = pattern.inner.name
            elif isinstance(pattern, (PatIdent, PatBinding)):
                name = pattern.name
            else:
                name = f"arg{index}"
            if name == "self":
                owner = self._self_type or "Self"
                if isinstance(pattern, PatRef):
                    is_mut = getattr(pattern, "mutable", False)
                    if not is_mut and owner:
                        is_mut = self._method_self_mut.get((owner, fn.name), False)
                    if is_mut:
                        ztype = f"*{owner}"
                    else:
                        ztype = f"*const {owner}"
                else:
                    ztype = owner
            else:
                ztype = self._zig_type(param.ty) if param.ty else "anytype"
            rows.append((name, ztype))
        return rows

    def _result_error_zig(self, ty: Any) -> str | None:
        if isinstance(ty, TypeName) and ty.name == "Result" and len(ty.args) == 2:
            return self._zig_type(ty.args[1])
        if isinstance(ty, TypeRef):
            return self._result_error_zig(ty.inner)
        return None

    def _error_global(self, ztype: str | None) -> str | None:
        if not ztype or ztype in {"PillarError", "anytype", "void"}:
            return None
        if ztype not in self._err_globals:
            name = "_pg_err_" + re.sub(r"[^A-Za-z0-9]", "_", ztype)
            self._err_globals[ztype] = name
            self._err_global_order.append(ztype)
        return self._err_globals[ztype]

    def _expr_result_err(self, expr: Any) -> str | None:
        if isinstance(expr, Paren):
            return self._expr_result_err(expr.inner)
        if isinstance(expr, Ident):
            return self._local_result_err.get(expr.name)
        if isinstance(expr, Closure):
            return self._result_error_zig(expr.ret) if expr.ret is not None else None
        if isinstance(expr, Call):
            func = expr.func
            if isinstance(func, MethodCall):
                return self._expr_result_err(func)
            if isinstance(func, Ident):
                if func.name in self._local_result_err:
                    return self._local_result_err[func.name]
                return self._fn_result_err_types.get(func.name)
            if isinstance(func, AstPath):
                segs = func.segments
                if len(segs) == 2:
                    hit = self._method_result_err_types.get((segs[0], segs[-1]))
                    if hit:
                        return hit
                return self._fn_result_err_types.get(segs[-1])
            if isinstance(func, Field) and isinstance(func.receiver, Ident):
                hit = self._method_result_err_types.get((func.receiver.name, func.name))
                if hit:
                    return hit
                return self._fn_result_err_types.get(func.name)
            return None
        if isinstance(expr, MethodCall):
            if expr.method == "clone":
                return self._expr_result_err(expr.receiver)
            owner = self._infer_type(expr.receiver)
            owner = owner.lstrip("*").removeprefix("const ").strip()
            hit = self._method_result_err_types.get((owner, expr.method))
            if hit:
                return hit
            return self._fn_result_err_types.get(expr.method)
        return None

    # ------------------------------------------------------------------
    # Inference helpers
    # ------------------------------------------------------------------

    def _infer_type(self, expr: Any) -> str:
        if isinstance(expr, MacroCall):
            if expr.path == "format":
                return "[]const u8"
            return "i64"
        if isinstance(expr, Try):
            inner = self._infer_type(expr.expr)
            if "!" in inner:
                return inner.split("!", 1)[1].strip()
            if inner.startswith("?"):
                return inner[1:]
            return inner
        if isinstance(expr, Ident):
            # Inside a generator every local lives in the frame, so the frame
            # field's declared type is the only place the type still exists.
            field = self._sm_field(expr.name)
            if field is not None and self._sm_machine is not None:
                ztype = self._sm_machine._field_type(field)
                if ztype is not None:
                    return ztype
            lookup = expr.name
            if lookup == "self" and getattr(self, "_self_type", None):
                if "self" in self._locals:
                    return self._locals["self"]
                return self._self_type
            if lookup not in self._locals:
                # alias-aware lookup for renamed locals: an original name that
                # was renamed resolves to its safe name.
                for orig, safe in self._name_aliases.items():
                    if orig == lookup:
                        lookup = safe
                        break
            return self._locals.get(lookup, "i64")
        if isinstance(expr, Index):
            rt = self._infer_type(expr.receiver)
            if rt.startswith("PolyVec(") and rt.endswith(")"):
                return rt[len("PolyVec("):-1]
            return "i64"
        if isinstance(expr, Paren):
            return self._infer_type(expr.inner)
        if isinstance(expr, OptionSome):
            return f"?{self._infer_type(expr.value)}"
        if isinstance(expr, ResultOk):
            return f"anyerror!{self._infer_type(expr.value)}"
        if isinstance(expr, OptionNone):
            return "?i64"
        if isinstance(expr, LitInt):
            return "i64"
        if isinstance(expr, LitFloat):
            return "f64"
        if isinstance(expr, Binary):
            left_type = self._infer_type(expr.left)
            right_type = self._infer_type(expr.right)
            if left_type in {"f32", "f64"} or right_type in {"f32", "f64"}:
                return "f64"
            if expr.op in {"/", "%"}:
                return left_type
            if expr.op in {"==", "!=", "<", "<=", ">", ">=", "&&", "||"}:
                return "bool"
            if (
                expr.op == "+"
                and left_type.endswith("u8")
                and right_type.endswith("u8")
            ):
                return "[]const u8"
        if isinstance(expr, LitBool):
            return "bool"
        if isinstance(expr, LitChar):
            return "u21"
        if isinstance(expr, LitStr):
            return "[]const u8"
        if isinstance(expr, StructLiteral):
            return self._emit_path_text(expr.path)
        if isinstance(expr, Field):
            if expr.name == "len":
                return "usize"
            receiver_type = self._infer_type(expr.receiver)
            clean_owner = receiver_type.lstrip("*").removeprefix("const ").strip()
            fields = self._struct_fields.get(clean_owner)
            if fields and expr.name in fields:
                return fields[expr.name]
            return "i64"
        if isinstance(expr, MethodCall) and expr.method in {"pop", "first", "last"}:
            receiver_type = self._infer_type(expr.receiver)
            if receiver_type.startswith("PolyVec(") and receiver_type.endswith(")"):
                return "?" + receiver_type[len("PolyVec(") : -1]
        if isinstance(expr, Index):
            receiver_type = self._infer_type(expr.receiver)
            if receiver_type.startswith("PolyVec(") and receiver_type.endswith(")"):
                return receiver_type[len("PolyVec(") : -1]
            return "i64"
        if isinstance(expr, MethodCall) and expr.method == "len":
            return "i64"
        if isinstance(expr, MethodCall) and expr.method == "clone":
            return self._infer_type(expr.receiver).lstrip("*").removeprefix("const ").strip()
        if isinstance(expr, MethodCall) and expr.method == "first_tool_call" and not expr.args:
            return "?ToolCall"
        if isinstance(expr, MethodCall) and expr.method == "unwrap" and not expr.args:
            rt = self._infer_type(expr.receiver)
            if rt.startswith("?"):
                return rt[1:]
            if "!" in rt:
                return rt.split("!", 1)[-1].strip()
            return rt
        if isinstance(expr, MethodCall) and expr.method == "unwrap_or":
            rt = self._infer_type(expr.receiver)
            if rt.startswith("?"):
                return rt[1:]
            if "!" in rt:
                return rt.split("!", 1)[-1].strip()
            if expr.args:
                return self._infer_type(expr.args[0])
            return rt
        if isinstance(expr, MethodCall) and expr.method == "unwrap_err" and not expr.args:
            return self._expr_result_err(expr.receiver) or "i64"
        if isinstance(expr, MethodCall) and expr.method == "chars" and not expr.args:
            return "PolyVec(u21)"
        if isinstance(expr, MethodCall) and expr.method == "to_string":
            rt = self._infer_type(expr.receiver)
            if rt == "u21":
                return "[]const u8"
            if rt == "[]const u8":
                return "[]const u8"
        if isinstance(expr, MethodCall) and expr.method in {"to_uppercase", "to_lowercase", "to_upper", "to_lower"}:
            rt = self._infer_type(expr.receiver)
            if rt == "u21":
                return "u21"
        if isinstance(expr, MethodCall) and expr.method in {"find", "index_of", "rfind", "last_index_of"}:
            return "?i64"
        if isinstance(expr, MethodCall):
            rt = self._infer_type(expr.receiver)
            if rt == "[]const u8":
                if expr.method in {
                    "trim", "trim_start", "trim_end", "to_string", "clone",
                    "as_str", "as_bytes", "to_lowercase", "to_uppercase",
                    "replace", "replacen", "repeat", "char_slice",
                }:
                    return "[]const u8"
                if expr.method == "lines":
                    return "PolyVec([]const u8)"
                if expr.method == "split_whitespace":
                    return "PolyVec([]const u8)"
        if (
            isinstance(expr, MethodCall)
            and expr.method in {"resume", "next", "send"}
            and self._infer_type(expr.receiver) == "*PgGen"
        ):
            elem = None
            if isinstance(expr.receiver, Ident):
                elem = self._gen_elem_vars.get(expr.receiver.name)
                if elem is None:
                    gen_fn = self._gen_fn_vars.get(expr.receiver.name)
                    if gen_fn is not None:
                        elem = self._gen_elem_by_fn.get(gen_fn)
            return "?" + (elem or "i64")
        if isinstance(expr, (Call, AstPath)):
            if isinstance(expr, Call):
                callee_type = self._infer_type(expr.func)
                if "!" in callee_type:
                    import re
                    m = re.search(r"\)\s+(.+)$", callee_type)
                    if m:
                        return m.group(1).strip()
                    idx = callee_type.rfind(")")
                    if idx >= 0:
                        return callee_type[idx+1:].strip()
                    return callee_type
            if isinstance(expr, Call) and isinstance(expr.func, Ident) and expr.func.name in self._locals:
                lt = self._locals.get(expr.func.name, "")
                if "!" in lt:
                    # function-pointer call inherits the callee's Result type
                    import re
                    m = re.search(r"\)\s+(.+)$", lt)
                    if m:
                        return m.group(1).strip()
                    idx = lt.rfind(")")
                    if idx >= 0:
                        return lt[idx+1:].strip()
                    return lt
            segments = getattr(expr, "segments", None)
            if segments is None and isinstance(expr.func, AstPath):
                segments = expr.func.segments
            if segments == ["String", "new"]:
                return "[]const u8"
            if isinstance(expr, AstPath):
                name = expr.segments[-1]
            elif isinstance(expr.func, (Ident, AstPath)):
                name = (
                    expr.func.name
                    if isinstance(expr.func, Ident)
                    else expr.func.segments[-1]
                )
            else:
                return "i64"
            if name == "_poly_char_to_string":
                return "[]const u8"
            if name in {"_zig_div", "_zig_rem"} and expr.args:
                return self._infer_type(expr.args[0])
            if name in self._generator_fns:
                return "*PgGen"
            if isinstance(segments, (list, tuple)) and len(segments) == 2:
                mr = self._method_returns.get((segments[0], name))
                if mr is not None:
                    return mr
            return self._fn_returns.get(name, "i64")
        if isinstance(expr, IfExpr) and expr.then_block.tail is not None:
            return self._infer_type(expr.then_block.tail)
        if isinstance(expr, MatchExpr):
            subject_type = self._infer_type(expr.scrutinee)
            clean_subject = subject_type
            if clean_subject.startswith("?"):
                clean_subject = clean_subject[1:]
            if "!" in clean_subject:
                clean_subject = clean_subject.split("!", 1)[-1].strip()
            for arm in expr.arms:
                if arm.body is None:
                    continue
                saved_locals = dict(self._locals)
                self._register_pattern_bindings(
                    arm.pattern, clean_subject, self._locals
                )
                tail = getattr(arm.body, "tail", None)
                result = None
                if tail is not None:
                    result = self._infer_type(tail)
                else:
                    try:
                        result = self._infer_type(arm.body)
                    except Exception:
                        result = None
                self._locals = saved_locals
                if result is not None and result != "void":
                    return result
            return "i64"
        if isinstance(expr, MethodCall):
            owner = self._infer_type(expr.receiver)
            owner = owner.lstrip("*").removeprefix("const ").strip()
            if (owner, expr.method) in self._method_returns:
                return self._method_returns[(owner, expr.method)]
            if expr.method in {"find", "index_of", "rfind", "last_index_of"}:
                return "?i64"
            if expr.method == "chars":
                return "PolyVec(u21)"
            return self._fn_returns.get(expr.method, "i64")
        if self._vec_literal(expr):
            # An unannotated literal is a `Vec` whose element type is the
            # first element's; an empty one has nothing to go on and keeps the
            # lane's integer default.
            if isinstance(expr, ArrayExpr):
                elems = expr.elems
            else:
                elems = () if isinstance(expr.args, str) else expr.args
            return f"PolyVec({self._infer_type(elems[0]) if elems else 'i64'})"
        return "i64"

    # ------------------------------------------------------------------
    # Module assembly
    # ------------------------------------------------------------------

    #: The synchronisation layer needs a thread model; the zig backend emits a
    #: single-threaded program, so name the construct instead of letting
    #: `zig build-lib` report an undefined symbol.
    _THREAD_LAYER_NAMES = frozenset(
        {
            "Condvar",
            "Barrier",
            "Mutex",
            "RwLock",
            "AtomicBool",
            "AtomicI32",
            "AtomicI64",
            "AtomicU32",
            "AtomicU64",
            "AtomicUsize",
            "Ordering",
        }
    )

    def _reject_lane_layer(self, program: Program) -> None:
        """Lanes are named here rather than half-emitted.

        This backend's own `SimdN<T>` intrinsics live in the opt-in zig mode
        (SPEC 8.12.8); the parity lane type would need a lane-count and element
        table the emitter does not carry, so it is refused with a pointer to
        the spelling that does work.
        """
        for node in _walk_ast(program):
            if isinstance(node, (TypeVector, TypeMask)):
                _fail(
                    "E003",
                    "`Vector<T, N>`/`Mask<N>` are not modelled by this backend; "
                    "use the opt-in `Simd4<T>` intrinsics of the zig mode "
                    "instead (SPEC 8.12.8)",
                )

    def _reject_pin_layer(self, program: Program) -> None:
        """`Pin<T>` needs a place rule this backend has no place to enforce.

        The promise is checked in the shared front end and carried by the python
        and native backends; zig emits by-value locals and has no deref-copy
        distinction to hang it on, so it is refused by name instead of building
        a program whose `*p` would quietly be another local.
        """
        for node in _walk_ast(program):
            name = getattr(getattr(node, "ty", None), "name", None)
            path = getattr(node, "path", None)
            head = getattr(path, "segments", None) or getattr(node, "segments", None)
            named = name == "Pin" or (head and head[0] == "Pin")
            if named:
                _fail(
                    "E003",
                    "`Pin<T>` is not modelled by this backend; the pin promise "
                    "is enforced by the python and native backends",
                    reason="zig emits by-value locals and has no pinned place",
                    help_text="run this program on the python or native backend",
                )

    def _reject_thread_layer(self, program: Program) -> None:
        for item in program.items:
            for node in _walk_ast(item):
                path = getattr(node, "path", None)
                segments = getattr(path, "segments", None) or getattr(
                    node, "segments", None
                )
                if not segments:
                    continue
                head = segments[0]
                if head in self._THREAD_LAYER_NAMES or (
                    head == "thread" and len(segments) > 1
                ):
                    _fail(
                        "E003",
                        "the thread and lock layer "
                        f"(`{'::'.join(segments)}`) is not supported: only the "
                        "python and native backends have a thread model",
                        reason="the zig backend emits a single-threaded program",
                        help_text="run this program on the python or native backend",
                    )

    def generate(self, program: Program) -> str:
        self._reject_thread_layer(program)
        self._reject_lane_layer(program)
        self._reject_pin_layer(program)
        # Zig has no nested functions: hoist any `fn` declared inside a body to
        # module scope so calls to it resolve.
        _seen_fn_names = {
            getattr(item, "name", None)
            for item in program.items
            if isinstance(item, FnDecl)
        }
        _nested_fns: list[Any] = []
        for _item in list(program.items):
            if isinstance(_item, FnDecl) and _item.body is not None:
                for _node in _walk_ast(_item.body):
                    if (
                        isinstance(_node, FnDecl)
                        and _node is not _item
                        and _node.name not in _seen_fn_names
                    ):
                        _seen_fn_names.add(_node.name)
                        _nested_fns.append(_node)
        if _nested_fns:
            program.items = list(program.items) + _nested_fns
        self.lines = []
        self.exported_fns = []
        self._helpers = []
        self._locals = {}
        self._name_aliases = {}
        self._vector_abi_types = {}
        self._generic_fns = set()
        self._struct_names = set()
        self._union_names = set()
        self._foreign_decls = set()
        self._enum_names = set()
        self._enum_variant_payload_types = {}
        self._method_names = {}
        self._method_returns = {}
        self._method_self_pointer = {}
        self._method_self_mut = {}
        self._exported_names = set()
        self._fn_returns = {}
        self._fn_params = {}
        self._struct_fields = {}
        self._self_type = None
        self._current_ret = "void"
        self._label = 0
        self._cimports = []
        self._extern_fns = []
        self._impl_fns = []
        self._link_libs = []
        self._uses_defer = False
        self._parallel_fallback = False
        self._allocator_name = None
        self._block_labels = []
        self._fn_body = None
        self._closure_fns = []
        self._closure_types = {}
        self._impls = []
        self._err_globals = {}
        self._err_global_order = []
        self._current_err_type = None
        self._local_result_err = {}
        self._fn_result_err_types = {}
        self._method_result_err_types = {}

        self._scan(program)
        for item in program.items:
            if (
                isinstance(item, FnDecl)
                and item.body is not None
                and any(
                    isinstance(node, (Yield, YieldFrom))
                    for node in _walk_ast(item.body)
                )
            ):
                self._generator_fns.add(item.name)
                if (
                    isinstance(item.ret, TypeName)
                    and item.ret.name in {"Iterator", "Generator"}
                    and len(item.ret.args) == 1
                ):
                    self._gen_elem_by_fn[item.name] = self._zig_type(item.ret.args[0])
        self.emit("// Generated by polyglot-lang (Zig backend).")
        self.emit('const std = @import("std");')
        self.emit()
        if self._cimports:
            self.emit("const c = @cImport({")
            self.indent += 1
            for header in self._cimports:
                self.emit(f"@cInclude({_quote(header)});")
            self.indent -= 1
            self.emit("});")
            self.emit()
        self.emit("pub const PillarError = error{ " + ", ".join(_PILLAR_ERRORS) + " };")
        self.emit()
        self._emit_zig_helpers()
        self.emit(_POLY_EXTRA_ZIG_HELPERS)
        if self._generator_fns:
            self._emit_generator_runtime()
            self.emit()

        for item in program.items:
            if isinstance(item, ExceptionDecl):
                raise ZigUnsupportedError(
                    "`exception` declarations are python-lane only: zig errors "
                    "are a closed set per function, not a value that travels",
                    item,
                )
        for item in program.items:
            if isinstance(item, UnionDecl):
                self._emit_union(item)
            elif isinstance(item, StructDecl):
                self._emit_struct(item)
            elif isinstance(item, EnumDecl):
                self._emit_enum(item)
            elif isinstance(item, TypeAlias):
                self._emit_type_alias(item)
            elif isinstance(item, ConstDecl):
                self._emit_const(item)
        if self._impls:
            self._emit_dyn_types()
        # Deduplicate impl methods by (owner, name), keeping the last
        # definition, matching the Rust lane's duplicate-method behaviour.
        deduped: dict[tuple[str, str], tuple[str, Any]] = {}
        for owner, method in self._impl_fns:
            deduped[(owner, method.name)] = (owner, method)
        for owner, method in deduped.values():
            self._emit_fn(method, owner=owner)
        for fn in self._extern_fns:
            self._emit_extern_fn(fn)
        # Deduplicate top-level functions by name, keeping the last
        # definition, matching the Rust lane's behaviour for `get`/`slice_text`.
        top_fns: dict[str, Any] = {}
        for item in program.items:
            if isinstance(item, FnDecl):
                top_fns[item.name] = item
        for item in top_fns.values():
            self._emit_fn(item)
        for closure_name, closure in self._closure_fns:
            self._emit_closure_fn(closure_name, closure)

        for ztype, name in sorted(self._vector_abi_types.items()):
            count, scalar = _vector_shape(ztype) or (0, "f64")
            self.emit(f"const {name} = extern struct {{ v: [{count}]{scalar} }};\n")

        if self._err_global_order:
            self.emit()
            for ztype in self._err_global_order:
                gname = self._err_globals[ztype]
                init = '""' if ztype == "[]const u8" else "undefined"
                self.emit(f"var {gname}: {ztype} = {init};")
        self._emit_cabi_shims()
        return "\n".join(self.lines)

    def _scan(self, program: Program) -> None:
        for item in program.items:
            if isinstance(item, FnDecl):
                if item.generics:
                    self._generic_fns.add(item.name)
                    self._generic_params[item.name] = [
                        generic.name for generic in item.generics
                    ]
                self._fn_returns[item.name] = self._zig_type(item.ret)
                _fn_err = self._result_error_zig(item.ret)
                if _fn_err:
                    self._fn_result_err_types[item.name] = _fn_err
                self._fn_params[item.name] = [
                    self._zig_type(p.ty) if p.ty else "anytype" for p in item.params
                ]
                for param in item.params:
                    ztype = self._zig_type(param.ty) if param.ty else ""
                    if _vector_shape(ztype) is not None:
                        self._vector_abi_types.setdefault(
                            ztype, _vector_struct_name(ztype)
                        )
                ret_type = self._zig_type(item.ret)
                if _vector_shape(ret_type) is not None:
                    self._vector_abi_types.setdefault(
                        ret_type, _vector_struct_name(ret_type)
                    )
                if _has_attr(item, "extern", "c_extern", "external"):
                    self._extern_fns.append(item)
                header = _attr_arg(item, "cinclude", "cImport", "c_import")
                if header and header not in self._cimports:
                    self._cimports.append(header)
                for attr in item.attributes:
                    if attr.name in {"link", "link_lib"} and attr.args:
                        self._link_libs.append(attr.args.strip().strip('"'))
            elif isinstance(item, StructDecl):
                self._struct_names.add(item.name)
                self._struct_fields[item.name] = {
                    fname: self._zig_type(ftype) for fname, ftype, _ in item.fields
                }
            elif isinstance(item, UnionDecl):
                self._union_names.add(item.name)
                self._struct_fields[item.name] = {
                    fname: self._zig_type(ftype) for fname, ftype, _ in item.fields
                }
            elif isinstance(item, EnumDecl):
                self._enum_names.add(item.name)
                self._enum_variants[item.name] = {
                    variant.name: len(variant.fields or ()) for variant in item.variants
                }
                for variant in item.variants:
                    self._enum_variant_payload_types[(item.name, variant.name)] = [
                        self._zig_type(field) for field in (variant.fields or ())
                    ]
            elif isinstance(item, ImplBlock):
                owner = (
                    item.ty.name
                    if isinstance(item.ty, TypeName)
                    else self._zig_type(item.ty)
                )
                trait_name = item.trait.name if item.trait is not None else ""
                methods = [
                    member for member in item.items if isinstance(member, FnDecl)
                ]
                if trait_name:
                    self._impls.append((owner, trait_name, methods))
                for member in item.items:
                    if isinstance(member, FnDecl):
                        name = f"{owner}_{member.name}"
                        self._method_names[(owner, member.name)] = name
                        self._method_self_pointer[(owner, member.name)] = bool(
                            member.params
                        ) and isinstance(member.params[0].pattern, PatRef)
                        self._method_self_mut[(owner, member.name)] = (
                            bool(member.params)
                            and isinstance(member.params[0].pattern, PatRef)
                            and getattr(member.params[0].pattern, "mutable", False)
                        )
                        self._fn_returns[member.name] = self._zig_type(member.ret)
                        self._method_returns[(owner, member.name)] = self._zig_type(member.ret)
                        _m_err = self._result_error_zig(member.ret)
                        if _m_err:
                            self._method_result_err_types[(owner, member.name)] = _m_err
                        self._impl_fns.append((owner, member))
            elif isinstance(item, UseDecl):
                # `use std::mem;` is already covered by the std import.
                continue
            elif isinstance(item, (TypeAlias, ConstDecl)):
                continue
            else:
                path = getattr(item, "path", None)
                if (
                    isinstance(path, str)
                    and path.endswith((".h", ".hpp"))
                    and path not in self._cimports
                ):
                    self._cimports.append(path)

    def _emit_zig_helpers(self) -> None:
        helper = """fn pg_write_once(fd: i32, bytes: []const u8) usize {
    // Written by hand rather than through `std.debug.print`: that path brings
    // in the debug Io singleton (threads, TLS, libc streams), which leaves a
    // shared library with libc symbols an embedding process may not have. A
    // plain fd write is the same on every target that has one.
    const builtin = @import("builtin");
    if (comptime builtin.os.tag == .linux and !builtin.link_libc) {
        return std.os.linux.write(fd, bytes.ptr, bytes.len);
    }
    const written = std.c.write(fd, bytes.ptr, bytes.len);
    return if (written < 0) 0 else @intCast(written);
}

fn pg_write_fd(fd: i32, bytes: []const u8) void {
    var rest = bytes;
    while (rest.len > 0) {
        const written = pg_write_once(fd, rest);
        if (written == 0 or written > rest.len) return;
        rest = rest[written..];
    }
}

fn pg_oom(comptime what: []const u8) noreturn {
    pg_eprint("out of memory: {s}\\n", .{what});
    std.process.exit(134);
}

fn pg_print(comptime fmt: []const u8, args: anytype) void {
    var buffer: [1024]u8 = undefined;
    if (std.fmt.bufPrint(&buffer, fmt, args)) |text| {
        pg_write_fd(1, text);
    } else |_| {
        const text = std.fmt.allocPrint(_poly_alloc, fmt, args) catch return;
        defer _poly_alloc.free(text);
        pg_write_fd(1, text);
    }
}

fn pg_eprint(comptime fmt: []const u8, args: anytype) void {
    var buffer: [1024]u8 = undefined;
    if (std.fmt.bufPrint(&buffer, fmt, args)) |text| {
        pg_write_fd(2, text);
    } else |_| {
        const text = std.fmt.allocPrint(_poly_alloc, fmt, args) catch return;
        defer _poly_alloc.free(text);
        pg_write_fd(2, text);
    }
}

fn _zig_sat_add(a: anytype, b: anytype) @TypeOf(a) {
    const res = @addWithOverflow(a, b);
    if (res[1] != 0) {
        return if (a > 0) std.math.maxInt(@TypeOf(a)) else std.math.minInt(@TypeOf(a));
    }
    return res[0];
}

fn _zig_sat_sub(a: anytype, b: anytype) @TypeOf(a) {
    const res = @subWithOverflow(a, b);
    if (res[1] != 0) {
        return if (a > 0) std.math.minInt(@TypeOf(a)) else std.math.maxInt(@TypeOf(a));
    }
    return res[0];
}

fn _zig_sat_mul(a: anytype, b: anytype) @TypeOf(a) {
    const res = @mulWithOverflow(a, b);
    if (res[1] != 0) {
        return if ((a > 0) == (b > 0)) std.math.maxInt(@TypeOf(a)) else std.math.minInt(@TypeOf(a));
    }
    return res[0];
}

fn _zig_optional(value: anytype) ?@TypeOf(value) {
    return value;
}

fn _zig_bitcast(comptime T: type, value: anytype) T {
    return @bitCast(value);
}

fn _zig_fail(code: []const u8, message: []const u8, line: u32, col: u32) noreturn {
    pg_eprint("error[{s}]: {s}\\n  at: line {d}, column {d}\\n", .{ code, message, line, col });
    std.process.exit(1);
}

fn _zig_div(a: anytype, b: anytype, line: u32, col: u32) @TypeOf(a) {
    if (b == 0) _zig_fail("E002", "division by zero", line, col);
    return @divTrunc(a, b);
}

fn _zig_rem(a: anytype, b: anytype, line: u32, col: u32) @TypeOf(a) {
    if (b == 0) _zig_fail("E002", "remainder by zero", line, col);
    return @rem(a, b);
}

fn _zig_assert(condition: bool, message: []const u8, line: u32, col: u32) void {
    if (!condition) _zig_fail("E002", message, line, col);
}

const _poly_alloc = std.heap.page_allocator;

// String lookups answer -1 when the needle is absent, the rule the python lane
// keeps: a caller tests the number, it does not catch an error. Indices are
// byte offsets here; a multi-byte needle reports the same offset on the c99
// lane, so the two keep agreeing while the python lane counts code points.
// Zig 0.17 dropped `Allocator.dupeZ`, so the sentinel tail is spelled by hand:
// the caller owns the copy and the runtime frees it like any other String.
fn _poly_dupz(bytes: []const u8) [*:0]const u8 {
    const buf = _poly_alloc.alloc(u8, bytes.len + 1) catch pg_oom("out of memory");
    @memcpy(buf[0..bytes.len], bytes);
    buf[bytes.len] = 0;
    return @as([*:0]const u8, @ptrCast(buf.ptr));
}

fn _poly_str_index_of(hay: []const u8, needle: []const u8) i64 {
    return if (std.mem.indexOf(u8, hay, needle)) |i| @as(i64, @intCast(i)) else -1;
}

fn _poly_str_last_index_of(hay: []const u8, needle: []const u8) i64 {
    return if (std.mem.lastIndexOf(u8, hay, needle)) |i| @as(i64, @intCast(i)) else -1;
}

fn _poly_str_contains(hay: []const u8, needle: []const u8) bool {
    return std.mem.indexOf(u8, hay, needle) != null;
}

fn PolyVec(comptime T: type) type {
    return struct {
        const Self = @This();
        buf: [*]T = undefined,
        len: usize = 0,
        cap: usize = 0,

        fn init() Self {
            return .{};
        }

        /// The value a `vec![..]` literal builds: one exact-size buffer, so a
        /// literal never over-allocates the way `push` would.
        fn from(source: []const T) Self {
            var out = Self{};
            if (source.len == 0) return out;
            const memory = _poly_alloc.alloc(T, source.len) catch pg_oom("out of memory");
            @memcpy(memory, source);
            out.buf = memory.ptr;
            out.len = source.len;
            out.cap = source.len;
            return out;
        }

        fn clone(self: Self) Self {
            var out = Self{};
            if (self.len == 0) return out;
            const memory = _poly_alloc.alloc(T, self.len) catch pg_oom("out of memory");
            @memcpy(memory, self.buf[0..self.len]);
            out.buf = memory.ptr;
            out.len = self.len;
            out.cap = self.len;
            return out;
        }

        fn grow(self: *Self, need: usize) void {
            var new_cap: usize = if (self.cap == 0) 4 else self.cap;
            while (new_cap < need) new_cap *= 2;
            const fresh = _poly_alloc.alloc(T, new_cap) catch pg_oom("out of memory");
            if (self.cap != 0) {
                @memcpy(fresh[0..self.len], self.buf[0..self.len]);
                _poly_alloc.free(self.buf[0..self.cap]);
            }
            self.buf = fresh.ptr;
            self.cap = new_cap;
        }

        fn deinit(self: *Self) void {
            if (self.cap != 0) _poly_alloc.free(self.buf[0..self.cap]);
            self.buf = undefined;
            self.len = 0;
            self.cap = 0;
        }

        fn push(self: *Self, value: T) void {
            if (self.len == self.cap) self.grow(self.len + 1);
            self.buf[self.len] = value;
            self.len += 1;
        }

        fn pop(self: *Self) ?T {
            if (self.len == 0) return null;
            self.len -= 1;
            return self.buf[self.len];
        }

        fn at(self: *const Self, index: anytype) T {
            return self.buf[@intCast(index)];
        }

        fn slice(self: *const Self, start: anytype, end: anytype) Self {
            var out = Self.init();
            var i: usize = @intCast(start);
            const e: usize = @intCast(end);
            while (i < e) : (i += 1) {
                out.push(self.buf[i]);
            }
            return out;
        }

        fn set(self: *Self, index: anytype, value: T) void {
            self.buf[@intCast(index)] = value;
        }

        fn insert(self: *Self, index: anytype, value: T) void {
            if (self.len == self.cap) self.grow(self.len + 1);
            const slot: usize = @intCast(index);
            var i = self.len;
            while (i > slot) : (i -= 1) {
                self.buf[i] = self.buf[i - 1];
            }
            self.buf[slot] = value;
            self.len += 1;
        }

        fn remove(self: *Self, index: anytype) T {
            const slot: usize = @intCast(index);
            const out = self.buf[slot];
            var i = slot;
            while (i + 1 < self.len) : (i += 1) {
                self.buf[i] = self.buf[i + 1];
            }
            self.len -= 1;
            return out;
        }

        fn swap(self: *Self, a: anytype, b: anytype) void {
            const left: usize = @intCast(a);
            const right: usize = @intCast(b);
            const tmp = self.buf[left];
            self.buf[left] = self.buf[right];
            self.buf[right] = tmp;
        }

        fn count(self: *const Self) i64 {
            return @intCast(self.len);
        }

        fn rotateLeft(self: *Self, by: anytype) void {
            var n = @as(usize, @intCast(by)) % self.len;
            while (n > 0) : (n -= 1) {
                const head = self.buf[0];
                _ = self.remove(0);
                self.push(head);
            }
        }

        fn rotateRight(self: *Self, by: anytype) void {
            var n = @as(usize, @intCast(by)) % self.len;
            while (n > 0) : (n -= 1) {
                const tail = self.buf[self.len - 1];
                self.len -= 1;
                self.insert(0, tail);
            }
        }

        fn sortAsc(self: *Self) void {
            const Cmp = struct {
                fn lessThan(_: void, a: T, b: T) bool {
                    return a < b;
                }
            };
            std.mem.sort(T, self.itemsMut(), {}, Cmp.lessThan);
        }

        fn sortDesc(self: *Self) void {
            const Cmp = struct {
                fn lessThan(_: void, a: T, b: T) bool {
                    return a > b;
                }
            };
            std.mem.sort(T, self.itemsMut(), {}, Cmp.lessThan);
        }

        fn clear(self: *Self) void {
            self.len = 0;
        }

        fn truncate(self: *Self, keep_len: anytype) void {
            const slot: usize = @intCast(keep_len);
            if (slot < self.len) self.len = slot;
        }

        fn first(self: *const Self) ?T {
            if (self.len == 0) return null;
            return self.buf[0];
        }

        fn last(self: *const Self) ?T {
            if (self.len == 0) return null;
            return self.buf[self.len - 1];
        }

        fn items(self: *const Self) []const T {
            return self.buf[0..self.len];
        }

        fn itemsMut(self: *Self) []T {
            return self.buf[0..self.len];
        }

        fn contains(self: *const Self, value: T) bool {
            for (self.items()) |item| {
                if (item == value) return true;
            }
            return false;
        }

        fn extendFrom(self: *Self, others: []const T) void {
            for (others) |item| self.push(item);
        }
    };
}
"""
        self.lines.append(helper)

    # ------------------------------------------------------------------
    # Declarations
    # ------------------------------------------------------------------

    def _emit_generic_head(self, name: str, generics: list[Any]) -> None:
        params = ", ".join(f"comptime {generic.name}: type" for generic in generics)
        self.emit(f"fn {name}({params}) type {{")
        self.indent += 1
        self.emit("return struct {")
        self.indent += 1

    def _emit_struct(self, decl: StructDecl) -> None:
        name = decl.name
        if _has_attr(decl, "packed") or _has_repr(decl, "packed"):
            self._emit_packed_struct(decl)
            return
        if _has_repr(decl, "C"):
            if decl.generics:
                _fail(
                    "E003",
                    f"repr(C) struct {name} cannot be generic",
                    help_text="declare a concrete struct, or drop #[repr(C)]",
                )
            public = "pub " if decl.is_pub else ""
            self.emit(f"{public}const {name} = extern struct {{")
            self.indent += 1
            for field_name, field_type, _ in decl.fields:
                self.emit(f"{field_name}: {self._zig_type(field_type)},")
            self.indent -= 1
            self.emit("};\n")
            return
        if decl.generics:
            params = ", ".join(
                f"comptime {generic.name}: type" for generic in decl.generics
            )
            self.emit(f"fn {name}({params}) type {{")
            self.indent += 1
            self.emit("return struct {")
            self.indent += 1
            for field_name, field_type, _ in decl.fields:
                self.emit(f"{field_name}: {self._zig_type(field_type)},")
            self.indent -= 1
            self.emit("};")
            self.indent -= 1
            self.emit("}\n")
            return
        public = "pub " if decl.is_pub else ""
        self.emit(f"{public}const {name} = struct {{")
        self.indent += 1
        for field_name, field_type, _ in decl.fields:
            self.emit(f"{field_name}: {self._zig_type(field_type)},")
        self.indent -= 1
        self.emit("};\n")

    def _emit_union(self, decl: UnionDecl) -> None:
        """Emit a C-layout union: every field starts at offset 0 (SPEC 8.23.14)."""
        public = "pub " if decl.is_pub else ""
        self.emit(f"{public}const {decl.name} = extern union {{")
        self.indent += 1
        for field_name, field_type, _ in decl.fields:
            ztype = self._zig_type(field_type)
            if _vector_shape(ztype) is not None:
                _fail(
                    "E003",
                    f"union {decl.name}: field `{field_name}` has vector type "
                    f"`{ztype}`, which has no C union layout",
                )
            self.emit(f"{field_name}: {ztype},")
        self.indent -= 1
        self.emit("};\n")

    def _emit_packed_struct(self, decl: StructDecl) -> None:
        """Emit a Zig ``packed struct`` with a compile-time bit-size guarantee.

        Every field must have a known bit width and none may be a float: a
        packed struct's size is the sum of its fields, and a float would leave
        the layout to the backend rather than to the declaration.
        """
        name = decl.name
        if decl.generics:
            _fail(
                "E003",
                f"packed struct {name} cannot be generic",
                help_text="declare a concrete packed struct, or drop #[packed]",
            )
        if not decl.fields:
            _fail("E003", f"packed struct {name} has no fields")
        total = 0
        rows: list[str] = []
        for field_name, field_type, _is_pub in decl.fields:
            ztype = self._zig_type(field_type)
            if is_float(ztype):
                _fail(
                    "E001",
                    f"packed struct field {name}.{field_name} is {ztype}; "
                    "floats have no fixed bit width in this backend",
                    help_text="use an integer type, or drop #[packed] for a normal struct",
                )
            width = bit_width(ztype)
            if width is None:
                _fail(
                    "E001",
                    f"packed struct field {name}.{field_name} has type {ztype}, "
                    "which has no known bit width",
                    help_text="packed fields must be integers or bool",
                )
            total += width
            rows.append(f"{field_name}: {ztype},")
        public = "pub " if decl.is_pub else ""
        self.emit(f"{public}const {name} = packed struct {{")
        self.indent += 1
        for row in rows:
            self.emit(row)
        self.indent -= 1
        self.emit("};")
        self.emit(f"// {name}: {total} bits, packed\n")

    @staticmethod
    def _payload_struct_name(enum: str, variant: str) -> str:
        return f"{enum}__{variant}"

    def _enum_variant_arity(self, path: str) -> int | None:
        parts = path.split("::")
        if len(parts) != 2:
            return None
        table = self._enum_variants.get(parts[0])
        if table is None:
            return None
        return table.get(parts[1])

    def _emit_enum_constructor(self, path: str, args: list[Any]) -> str | None:
        parts = path.split("::")
        if len(parts) != 2 or parts[0] not in self._enum_names:
            return None
        enum, variant = parts
        arity = self._enum_variants.get(enum, {}).get(variant)
        if arity is None:
            return None
        rendered = [self._emit_expr(arg) for arg in args]
        if len(rendered) != arity:
            _fail(
                "E008",
                f"enum variant {enum}::{variant} takes {arity} value(s), "
                f"got {len(rendered)}",
                reason="payload arity is checked before emitting Zig",
            )
        if arity == 0:
            return f"{enum}.{variant}"
        if arity == 1:
            return f"{enum}{{ .{variant} = {rendered[0]} }}"
        struct_name = self._payload_struct_name(enum, variant)
        fields = ", ".join(
            f".f{index} = {value}" for index, value in enumerate(rendered)
        )
        return f"{enum}{{ .{variant} = {struct_name}{{ {fields} }} }}"

    def _emit_enum(self, decl: EnumDecl) -> None:
        name = decl.name
        payload = any(variant.fields for variant in decl.variants)
        rows: list[str] = []
        payload_structs: list[str] = []
        if payload:
            for variant in decl.variants:
                if not variant.fields:
                    rows.append(f"{variant.name},")
                elif len(variant.fields) == 1:
                    rows.append(f"{variant.name}: {self._zig_type(variant.fields[0])},")
                else:
                    # Zig has no unnamed-field struct literal syntax, so a
                    # multi-field payload becomes a named struct with f0..fN.
                    struct_name = self._payload_struct_name(decl.name, variant.name)
                    fields = ", ".join(
                        f"f{index}: {self._zig_type(field)}"
                        for index, field in enumerate(variant.fields)
                    )
                    payload_structs.append(
                        f"const {struct_name} = struct {{ {fields} }};"
                    )
                    rows.append(f"{variant.name}: {struct_name},")
            kind = "union(enum)"
        else:
            rows = [f"{variant.name}," for variant in decl.variants]
            kind = "enum"
        if decl.generics:
            params = ", ".join(
                f"comptime {generic.name}: type" for generic in decl.generics
            )
            self.emit(f"fn {name}({params}) type {{")
            self.indent += 1
            self.emit(f"return {kind} {{")
            self.indent += 1
            for declaration in payload_structs:
                self.emit(declaration)
            for row in rows:
                self.emit(row)
            self.indent -= 1
            self.emit("};")
            self.indent -= 1
            self.emit("}\n")
            return
        public = "pub " if decl.is_pub else ""
        for declaration in payload_structs:
            self.emit(f"{public}{declaration}")
        self.emit(f"{public}const {name} = {kind} {{")
        self.indent += 1
        for row in rows:
            self.emit(row)
        self.indent -= 1
        self.emit("};\n")

    def _emit_type_alias(self, decl: TypeAlias) -> None:
        if decl.generics:
            params = ", ".join(
                f"comptime {generic.name}: type" for generic in decl.generics
            )
            self.emit(f"fn {decl.name}({params}) type {{")
            self.indent += 1
            self.emit(f"return {self._zig_type(decl.ty)};")
            self.indent -= 1
            self.emit("}\n")
            return
        public = "pub " if decl.is_pub else ""
        self.emit(f"{public}const {decl.name} = {self._zig_type(decl.ty)};\n")

    def _emit_const(self, decl: ConstDecl) -> None:
        if decl.is_static and decl.is_mut:
            raise ZigUnsupportedError(
                "`static mut` is not lowered on the zig backend: a mutable "
                "global needs explicit synchronization there",
                decl,
            )
        if getattr(decl.ty, "name", None) == "OnceLock":
            raise ZigUnsupportedError(
                "`OnceLock` is not lowered on the zig backend: use a "
                "`var` plus explicit synchronisation there",
                decl,
            )
        public = "pub " if decl.is_pub else ""
        self.emit(f"{public}const {decl.name} = {self._emit_expr(decl.value)};\n")

    # ------------------------------------------------------------------
    # Functions
    # ------------------------------------------------------------------

    def _emit_extern_fn(self, fn: FnDecl) -> None:
        params = ", ".join(f"{name}: {ztype}" for name, ztype in self._params(fn))
        ret = self._zig_type(fn.ret)
        self.emit(f"extern fn {fn.name}({params}) callconv(.c) {ret};")

    # ------------------------------------------------------------------
    # Generator runtime
    # ------------------------------------------------------------------

    def _emit_generator_runtime(self) -> None:
        """Suspendable `Iterator<T>` generators, as frames plus a `pc`.

        A generator is a frame of locals and a `pc`; a step runs the state the
        `pc` names until that state sets the next `pc`, and a `yield` stores
        its value and returns to the caller. Nothing here switches stacks,
        saves registers or asks one kernel for a guard page, so the same code
        runs on every target Zig can emit — the price is that control flow
        inside a generator is lowered to states instead of staying a loop,
        which `_GeneratorMachine` does.
        """
        self.emit("pub const PgGen = struct {")
        self.indent += 1
        self.emit("frame: *anyopaque,")
        self.emit("drop: *const fn (*anyopaque) void,")
        self.emit("step: *const fn (*PgGen) bool,")
        self.emit("value: i64 = 0,")
        self.emit('value_str: []const u8 = "",')
        self.emit("sent: i64 = 0,")
        self.emit('sent_str: []const u8 = "",')
        self.emit("done: bool = false,")
        self.emit("disposed: bool = false,")
        self.indent -= 1
        self.emit("};")
        self.emit()
        self.emit(
            "fn pg_gen_new(frame: anytype, drop: *const fn (*anyopaque) void, step: *const fn (*PgGen) bool) *PgGen {"
        )
        self.indent += 1
        self.emit(
            'const g = _poly_alloc.create(PgGen) catch pg_oom("generator out of memory");'
        )
        self.emit("g.* = .{ .frame = @ptrCast(frame), .drop = drop, .step = step };")
        self.emit("return g;")
        self.indent -= 1
        self.emit("}")
        self.emit()
        self.emit("fn pg_gen_advance(g: *PgGen, out: *i64) bool {")
        self.indent += 1
        self.emit("if (g.done or g.disposed) return false;")
        self.emit("if (!g.step(g)) {")
        self.indent += 1
        self.emit("g.done = true;")
        self.emit("return false;")
        self.indent -= 1
        self.emit("}")
        self.emit("out.* = g.value;")
        self.emit("return true;")
        self.indent -= 1
        self.emit("}")
        self.emit()
        self.emit("fn pg_gen_next(g: *PgGen, out: *i64) bool {")
        self.indent += 1
        self.emit("g.sent = 0;")
        self.emit("return pg_gen_advance(g, out);")
        self.indent -= 1
        self.emit("}")
        self.emit()
        self.emit("fn pg_gen_send(g: *PgGen, value: i64) ?i64 {")
        self.indent += 1
        self.emit("g.sent = value;")
        self.emit("var out: i64 = 0;")
        self.emit("if (pg_gen_advance(g, &out)) return out;")
        self.emit("return null;")
        self.indent -= 1
        self.emit("}")
        self.emit()
        self.emit("fn pg_gen_resume(g: *PgGen) ?i64 {")
        self.indent += 1
        self.emit("g.sent = 0;")
        self.emit("var out: i64 = 0;")
        self.emit("if (pg_gen_advance(g, &out)) return out;")
        self.emit("return null;")
        self.indent -= 1
        self.emit("}")
        self.emit()
        self.emit("fn pg_gen_advance_str(g: *PgGen, out: *[]const u8) bool {")
        self.indent += 1
        self.emit("if (g.done or g.disposed) return false;")
        self.emit("if (!g.step(g)) {")
        self.indent += 1
        self.emit("g.done = true;")
        self.emit("return false;")
        self.indent -= 1
        self.emit("}")
        self.emit("out.* = g.value_str;")
        self.emit("return true;")
        self.indent -= 1
        self.emit("}")
        self.emit()
        self.emit("fn pg_gen_next_str(g: *PgGen, out: *[]const u8) bool {")
        self.indent += 1
        self.emit('g.sent_str = "";')
        self.emit("return pg_gen_advance_str(g, out);")
        self.indent -= 1
        self.emit("}")
        self.emit()
        self.emit("fn pg_gen_send_str(g: *PgGen, value: []const u8) ?[]const u8 {")
        self.indent += 1
        self.emit("g.sent_str = value;")
        self.emit('var out: []const u8 = "";')
        self.emit("if (pg_gen_advance_str(g, &out)) return out;")
        self.emit("return null;")
        self.indent -= 1
        self.emit("}")
        self.emit()
        self.emit("fn pg_gen_resume_str(g: *PgGen) ?[]const u8 {")
        self.indent += 1
        self.emit('g.sent_str = "";')
        self.emit('var out: []const u8 = "";')
        self.emit("if (pg_gen_advance_str(g, &out)) return out;")
        self.emit("return null;")
        self.indent -= 1
        self.emit("}")
        self.emit()
        self.emit("fn pg_gen_feed(g: *PgGen, sent: i64, out: *i64) bool {")
        self.indent += 1
        self.emit("g.sent = sent;")
        self.emit("return pg_gen_advance(g, out);")
        self.indent -= 1
        self.emit("}")
        self.emit()
        self.emit(
            "fn pg_gen_feed_str(g: *PgGen, sent: []const u8, out: *[]const u8) bool {"
        )
        self.indent += 1
        self.emit("g.sent_str = sent;")
        self.emit("return pg_gen_advance_str(g, out);")
        self.indent -= 1
        self.emit("}")
        self.emit()
        self.emit("fn pg_gen_dispose(g: *PgGen) void {")
        self.indent += 1
        self.emit("if (g.disposed) return;")
        self.emit("g.disposed = true;")
        self.emit("g.drop(g.frame);")
        self.emit("_poly_alloc.destroy(g);")
        self.indent -= 1
        self.emit("}")

    def _is_reassigned(self, name: str, node: Any) -> bool:
        if node is None:
            return False
        if isinstance(node, Assign):
            t = node.target
            if isinstance(t, Ident) and t.name == name:
                return True
            return self._is_reassigned(name, t) or self._is_reassigned(name, node.value)
        if isinstance(node, CompoundAssign):
            t = node.target
            if isinstance(t, Ident) and t.name == name:
                return True
            return self._is_reassigned(name, t) or self._is_reassigned(name, node.value)
        for attr in ("body", "then_block", "else_block", "stmts", "items", "arms",
                     "elems", "args", "value", "left", "right", "inner", "tail",
                     "block", "cond", "test", "init", "update", "expr"):
            v = getattr(node, attr, None)
            if v is None:
                continue
            if isinstance(v, (list, tuple)):
                for item in v:
                    if self._is_reassigned(name, item):
                        return True
            else:
                if self._is_reassigned(name, v):
                    return True
        return False

    def _is_mutated_single(self, name: str, node: Any) -> bool:
        seen = set()

        def walk(n):
            if n is None:
                return False
            if not hasattr(n, "__dict__"):
                if isinstance(n, (list, tuple)):
                    for x in n:
                        if walk(x):
                            return True
                return False
            oid = id(n)
            if oid in seen:
                return False
            seen.add(oid)
            if isinstance(n, Assign):
                t = n.target
                if isinstance(t, Ident) and t.name == name:
                    return True
                # field assignment: next.field = ...
                if isinstance(t, Field) and isinstance(t.receiver, Ident) and t.receiver.name == name:
                    return True
            if isinstance(n, CompoundAssign):
                t = n.target
                if isinstance(t, Ident) and t.name == name:
                    return True
                if isinstance(t, Field) and isinstance(t.receiver, Ident) and t.receiver.name == name:
                    return True
            if isinstance(n, MethodCall):
                if isinstance(n.receiver, Ident) and n.receiver.name == name:
                    if n.method in {
                        "push", "pop", "insert", "remove", "clear", "append",
                        "extend", "set", "resize", "truncate", "swap", "sort",
                        "reverse", "retain", "dedup",
                    }:
                        return True
            for v in n.__dict__.values():
                if isinstance(v, (list, tuple)):
                    for x in v:
                        if walk(x):
                            return True
                else:
                    if walk(v):
                        return True
            return False

        return walk(node)

    def _emit_fn(self, fn: FnDecl, *, owner: str | None = None) -> None:
        if _has_attr(fn, "extern", "c_extern", "external"):
            return
        if fn.body is None:
            if fn.abi is None:
                _fail(
                    "E003",
                    f"function `{fn.name}` has no body and no `extern` ABI; "
                    "only a foreign declaration may omit its body",
                    line=fn.line,
                )
            # A foreign declaration: the symbol is resolved by the host when
            # the artifact is linked (SPEC 8.23.15). Two modules that declare
            # the same C function must not produce two Zig declarations.
            signature = (fn.name, tuple(self._params(fn)), self._zig_type(fn.ret))
            if signature in self._foreign_decls:
                return
            self._foreign_decls.add(signature)
            self._emit_extern_fn(fn)
            self.emit("")
            return
        if fn.name in self._generator_fns:
            if owner is not None:
                raise ZigUnsupportedError("generator methods on the zig lane", fn)
            return self._emit_generator_fn(fn)
        self._self_type = owner
        self._fn_body = fn.body
        self._fn_used_names = (
            _referenced_names(fn.body) if fn.body is not None else set()
        )
        params = self._params(fn)
        ret = self._zig_type(fn.ret)
        self._current_ret = ret
        previous_err_type = self._current_err_type
        self._current_err_type = self._result_error_zig(fn.ret)
        original_params = list(params)
        self._name_aliases = {}
        safe_params: list[tuple[str, str]] = []
        for name, ztype in params:
            safe = name
            if name in self._fn_returns:
                safe = f"_{name}"
                while safe in self._fn_returns or safe in self._name_aliases.values():
                    safe += "_"
                self._name_aliases[name] = safe
            safe_params.append((safe, ztype))
        params = safe_params
        self._locals = {
            name: ztype for name, ztype in original_params if ztype not in {"anytype"}
        }
        self._local_result_err = {}
        for (pname, _pztype), param in zip(original_params, fn.params):
            pty = param.ty
            if isinstance(pty, TypeFn) and pty.ret is not None:
                p_err = self._result_error_zig(pty.ret)
            else:
                p_err = self._result_error_zig(pty)
            if p_err:
                self._local_result_err[pname] = p_err
        self._allocator_name = next(
            (name for name, ztype in params if ztype == "std.mem.Allocator"),
            None,
        )
        generic_prefix = ""
        if fn.generics:
            generic_prefix = (
                ", ".join(f"comptime {generic.name}: type" for generic in fn.generics)
                + ", "
            )
        is_par = _has_attr(fn, "parallel") and self._parallel_loop(fn) is not None
        oparams = [(f"__arg_{n}", z) for n, z in params] if is_par else params
        used: set[str] = set()
        if fn.body is not None:
            used = _referenced_names(fn.body)
        declared = [(n, z) for n, z in oparams]
        # Zig rejects an unused parameter, and a leading underscore does not
        # excuse it: only the bare name `_` does. A parameter the body never
        # mentions becomes `_`, which may repeat.
        # `parallel` bodies are emitted from a template that spells the
        # parameters itself, so the AST never mentions them; renaming those
        # would produce undeclared identifiers in the generated source.
        keep_all = _has_attr(fn, "parallel")
        reverse_aliases = {safe: orig for orig, safe in self._name_aliases.items()}
        oparams = [
            (n, z)
            if keep_all or n == "_" or reverse_aliases.get(n, n) in used
            else ("_", z)
            for n, z in declared
        ]
        param_text = generic_prefix + ", ".join(f"{n}: {z}" for n, z in oparams)
        c_abi = owner is None and (fn.abi is not None or _has_attr(fn, "no_mangle"))
        public = "pub " if fn.is_pub else ""
        if c_abi:
            # `export` is Zig's unmangled, externally visible symbol; the
            # calling convention has to say `C` for another language to call it.
            public = "export "
        emitted_name = f"{owner}_{fn.name}" if owner else fn.name
        convention = " callconv(.c)" if c_abi else ""
        self.emit(f"{public}fn {emitted_name}({param_text}){convention} {ret} {{")
        self.indent += 1
        if _has_attr(fn, "unchecked"):
            # Zig's safety checks (overflow, integer bounds) are disabled for
            # this function body only; the caller opts in per function.
            self.emit("@setRuntimeSafety(false);")
        parallel = _has_attr(fn, "parallel") and self._emit_parallel_body(fn, params)
        if parallel:
            pass
        if parallel:
            pass
        if not parallel:
            if _has_attr(fn, "parallel"):
                self._parallel_fallback = True
            if fn.body:
                self._emit_block(fn.body, is_fn=True)
        self.indent -= 1
        self.emit("}\n")
        if owner is None and (c_abi or _has_attr(fn, "no_mangle")):
            self._exported_names.add(fn.name)
        self.exported_fns.append((fn.name, params, ret, owner is not None))
        self._current_err_type = previous_err_type

    def _emit_generator_fn(self, fn: FnDecl) -> None:
        """Emit an `Iterator<T>` function as a resumable state machine.

        The body is lowered to states by `_GeneratorMachine`; what is emitted
        here is the frame type, a step function that switches on `pc`, a
        constructor that fills the parameters in, and the element-typed
        `resume`/`send` wrappers the rest of the module calls.
        """
        name = fn.name
        elem = self._gen_elem_by_fn.get(name, "i64")
        frame_type = f"PgFrame_{name}"
        params = self._params(fn)
        used = _referenced_names(fn.body) if fn.body is not None else set()
        machine = _GeneratorMachine(self, fn, elem)
        machine.param_elems = self._iterator_param_elems(fn)
        machine.scopes.append({})
        param_fields: list[tuple[str, str, str]] = []
        for pname, ztype in params:
            field = machine.add_field(pname, ztype)
            machine.scopes[0][pname] = field
            param_fields.append((pname, field, ztype))
        saved = self._sm_machine
        self._sm_machine = machine
        try:
            entry = (
                machine.block(fn.body, machine.done)
                if fn.body is not None
                else machine.done
            )
        finally:
            self._sm_machine = saved
            machine.scopes.pop()

        self.emit(f"const {frame_type} = struct {{")
        self.indent += 1
        self.emit(f"pc: u32 = {entry},")
        for fname, ftype, fdefault in machine.fields:
            self.emit(f"{fname}: {ftype} = {fdefault},")
        self.indent -= 1
        self.emit("};")
        self.emit()
        self.emit(f"fn pg_{name}_free(ptr: *anyopaque) void {{")
        self.indent += 1
        self.emit(f"const frame: *{frame_type} = @ptrCast(@alignCast(ptr));")
        self.emit("_poly_alloc.destroy(frame);")
        self.indent -= 1
        self.emit("}")
        self.emit()
        self.emit(f"fn pg_{name}_step(g: *PgGen) bool {{")
        self.indent += 1
        self.emit(f"const frame: *{frame_type} = @ptrCast(@alignCast(g.frame));")
        self.emit("while (true) {")
        self.indent += 1
        self.emit("switch (frame.pc) {")
        self.indent += 1
        for index, lines in enumerate(machine.states):
            self.emit(f"{index} => {{")
            self.indent += 1
            for line in lines:
                self.emit(line)
            self.indent -= 1
            self.emit("},")
        self.emit("else => return false,")
        self.indent -= 1
        self.emit("}")
        self.indent -= 1
        self.emit("}")
        self.indent -= 1
        self.emit("}")
        self.emit()
        ctor_params = ", ".join(
            f"{pname if pname in used else '_' + pname}: {ztype}"
            for pname, ztype in params
        )
        self.emit(f"fn {name}({ctor_params}) *PgGen {{")
        self.indent += 1
        self.emit(
            f"const frame = _poly_alloc.create({frame_type}) "
            'catch pg_oom("generator frame out of memory");'
        )
        self.emit("frame.* = .{};")
        for pname, field, _ in param_fields:
            self.emit(f"frame.{field} = {pname if pname in used else '_' + pname};")
        self.emit(f"return pg_gen_new(frame, pg_{name}_free, pg_{name}_step);")
        self.indent -= 1
        self.emit("}")
        self.emit()
        if elem == "[]const u8":
            self.emit(f"fn pg_{name}_resume(g: *PgGen) ?[]const u8 {{")
            self.indent += 1
            self.emit("if (pg_gen_resume_str(g)) |value| return value;")
            self.emit("return null;")
            self.indent -= 1
            self.emit("}")
            self.emit()
            self.emit(f"fn pg_{name}_send(g: *PgGen, value: []const u8) ?[]const u8 {{")
            self.indent += 1
            self.emit("if (pg_gen_send_str(g, value)) |out| return out;")
            self.emit("return null;")
            self.indent -= 1
            self.emit("}")
            self.emit()
        else:
            convert_in = self._gen_value_expr("bits", elem)
            convert_out = self._gen_bits_expr("value", elem)
            self.emit(f"fn pg_{name}_resume(g: *PgGen) ?{elem} {{")
            self.indent += 1
            self.emit("if (pg_gen_resume(g)) |bits| return " + convert_in + ";")
            self.emit("return null;")
            self.indent -= 1
            self.emit("}")
            self.emit()
            self.emit(f"fn pg_{name}_send(g: *PgGen, value: {elem}) ?{elem} {{")
            self.indent += 1
            self.emit(f"const bits = {convert_out};")
            self.emit(
                "if (pg_gen_send(g, bits)) |out| return "
                + self._gen_value_expr("out", elem)
                + ";"
            )
            self.emit("return null;")
            self.indent -= 1
            self.emit("}")
            self.emit()

    def _iterator_param_elems(self, fn: FnDecl) -> dict[str, str]:
        """Element type of each `Iterator<T>` parameter, by parameter name."""
        elems: dict[str, str] = {}
        for index, param in enumerate(fn.params):
            ty = param.ty
            if not (
                isinstance(ty, TypeName)
                and ty.name in {"Iterator", "Generator"}
                and len(ty.args) == 1
            ):
                continue
            pattern = param.pattern
            if isinstance(pattern, PatRef) and isinstance(pattern.inner, PatIdent):
                name = pattern.inner.name
            elif isinstance(pattern, (PatIdent, PatBinding)):
                name = pattern.name
            else:
                name = f"arg{index}"
            elems[name] = self._zig_type(ty.args[0])
        return elems

    def _emit_block(
        self,
        block: Block,
        *,
        is_fn: bool = False,
        as_expr: bool = False,
        label: str | None = None,
    ) -> None:
        saved_locals = dict(self._locals)
        saved_aliases = dict(self._name_aliases)
        saved_local_err = dict(self._local_result_err)
        for statement in block.stmts:
            self._emit_stmt(statement)
        if block.tail is not None:
            value = self._emit_expr(block.tail)
            if as_expr and label is not None:
                self.emit(f"break :{label} {value};")
            elif is_fn:
                self.emit(f"return {value};")
            else:
                self.emit(f"_ = {value};")
        elif (
            as_expr
            and label is not None
            and not (
                block.stmts
                and (
                    isinstance(getattr(block.stmts[-1], "expr", None), (Break, Return))
                    or isinstance(block.stmts[-1], (Break, Return))
                )
            )
        ):
            self.emit(f"break :{label} {{}};")
        self._locals = saved_locals
        self._name_aliases = saved_aliases
        self._local_result_err = saved_local_err

    def _emit_stmt(self, statement: Any) -> None:
        if isinstance(statement, CatchBlock):
            raise ZigUnsupportedError(
                "`catch ... handle ...` is python-lane only; use `try { }` and "
                "a Result on this lane",
                statement,
            )
        if isinstance(statement, LetStmt):
            self._emit_let(statement)
        elif isinstance(statement, ExprStmt):
            self._emit_expr_stmt(statement.expr)
        elif isinstance(statement, (DeferStmt, ErrDeferStmt)):
            keyword = "defer" if isinstance(statement, DeferStmt) else "errdefer"
            self._uses_defer = True
            if isinstance(statement.body, Block):
                self.emit(f"{keyword} {{")
                self.indent += 1
                self._emit_block(statement.body)
                self.indent -= 1
                self.emit("}")
            else:
                self.emit(f"{keyword} {self._emit_expr(statement.body)};")
        elif isinstance(statement, ItemStmt):
            item = statement.item
            if isinstance(item, ConstDecl):
                self._emit_const(item)
            elif isinstance(item, (FnDecl, StructDecl, EnumDecl)):
                self.emit(f"// nested item `{getattr(item, 'name', '_')}` omitted")
            else:
                self.emit("// unsupported nested item")
        else:
            self.emit("// unsupported statement")

    def _emit_let(self, statement: LetStmt) -> None:
        pattern = statement.pattern
        name = (
            pattern.name
            if isinstance(pattern, (PatIdent, PatBinding))
            else self._next_label("tmp")
        )
        renamed = False
        safe_name = name
        local_collision = isinstance(pattern, (PatIdent, PatBinding)) and name in self._locals
        fn_collision = isinstance(pattern, (PatIdent, PatBinding)) and name in self._fn_returns
        if local_collision or fn_collision:
            safe_name = f"_{name}"
            while (
                safe_name in self._locals
                or safe_name in self._fn_returns
                or safe_name in self._name_aliases.values()
            ):
                safe_name += "_"
            self._name_aliases[name] = safe_name
            renamed = True
        # A renamed (colliding) binding: keep `var` only if it is
        # reassigned somewhere in the function body; otherwise use `const`
        # (Zig rejects `var` that is never mutated).
        if renamed:
            if local_collision:
                # local-local collision: the renamed binding is the second
                # declaration and is typically never mutated on this lane.
                keyword = "const"
            else:
                # function-name shadowing: honour source mutability.
                keyword = "var" if statement.mutable else "const"
        else:
            keyword = "var" if statement.mutable else "const"
        ztype = self._zig_type(statement.ty) if statement.ty is not None else None
        annotation = f": {ztype}" if ztype is not None else ""
        if renamed and ztype is not None and isinstance(pattern, (PatIdent, PatBinding)) and pattern.name not in {"_", ""}:
            self._locals[safe_name] = ztype
        if isinstance(statement.value, Closure):
            value = self._emit_closure_literal(statement.value)
        else:
            value = self._emit_expr(statement.value) if statement.value else "undefined"
        if (
            ztype is not None
            and ztype.startswith("Dyn")
            and self._is_new_call(statement.value)
            and isinstance(statement.value, Call)
            and statement.value.args
        ):
            value = self._emit_dyn_box(ztype, statement.value.args[0])
        elif (
            ztype is not None
            and ztype.startswith("PolyVec(")
            and self._vec_new_call(statement.value)
        ):
            value = f"{ztype}.init()"
        elif (
            ztype is not None
            and ztype.startswith("PolyVec(")
            and self._vec_literal(statement.value)
        ):
            # `vec![...]` is a `Vec`, so the annotation names the element type
            # and the literal has to become the same value type `Vec::new()`
            # produces. A bare `.{ ... }` is an anonymous struct: `for x in v`
            # and `v.push(..)` then read an integer as a slice.
            value = self._vec_from(ztype, statement.value)
        elif (
            ztype is not None
            and ztype.startswith("[")
            and isinstance(statement.value, ArrayExpr)
        ):
            # A `[T; N]` annotation is the request for the fixed array; the
            # unannotated literal above is a `Vec` on every lane.
            value = self._tuple_literal(statement.value)
        if statement.mutable and statement.ty is None:
            mutable_type = self._infer_type(statement.value)
            if mutable_type not in {"void", "anytype", "unknown"}:
                annotation = f": {mutable_type}"
        if statement.ty is None and isinstance(statement.value, (IfExpr, MatchExpr)):
            inferred_value = self._infer_type(statement.value)
            if inferred_value != "void":
                annotation = f": {inferred_value}"

        if isinstance(pattern, PatTuple):
            tmp = safe_name
            self.emit(f"const {tmp} = {value};")
            for idx, elem in enumerate(pattern.elems):
                elem_name = (
                    elem.name if isinstance(elem, (PatIdent, PatBinding)) else f"_f{idx}"
                )
                self.emit(f"{keyword} {elem_name} = {tmp}.@\"{idx}\";")
        elif isinstance(pattern, PatStruct):
            tuple_pattern = self._emit_pattern(pattern, binding=True)
            self.emit(f"{keyword} {tuple_pattern}{annotation} = {value};")
        else:
            self.emit(f"{keyword} {safe_name}{annotation} = {value};")
        inferred = ztype if ztype is not None else self._infer_type(statement.value)
        self._locals[safe_name] = inferred
        if safe_name != name:
            # keep original name resolvable via alias; remove stale entry
            self._locals.pop(name, None)
        _value_err_type = self._expr_result_err(statement.value)
        if _value_err_type:
            self._local_result_err[name] = _value_err_type
        else:
            self._local_result_err.pop(name, None)
        if (
            not statement.mutable
            and name not in {"_", ""}
            and name not in self._fn_used_names
            and not isinstance(pattern, PatTuple)
        ):
            self.emit(f"_ = {safe_name};")
        if inferred == "*PgGen":
            elem = None
            gen_fn = None
            if (
                isinstance(statement.ty, TypeName)
                and statement.ty.name in {"Iterator", "Generator"}
                and len(statement.ty.args) == 1
            ):
                elem = self._zig_type(statement.ty.args[0])
            if isinstance(statement.value, Call) and isinstance(
                statement.value.func, Ident
            ):
                gen_fn = statement.value.func.name
                if elem is None:
                    elem = self._gen_elem_by_fn.get(gen_fn)
            if elem is not None:
                self._gen_elem_vars[name] = elem
            if gen_fn is not None:
                self._gen_fn_vars[name] = gen_fn
        if (
            isinstance(pattern, (PatIdent, PatBinding))
            and inferred.startswith("PolyVec(")
            and statement.mutable
            and not self._vec_escapes(name)
        ):
            # The binding owns the buffer; only emit cleanup when nothing in
            # this function moves it out. An escaping vector is left to the
            # caller rather than freed under it.
            self.emit(f"defer {name}.deinit();")

    def _emit_closure_literal(self, closure: Any) -> str:
        """Lift a capture-free closure to a module-level function.

        Zig has no closure type, and a nested function would not be reachable
        from a value, so the body moves to a generated top-level function and
        the binding becomes a function pointer. Capturing closures are refused
        by name: pretending they work would silently drop the captured state.
        """
        params = list(closure.params or ())
        shadowed = {
            pattern.name for pattern, _ in params if isinstance(pattern, PatIdent)
        }
        for name in self._idents(closure.body):
            if name in self._locals and name not in shadowed:
                _fail(
                    "E008",
                    f"closure captures `{name}`, which the Zig backend does not "
                    "support",
                    reason="capture-free closures lift to a function pointer",
                )
        if closure.ret is not None:
            ret = self._zig_type(closure.ret)
        else:
            ret = self._infer_type(closure.body)
        generated = self._next_label("__poly_closure")
        self._closure_fns.append((generated, closure))
        self._closure_types[generated] = ret
        return generated

    def _idents(self, node: Any) -> list[str]:
        names: list[str] = []
        self._collect_idents(node, names)
        return names

    def _collect_idents(self, node: Any, out: list[str]) -> None:
        if node is None or isinstance(node, (str, int, float, bool)):
            return
        if isinstance(node, Ident):
            out.append(node.name)
            return
        if isinstance(node, LetStmt):
            self._collect_idents(node.value, out)
            return
        if isinstance(node, (list, tuple)):
            for item in node:
                self._collect_idents(item, out)
            return
        if hasattr(node, "__dict__"):
            for key, value in vars(node).items():
                if key == "pattern":
                    continue
                self._collect_idents(value, out)

    @staticmethod
    def _trait_name(type_ref: Any) -> str:
        if isinstance(type_ref, TypeName):
            return type_ref.name
        return str(type_ref)

    def _dyn_trait_names(self) -> list[str]:
        return sorted({trait for _, trait, _ in self._impls})

    def _dyn_specs(
        self,
    ) -> list[tuple[tuple[str, ...], list[tuple[str, list[Any], Any]]]]:
        owner_traits: dict[str, set[str]] = {}
        for owner, trait, _methods in self._impls:
            owner_traits.setdefault(owner, set()).add(trait)
        specs: list[tuple[tuple[str, ...], list[tuple[str, list[Any], Any]]]] = []
        seen: set[tuple[str, ...]] = set()
        for trait in self._dyn_trait_names():
            specs.append(((trait,), self._impl_methods(trait)))
            seen.add((trait,))
        for traits_set in owner_traits.values():
            if len(traits_set) < 2:
                continue
            traits = tuple(sorted(traits_set))
            if traits in seen:
                continue
            methods: dict[str, tuple[list[Any], Any]] = {}
            for trait in traits:
                for name, extra, ret in self._impl_methods(trait):
                    methods.setdefault(name, (extra, ret))
            specs.append(
                (traits, [(name, extra, ret) for name, (extra, ret) in methods.items()])
            )
            seen.add(traits)
        return specs

    def _impl_methods(self, trait: str) -> list[tuple[str, list[Any], Any]]:
        """Return (method, extra params, return type) for one trait.

        Every impl of a trait has to agree on the signature, so the first impl
        defines the vtable's shape.
        """
        for _, trait_name, methods in self._impls:
            if trait_name != trait:
                continue
            rows = []
            for method in methods:
                extra = [
                    param
                    for param in method.params
                    if not (
                        isinstance(param.pattern, (PatIdent, PatRef))
                        and isinstance(
                            param.pattern.inner
                            if isinstance(param.pattern, PatRef)
                            else param.pattern,
                            PatIdent,
                        )
                        and (
                            param.pattern.inner.name
                            if isinstance(param.pattern, PatRef)
                            else param.pattern.name
                        )
                        == "self"
                    )
                ]
                rows.append((method.name, extra, method.ret))
            return rows
        return []

    def _emit_dyn_types(self) -> None:
        for traits, methods in self._dyn_specs():
            key = "__".join(traits)
            dyn_name = "Dyn" + key
            signature_rows = []
            dispatch_rows = []
            for method_name, extra, ret in methods:
                params = ["__self: *anyopaque"]
                call_args = ["self.ptr"]
                for index, param in enumerate(extra):
                    ztype = self._zig_type(param.ty) if param.ty else "anytype"
                    params.append(f"a{index}: {ztype}")
                    call_args.append(f"a{index}")
                retype = self._zig_type(ret)
                signature_rows.append(
                    f"{method_name}: *const fn ({', '.join(params)}) {retype},"
                )
                dispatch_params = [f"self: {dyn_name}"]
                dispatch_args: list[str] = []
                for index, param in enumerate(extra):
                    ztype = self._zig_type(param.ty) if param.ty else "anytype"
                    dispatch_params.append(f"a{index}: {ztype}")
                    dispatch_args.append(f"a{index}")
                call = (
                    f"self.vtable.{method_name}(self.ptr"
                    + "".join(f", {arg}" for arg in dispatch_args)
                    + ")"
                )
                dispatch_rows.append(
                    f"fn {method_name}({', '.join(dispatch_params)}) {retype} {{"
                    f" return {call}; }}"
                )
            self.emit(f"const {dyn_name} = struct {{")
            self.indent += 1
            self.emit("ptr: *anyopaque,")
            self.emit("vtable: *const VTable,")
            self.emit()
            self.emit("const VTable = struct {")
            self.indent += 1
            for row in signature_rows:
                self.emit(row)
            self.indent -= 1
            self.emit("};")
            self.emit()
            for row in dispatch_rows:
                self.emit(row)
            self.indent -= 1
            self.emit("};\n")

        owner_traits: dict[str, set[str]] = {}
        for owner, trait, _methods in self._impls:
            owner_traits.setdefault(owner, set()).add(trait)
        for traits, methods in self._dyn_specs():
            key = "__".join(traits)
            dyn_name = "Dyn" + key
            for owner, implemented in sorted(owner_traits.items()):
                if not all(trait in implemented for trait in traits):
                    continue
                field_rows = []
                for method_name, _extra, _ret in methods:
                    method = next(
                        (
                            candidate
                            for candidate_owner, candidate_trait, rows in self._impls
                            if candidate_owner == owner and candidate_trait in traits
                            for candidate in rows
                            if candidate.name == method_name
                        ),
                        None,
                    )
                    if method is None:
                        continue
                    shim = f"__poly_dyn_{key}_{owner}_{method.name}"
                    base_params = ["q: *anyopaque"]
                    borrowed = any(
                        isinstance(param.pattern, PatRef)
                        and isinstance(param.pattern.inner, PatIdent)
                        and param.pattern.inner.name == "self"
                        for param in method.params
                    )
                    receiver = f"@as(*{owner}, @ptrCast(@alignCast(q)))"
                    call_args = [receiver if borrowed else f"{receiver}.*"]
                    extra: list[Any] = []
                    for param in method.params:
                        pattern = param.pattern
                        if isinstance(pattern, PatRef):
                            pattern = pattern.inner
                        if isinstance(pattern, PatIdent) and pattern.name == "self":
                            continue
                        ztype = self._zig_type(param.ty) if param.ty else "anytype"
                        base_params.append(f"a{len(extra)}: {ztype}")
                        call_args.append(f"a{len(extra)}")
                        extra.append(param)
                    retype = self._zig_type(method.ret)
                    impl_name = self._method_names.get(
                        (owner, method.name), f"{owner}_{method.name}"
                    )
                    self.emit(
                        f"fn {shim}({', '.join(base_params)}) {retype} {{"
                        f" return {impl_name}({', '.join(call_args)}); }}"
                    )
                    field_rows.append(f".{method.name} = {shim},")
                if field_rows:
                    self.emit(
                        f"const __poly_dyn_{key}_{owner}: {dyn_name}.VTable = "
                        f".{{ {' '.join(field_rows)} }};"
                    )
        self.emit("")

    def _emit_closure_fn(self, name: str, closure: Any) -> None:
        params = list(closure.params or ())
        saved_locals = self._locals
        saved_ret = self._current_ret
        saved_err_type = self._current_err_type
        saved_local_err = self._local_result_err
        rendered = []
        self._locals = {}
        self._local_result_err = {}
        self._fn_used_names = (
            _referenced_names(closure.body) if closure.body is not None else set()
        )
        self._name_aliases = {}
        for pattern, ty in params:
            bind = (
                pattern.name
                if isinstance(pattern, PatIdent)
                else self._next_label("arg")
            )
            ztype = self._zig_type(ty) if ty is not None else "anytype"
            if (
                isinstance(pattern, PatIdent)
                and bind not in {"_", ""}
                and bind not in self._fn_used_names
            ):
                bind = "_"
            rendered.append(f"{bind}: {ztype}")
            if bind != "_":
                self._locals[bind] = ztype
        self._current_ret = self._closure_types.get(name, "i64")
        self._current_err_type = (
            self._result_error_zig(closure.ret) if closure.ret is not None else None
        )
        self.emit(f"fn {name}({', '.join(rendered)}) {self._current_ret} {{")
        self.indent += 1
        body = closure.body
        if isinstance(body, Block):
            self._emit_block(body, is_fn=True)
        else:
            self.emit(f"return {self._emit_expr(body)};")
        self.indent -= 1
        self.emit("}\n")
        self._locals = saved_locals
        self._current_ret = saved_ret
        self._current_err_type = saved_err_type
        self._local_result_err = saved_local_err

    @staticmethod
    def _is_new_call(value: Any) -> bool:
        if not isinstance(value, Call):
            return False
        segments = getattr(value.func, "segments", None)
        return bool(segments) and segments[-1] == "new"

    def _emit_dyn_box(self, dyn_type: str, argument: Any) -> str:
        """Box::new(value) behind a trait object.

        The value moves to the heap and the box carries a pointer to the
        vtable generated for (trait, concrete type), so dispatch never
        depends on the static type of the binding.
        """
        traits = tuple(dyn_type[len("Dyn") :].split("__"))
        if isinstance(argument, StructLiteral):
            owner = self._emit_path_text(argument.path)
        else:
            owner = self._infer_type(argument)
        if owner not in self._struct_names:
            _fail(
                "E008",
                f"Box::new for the Zig backend needs a struct literal, got `{owner}`",
                reason="the vtable is chosen from the concrete type",
            )
        if any(
            not any(o == owner and t == trait for o, t, _ in self._impls)
            for trait in traits
        ):
            _fail(
                "E008",
                f"`{owner}` does not implement `dyn {' + '.join(traits)}`",
                reason="a trait object needs an impl for every one of its bounds",
            )
        slot = self._next_label("__poly_slot")
        label = self._next_label("blk")
        value = self._emit_expr(argument)
        table = f"__poly_dyn_{'__'.join(traits)}_{owner}"
        return (
            f"{label}: {{"
            f' const {slot} = _poly_alloc.create({owner}) catch pg_oom("out of memory");'
            f" {slot}.* = {value};"
            f" break :{label} {dyn_type}{{ .ptr = @ptrCast({slot}), .vtable = &{table} }};"
            f" }}"
        )

    @staticmethod
    def _vec_literal(value: Any) -> bool:
        """True for a `Vec` literal.

        `vec![a, b]` and `[a, b]` lower to the same `ArrayExpr` in the parser,
        and the other two lanes read an unannotated literal as a `Vec`, so this
        lane does too. A `[T; N]` annotation is what asks for the fixed array,
        and the caller that has the annotation picks the array form instead.
        """
        if isinstance(value, ArrayExpr):
            return True
        return isinstance(value, MacroCall) and value.path == "vec"

    def _array_literal(self, expr: ArrayExpr) -> str:
        """A `Vec` value from a literal, with the element type from the first."""
        elem = self._infer_type(expr.elems[0]) if expr.elems else "i64"
        items = ", ".join(self._emit_expr(item) for item in expr.elems)
        return f"PolyVec({elem}).from(&[_]{elem}{{ {items} }})"

    def _tuple_literal(self, expr: ArrayExpr) -> str:
        """The fixed-array spelling, kept for a `[T; N]` annotation."""
        items = ", ".join(self._emit_expr(item) for item in expr.elems)
        return f".{{ {items} }}"

    def _vec_from(self, ztype: str, value: MacroCall | ArrayExpr) -> str:
        """`vec![a, b]` as the same value type `Vec::new()` builds.

        The element type comes from the binding's annotation, because an empty
        literal (`let v: Vec<i64> = vec![];`) carries no element of its own.
        """
        elem = ztype[len("PolyVec(") : -1]
        if isinstance(value, ArrayExpr):
            args: tuple = tuple(value.elems)
        else:
            args = () if isinstance(value.args, str) else tuple(value.args)
        items = ", ".join(self._emit_expr(arg) for arg in args)
        return f"{ztype}.from(&[_]{elem}{{ {items} }})"

    @staticmethod
    def _vec_new_call(value: Any) -> bool:
        if not isinstance(value, Call):
            return False
        func = value.func
        if isinstance(func, Ident):
            return func.name == "Vec"
        if isinstance(func, AstPath):
            segments = list(func.segments)
            return segments[:1] == ["Vec"] and segments[-1] in {"Vec", "new"}
        return False

    def _vec_escapes(self, name: str) -> bool:
        """True when *name* may leave the owning scope.

        The walk is deliberately pessimistic: the identifier is safe only as a
        let pattern, as the receiver of a method call, or as the base of an
        index expression. Every other occurrence (a return value, an argument,
        an assignment, a struct literal field, an arithmetic operand) counts as
        a move, and a moved vector is not deinitialised here.
        """
        body = self._fn_body
        if body is None:
            return True
        return self._walks_out(body, name, safe=False)

    def _walks_out(self, node: Any, name: str, *, safe: bool) -> bool:
        if node is None or isinstance(node, (str, int, float, bool)):
            return False
        if isinstance(node, Ident):
            return (node.name == name) and not safe
        if (
            isinstance(node, LetStmt)
            and isinstance(node.pattern, PatIdent)
            and node.pattern.name == name
        ):
            return False
        if isinstance(node, (list, tuple)):
            return any(self._walks_out(item, name, safe=safe) for item in node)
        if isinstance(node, MethodCall):
            if self._walks_out(node.receiver, name, safe=True):
                return True
            return any(self._walks_out(arg, name, safe=False) for arg in node.args)
        if isinstance(node, Index):
            if self._walks_out(node.receiver, name, safe=True):
                return True
            return self._walks_out(node.index, name, safe=False)
        if hasattr(node, "__dict__"):
            return any(
                self._walks_out(value, name, safe=False)
                for key, value in vars(node).items()
                if key != "pattern"
            )
        return False

    def _emit_expr_stmt(self, expr: Any) -> None:
        if isinstance(expr, Yield):
            raise ZigUnsupportedError(
                "`yield` must be a statement of the generator body, not part of "
                "a nested block this lane emits as plain Zig",
                expr,
            )
        if isinstance(expr, YieldFrom):
            raise ZigUnsupportedError(
                "`yield from` must be a statement of the generator body, not "
                "part of a nested block this lane emits as plain Zig",
                expr,
            )
        if isinstance(expr, For):
            self._emit_for(expr)
            return
        if isinstance(expr, While):
            self.emit(f"while ({self._emit_expr(expr.cond)}) {{")
            self.indent += 1
            self._emit_block(expr.body)
            self.indent -= 1
            self.emit("}")
            return
        if isinstance(expr, Loop):
            self.emit("while (true) {")
            self.indent += 1
            self._emit_block(expr.body)
            self.indent -= 1
            self.emit("}")
            return
        if isinstance(expr, Return):
            if self._generator:
                if expr.value is not None:
                    self.emit(f"_ = {self._emit_expr(expr.value)};")
                self.emit("return;")
            elif expr.value is None:
                self.emit("return;")
            else:
                self.emit(f"return {self._emit_expr(expr.value)};")
            return
        if isinstance(expr, Break):
            if expr.label is None and expr.value is not None and self._block_labels:
                self.emit(
                    f"break :{self._block_labels[-1]} {self._emit_expr(expr.value)};"
                )
                return
            label = f" :{expr.label}" if expr.label else ""
            value = f" {self._emit_expr(expr.value)}" if expr.value else ""
            self.emit(f"break{label}{value};")
            return
        if isinstance(expr, Continue):
            label = f" :{expr.label}" if expr.label else ""
            self.emit(f"continue{label};")
            return
        if isinstance(expr, Assign):
            self.emit(f"{self._emit_expr(expr)};")
            return
        if isinstance(expr, (IfExpr, IfLet, MatchExpr)):
            rendered = self._emit_expr(expr)
            if isinstance(expr, IfExpr) and expr.else_branch is None:
                self.emit(rendered)
            else:
                self.emit(f"_ = {rendered};")
            return
        if isinstance(expr, CompoundAssign):
            target = expr.target
            if isinstance(target, Index) and self._infer_type(
                target.receiver
            ).startswith("PolyVec("):
                base = self._emit_expr(target.receiver)
                index = self._emit_expr(target.index)
                value = self._emit_expr(expr.value)
                if expr.op in {"+|", "-|", "*|"}:
                    helper = {
                        "+|": "_zig_sat_add",
                        "-|": "_zig_sat_sub",
                        "*|": "_zig_sat_mul",
                    }[expr.op]
                    self.emit(
                        f"{base}.set({index}, {helper}({base}.at(@as(usize, @intCast({index}))), {value}));"
                    )
                    return
                self.emit(
                    f"{base}.set({index}, {base}.at(@as(usize, @intCast({index}))) {expr.op} {value});"
                )
                return
            self.emit(f"{self._emit_expr(expr)};")
            return
        self.emit(f"_ = {self._emit_expr(expr)};")

    def _emit_for(self, node: For) -> None:
        pattern = node.pattern
        name = pattern.name if isinstance(pattern, PatIdent) else "item"
        iterator_expr: str | None = None
        if (
            isinstance(node.iter, Call)
            and isinstance(node.iter.func, Ident)
            and node.iter.func.name in self._generator_fns
        ):
            iterator_expr = self._emit_expr(node.iter)
        elif (
            isinstance(node.iter, Ident)
            and self._locals.get(node.iter.name) == "*PgGen"
        ):
            iterator_expr = node.iter.name
        if iterator_expr is not None:
            elem = None
            if isinstance(node.iter, Call) and isinstance(node.iter.func, Ident):
                elem = self._gen_elem_by_fn.get(node.iter.func.name)
            elif isinstance(node.iter, Ident):
                elem = self._gen_elem_vars.get(node.iter.name)
            elem = elem or "i64"
            it = self._next_label("gen_it")
            slot = self._next_label("gen_item")
            self.emit(f"const {it} = {iterator_expr};")
            if elem == "[]const u8":
                self.emit(f'var {slot}: []const u8 = "";')
                self.emit(f"while (pg_gen_next_str({it}, &{slot})) {{")
                self.indent += 1
                self._locals[name] = elem
                self.emit(f"const {name} = {slot};")
            else:
                self.emit(f"var {slot}: i64 = 0;")
                self.emit(f"while (pg_gen_next({it}, &{slot})) {{")
                self.indent += 1
                self._locals[name] = elem
                self.emit(f"const {name} = {self._gen_value_expr(slot, elem)};")
            self._emit_block(node.body)
            self.indent -= 1
            self.emit("}")
            self.emit(f"pg_gen_dispose({it});")
            return
        if isinstance(node.iter, Range):
            start = self._emit_expr(node.iter.start) if node.iter.start else "0"
            end = self._emit_expr(node.iter.end) if node.iter.end else "0"
            bound = "<=" if node.iter.inclusive else "<"
            self._locals[name] = "usize"
            self.emit(f"var {name}: usize = {start};")
            self.emit(f"while ({name} {bound} {end}) : ({name} += 1) {{")
            self.indent += 1
            self._emit_block(node.body)
            self.indent -= 1
            self.emit("}")
            return
        iterable = self._emit_expr(node.iter)
        capture = name if isinstance(pattern, PatIdent) else self._emit_pattern(pattern)
        if isinstance(pattern, PatIdent) and name in self._fn_returns:
            safe_capture = f"_{name}"
            while safe_capture in self._fn_returns or safe_capture in self._name_aliases.values():
                safe_capture += "_"
            self._name_aliases[name] = safe_capture
            capture = safe_capture
        if self._infer_type(node.iter).startswith("PolyVec("):
            # `PolyVec` is a value type, not a slice: iterate the borrowed view
            # so the vector stays owned by its binding.
            iter_type = self._infer_type(node.iter)
            elem_type = iter_type[len("PolyVec("):-1]
            self._locals[name] = elem_type
            self.emit(f"for ({iterable}.items()) |{capture}| {{")
            self.indent += 1
            self._emit_block(node.body)
            self.indent -= 1
            self.emit("}")
            return
        self.emit(f"for ({iterable}) |{capture}| {{")
        self.indent += 1
        self._emit_block(node.body)
        self.indent -= 1
        self.emit("}")

    # ------------------------------------------------------------------
    # Parallel range lowering
    # ------------------------------------------------------------------

    def _parallel_loop(self, fn: FnDecl) -> tuple[For, Range] | None:
        if fn.body is None or fn.body.tail is not None:
            return None
        loops = [
            statement.expr
            for statement in fn.body.stmts
            if isinstance(statement, ExprStmt)
            and isinstance(statement.expr, For)
            and isinstance(statement.expr.iter, Range)
        ]
        if len(loops) != 1 or len(fn.body.stmts) != 1:
            return None
        loop = loops[0]
        if isinstance(loop.pattern, (PatTuple, PatStruct, PatSlice)):
            return None
        if self._contains_flow(loop.body):
            return None
        return loop, loop.iter

    def _contains_flow(self, block: Block) -> bool:
        for statement in block.stmts:
            if isinstance(statement, ExprStmt) and isinstance(
                statement.expr, (Return, Break, Continue)
            ):
                return True
            if isinstance(statement, ExprStmt) and isinstance(
                statement.expr, (For, While, WhileLet, Loop)
            ):
                return True
        return False

    def _emit_parallel_body(self, fn: FnDecl, params: list[tuple[str, str]]) -> bool:
        found = self._parallel_loop(fn)
        if found is None:
            return False
        loop, range_expr = found
        name = loop.pattern.name if isinstance(loop.pattern, PatIdent) else "index"
        start = self._emit_expr(range_expr.start) if range_expr.start else "0"
        end = self._emit_expr(range_expr.end) if range_expr.end else "0"
        oparams = [(f"__arg_{n}", z) for n, z in params]
        for (pn, _), (on, _) in zip(params, oparams):
            start = start.replace(pn, on)
            end = end.replace(pn, on)
        if range_expr.inclusive:
            end = f"({end}) + 1"
        oparams = [(f"__arg_{n}", z) for n, z in params]
        initializers = ", ".join(
            f".{p} = {o}" for (p, _), (o, _) in zip(params, oparams)
        )
        self.emit("const Ctx = struct {")
        self.indent += 1
        for param, ztype in params:
            self.emit(f"{param}: {ztype},")
        self.emit("start: usize,")
        self.emit("end: usize,")
        self.emit("next: std.atomic.Value(usize) = std.atomic.Value(usize).init(0),")
        self.indent -= 1
        self.emit("};")
        self.emit(
            f"var ctx = Ctx{{ {initializers}, .start = {start}, .end = {end}, "
            f".next = std.atomic.Value(usize).init({start}) }};"
        )
        self.emit("const Worker = struct {")
        self.indent += 1
        self.emit("fn work(c: *Ctx) void {")
        self.indent += 1
        for param, _ in params:
            self.emit(f"const {param} = c.{param}; _ = &{param};")
        self.emit("while (true) {")
        self.indent += 1
        self.emit("const index = c.next.fetchAdd(1, .monotonic);")
        self.emit("if (index >= c.end) break;")
        self.emit(f"const {name} = index;")
        self._emit_block(loop.body)
        self.indent -= 1
        self.emit("}")
        self.indent -= 1
        self.emit("}")
        self.indent -= 1
        self.emit("};")
        self.emit("const count = @min(std.Thread.getCpuCount() catch 1, 64);")
        self.emit("var threads: [64]std.Thread = undefined;")
        self.emit("var spawned: usize = 0;")
        self.emit("while (spawned < count) : (spawned += 1) {")
        self.indent += 1
        self.emit(
            "threads[spawned] = std.Thread.spawn(.{}, Worker.work, .{&ctx}) "
            "catch break;"
        )
        self.indent -= 1
        self.emit("}")
        self.emit("for (threads[0..spawned]) |thread| thread.join();")
        self.emit("Worker.work(&ctx);")
        return True

    # ------------------------------------------------------------------
    # Patterns and expressions
    # ------------------------------------------------------------------

    def _emit_pattern(self, pattern: Any, *, binding: bool = False) -> str:
        if isinstance(pattern, PatWildcard):
            return "_"
        if isinstance(pattern, PatIdent):
            return pattern.name if binding else "else"
        if isinstance(pattern, PatLiteral):
            return self._emit_expr(pattern.value)
        if isinstance(pattern, PatPath):
            return self._emit_path_text(pattern.path, switch_pattern=True)
        if isinstance(pattern, PatEnum):
            return self._emit_path_text(pattern.path, switch_pattern=True)
        if isinstance(pattern, PatTuple):
            items = ", ".join(
                self._emit_pattern(item, binding=binding) for item in pattern.elems
            )
            return f".{{ {items} }}"
        if isinstance(pattern, PatStruct):
            fields = ", ".join(
                f".{name} = {self._emit_pattern(value, binding=binding)}"
                for name, value in pattern.fields
            )
            if pattern.rest:
                fields = f"{fields}, .." if fields else ".."
            return f".{{ {fields} }}"
        if isinstance(pattern, PatOr):
            return ", ".join(
                self._emit_pattern(alt, binding=binding) for alt in pattern.alts
            )
        if isinstance(pattern, PatRange):
            start = self._emit_expr(pattern.start) if pattern.start else ""
            end = self._emit_expr(pattern.end) if pattern.end else ""
            operator = "..." if pattern.inclusive else ".."
            return f"{start}{operator}{end}"
        if isinstance(pattern, PatBinding):
            return self._emit_pattern(pattern.inner, binding=binding)
        if isinstance(pattern, PatRef):
            return self._emit_pattern(pattern.inner, binding=binding)
        if isinstance(pattern, PatRest):
            return ".."
        if isinstance(pattern, PatSlice):
            return (
                ".{ "
                + ", ".join(
                    self._emit_pattern(item, binding=binding) for item in pattern.elems
                )
                + " }"
            )
        if isinstance(pattern, PatConst):
            return self._emit_path_text(pattern.path)
        return "_"

    def _register_pattern_bindings(
        self, pattern: Any, subject_type: str, locals_dict: dict[str, str]
    ) -> None:
        """Record the Zig type of every binding a pattern introduces."""
        clean = subject_type
        if clean.startswith("?"):
            clean = clean[1:]
        if "!" in clean:
            clean = clean.split("!", 1)[-1].strip()
        if isinstance(pattern, (PatIdent, PatBinding)):
            name = pattern.name
            if name not in {"_", ""}:
                locals_dict[name] = clean
            return
        if not isinstance(pattern, PatEnum):
            return
        parts = str(pattern.path).split("::")
        enum_name = parts[0] if parts else None
        variant_name = parts[-1] if parts else None
        if enum_name in {"Some", "Ok", "Err", "None"} and len(parts) == 1:
            payloads = [clean]
        else:
            payloads = self._enum_variant_payload_types.get(
                (enum_name, variant_name), []
            )
        for idx, arg in enumerate(pattern.args or ()):
            if idx < len(payloads):
                self._register_pattern_bindings(arg, payloads[idx], locals_dict)

    def _emit_path_text(self, path: str, *, switch_pattern: bool = False) -> str:
        parts = path.split("::")
        if len(parts) == 2 and parts[0] in ("f64", "f32"):
            name = parts[1]
            if name in _FLOAT_CONSTANTS:
                return _FLOAT_CONSTANTS[name]
            if name in _SPECIAL_FLOATS:
                return _SPECIAL_FLOATS[name]
        if len(parts) == 2 and (parts[0], parts[1]) in self._method_names:
            return self._method_names[(parts[0], parts[1])]
        if parts[-1] == "None":
            return "null"
        if (
            switch_pattern
            and len(parts) >= 2
            and parts[0] in (self._struct_names | self._enum_names)
        ):
            return "." + ".".join(parts[1:])
        return ".".join(parts)

    def _emit_capture(self, pattern: Any) -> str:
        if isinstance(pattern, PatEnum) and pattern.args:
            if all(
                isinstance(arg, PatWildcard)
                or (isinstance(arg, PatIdent) and arg.name == "_")
                for arg in pattern.args
            ):
                return ""
            inner = ", ".join(
                self._emit_pattern(arg, binding=True) for arg in pattern.args
            )
            if inner.strip(", ") == "_" or all(
                part.strip() == "_" for part in inner.split(",")
            ):
                return ""
            return f" |{inner}|"
        if isinstance(pattern, PatIdent):
            if pattern.name == "_":
                return ""
            return f" |{pattern.name}|"
        if isinstance(pattern, PatBinding):
            if pattern.name not in {"_", ""}:
                return f" |{pattern.name}|"
            return self._emit_capture(pattern.inner)
        return ""

    @staticmethod
    def _gen_bits_expr(value: str, ztype: str) -> str:
        if ztype == "bool":
            return f"@intFromBool({value})"
        if ztype == "f64":
            return f"@as(i64, @bitCast(@as(f64, {value})))"
        return value

    @staticmethod
    def _gen_value_expr(bits: str, ztype: str) -> str:
        if ztype == "bool":
            return f"(({bits}) != 0)"
        if ztype == "f64":
            return f"@as(f64, @bitCast({bits}))"
        return bits

    def _emit_expr(self, expr: Any) -> str:
        if isinstance(expr, Yield):
            raise ZigUnsupportedError(
                "`yield` in an expression position; bind it first "
                "(`let x = yield v;`) and use the name",
                expr,
            )
        if isinstance(expr, YieldFrom):
            raise ZigUnsupportedError(
                "`yield from` used as a value; write it as a statement",
                expr,
            )
        if isinstance(expr, Raise):
            raise ZigUnsupportedError(
                "`raise` is python-lane only; zig errors are declared per "
                "function and returned with `try`",
                expr,
            )
        if isinstance(expr, Paren):
            return f"({self._emit_expr(expr.inner)})"
        if isinstance(expr, Cast):
            return self._emit_cast(expr)
        if isinstance(expr, LitInt):
            return str(expr.value)
        if isinstance(expr, LitFloat):
            return str(expr.value)
        if isinstance(expr, LitStr):
            return _quote(expr.value)
        if isinstance(expr, LitChar):
            return _quote_char(expr.value)
        if isinstance(expr, LitBool):
            return "true" if expr.value else "false"
        if isinstance(expr, Ident):
            if expr.name == "None":
                return "null"
            field = self._sm_field(expr.name)
            out_name = self._name_aliases.get(expr.name, expr.name)
            return f"frame.{field}" if field is not None else out_name
        if isinstance(expr, AstPath):
            return self._emit_path_text("::".join(expr.segments))
        if isinstance(expr, Index):
            base = self._emit_expr(expr.receiver)
            index = self._emit_expr(expr.index)
            if self._infer_type(expr.receiver).startswith("PolyVec("):
                return f"{base}.at(@as(usize, @intCast({index})))"
            return f"{base}[@as(usize, @intCast({index}))]"
        if isinstance(expr, Field):
            name = expr.name
            if name.isdigit():
                name = chr(64) + chr(34) + name + chr(34)
            return f"{self._emit_expr(expr.receiver)}.{name}"
        if isinstance(expr, Assign):
            target = expr.target
            if isinstance(target, Index) and self._infer_type(
                target.receiver
            ).startswith("PolyVec("):
                base = self._emit_expr(target.receiver)
                index = self._emit_expr(target.index)
                return f"{base}.set({index}, {self._emit_expr(expr.value)})"
            return f"{self._emit_expr(target)} = {self._emit_expr(expr.value)}"
        if isinstance(expr, CompoundAssign):
            target = self._emit_expr(expr.target)
            value = self._emit_expr(expr.value)
            if expr.op in {"+|", "-|", "*|"}:
                helper = {
                    "+|": "_zig_sat_add",
                    "-|": "_zig_sat_sub",
                    "*|": "_zig_sat_mul",
                }[expr.op]
                return f"{target} = {helper}({target}, {value})"
            return f"{target} {expr.op} {value}"
        if isinstance(expr, Unary):
            operator = "&" if expr.op in {"&", "&mut"} else expr.op
            return f"{operator}{self._emit_expr(expr.operand)}"
        if isinstance(expr, Binary):
            return self._emit_binary(expr)
        if isinstance(expr, Call):
            return self._emit_call(expr)
        if isinstance(expr, MethodCall):
            return self._emit_method(expr)
        if isinstance(expr, TupleExpr):
            if not expr.elems:
                return ""
            items = ", ".join(self._emit_expr(item) for item in expr.elems)
            return f".{{ {items} }}"
        if isinstance(expr, ArrayExpr):
            return self._array_literal(expr)
        if isinstance(expr, RepeatArray):
            return f"[_]{self._emit_expr(expr.elem)} ** {self._emit_expr(expr.count)}"
        if isinstance(expr, StructLiteral):
            name = self._emit_path_text(expr.path)
            if expr.generic_args:
                args = ", ".join(self._zig_type(arg) for arg in expr.generic_args)
                name = f"{name}({args})"
            rendered_fields = []
            for key, value in expr.fields:
                if self._vec_new_call(value):
                    field_type = self._struct_fields.get(name, {}).get(key)
                    if field_type and field_type.startswith("PolyVec("):
                        rendered = f"{field_type}.init()"
                    else:
                        rendered = self._emit_expr(value)
                else:
                    rendered = self._emit_expr(value)
                rendered_fields.append(f".{key} = {rendered}")
            fields = ", ".join(rendered_fields)
            if expr.rest is not None:
                fields = f"{fields}, ..{self._emit_expr(expr.rest)}"
            return f"{name}{{ {fields} }}"
        if isinstance(expr, IfExpr):
            return self._emit_if(expr)
        if isinstance(expr, IfLet):
            return self._emit_if_let(expr)
        if isinstance(expr, MatchExpr):
            return self._emit_match(expr)
        if isinstance(expr, Block):
            return self._render_block_expr(expr)
        if isinstance(expr, TryBlock):
            # Without this the fallback at the end of this method lowers any
            # unknown expression to `0`, which would compile and then mean
            # something else entirely.
            raise ZigUnsupportedError(
                "`try { .. }` is lowered on the python lane only; the zig "
                "backend has no `Result`-carrying block",
                expr,
            )
        if isinstance(expr, Range):
            start = self._emit_expr(expr.start) if expr.start else ""
            end = self._emit_expr(expr.end) if expr.end else ""
            return f"{start}{'..=' if expr.inclusive else '..'}{end}"
        if isinstance(expr, Return):
            return (
                "return;"
                if expr.value is None
                else f"return {self._emit_expr(expr.value)}"
            )
        if isinstance(expr, Break):
            if expr.label is None and expr.value is not None and self._block_labels:
                statement = (
                    f"break :{self._block_labels[-1]} {self._emit_expr(expr.value)};"
                )
                self.emit(statement)
                # Return the text as well as emitting it: this method is typed
                # to return the rendered expression, and a bare `return` would
                # hand callers `None` to interpolate into a string.
                return statement
            return "break"
        if isinstance(expr, Continue):
            return "continue"
        if isinstance(expr, Try):
            inner = self._infer_type(expr.expr)
            if inner.startswith("?"):
                label = self._next_label("blk")
                storage = f"__q_{self._label}"
                return (
                    f"{label}: {{ const {storage} = {self._emit_expr(expr.expr)}; "
                    f"if ({storage} == null) return null; "
                    f"break :{label} {storage}.?; }}"
                )
            return f"try {self._emit_expr(expr.expr)}"
        if isinstance(expr, Await):
            return self._emit_expr(expr.expr)
        if isinstance(expr, OptionSome):
            return self._emit_expr(expr.value)
        if isinstance(expr, OptionNone):
            return "null"
        if isinstance(expr, ResultOk):
            return self._emit_expr(expr.value)
        if isinstance(expr, ResultErr):
            code = _error_expr(expr.value, None)
            err_global = self._error_global(self._current_err_type)
            if err_global is not None:
                payload = self._emit_expr(expr.value)
                return f"blk: {{ {err_global} = {payload}; break :blk {code}; }}"
            return code
        if isinstance(expr, MacroCall):
            return self._emit_macro(expr)
        if isinstance(expr, Closure):
            return '@compileError("closures are not supported by the Zig backend")'
        return "0"

    def _emit_cast(self, expr: Cast) -> str:
        target = self._zig_type(expr.ty)
        inner = self._emit_expr(expr.expr)
        if target in {"f32", "f64"}:
            if isinstance(expr.expr, LitFloat):
                return f"@as({target}, {inner})"
            return f"@as({target}, @floatFromInt({inner}))"
        if (
            target in {"i64", "i32", "u64", "u32", "u16", "u8"}
            and isinstance(expr.expr, LitFloat)
            or self._infer_type(expr.expr) in {"f32", "f64"}
        ):
            return f"@as({target}, @intFromFloat({inner}))"
        return f"@as({target}, @intCast({inner}))"

    def _emit_binary(self, expr: Binary) -> str:
        left = self._emit_expr(expr.left)
        right = self._emit_expr(expr.right)
        if expr.op in {"+|", "-|", "*|"}:
            helper = {
                "+|": "_zig_sat_add",
                "-|": "_zig_sat_sub",
                "*|": "_zig_sat_mul",
            }[expr.op]
            return f"{helper}({left}, {right})"
        integer = self._infer_type(expr.left)
        is_integer = integer in {"isize", "usize"} or (
            integer[:1] in {"i", "u"} and integer[1:].isdigit()
        )
        if expr.op in {"/", "%"} and is_integer:
            helper = "_zig_div" if expr.op == "/" else "_zig_rem"
            return (
                f"{helper}({left}, {right}, "
                f"{getattr(expr, 'line', 0) or 0}, {getattr(expr, 'col', 0) or 0})"
            )
        left_type = self._infer_type(expr.left)
        right_type = self._infer_type(expr.right)
        import sys
        if expr.op in {"==", "!="}:
            owner = next(
                (
                    ty
                    for ty in (left_type, right_type)
                    if (ty, "eq") in self._method_names
                ),
                None,
            )
            if owner is not None:
                call = f"{self._method_names[(owner, 'eq')]}(&{left}, &{right})"
                return f"!{call}" if expr.op == "!=" else call
        if (
            expr.op == "+"
            and left_type.startswith("[]")
            and right_type.startswith("[]")
            and left_type.endswith("u8")
            and right_type.endswith("u8")
        ):
            return f'(std.mem.concat(_poly_alloc, u8, &.{{ {left}, {right} }}) catch pg_oom("out of memory"))'
        if left_type.startswith("[]") and left_type.endswith("u8"):
            # Zig has no ordering or equality on slices; both go through std.mem
            # so a String comparison keeps byte-wise semantics.
            if expr.op == "==":
                return f"std.mem.eql(u8, {left}, {right})"
            if expr.op == "!=":
                return f"(!std.mem.eql(u8, {left}, {right}))"
            if expr.op in {"<", "<=", ">", ">="}:
                order = {
                    "<": "std.mem.lessThan(u8, {l}, {r})",
                    "<=": "(!std.mem.lessThan(u8, {r}, {l}))",
                    ">": "std.mem.lessThan(u8, {r}, {l})",
                    ">=": "(!std.mem.lessThan(u8, {l}, {r}))",
                }[expr.op]
                return "(" + order.format(l=left, r=right) + ")"
        if expr.op == "+" and left_type.startswith("[]") and left_type.endswith("u8") and right_type == "u21":
            return f'(std.mem.concat(_poly_alloc, u8, &.{{ {left}, _poly_char_to_string({right}) }}) catch pg_oom("out of memory"))'
        if expr.op == "+" and right_type.startswith("[]") and right_type.endswith("u8") and left_type == "u21":
            return f'(std.mem.concat(_poly_alloc, u8, &.{{ _poly_char_to_string({left}), {right} }}) catch pg_oom("out of memory"))'
        if expr.op in {"==", "!="} and left_type == "u21" and right_type.startswith("[]") and right_type.endswith("u8"):
            cmp = f"std.mem.eql(u8, _poly_char_to_string({left}), {right})"
            return f"(!{cmp})" if expr.op == "!=" else cmp
        if expr.op in {"==", "!="} and right_type == "u21" and left_type.startswith("[]") and left_type.endswith("u8"):
            cmp = f"std.mem.eql(u8, {left}, _poly_char_to_string({right}))"
            return f"(!{cmp})" if expr.op == "!=" else cmp
        if expr.op == "-" and left_type == "usize" and right_type == "i64":
            return f"({left} - @as(usize, @intCast({right})))"
        if expr.op == "-" and right_type == "usize" and left_type == "i64":
            return f"(@as(usize, @intCast({left})) - {right})"
        if expr.op == "+" and left_type == "i64" and right_type == "usize":
            return f"({left} + @as(i64, @intCast({right})))"
        if expr.op == "+" and left_type == "usize" and right_type == "i64":
            return f"(@as(i64, @intCast({left})) + {right})"
        if expr.op == "<" and left_type == "i64" and right_type == "usize":
            return f"({left} < @as(i64, @intCast({right})))"
        if expr.op == "<" and left_type == "usize" and right_type == "i64":
            return f"(@as(i64, @intCast({left})) < {right})"
        operator = {"&&": "and", "||": "or"}.get(expr.op, expr.op)
        return f"({left} {operator} {right})"

    def _coerce_call_arg(self, arg: Any, expected_ztype: str | None) -> str:
        if expected_ztype and expected_ztype.startswith("PolyVec(") and self._vec_new_call(arg):
            return f"{expected_ztype}.init()"
        rendered = self._emit_expr(arg)
        if not expected_ztype or expected_ztype == "anytype":
            return rendered
        inferred = self._infer_type(arg)
        if inferred == expected_ztype:
            return rendered
        if (
            (_INT_RE.fullmatch(expected_ztype) or expected_ztype in {"usize", "isize"})
            and (_INT_RE.fullmatch(inferred) or inferred in {"usize", "isize"})
            and not isinstance(arg, LitInt)
        ):
            return f"@as({expected_ztype}, @intCast({rendered}))"
        return rendered

    def _emit_print(self, call: str, holes: list[Any]) -> str:
        """Lower `println!`/`print!` onto `pg_print`.

        Zig's printer takes a comptime format string and a tuple, so a call
        written as `println!("{}", x)` cannot be passed through: the language's
        `{}` has to become a Zig specifier that matches the argument's type, and
        the arguments have to be a tuple. Printing was never exercised here
        because the tests compare return values, so every hole took the
        `std.debug.print(x)` shape and `zig build-lib` refused an integer where
        a tuple was expected.
        """
        if not holes:
            text = "\n" if call == "println" else ""
            return f'pg_print("{text}", .{{}})'
        fmt = holes[0]
        if not isinstance(fmt, LitStr):
            raise ZigUnsupportedError(
                "`print` with a computed format string; pass a literal",
                fmt,
            )
        rest = holes[1:]
        arg_types = []
        arg_exprs = []
        for arg in rest:
            arg_type = self._infer_type(arg)
            if arg_type == "u21":
                arg_types.append("[]const u8")
                arg_exprs.append(f"_poly_char_to_string({self._emit_expr(arg)})")
            else:
                arg_types.append(arg_type)
                arg_exprs.append(self._emit_expr(arg))
        piece = _zig_format(fmt.value, arg_types)
        if call == "println":
            piece += "\n"
        body = ", ".join(arg_exprs)
        suffix = f", .{{ {body} }}" if rest else ", .{}"
        return f"pg_print({_quote(piece)}{suffix})"

    def _emit_call(self, expr: Call) -> str:
        func = expr.func
        if isinstance(func, Ident) and func.name == "_fmt":
            # A format-string hole has no zig spelling yet: the python lane
            # renders it with `str()`, and guessing at printf would silently
            # change how a bool or a float prints.
            raise ZigUnsupportedError(
                'format-string holes (f"...{x}...") are python-lane only; '
                "write the concatenation explicitly",
                expr,
            )
        fn_name = ""
        if isinstance(func, Ident):
            fn_name = func.name
        elif isinstance(func, AstPath):
            fn_name = func.segments[-1]
        expected_params = self._fn_params.get(fn_name, [])
        args = ", ".join(
            self._coerce_call_arg(
                arg, expected_params[idx] if idx < len(expected_params) else None
            )
            for idx, arg in enumerate(expr.args)
        )
        if isinstance(func, AstPath):
            segments = list(func.segments)
            if segments and segments[0] in {"str_utils", "json_text"}:
                segments = segments[1:]
            name = segments[-1] if segments else ""
            constructor = self._emit_enum_constructor("::".join(segments), expr.args)
            if constructor is not None:
                return constructor
            if name in {"Some", "Ok"} and len(expr.args) == 1:
                return self._emit_expr(expr.args[0])
            if name in {"None"}:
                return "null"
            if name == "Err" and len(expr.args) == 1:
                return _error_expr(expr.args[0], None)
            if segments[:1] == ["Simd"]:
                return self._emit_simd(name, expr.args)
            if segments[:1] == ["VecDeque"]:
                raise ZigUnsupportedError(
                    "`VecDeque` is lowered on the python and native lanes only; "
                    "the zig backend has no double-ended queue",
                    expr,
                )
            if segments[:1] == ["Vec"] and name in {"new", "with_capacity"}:
                if self._current_ret and "PolyVec(" in self._current_ret:
                    start = self._current_ret.find("PolyVec(")
                    end = self._current_ret.find(")", start)
                    if start != -1 and end != -1:
                        t = self._current_ret[start + len("PolyVec(") : end]
                        return f"PolyVec({t}).init()"
                return "PolyVec(i64).init()"
            if segments[:1] == ["String"] and name == "new":
                return '""'
            if segments[:1] == ["String"] and name == "from" and expr.args:
                return self._emit_expr(expr.args[0])
            if name in {"print", "println", "eprintln"}:
                return self._emit_print(name, list(expr.args))
            if name == "panic":
                return self._emit_fail(expr, args)
            if len(segments) == 2 and (segments[0], name) in self._method_names:
                return f"{self._method_names[(segments[0], name)]}({args})"
            base = ".".join(segments)
            if func.generic_args:
                type_args = ", ".join(self._zig_type(arg) for arg in func.generic_args)
                if segments[-1] in self._generic_fns:
                    return f"{base}({type_args}{', ' if args else ''}{args})"
            return f"{base}({args})"
        if isinstance(func, Ident):
            name = func.name
            if name in {"Some", "Ok"} and len(expr.args) == 1:
                return self._emit_expr(expr.args[0])
            if name == "None":
                return "null"
            if name == "Err" and len(expr.args) == 1:
                return _error_expr(expr.args[0], None)
            if name in {"print", "println", "eprintln"}:
                return self._emit_print(name, list(expr.args))
            if name == "panic":
                return self._emit_fail(expr, args)
            if name in {"assert"}:
                return self._emit_assert(expr)
            if name in self._generic_fns:
                types = self._infer_generic_types(name, expr.args)
                if types:
                    return f"{name}({types}{', ' if args else ''}{args})"
            return f"{name}({args})"
        if isinstance(func, Field):
            receiver = self._emit_expr(func.receiver)
            return f"{receiver}.{func.name}({args})"
        return f"{self._emit_expr(func)}({args})"

    def _infer_generic_types(self, name: str, args: list[Any]) -> str:
        """Fill a generic call's type arguments from the argument types.

        Zig generics are comptime parameters, so ``id(5)`` has to become
        ``id(i64, 5)``. The inference is positional: the i-th type parameter
        takes the type of the argument bound to the i-th value parameter.
        """
        params = self._generic_params.get(name, [])
        rendered: list[str] = []
        for index, _ in enumerate(params):
            if index >= len(args):
                return ""
            ztype = self._infer_type(args[index])
            # Any resolved type name works here: a generic parameter can be
            # bound to a struct or to another comptime type just as well as to
            # a scalar.
            if ztype in {"anytype", "void", ""}:
                return ""
            rendered.append(ztype)
        return ", ".join(rendered)

    def _emit_simd(self, method: str, args: list[Any]) -> str:
        if method == "splat" and len(args) == 1:
            return f"@splat({self._emit_expr(args[0])})"
        if method == "load" and len(args) == 3:
            return (
                f"{self._emit_expr(args[0])}[{self._emit_expr(args[1])}..]"
                f"[0..{self._emit_expr(args[2])}].*"
            )
        if method == "store" and len(args) == 4:
            return (
                f"{self._emit_expr(args[0])}[{self._emit_expr(args[1])}..]"
                f"[0..{self._emit_expr(args[2])}].* = {self._emit_expr(args[3])}"
            )
        if method in {
            "reduce_add",
            "reduce_mul",
            "reduce_min",
            "reduce_max",
            "reduce_and",
            "reduce_or",
            "reduce_xor",
        }:
            op = {
                "reduce_add": ".Add",
                "reduce_mul": ".Mul",
                "reduce_min": ".Min",
                "reduce_max": ".Max",
                "reduce_and": ".And",
                "reduce_or": ".Or",
                "reduce_xor": ".Xor",
            }[method]
            return f"@reduce({op}, {self._emit_expr(args[0])})"
        return f"Simd.{method}()"

    def _emit_vec_method(self, receiver: str, expr: MethodCall, args: str) -> str:
        """Lower a ``Vec<T>`` method onto the ``PolyVec`` value type.

        The receiver is a value struct, so ``push``/``pop`` and the other
        mutating methods resolve to a pointer receiver through Zig's automatic
        address-of on an lvalue. Anything the value type does not implement is
        rejected by name instead of emitting a call Zig would then refuse with
        its own diagnostic.
        """
        method = expr.method
        arity = len(expr.args)
        if method == "join":
            allocator = self._allocator_name or "_poly_alloc"
            return f"std.mem.join({allocator}, {args}, {receiver}.items())"
        simple = {
            "len": ("len", 0),
            "is_empty": ("len", 0),
            "push": ("push", 1),
            "append": ("push", 1),
            "pop": ("pop", 0),
            "insert": ("insert", 2),
            "remove": ("remove", 1),
            "swap": ("swap", 2),
            "rotate_left": ("rotateLeft", 1),
            "rotate_right": ("rotateRight", 1),
            "sort": ("sortAsc", 0),
            "sort_unstable": ("sortAsc", 0),
            "sort_desc": ("sortDesc", 0),
            "clear": ("clear", 0),
            "truncate": ("truncate", 1),
            "first": ("first", 0),
            "last": ("last", 0),
            "contains": ("contains", 1),
            "extend": ("extendFrom", 1),
            "as_slice": ("items", 0),
            "iter": ("items", 0),
            "to_vec": ("clone", 0),
            "clone": ("clone", 0),
        }
        entry = simple.get(method)
        if entry is None:
            _fail(
                "E008",
                f"Vec method `{method}` is not supported by the Zig backend",
                reason="name the supported method explicitly",
            )
        name, expected = entry
        if arity != expected:
            _fail(
                "E008",
                f"Vec::{method} takes {expected} argument(s), got {arity}",
                reason="arity is part of the lowering contract",
            )
        if method == "is_empty":
            return f"(({receiver}).len == 0)"
        if name == "len":
            return f"({receiver}).count()"
        if arity == 0:
            return f"({receiver}).{name}()"
        return f"({receiver}).{name}({args})"

    def _emit_method(self, expr: MethodCall) -> str:
        receiver = self._emit_expr(expr.receiver)
        args = ", ".join(self._emit_expr(arg) for arg in expr.args)
        receiver_type = self._infer_type(expr.receiver)
        if receiver_type == "*PgGen":
            gen_fn = None
            if isinstance(expr.receiver, Ident):
                gen_fn = self._gen_fn_vars.get(expr.receiver.name)
            resume = f"pg_{gen_fn}_resume" if gen_fn is not None else "pg_gen_resume"
            send = f"pg_{gen_fn}_send" if gen_fn is not None else "pg_gen_send"
            if expr.method in ("resume", "next") and not expr.args:
                return f"{resume}({receiver})"
            if expr.method == "send" and len(expr.args) == 1:
                return f"{send}({receiver}, {self._emit_expr(expr.args[0])})"
            raise ZigUnsupportedError(f"`{expr.method}()` on a generator", expr)
        if receiver_type.startswith("PolyVec("):
            return self._emit_vec_method(receiver, expr, args)
        method = expr.method
        owner = receiver_type.lstrip("*").removeprefix("const ").strip()
        method_fn = self._method_names.get((owner, method))
        if method_fn is not None:
            needs_ptr = bool(self._method_self_pointer.get((owner, method)))
            if needs_ptr and isinstance(expr.receiver, Ident) and expr.receiver.name == "self":
                receiver_arg = receiver
            elif needs_ptr and receiver_type.lstrip().startswith("*"):
                receiver_arg = receiver
            elif needs_ptr:
                receiver_arg = f"&{receiver}"
            else:
                receiver_arg = receiver
            return f"{method_fn}({receiver_arg}{', ' if args else ''}{args})"
        numeric = self._emit_numeric_method(expr, receiver, receiver_type)
        if numeric is not None:
            return numeric
        if method == "len":
            return f"({receiver}).len"
        if receiver_type == "u21":
            if method == "to_string":
                return f"_poly_char_to_string({receiver})"
            if method == "clone":
                return receiver
        if method in {"to_string", "clone", "as_str", "as_bytes"}:
            if (
                receiver_type.startswith("*")
                and "fn" not in receiver_type
            ):
                return f"({receiver}).*"
            return receiver
        if method == "unwrap":
            is_result = ("!" in receiver_type and not receiver_type.startswith("?")) or (self._expr_result_err(expr.receiver) is not None)
            if is_result:
                return f"({receiver}) catch unreachable"
            return f"({receiver}).?"
        if method == "unwrap_err":
            err_global = self._error_global(self._expr_result_err(expr.receiver))
            if err_global is not None:
                return f"(if ({receiver}) |_| unreachable else |_| {err_global})"
            if "!" in receiver_type and not receiver_type.startswith("?"):
                return f"(({receiver}) catch |e| e)"
            return receiver
        if method == "unwrap_or":
            if receiver_type.startswith("?"):
                return f"(({receiver}) orelse ({args}))"
            return f"(({receiver}) catch ({args}))"
        if method == "expect":
            if receiver_type.startswith("?"):
                return f"(({receiver}) orelse unreachable)"
            return f"(({receiver}) catch unreachable)"
        if method == "is_some":
            return f"(({receiver}) != null)"
        if method == "is_none":
            return f"(({receiver}) == null)"
        if method == "is_ok":
            lab = f"blk_isok_{self._label}"
            self._label += 1
            return f"{lab}: {{ _ = {receiver} catch {{ break :{lab} false; }}; break :{lab} true; }}"
        if method == "is_err":
            lab = f"blk_iserr_{self._label}"
            self._label += 1
            return f"{lab}: {{ _ = {receiver} catch {{ break :{lab} true; }}; break :{lab} false; }}"
        if receiver_type == "u21":
            if method == "clone":
                return receiver
            if method == "to_string":
                return f"_poly_char_to_string({receiver})"
            if method == "to_uppercase":
                return f"_poly_ascii_upper({receiver})"
            if method == "to_lowercase":
                return f"_poly_ascii_lower({receiver})"
        if receiver_type == "u21":
            if method == "to_string" and not expr.args:
                return f"_poly_char_to_string({receiver})"
            if method == "clone" and not expr.args:
                return receiver
        if receiver_type == "[]const u8":
            if method == "chars" and not expr.args:
                return f"_poly_str_chars({receiver})"
            if method == "is_empty" and not expr.args:
                return f"({receiver}.len == 0)"
            if method == "char_slice" and len(expr.args) == 2:
                return f"_poly_str_char_slice({receiver}, {args})"
            if method in {"to_lowercase", "to_lower"} and not expr.args:
                return f"_poly_str_to_lower({receiver})"
            if method in {"to_uppercase", "to_upper"} and not expr.args:
                return f"_poly_str_to_upper({receiver})"
            if method == "trim_start" and not expr.args:
                return f"std.mem.trimStart(u8, {receiver}, \" \\t\\n\\r\")"
            if method == "trim_end" and not expr.args:
                return f"std.mem.trimEnd(u8, {receiver}, \" \\t\\n\\r\")"
            if method == "trim" and not expr.args:
                return f"std.mem.trim(u8, {receiver}, \" \\t\\n\\r\")"
            if method == "repeat" and len(expr.args) == 1:
                return f"_poly_str_repeat({receiver}, {args})"
            if method == "replace" and len(expr.args) == 2:
                return f"_poly_str_replace({receiver}, {args})"
            if method == "replacen" and len(expr.args) == 3:
                return f"_poly_str_replacen({receiver}, {args})"
            if method == "lines" and not expr.args:
                return f"_poly_str_lines({receiver})"
            if method == "split_whitespace" and not expr.args:
                return f"_poly_str_split_whitespace({receiver})"
            if method == "is_ascii" and not expr.args:
                return f"_poly_str_is_ascii({receiver})"
            if method in {"index_of", "find"} and len(expr.args) == 1:
                return f"_poly_str_find({receiver}, {args})"
            if method in {"last_index_of", "rfind"} and len(expr.args) == 1:
                return f"_poly_str_rfind({receiver}, {args})"
            if method == "contains" and len(expr.args) == 1:
                return f"_poly_str_contains({receiver}, {args})"
            if method == "starts_with" and len(expr.args) == 1:
                return f"std.mem.startsWith(u8, {receiver}, {args})"
            if method == "ends_with" and len(expr.args) == 1:
                return f"std.mem.endsWith(u8, {receiver}, {args})"
            if method in {"to_string", "clone", "as_str"}:
                return receiver
            if method == "char_at" and len(expr.args) == 1:
                return f"({receiver})[@as(usize, @intCast({args}))]"
            if method == "trim":
                return f'std.mem.trim(u8, {receiver}, " \\t\\n\\r")'
        if method == "split":
            sep = expr.args[0] if expr.args else None
            helper = (
                "splitScalar"
                if isinstance(sep, LitStr) and len(sep.value) == 1
                else "splitSequence"
            )
            return f"std.mem.{helper}(u8, {receiver}, {args})"
        if method == "join" and self._allocator_name:
            return f"std.mem.join({self._allocator_name}, {args}, {receiver})"
        if method == "replace" and self._allocator_name:
            return (
                f"std.mem.replaceOwned(u8, {self._allocator_name}, {receiver}, {args})"
            )
        if method == "alloc" and expr.generic_args:
            types = ", ".join(self._zig_type(arg) for arg in expr.generic_args)
            return f"{receiver}.alloc({types}{', ' if args else ''}{args})"
        if method == "free":
            return f"{receiver}.free({args})"
        if method in {"push", "append"}:
            allocator = self._allocator_name or "_poly_alloc"
            return f"{receiver}.append({allocator}, {args})"
        if method == "pop":
            return f"{receiver}.pop()"
        if expr.generic_args:
            types = ", ".join(self._zig_type(arg) for arg in expr.generic_args)
            return f"{receiver}.{method}({types}{', ' if args else ''}{args})"
        return f"{receiver}.{method}({args})"

    def _emit_numeric_method(
        self, expr: MethodCall, receiver: str, receiver_type: str
    ) -> str | None:
        """The numeric surface, answered by Zig's own math surface."""
        kind = receiver_type.lstrip("*").strip()
        if kind in ("comptime_float", "comptime_int"):
            kind = "f64" if kind == "comptime_float" else "i64"
        is_float = kind in ("f64", "f32")
        is_int = kind.startswith(("i", "u")) and kind not in ("", "isize", "usize")
        if not is_float and not is_int:
            return None
        method = expr.method
        args = [self._emit_expr(arg) for arg in expr.args]
        if method in _ZIG_BUILTIN_CALLS and not args:
            return f"{_ZIG_BUILTIN_CALLS[method]}({receiver})"
        if method in _ZIG_STD_CALLS and not args:
            if not is_float:
                return None
            return f"{_ZIG_STD_CALLS[method]}({receiver})"
        if method == "abs" and not args:
            # 0.17's `@abs` widens to an unsigned type, so the integer case
            # goes back through a cast the return type accepts.
            return f"@abs({receiver})" if is_float else f"@intCast(@abs({receiver}))"
        if method == "round" and not args:
            if not is_float:
                return None
            return f"@floor(({receiver}) + 0.5)"
        if method == "clamp" and len(args) == 2:
            if not is_float:
                return None
            return f"std.math.clamp({receiver}, {args[0]}, {args[1]})"
        if method == "pow" and len(args) == 1:
            if not is_float:
                return None
            return f"std.math.pow(f64, {receiver}, {args[0]})"
        if method == "hypot" and len(args) == 1:
            if not is_float:
                return None
            return f"std.math.hypot({receiver}, {args[0]})"
        if method in ("min", "max") and len(args) == 1:
            if not is_float:
                return None
            builtin = "@min" if method == "min" else "@max"
            return f"{builtin}({receiver}, {args[0]})"
        return None

    def _emit_macro(self, expr: MacroCall) -> str:
        if expr.path == "asm":
            return self._emit_asm(expr)
        if isinstance(expr.args, str):
            return f"@{expr.path}({expr.args})"
        if shape_for(expr.path) is not None:
            return self._emit_value_intrinsic(expr)
        if expr.path == "bitcast":
            return self._emit_bitcast(expr)
        if expr.path in TYPE_INTRINSICS:
            return self._emit_type_intrinsic(expr)
        if expr.path in OVERFLOW_INTRINSICS or expr.path in WRAPPING_INTRINSICS:
            return self._emit_overflow_intrinsic(expr)
        if expr.path in ROTATE_INTRINSICS:
            return self._emit_rotate_intrinsic(expr)
        if expr.path in CONVERSION_INTRINSICS:
            return self._emit_conversion_intrinsic(expr)
        if expr.path in MEMORY_INTRINSICS:
            return self._emit_memory_intrinsic(expr)
        if expr.path == "format":
            args_list = () if isinstance(expr.args, str) else (expr.args or ())
            if not args_list or not isinstance(args_list[0], LitStr):
                raise ZigUnsupportedError(
                    "`format!` requires a string literal template on the zig lane",
                    expr,
                )
            fmt = args_list[0]
            rest = list(args_list[1:])
            arg_types = []
            arg_exprs = []
            for arg in rest:
                arg_type = self._infer_type(arg)
                if arg_type == "u21":
                    arg_types.append("[]const u8")
                    arg_exprs.append(
                        f"_poly_char_to_string({self._emit_expr(arg)})"
                    )
                else:
                    arg_types.append(arg_type)
                    arg_exprs.append(self._emit_expr(arg))
            piece = _zig_format(fmt.value, arg_types)
            body = ", ".join(arg_exprs)
            tuple_part = f".{{ {body} }}" if rest else ".{}"
            return (
                f'std.fmt.allocPrint(_poly_alloc, {_quote(piece)}, {tuple_part}) '
                f'catch pg_oom("out of memory")'
            )
        args = ", ".join(self._emit_expr(arg) for arg in expr.args)
        if expr.path == "panic":
            return self._emit_fail(expr, args)
        if expr.path == "assert":
            return self._emit_assert(expr)
        if expr.path in {"println", "print"}:
            return self._emit_print(expr.path, list(expr.args or ()))
        if expr.path == "vec":
            # A `vec![...]` is a `Vec`, not a tuple: the value type carries the
            # length, so a bare `.{ .. }` would be read back as an anonymous
            # struct by `for x in v`, `v.push(..)` and `v.len()`.
            args_list = () if isinstance(expr.args, str) else expr.args
            elem = self._infer_type(args_list[0]) if args_list else "i64"
            return f"PolyVec({elem}).from(&[_]{elem}{{ {args} }})"
        return f"@{expr.path}({args})"

    def _emit_asm(self, expr: MacroCall) -> str:
        """Zig's own asm syntax, with the operand contract from `asm_spec`.

        Zig names its operands (`%[o0]`) instead of numbering them, so the
        shared `{k}` template is rewritten rather than reused verbatim; the
        instruction text and the read-write output convention are unchanged.
        """
        try:
            require_assembler()
            form = parse_asm(expr)
        except AsmError as exc:
            _fail("E003", exc.message)
        template = zig_template(form)
        outs = ", ".join(
            f'[o{index}] "+r" ({self._emit_expr(operand)})'
            for index, operand in enumerate(form.outputs)
        )
        ins = ", ".join(
            f'[i{index + len(form.outputs)}] "r" ({self._emit_expr(operand)})'
            for index, operand in enumerate(form.inputs)
        )
        sections = [f": {outs}" if outs else ":", f": {ins}" if ins else ":"]
        if form.clobbers:
            # Zig spells the clobber list as a struct of flags, not a list of
            # strings: `.{ .cc = true }` is the same contract `["cc"]` means.
            flags = ", ".join(f".{name} = true" for name in form.clobbers)
            sections.append(": .{ " + flags + " }")
        return f'asm volatile ("{template}" ' + " ".join(sections) + ")"

    def _emit_fail(self, expr: MacroCall, args: str) -> str:
        """Lower ``panic!`` onto the guarded failure helper."""
        message = args or '"panic called"'
        return self._fail_call(message, expr)

    def _fail_call(self, message: str, expr: Any) -> str:
        line = getattr(expr, "line", 0) or 0
        col = getattr(expr, "col", 0) or 0
        return f'_zig_fail("E002", {message}, {line}, {col})'

    def _emit_assert(self, expr: MacroCall) -> str:
        """Lower ``assert!`` onto the guarded helper so it reports a position."""
        if not expr.args or isinstance(expr.args, str):
            return '_zig_assert(false, "assertion failed", 0, 0)'
        condition = self._emit_expr(expr.args[0])
        message = '"assertion failed"'
        if len(expr.args) >= 2:
            message = self._emit_expr(expr.args[1])
        line = getattr(expr, "line", 0) or 0
        col = getattr(expr, "col", 0) or 0
        return f"_zig_assert({condition}, {message}, {line}, {col})"

    def _emit_value_intrinsic(self, expr: MacroCall) -> str:
        """Lower popcount!/clz!/ctz!/bswap!/bitreverse! onto Zig builtins."""
        if len(expr.args) != 1:
            _fail(
                "E003",
                f"{expr.path}! takes exactly one operand, got {len(expr.args)}",
            )
        operand = expr.args[0]
        operand_type = self._infer_type(operand)
        try:
            shape = require_value_operand(expr.path, operand_type)
        except IntrinsicError as error:
            _fail("E001", str(error))
        pinned = f"@as({operand_type}, {self._emit_expr(operand)})"
        builtin = f"{shape.builtin}({pinned})"
        if expr.path in {"bswap", "bitreverse"}:
            # These preserve the operand width, so the caller's return type
            # decides the widening; an explicit i64 cast could trap on u64.
            return builtin
        # The counting builtins return a width-dependent integer (u7 for
        # @popCount of a u64); widen to the documented i64 result.
        return f"@as(i64, @intCast({builtin}))"

    def _type_argument(self, arg: Any, name: str) -> str:
        if isinstance(arg, Ident):
            return arg.name
        if isinstance(arg, AstPath):
            return arg.segments[-1]
        if isinstance(arg, TypeName):
            return arg.name
        _fail(
            "E003",
            f"{name}! second argument must be a type name, not an expression",
            help_text="pass a declared type, for example bitsizeof!(Flags)",
        )

    def _emit_type_intrinsic(self, expr: MacroCall) -> str:
        if len(expr.args) != 1:
            _fail("E003", f"{expr.path}! takes exactly one type, got {len(expr.args)}")
        type_name = self._type_argument(expr.args[0], expr.path)
        if type_name in self._struct_names or type_name in self._enum_names:
            builtin = TYPE_INTRINSICS[expr.path]
        else:
            try:
                builtin = require_type_operand(expr.path, type_name)
            except IntrinsicError as error:
                _fail("E001", str(error))
        return f"@as(i64, {builtin}({type_name}))"

    def _emit_bitcast(self, expr: MacroCall) -> str:
        """Lower bitcast!(value, T) to the generic @bitCast helper."""
        if len(expr.args) != 2:
            _fail(
                "E003",
                f"bitcast! takes a value and a type, got {len(expr.args)} argument(s)",
            )
        value_type = self._infer_type(expr.args[0])
        target = self._type_argument(expr.args[1], "bitcast")
        source_width = bit_width(value_type)
        target_width = bit_width(target)
        if source_width is None or target_width is None:
            _fail(
                "E001",
                f"bitcast! needs types with known bit widths, got {value_type} -> {target}",
                help_text="use fixed-width integers or floats",
            )
        if source_width != target_width:
            _fail(
                "E001",
                f"bitcast! cannot reinterpret {value_type} ({source_width} bits) "
                f"as {target} ({target_width} bits)",
                help_text="both sides of a bit cast must have the same bit count",
            )
        return f"_zig_bitcast({target}, {self._emit_expr(expr.args[0])})"

    def _emit_overflow_intrinsic(self, expr: MacroCall) -> str:
        """Lower add_with_overflow!/mul_with_overflow!/wrapping_add!/wrapping_mul!.

        `@addWithOverflow` returns a tuple `.{ value, flag }`. Struct
        construction is not part of this backend's subset, so the two entry
        points index the tuple directly instead of returning a struct.
        """
        name = expr.path
        if len(expr.args) != 2:
            _fail("E003", f"{name}! takes two operands, got {len(expr.args)}")
        left_type = self._infer_type(expr.args[0])
        right_type = self._infer_type(expr.args[1])
        try:
            require_matching_operands(name, left_type, right_type)
            require_arithmetic_operand(name, left_type)
        except IntrinsicError as error:
            _fail("E001", str(error))
        builtin = OVERFLOW_INTRINSICS.get(name) or WRAPPING_INTRINSICS[name]
        operands = (
            f"@as({left_type}, {self._emit_expr(expr.args[0])}), "
            f"@as({left_type}, {self._emit_expr(expr.args[1])})"
        )
        if name in WRAPPING_INTRINSICS:
            # The wrapped value keeps the operand width.
            return f"{builtin}({operands})[0]"
        # The overflow flag is a u1; widen it to the documented i64 result.
        return f"@as(i64, @intCast({builtin}({operands})[1]))"

    def _emit_rotate_intrinsic(self, expr: MacroCall) -> str:
        """Lower rotl!/rotr! onto `std.math.rotl`/`rotr`, keeping the width."""
        name = expr.path
        if len(expr.args) != 2:
            _fail("E003", f"{name}! takes a value and a count, got {len(expr.args)}")
        value_type = self._infer_type(expr.args[0])
        count_type = self._infer_type(expr.args[1])
        try:
            require_arithmetic_operand(name, value_type)
            require_arithmetic_operand(f"{name} count", count_type)
        except IntrinsicError as error:
            _fail("E001", str(error))
        function = f"std.math.{ROTATE_INTRINSICS[name]}"
        value = f"@as({value_type}, {self._emit_expr(expr.args[0])})"
        # The count must be the operand's own integer type; a negative or
        # over-wide count traps on @intCast rather than rotating silently.
        count = f"@as({value_type}, @intCast({self._emit_expr(expr.args[1])}))"
        return f"{function}({value_type}, {value}, {count})"

    def _emit_conversion_intrinsic(self, expr: MacroCall) -> str:
        """Lower int_from_float! (-> i64) and float_from_int! (-> f64)."""
        name = expr.path
        if len(expr.args) != 1:
            _fail("E003", f"{name}! takes exactly one operand, got {len(expr.args)}")
        operand_type = self._infer_type(expr.args[0])
        try:
            if name == "int_from_float":
                require_float_operand(name, operand_type)
            else:
                require_arithmetic_operand(name, operand_type)
        except IntrinsicError as error:
            _fail("E001", str(error))
        builtin = CONVERSION_INTRINSICS[name]
        result = "i64" if name == "int_from_float" else "f64"
        return f"@as({result}, {builtin}({self._emit_expr(expr.args[0])}))"

    def _emit_memory_intrinsic(self, expr: MacroCall) -> str:
        """Lower memcpy_bytes!/memset_bytes! onto `@memcpy`/`@memset`."""
        name = expr.path
        if len(expr.args) != 3:
            _fail(
                "E003",
                f"{name}! takes a destination, a "
                f"{'source' if name == 'memcpy_bytes' else 'byte value'} "
                f"and a count, got {len(expr.args)}",
            )
        destination = self._emit_expr(expr.args[0])
        destination_type = self._infer_type(expr.args[0])
        if "*" not in destination_type and "[" not in destination_type:
            _fail(
                "E001",
                f"{name}! needs a pointer or slice destination, "
                f"got {destination_type!r}",
                help_text="pass a &mut [u8], a *u8, or another byte buffer",
            )
        count = self._emit_expr(expr.args[2])
        destination_view = f"({destination})[0..{count}]"
        if name == "memcpy_bytes":
            source = self._emit_expr(expr.args[1])
            source_type = self._infer_type(expr.args[1])
            if "*" not in source_type and "[" not in source_type:
                _fail(
                    "E001",
                    f"{name}! needs a pointer or slice source, got {source_type!r}",
                )
            return f"@memcpy({destination_view}, ({source})[0..{count}])"
        value = self._emit_expr(expr.args[1])
        return f"@memset({destination_view}, @as(u8, @intCast({value})))"

    # ------------------------------------------------------------------
    # Control-flow expressions
    # ------------------------------------------------------------------

    def _render_block_expr(self, block: Block) -> str:
        if block.tail is not None and not block.stmts:
            return self._emit_expr(block.tail)
        if block.stmts and (
            isinstance(block.stmts[-1], Return)
            or isinstance(getattr(block.stmts[-1], "expr", None), Return)
        ):
            saved = self._capture()
            self._emit_block(block, as_expr=False, label=None)
            body = self._restore(saved)
            text = "\n".join(f"    {line}" for line in body)
            return f"{{\n{text}\n}}"
        label = self._next_label()
        saved = self._capture()
        self._block_labels.append(label)
        try:
            self._emit_block(block, as_expr=True, label=label)
        finally:
            self._block_labels.pop()
        body = self._restore(saved)
        text = "\n".join(f"    {line}" for line in body)
        return f"{label}: {{\n{text}\n}}"

    def _emit_if(self, expr: IfExpr) -> str:
        condition = self._emit_expr(expr.cond)
        if expr.else_branch is None:
            saved = self._capture()
            self._emit_block(expr.then_block, is_fn=False, as_expr=False)
            body = self._restore(saved)
            text = chr(10).join(f"    {line}" for line in body)
            return f"if ({condition}) {{{chr(10)}{text}{chr(10)}}}"
        then_value = self._render_block_expr(expr.then_block)
        if isinstance(expr.else_branch, Block):
            else_value = self._render_block_expr(expr.else_branch)
        elif isinstance(expr.else_branch, (IfExpr, IfLet)):
            else_value = self._emit_expr(expr.else_branch)
        else:
            else_value = self._emit_expr(expr.else_branch)
        return f"if ({condition}) {then_value} else {else_value}"

    def _emit_if_let(self, expr: IfLet) -> str:
        value = self._emit_expr(expr.value)
        pattern = expr.pattern
        then_value = self._render_block_expr(expr.then_block)
        else_value = (
            self._render_block_expr(expr.else_branch)
            if isinstance(expr.else_branch, Block)
            else self._emit_expr(expr.else_branch)
            if expr.else_branch is not None
            else "{}"
        )
        if isinstance(pattern, PatEnum) and pattern.path.endswith(("Ok", "Some")):
            capture = (
                self._emit_pattern(pattern.args[0], binding=True)
                if pattern.args
                else "_"
            )
            if pattern.path.endswith("Some"):
                return f"if ({value}) |{capture}| {then_value} else {else_value}"
            return f"if ({value}) |{capture}| {then_value} else |_| {else_value}"
        if isinstance(pattern, PatIdent):
            return f"if ({value}) |{pattern.name}| {then_value} else {else_value}"
        if isinstance(pattern, PatPath) and pattern.path.endswith("None"):
            return f"if ({value} == null) {then_value} else {else_value}"
        return f"if ({value}) {then_value} else {else_value}"

    def _emit_match(self, expr: MatchExpr) -> str:
        subject = self._emit_expr(expr.scrutinee)
        subject_type = self._infer_type(expr.scrutinee)
        if subject_type.startswith("?") or "!" in subject_type:
            return self._emit_option_match(subject, subject_type, expr)
        if subject_type.startswith("PolyVec(") and any(
            isinstance(arm.pattern, PatSlice) for arm in expr.arms
        ):
            # Slice patterns (including nested/rest/guards) lower through the
            # generic if/else chain: Zig has no switch prong for a runtime
            # slice, and the chain is the only place that binds rest elements.
            return self._emit_guarded_match(subject, subject_type, expr)
        if any(
            arm.guard is not None
            or isinstance(arm.pattern, (PatTuple, PatRange, PatSlice))
            for arm in expr.arms
        ):
            return self._emit_guarded_match(subject, subject_type, expr)
        lines = [f"switch ({subject}) {{"]
        has_else = False
        for arm in expr.arms:
            pattern = self._emit_pattern(arm.pattern)
            capture = self._emit_capture(arm.pattern)
            if pattern in {"_", "else"}:
                pattern = "else"
                has_else = True
            guard = f" if {self._emit_expr(arm.guard)}" if arm.guard else ""
            saved_locals = dict(self._locals)
            self._register_pattern_bindings(arm.pattern, subject_type, self._locals)
            body = (
                self._render_block_expr(arm.body)
                if isinstance(arm.body, Block)
                else self._emit_expr(arm.body)
            )
            self._locals = saved_locals
            if not capture:
                lines.append(f"    {pattern}{guard} => {body},")
                continue
            arm = arm.pattern
            if not isinstance(arm, PatEnum) or len(arm.args or ()) < 2:
                lines.append(f"    {pattern} =>{capture}{guard} {body},")
                continue
            # Multi-field payload: Zig captures the whole payload once, so the
            # arm rebinds each polyglot name from the named struct's field.
            bindings = []
            for index, arg in enumerate(arm.args or ()):
                bind_name = self._emit_pattern(arg, binding=True)
                bindings.append(f"const {bind_name} = __poly_arm.f{index}")
            inner = "; ".join(bindings)
            lines.append(
                f"    {pattern} => |__poly_arm|{guard} blk: "
                f"{{ {inner}; break :blk ({body}); }},"
            )
        if not has_else and subject_type not in self._enum_names:
            # A union(enum) switch is exhaustive by construction; adding an
            # `else` prong would be rejected by Zig itself.
            lines.append("    else => unreachable,")
        lines.append("}")
        return "\n".join(lines)

    def _emit_guarded_option_match(self, subject: str, subject_type: str, expr: MatchExpr) -> str:
        """Option match with guards: an if/else chain over the optional."""
        label = self._next_label("blk")
        payload_type = subject_type[1:] if subject_type.startswith("?") else "i64"
        ok_arms = [
            arm for arm in expr.arms
            if isinstance(arm.pattern, PatEnum)
            and str(getattr(arm.pattern, "path", "")).split("::")[-1] == "Some"
        ]
        none_arms = [
            arm for arm in expr.arms
            if not (
                isinstance(arm.pattern, PatEnum)
                and str(getattr(arm.pattern, "path", "")).split("::")[-1] == "Some"
            )
        ]
        ok_names = set()
        for arm in ok_arms:
            if arm.pattern.args and isinstance(arm.pattern.args[0], (PatIdent, PatBinding)):
                name = arm.pattern.args[0].name
                if name not in {"_", ""}:
                    ok_names.add(name)

        ok_rendered = []
        for arm in ok_arms:
            saved = dict(self._locals)
            if arm.pattern.args and isinstance(arm.pattern.args[0], (PatIdent, PatBinding)):
                name = arm.pattern.args[0].name
                if name not in {"_", ""}:
                    self._locals[name] = payload_type
            guard = self._emit_expr(arm.guard) if arm.guard is not None else None
            body = (
                self._render_block_expr(arm.body)
                if isinstance(arm.body, Block)
                else self._emit_expr(arm.body)
            )
            self._locals = saved
            ok_rendered.append((guard, body))

        none_rendered = []
        for arm in none_arms:
            saved = dict(self._locals)
            guard = self._emit_expr(arm.guard) if arm.guard is not None else None
            body = (
                self._render_block_expr(arm.body)
                if isinstance(arm.body, Block)
                else self._emit_expr(arm.body)
            )
            self._locals = saved
            none_rendered.append((guard, body))

        lines = [f"{label}: {{"]
        lines.append(f"    if ({subject}) |__pg_opt| {{")
        for name in ok_names:
            lines.append(f"        const {name} = __pg_opt;")
        _ok_has_unguarded = any(g is None for g, _ in ok_rendered)
        for guard, body in ok_rendered:
            if guard is not None:
                lines.append(f"        if ({guard}) break :{label} ({body});")
            else:
                lines.append(f"        break :{label} ({body});")
        if not _ok_has_unguarded:
            lines.append('        @panic("no match");')
        lines.append("    } else {")
        _none_has_unguarded = any(g is None for g, _ in none_rendered)
        for guard, body in none_rendered:
            if guard is not None:
                lines.append(f"        if ({guard}) break :{label} ({body});")
            else:
                lines.append(f"        break :{label} ({body});")
        if not _none_has_unguarded:
            lines.append('        @panic("no match");')
        lines.append("    }")
        lines.append("}")
        return " ".join(lines)

    def _emit_guarded_result_match(self, subject: str, subject_type: str, expr: MatchExpr) -> str:
        label = self._next_label("blk")
        is_result = "!" in subject_type and not subject_type.startswith("?")
        payload_type = subject_type.split("!", 1)[-1].strip() if is_result else subject_type
        err_type = self._expr_result_err(expr.scrutinee)
        err_global = self._error_global(err_type) if err_type else None
        ok_arms = [
            arm for arm in expr.arms
            if isinstance(arm.pattern, PatEnum)
            and str(getattr(arm.pattern, "path", "")).split("::")[-1] == "Ok"
        ]
        err_arms = [arm for arm in expr.arms if arm not in ok_arms]
        ok_rendered = []
        for arm in ok_arms:
            saved = dict(self._locals)
            bind_name = None
            if arm.pattern.args and isinstance(arm.pattern.args[0], (PatIdent, PatBinding)):
                name = arm.pattern.args[0].name
                if name not in {"_", ""}:
                    bind_name = name
                    self._locals[name] = payload_type
            guard = self._emit_expr(arm.guard) if arm.guard is not None else None
            body = (
                self._render_block_expr(arm.body)
                if isinstance(arm.body, Block)
                else self._emit_expr(arm.body)
            )
            self._locals = saved
            ok_rendered.append((bind_name, guard, body))
        err_rendered = []
        for arm in err_arms:
            saved = dict(self._locals)
            bind_name = None
            if isinstance(arm.pattern, PatEnum) and arm.pattern.args:
                a0 = arm.pattern.args[0]
                if isinstance(a0, (PatIdent, PatBinding)) and a0.name not in {"_", ""}:
                    bind_name = a0.name
            if bind_name and bind_name not in {"_", ""}:
                self._locals[bind_name] = err_type if err_type else "PillarError"
            guard = self._emit_expr(arm.guard) if arm.guard is not None else None
            body = (
                self._render_block_expr(arm.body)
                if isinstance(arm.body, Block)
                else self._emit_expr(arm.body)
            )
            self._locals = saved
            err_rendered.append((bind_name, guard, body))
        lines = [f"{label}: {{"]
        lines.append(f"    if ({subject}) |__pg_ok| {{")
        _ok_has_unguarded = any(g is None for _, g, _ in ok_rendered)
        for bind_name, guard, body in ok_rendered:
            lines.append("        {")
            if bind_name and bind_name not in {"_", ""}:
                lines.append(f"            const {bind_name} = __pg_ok;")
                if not ((guard is not None and bind_name in guard) or (bind_name in body)):
                    lines.append(f"            _ = {bind_name};")
            if guard is not None:
                lines.append(f"            if ({guard}) break :{label} ({body});")
            else:
                lines.append(f"            break :{label} ({body});")
            lines.append("        }")
        if not _ok_has_unguarded:
            lines.append('        @panic("no match");')
        lines.append("    } else |_| {")
        _err_has_unguarded = any(g is None for _, g, _ in err_rendered)
        for bind_name, guard, body in err_rendered:
            lines.append("        {")
            if bind_name and bind_name not in {"_", ""}:
                if err_global is not None:
                    lines.append(f"            const {bind_name} = {err_global};")
                else:
                    lines.append(f"            const {bind_name} = __pg_err;")
                if not ((guard is not None and bind_name in guard) or (bind_name in body)):
                    lines.append(f"            _ = {bind_name};")
            if guard is not None:
                lines.append(f"            if ({guard}) break :{label} ({body});")
            else:
                lines.append(f"            break :{label} ({body});")
            lines.append("        }")
        if not _err_has_unguarded:
            lines.append('        @panic("no match");')
        lines.append("    }")
        lines.append("}")
        return " ".join(lines)

    def _zig_pattern_cond(self, subject: str, pat: Any) -> str:
        if isinstance(pat, (PatWildcard, PatIdent)):
            return "true"
        if isinstance(pat, PatLiteral):
            return f"{subject} == {self._emit_expr(pat.value)}"
        if isinstance(pat, PatPath):
            path = self._emit_path_text(pat.path, switch_pattern=True)
            if not path.startswith("."):
                path = "." + path
            return f"{subject} == {path}"
        if isinstance(pat, PatRange):
            parts: list[str] = []
            if pat.start is not None:
                parts.append(f"{subject} >= {self._emit_expr(pat.start)}")
            if pat.end is not None:
                op = "<=" if pat.inclusive else "<"
                parts.append(f"{subject} {op} {self._emit_expr(pat.end)}")
            return " and ".join(parts) if parts else "true"
        if isinstance(pat, PatOr):
            conds = [self._zig_pattern_cond(subject, alt) for alt in pat.alts]
            return "(" + " or ".join(conds) + ")"
        if isinstance(pat, PatBinding):
            return self._zig_pattern_cond(subject, pat.inner)
        if isinstance(pat, PatEnum):
            parts = pat.path.split("::")
            variant = parts[-1]
            cond = f"{subject} == .{variant}"
            enum_name = parts[0] if len(parts) == 2 else None
            payload_types = self._enum_variant_payload_types.get(
                (enum_name, variant), []
            )
            if payload_types and pat.args:
                if len(payload_types) == 1:
                    accessor = f"{subject}.{variant}"
                    child_cond = self._zig_pattern_cond(accessor, pat.args[0])
                    if child_cond != "true":
                        cond = f"({cond}) and ({child_cond})"
                else:
                    for idx, arg in enumerate(pat.args):
                        accessor = f"{subject}.{variant}.f{idx}"
                        child_cond = self._zig_pattern_cond(accessor, arg)
                        if child_cond != "true":
                            cond = f"({cond}) and ({child_cond})"
            return cond
        if isinstance(pat, PatStruct):
            cond = "true"
            for fname, child in pat.fields:
                accessor = f"{subject}.{fname}"
                child_cond = self._zig_pattern_cond(accessor, child)
                if child_cond == "true":
                    continue
                cond = (
                    child_cond if cond == "true" else f"({cond}) and ({child_cond})"
                )
            return cond
        if isinstance(pat, PatTuple):
            # Zig tuples are anonymous structs; `pair[i]` and `pair.len` work at
            # runtime.  Elements after a rest slot count from the end.
            rest_index = next(
                (
                    i
                    for i, e in enumerate(pat.elems)
                    if isinstance(e, PatRest)
                    or (isinstance(e, PatBinding) and isinstance(e.inner, PatRest))
                ),
                None,
            )
            has_rest = rest_index is not None
            fixed_count = len(pat.elems) - int(has_rest)
            conds: list[str] = [
                f"{subject}.len == {fixed_count}"
                if not has_rest
                else f"{subject}.len >= {fixed_count}"
            ]
            for index, child in enumerate(pat.elems):
                if isinstance(child, PatRest) or (
                    isinstance(child, PatBinding) and isinstance(child.inner, PatRest)
                ):
                    continue
                if rest_index is not None and index > rest_index:
                    offset = len(pat.elems) - index
                    accessor = f"{subject}[{subject}.len - {offset}]"
                else:
                    accessor = f"{subject}[{index}]"
                child_cond = self._zig_pattern_cond(accessor, child)
                if child_cond != "true":
                    conds.append(child_cond)
            return " and ".join(conds) if conds else "true"
        if isinstance(pat, PatSlice):
            # Vec subject; elements after a rest slot count from the end.
            rest_index = next(
                (
                    i
                    for i, e in enumerate(pat.elems)
                    if isinstance(e, PatRest)
                    or (isinstance(e, PatBinding) and isinstance(e.inner, PatRest))
                ),
                None,
            )
            has_rest = rest_index is not None
            fixed_count = len(pat.elems) - int(has_rest)
            conds = [
                f"{subject}.count() == {fixed_count}"
                if not has_rest
                else f"{subject}.count() >= {fixed_count}"
            ]
            for index, child in enumerate(pat.elems):
                if isinstance(child, PatRest) or (
                    isinstance(child, PatBinding) and isinstance(child.inner, PatRest)
                ):
                    continue
                if rest_index is not None and index > rest_index:
                    offset = len(pat.elems) - index
                    accessor = (
                        f"{subject}.at(@as(usize, @intCast({subject}.count() - {offset})))"
                    )
                else:
                    accessor = (
                        f"{subject}.at(@as(usize, @intCast({index})))"
                    )
                child_cond = self._zig_pattern_cond(accessor, child)
                if child_cond != "true":
                    conds.append(child_cond)
            return " and ".join(conds) if conds else "true"
        if isinstance(pat, PatRest):
            return "true"
        if isinstance(pat, PatRef):
            return self._zig_pattern_cond(subject, pat.inner)
        if type(pat).__name__ == "PatBox":
            return self._zig_pattern_cond(subject, pat.inner)
        return "true"

    def _zig_pattern_bindings(self, subject: str, pat: Any) -> list[str]:
        out: list[str] = []
        if isinstance(pat, PatIdent):
            if pat.name not in {"_", ""}:
                out.append(f"const {pat.name} = {subject};")
            return out
        if isinstance(pat, PatBinding):
            if pat.name not in {"_", ""}:
                out.append(f"const {pat.name} = {subject};")
            out.extend(self._zig_pattern_bindings(subject, pat.inner))
            return out
        if isinstance(pat, PatEnum):
            parts = pat.path.split("::")
            variant = parts[-1]
            enum_name = parts[0] if len(parts) == 2 else None
            payload_types = self._enum_variant_payload_types.get(
                (enum_name, variant), []
            )
            if payload_types and pat.args:
                if len(payload_types) == 1:
                    accessor = f"{subject}.{variant}"
                    out.extend(self._zig_pattern_bindings(accessor, pat.args[0]))
                else:
                    for idx, arg in enumerate(pat.args):
                        accessor = f"{subject}.{variant}.f{idx}"
                        out.extend(self._zig_pattern_bindings(accessor, arg))
            return out
        if isinstance(pat, PatStruct):
            for fname, child in pat.fields:
                accessor = f"{subject}.{fname}"
                out.extend(self._zig_pattern_bindings(accessor, child))
            return out
        if isinstance(pat, PatTuple):
            rest_index = next(
                (
                    i
                    for i, e in enumerate(pat.elems)
                    if isinstance(e, PatRest)
                    or (isinstance(e, PatBinding) and isinstance(e.inner, PatRest))
                ),
                None,
            )
            for index, child in enumerate(pat.elems):
                if isinstance(child, PatRest) or (
                    isinstance(child, PatBinding) and isinstance(child.inner, PatRest)
                ):
                    continue
                if rest_index is not None and index > rest_index:
                    offset = len(pat.elems) - index
                    accessor = f"{subject}[{subject}.len - {offset}]"
                else:
                    accessor = f"{subject}[{index}]"
                out.extend(self._zig_pattern_bindings(accessor, child))
            # rest binding in tuples is not supported by the language (parser
            # rejects rest in tuple patterns); nothing to bind here.
            return out
        if isinstance(pat, PatSlice):
            rest_index = next(
                (
                    i
                    for i, e in enumerate(pat.elems)
                    if isinstance(e, PatRest)
                    or (isinstance(e, PatBinding) and isinstance(e.inner, PatRest))
                ),
                None,
            )
            for index, child in enumerate(pat.elems):
                if isinstance(child, PatRest) or (
                    isinstance(child, PatBinding) and isinstance(child.inner, PatRest)
                ):
                    continue
                if rest_index is not None and index > rest_index:
                    offset = len(pat.elems) - index
                    accessor = (
                        f"{subject}.at(@as(usize, @intCast({subject}.count() - {offset})))"
                    )
                else:
                    accessor = (
                        f"{subject}.at(@as(usize, @intCast({index})))"
                    )
                out.extend(self._zig_pattern_bindings(accessor, child))
            # rest binding: bind a PolyVec slice of the remaining elements.
            if rest_index is not None:
                for e in pat.elems:
                    if isinstance(e, PatBinding) and isinstance(e.inner, PatRest):
                        name = e.name
                        if name not in {"_", ""}:
                            trailing = len(pat.elems) - rest_index - 1
                            if trailing:
                                end_expr = f"{subject}.count() - {trailing}"
                            else:
                                end_expr = f"{subject}.count()"
                            out.append(
                                f"const {name} = {subject}.slice({rest_index}, {end_expr});"
                            )
            return out
        if isinstance(pat, PatOr):
            # bindings from first alternative
            if pat.alts:
                out.extend(self._zig_pattern_bindings(subject, pat.alts[0]))
            return out
        if isinstance(pat, (PatWildcard, PatLiteral, PatPath, PatRange, PatRest, PatRef, PatConst)) or type(pat).__name__ == "PatBox":
            if type(pat).__name__ == "PatBox":
                return self._zig_pattern_bindings(subject, pat.inner)
            return out
        return out

    def _emit_guarded_match(self, subject: str, subject_type: str, expr: MatchExpr) -> str:
        label = self._next_label("blk")
        lines = [f"{label}: {{"]
        has_unguarded = any(arm.guard is None for arm in expr.arms)
        for arm in expr.arms:
            cond = self._zig_pattern_cond(subject, arm.pattern)
            saved = dict(self._locals)
            self._register_pattern_bindings(arm.pattern, subject_type, self._locals)
            bind_stmts = self._zig_pattern_bindings(subject, arm.pattern)
            guard = self._emit_expr(arm.guard) if arm.guard is not None else None
            body = (
                self._render_block_expr(arm.body)
                if isinstance(arm.body, Block)
                else self._emit_expr(arm.body)
            )
            self._locals = saved
            lines.append(f"    if ({cond}) {{")
            for bs in bind_stmts:
                lines.append(f"        {bs}")
                if bs.startswith("const "):
                    name = bs.split()[1]
                    if not ((guard is not None and name in guard) or (name in body)):
                        lines.append(f"        _ = {name};")
            if guard is not None:
                lines.append(f"        if ({guard}) break :{label} ({body});")
            else:
                lines.append(f"        break :{label} ({body});")
            lines.append("    }")
        lines.append('    @panic("no match");')
        lines.append("}")
        return " ".join(lines)

    def _emit_slice_match(self, subject: str, expr: MatchExpr) -> str:
        """Slice patterns on a PolyVec become a chain of length checks.

        Zig has no switch prong for a slice of a runtime-length buffer, so the
        arms are lowered to comparisons on the element count, and the element
        bindings read from the vector by index.
        """
        label = self._next_label("blk")
        temp = self._next_label("__poly_subject")
        lines = [f"{label}: {{", f"    const {temp} = {subject};"]
        fallback = "unreachable"
        for arm in expr.arms:
            pattern = arm.pattern
            body = (
                self._render_block_expr(arm.body)
                if isinstance(arm.body, Block)
                else self._emit_expr(arm.body)
            )
            if not isinstance(pattern, PatSlice):
                fallback = body
                continue
            has_rest = any(isinstance(item, PatRest) for item in pattern.elems)
            fixed = [item for item in pattern.elems if not isinstance(item, PatRest)]
            comparison = ">=" if has_rest else "=="
            bindings = []
            for index, item in enumerate(
                item for item in pattern.elems if not isinstance(item, PatRest)
            ):
                bind_name = self._emit_pattern(item, binding=True)
                if bind_name in {"_", "else", ".."}:
                    continue
                bindings.append(f"const {bind_name} = {temp}.at(@as(usize, @intCast({index})))")
            condition = f"{temp}.count() {comparison} {len(fixed)}"
            if arm.guard:
                condition += f" and ({self._emit_expr(arm.guard)})"
            prefix = "; ".join(bindings)
            if prefix:
                prefix += "; "
            lines.append(f"    if ({condition}) {{ {prefix}break :{label} ({body}); }}")
        lines.append(f"    break :{label} ({fallback});")
        lines.append("}")
        return "\n".join(lines)

    def _emit_option_match(
        self, subject: str, subject_type: str, expr: MatchExpr
    ) -> str:
        if any(arm.guard is not None for arm in expr.arms):
            if subject_type.startswith("?"):
                return self._emit_guarded_option_match(subject, subject_type, expr)
            return self._emit_guarded_result_match(subject, subject_type, expr)
        some_arm = None
        none_arm = None
        err_arm = None
        if subject_type.startswith("?"):
            payload_type = subject_type[1:]
        elif "!" in subject_type:
            payload_type = subject_type.split("!", 1)[-1].strip()
        else:
            payload_type = subject_type
        for arm in expr.arms:
            pattern = arm.pattern
            text = pattern.path if isinstance(pattern, (PatEnum, PatPath)) else ""
            # A `None` value can be wrapped, e.g. `Ok(None)` or `Some(None)`;
            # classify those as the none-arm even though the outer variant is
            # `Ok`/`Some`.
            inner_is_none = (
                isinstance(pattern, PatEnum)
                and bool(pattern.args)
                and isinstance(pattern.args[-1], (PatEnum, PatPath))
                and str(getattr(pattern.args[-1], "path", "")).endswith("None")
            )
            if text.endswith("None") or inner_is_none:
                none_arm = arm
            elif text.endswith(("Some", "Ok")):
                some_arm = arm
            elif text.endswith("Err"):
                err_arm = arm
            elif isinstance(pattern, PatWildcard):
                none_arm = none_arm or arm
        else_arm = err_arm if err_arm is not None else none_arm
        if some_arm is None:
            return "unreachable"
        pattern = some_arm.pattern
        inner = pattern.args[0] if (isinstance(pattern, PatEnum) and pattern.args) else None
        # Special case: a Result whose success type is itself an Option, matched
        # with Ok(Some(c)) / Ok(None) arms. The Result unwrap yields ?T, so the
        # Ok arm must unwrap the optional again to reach c: T.
        ok_some_bind = None
        if (
            not subject_type.startswith("?")
            and "!" in subject_type
            and isinstance(inner, PatEnum)
            and str(getattr(inner, "path", "")).split("::")[-1] in {"Some", "Ok"}
            and bool(getattr(inner, "args", None))
            and isinstance(inner.args[0], (PatIdent, PatBinding))
            and inner.args[0].name not in {"_", ""}
            and payload_type.startswith("?")
        ):
            ok_some_bind = inner.args[0].name
        if ok_some_bind is not None:
            bind_name = ok_some_bind
            saved_locals = dict(self._locals)
            self._locals[bind_name] = payload_type[1:]
            # render then_value (Some arm body)
            then_value = (
                self._render_block_expr(some_arm.body)
                if isinstance(some_arm.body, Block)
                else self._emit_expr(some_arm.body)
            )
            # render none value (Ok(None) arm or wildcard)
            if none_arm is not None:
                saved_none = dict(self._locals)
                self._register_pattern_bindings(none_arm.pattern, subject_type, self._locals)
                none_value = (
                    self._render_block_expr(none_arm.body)
                    if isinstance(none_arm.body, Block)
                    else self._emit_expr(none_arm.body)
                )
                self._locals = saved_none
            else:
                none_value = "unreachable"
            # render err value
            if err_arm is not None:
                saved_err = dict(self._locals)
                bind_subject = (
                    (self._expr_result_err(expr.scrutinee) or subject_type)
                    if ("!" in subject_type) else subject_type
                )
                self._register_pattern_bindings(err_arm.pattern, bind_subject, self._locals)
                err_value = (
                    self._render_block_expr(err_arm.body)
                    if isinstance(err_arm.body, Block)
                    else self._emit_expr(err_arm.body)
                )
                self._locals = saved_err
            else:
                err_value = "unreachable"
            self._locals = saved_locals
            err_global = self._error_global(self._expr_result_err(expr.scrutinee)) if (
                "!" in subject_type
            ) else None
            if err_global is not None and err_arm is not None:
                epat = err_arm.pattern
                err_capture = "_"
                if isinstance(epat, PatEnum) and epat.args:
                    a0 = epat.args[0]
                    if isinstance(a0, (PatIdent, PatBinding)) and a0.name not in {"_", ""}:
                        err_capture = a0.name
                if err_capture != "_":
                    label = self._next_label("blk")
                    wrapped = (
                        f"{label}: {{ const {err_capture} = {err_global}; "
                        f"break :{label} ({err_value}); }}"
                    )
                    err_value = wrapped
            return (
                f"if ({subject}) |__poly_opt| "
                f"{{ if (__poly_opt) |{bind_name}| ({then_value}) else ({none_value}); }} "
                f"else |_| {err_value}"
            )
        # When the `Some` arm matches an enum variant of another type, e.g.
        # `Some(Color::Green(value))`, a single optional unwrap is not enough:
        # the inner value must be switched on the variant. Lower that as a
        # switch on the unwrapped optional payload.
        # Only treat the inner as a nested enum variant when it is a user
        # enum (not the Option/Result Some/Ok/Err/None wrappers).
        if isinstance(inner, PatEnum) and str(getattr(inner, "path", "")).split("::")[-1] not in {"Some", "Ok", "Err", "None"}:
            saved_locals = dict(self._locals)
            self._register_pattern_bindings(inner, payload_type, self._locals)
            then_value = (
                self._render_block_expr(some_arm.body)
                if isinstance(some_arm.body, Block)
                else self._emit_expr(some_arm.body)
            )
            saved_else_locals = dict(self._locals)
            if else_arm is not None and err_arm is not None:
                self._register_pattern_bindings(
                    else_arm.pattern, subject_type, self._locals
                )
            else_value = (
                self._render_block_expr(else_arm.body)
                if else_arm is not None and isinstance(else_arm.body, Block)
                else self._emit_expr(else_arm.body)
                if else_arm is not None
                else "unreachable"
            )
            self._locals = saved_locals
            variant_path = self._emit_path_text(inner.path, switch_pattern=True)
            if inner.args:
                bind_name = self._emit_pattern(inner.args[0], binding=True)
                switch_expr = (
                    f"switch (__poly_opt) {{ {variant_path} => |{bind_name}| {then_value}, "
                    f"else => {else_value} }}"
                )
            else:
                switch_expr = (
                    f"switch (__poly_opt) {{ {variant_path} => {then_value}, "
                    f"else => {else_value} }}"
                )
            if subject_type.startswith("?"):
                return f"if ({subject}) |__poly_opt| {switch_expr} else {else_value}"
            return f"if ({subject}) |__poly_opt| {switch_expr} else |_| {else_value}"
        capture = "_"
        if isinstance(pattern, PatEnum) and pattern.args:
            first = pattern.args[0]
            # Unwrap Option/Result wrappers (Some/Ok) to reach the bound name.
            wrapped = isinstance(first, PatEnum) and bool(first.args)
            while isinstance(first, PatEnum) and first.args:
                first = first.args[0]
            if isinstance(first, (PatIdent, PatBinding)) and first.name not in {"_", ""}:
                capture = first.name
            else:
                capture = self._emit_pattern(pattern.args[0], binding=True)
        if capture not in {"_", ""}:
            self._locals[capture] = payload_type
        then_value = (
            self._render_block_expr(some_arm.body)
            if isinstance(some_arm.body, Block)
            else self._emit_expr(some_arm.body)
        )
        is_result = not subject_type.startswith("?") and "!" in subject_type
        err_type = self._expr_result_err(expr.scrutinee) if is_result else None
        err_global = self._error_global(err_type) if err_type else None
        if err_arm is not None:
            saved_err_locals = dict(self._locals)
            bind_subject = err_type if (is_result and err_type) else subject_type
            self._register_pattern_bindings(err_arm.pattern, bind_subject, self._locals)
            if is_result and err_type:
                epat = err_arm.pattern
                if isinstance(epat, PatEnum) and epat.args:
                    arg0 = epat.args[0]
                    if isinstance(arg0, (PatIdent, PatBinding)) and arg0.name not in {"_", ""}:
                        self._locals[arg0.name] = err_type
        else_value = (
            self._render_block_expr(else_arm.body)
            if else_arm is not None and isinstance(else_arm.body, Block)
            else self._emit_expr(else_arm.body)
            if else_arm is not None
            else "unreachable"
        )
        if err_arm is not None:
            self._locals = saved_err_locals
        if subject_type.startswith("?"):
            return f"if ({subject}) |{capture}| {then_value} else {else_value}"
        # Result match: capture the error payload when the Err arm binds a name.
        err_capture = "_"
        if err_arm is not None:
            epat = err_arm.pattern
            if isinstance(epat, PatEnum) and epat.args:
                arg0 = epat.args[0]
                if isinstance(arg0, (PatIdent, PatBinding)) and arg0.name not in {"_", ""}:
                    err_capture = arg0.name
        if err_global is not None and err_capture != "_":
            label = self._next_label("blk")
            wrapped = (
                f"{label}: {{ const {err_capture} = {err_global}; "
                f"break :{label} ({else_value}); }}"
            )
            return f"if ({subject}) |{capture}| {then_value} else |_| {wrapped}"
        if err_capture != "_":
            return f"if ({subject}) |{capture}| {then_value} else |{err_capture}| {else_value}"
        return f"if ({subject}) |{capture}| {then_value} else |_| {else_value}"

    # ------------------------------------------------------------------
    # C ABI shims
    # ------------------------------------------------------------------

    def _emit_cabi_shims(self) -> None:
        for fname, params, ret, skip in self.exported_fns:
            if skip:
                continue
            abi_params: list[tuple[str, str, str]] = []
            supported = True
            for name, ztype in params:
                cabi = _cabi_type(ztype)
                if cabi is None:
                    supported = False
                    break
                abi_params.append((name, ztype, cabi))
            abi_ret = _cabi_type(ret)
            if not supported or abi_ret is None:
                if fname in self._exported_names:
                    raise ZigUnsupportedError(
                        f"function `{fname}` cannot cross the C ABI "
                        f"(signature not ABI-carryable)",
                    )
                continue
            for ztype in [ztype for _, ztype, _ in abi_params] + [ret]:
                if _vector_shape(ztype) is not None:
                    self._vector_abi_types.setdefault(ztype, _vector_struct_name(ztype))
            c_params = ", ".join(f"{name}: {cabi}" for name, _, cabi in abi_params)
            self.emit(f"export fn __cabi_{fname}({c_params}) callconv(.c) {abi_ret} {{")
            self.indent += 1
            args = [_cabi_arg(name, ztype) for name, ztype, _ in abi_params]
            if ret == "void":
                self.emit(f"{fname}({', '.join(args)});")
            else:
                self.emit(f"const res = {fname}({', '.join(args)});")
                self.emit(_cabi_return(ret, abi_ret))
            self.indent -= 1
            self.emit("}\n")


# `f64::PI` and friends, spelled as literals so the digits match the golden
# lane exactly; `std.math` only supplies the three special values.
_FLOAT_CONSTANTS: dict[str, str] = {
    "EPSILON": "2.220446049250313e-16",
    "MAX": "1.7976931348623157e308",
    "MIN": "2.2250738585072014e-308",
    "PI": "3.141592653589793",
    "E": "2.718281828459045",
    "TAU": "6.283185307179586",
    "SQRT2": "1.4142135623730951",
    "SQRT1_2": "0.7071067811865476",
    "LN2": "0.6931471805599453",
    "LN10": "2.302585092994046",
    "LOG2E": "1.4426950408889634",
    "LOG10E": "0.4342944819032518",
}

_SPECIAL_FLOATS: dict[str, str] = {
    "NAN": "std.math.nan(f64)",
    "INFINITY": "std.math.inf(f64)",
    "NEG_INFINITY": "(-std.math.inf(f64))",
}

_ZIG_BUILTIN_CALLS: dict[str, str] = {
    "floor": "@floor",
    "ceil": "@ceil",
    "trunc": "@trunc",
    "sqrt": "@sqrt",
    "exp": "@exp",
    "log": "@log",
    "log2": "@log2",
    "log10": "@log10",
    "sin": "@sin",
    "cos": "@cos",
    "tan": "@tan",
}

_ZIG_STD_CALLS: dict[str, str] = {
    "asin": "std.math.asin",
    "acos": "std.math.acos",
    "atan": "std.math.atan",
    "cbrt": "std.math.cbrt",
    "sinh": "std.math.sinh",
    "cosh": "std.math.cosh",
    "tanh": "std.math.tanh",
    "asinh": "std.math.asinh",
    "acosh": "std.math.acosh",
    "atanh": "std.math.atanh",
}


class _GeneratorMachine:
    """Lowers one generator body to a `pc` switch over Zig states.

    Every state is a list of Zig lines that ends by naming the next state
    (`frame.pc = n`), by returning `true` from a `yield`, or by returning
    `false` when the body finishes. Control flow is compiled into the `pc`
    graph, so a loop, a `break` or a nested `for` over another generator keeps
    no host stack between two `yield`s — which is what makes the lowering work
    on any target instead of on one architecture with one syscall.
    """

    def __init__(self, backend: ZigCodegen, fn: FnDecl, elem: str) -> None:
        self.b = backend
        self.fn = fn
        self.elem = elem
        self.states: list[list[str]] = []
        self.fields: list[tuple[str, str, str]] = []
        self.scopes: list[dict[str, str]] = []
        self.loops: list[tuple[int, int, list[str]]] = []
        self.serial = 0
        self.pre_bound: dict[int, str] = {}
        #: `Iterator<T>` parameters, so `for x in param` knows its element.
        self.param_elems: dict[str, str] = {}
        self.done = self.new_state(["return false;"])

    # -- bookkeeping ---------------------------------------------------

    def new_state(self, lines: list[str]) -> int:
        self.states.append(list(lines))
        return len(self.states) - 1

    def goto(self, state: int) -> str:
        return f"frame.pc = {state};"

    @staticmethod
    def _default_for(ztype: str) -> str:
        if ztype in {"i64", "u32", "usize", "i32", "u8", "f32"}:
            return "0"
        if ztype == "f64":
            return "0.0"
        if ztype == "bool":
            return "false"
        if ztype == "[]const u8":
            return '""'
        return "undefined"

    def add_field(self, label: str, ztype: str) -> str:
        safe = "".join(
            character if character.isalnum() or character == "_" else "_"
            for character in label
        )
        self.serial += 1
        name = f"v{self.serial}_{safe or 'tmp'}"
        self.fields.append((name, ztype, self._default_for(ztype)))
        return name

    def lookup(self, name: str) -> str | None:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    def sent_expr(self) -> str:
        if self.elem == "[]const u8":
            return "g.sent_str"
        return self.b._gen_value_expr("g.sent", self.elem)

    def slot_ztype(self) -> str:
        return "[]const u8" if self.elem == "[]const u8" else "i64"

    # -- statements ----------------------------------------------------

    def block(self, block: Block, nxt: int) -> int:
        self.scopes.append({})
        try:
            # States are built bottom-up, so every `let` in this block is
            # given its frame slot first; otherwise a statement compiled ahead
            # of the `let` that introduces a name could not resolve it.
            for statement in block.stmts:
                if not isinstance(statement, LetStmt):
                    continue
                pattern = statement.pattern
                if not isinstance(pattern, (PatIdent, PatBinding)):
                    continue
                field = self.add_field(pattern.name, self.let_ztype(statement))
                self.pre_bound[id(statement)] = field
                self.scopes[-1][pattern.name] = field
            entry = nxt
            if block.tail is not None:
                entry = self.expr_stmt(block.tail, entry)
            for statement in reversed(block.stmts):
                entry = self.stmt(statement, entry)
            return entry
        finally:
            self.scopes.pop()

    def stmt(self, statement: Any, nxt: int) -> int:
        if isinstance(statement, LetStmt):
            return self.let_stmt(statement, nxt)
        if isinstance(statement, ExprStmt):
            return self.expr_stmt(statement.expr, nxt)
        if isinstance(statement, (ItemStmt, DeferStmt, ErrDeferStmt)):
            raise ZigUnsupportedError(
                "an item or `defer` inside a generator body",
                statement,
            )
        return self.plain(statement, nxt)

    def plain(self, statement: Any, nxt: int) -> int:
        saved = self.b._capture()
        try:
            self.b._emit_stmt(statement)
        finally:
            body = self.b._restore(saved)
        return self.new_state(body + [self.goto(nxt)])

    def let_stmt(self, node: LetStmt, nxt: int) -> int:
        pattern = node.pattern
        if not isinstance(pattern, (PatIdent, PatBinding)):
            raise ZigUnsupportedError(
                "a destructuring `let` inside a generator body",
                node,
            )
        field = self.pre_bound.pop(id(node), None)
        if field is None:
            field = self.add_field(pattern.name, self.let_ztype(node))
        value = node.value
        if isinstance(value, Yield):
            inner = self.b._emit_expr(value.value) if value.value is not None else None
            entry = self.yield_state(inner, nxt, assign_field=field)
        elif isinstance(value, YieldFrom):
            raise ZigUnsupportedError(
                "`yield from` as the value of a `let`; write it as a statement",
                node,
            )
        else:
            rendered = self.b._emit_expr(value) if value is not None else "undefined"
            entry = self.new_state([f"frame.{field} = {rendered};", self.goto(nxt)])
        self.scopes[-1][pattern.name] = field
        return entry

    def let_ztype(self, node: LetStmt) -> str:
        ztype = (
            self.b._zig_type(node.ty)
            if node.ty is not None
            else self.b._infer_type(node.value)
        )
        if ztype in {"void", "unknown", "anytype"}:
            ztype = "i64"
        return ztype

    def expr_stmt(self, expr: Any, nxt: int) -> int:
        if isinstance(expr, Yield):
            value = self.b._emit_expr(expr.value) if expr.value is not None else None
            return self.yield_state(value, nxt, assign_field=None)
        if isinstance(expr, YieldFrom):
            return self.yield_from(expr, nxt)
        if isinstance(expr, While):
            return self.while_stmt(expr, nxt)
        if isinstance(expr, Loop):
            return self.loop_stmt(expr, nxt)
        if isinstance(expr, For):
            return self.for_stmt(expr, nxt)
        if isinstance(expr, IfExpr):
            return self.if_stmt(expr, nxt)
        if isinstance(expr, Return):
            return self.return_stmt(expr, nxt)
        if isinstance(expr, Break):
            return self.break_stmt(expr, nxt)
        if isinstance(expr, Continue):
            return self.continue_stmt(expr, nxt)
        if isinstance(expr, MatchExpr):
            for arm in expr.arms:
                if _contains_yield(arm.body):
                    raise ZigUnsupportedError(
                        "`yield` inside a `match` arm of a generator",
                        expr,
                    )
        return self.plain(ExprStmt(expr.line, expr.col, expr), nxt)

    def yield_state(
        self, value: str | None, nxt: int, *, assign_field: str | None
    ) -> int:
        if self.elem == "[]const u8":
            stored = "g.value_str"
            rendered = value if value is not None else '""'
        else:
            stored = "g.value"
            rendered = self.b._gen_bits_expr(
                value if value is not None else "0", self.elem
            )
        lines = [f"{stored} = {rendered};"]
        if assign_field is None:
            after = nxt
        else:
            after = self.new_state(
                [f"frame.{assign_field} = {self.sent_expr()};", self.goto(nxt)]
            )
        lines.append(self.goto(after))
        lines.append("return true;")
        return self.new_state(lines)

    def yield_from(self, node: YieldFrom, nxt: int) -> int:
        sub = self.add_field("sub", "*PgGen")
        slot = self.add_field("slot", self.slot_ztype())
        loop = self.new_state([])
        resume = self.new_state([self.goto(loop)])
        string = self.elem == "[]const u8"
        feed = "pg_gen_feed_str" if string else "pg_gen_feed"
        stored = "g.value_str" if string else "g.value"
        self.states[loop] = [
            f"if ({feed}(frame.{sub}, {self.sent_expr()}, &frame.{slot})) {{",
            f"    {stored} = frame.{slot};",
            f"    frame.pc = {resume};",
            "    return true;",
            "} else {",
            f"    pg_gen_dispose(frame.{sub});",
            f"    frame.pc = {nxt};",
            "}",
        ]
        init = self.new_state(
            [
                f"frame.{sub} = {self.b._emit_expr(node.value)};",
                self.goto(loop),
            ]
        )
        return init

    def while_stmt(self, node: While, nxt: int) -> int:
        cond_state = self.new_state([])
        self.loops.append((nxt, cond_state, []))
        try:
            body = self.block(node.body, cond_state)
        finally:
            self.loops.pop()
        cond = self.b._emit_expr(node.cond)
        self.states[cond_state] = [
            f"if ({cond}) {{",
            f"    frame.pc = {body};",
            "} else {",
            f"    frame.pc = {nxt};",
            "}",
        ]
        return cond_state

    def loop_stmt(self, node: Loop, nxt: int) -> int:
        cond_state = self.new_state([])
        self.loops.append((nxt, cond_state, []))
        try:
            body = self.block(node.body, cond_state)
        finally:
            self.loops.pop()
        self.states[cond_state] = [self.goto(body)]
        return cond_state

    def if_stmt(self, node: IfExpr, nxt: int) -> int:
        cond = self.b._emit_expr(node.cond)
        then_state = self.block(node.then_block, nxt)
        else_state = self.branch(node.else_branch, nxt)
        return self.new_state(
            [
                f"if ({cond}) {{",
                f"    frame.pc = {then_state};",
                "} else {",
                f"    frame.pc = {else_state};",
                "}",
            ]
        )

    def branch(self, branch: Any, nxt: int) -> int:
        if branch is None:
            return nxt
        if isinstance(branch, Block):
            return self.block(branch, nxt)
        if isinstance(branch, IfExpr):
            return self.if_stmt(branch, nxt)
        raise ZigUnsupportedError(
            f"an `else` of kind {type(branch).__name__} inside a generator",
            branch,
        )

    def for_stmt(self, node: For, nxt: int) -> int:
        if isinstance(node.iter, Range):
            return self.for_range(node, nxt)
        vec_elem = self._vec_element_of(node.iter)
        if vec_elem is not None:
            return self.for_vec(node, nxt, vec_elem)
        elem = self._element_of(node.iter)
        if elem is None:
            raise ZigUnsupportedError(
                "a `for` over a non-generator inside a generator body; only "
                "`for x in <generator>` and `for i in a..b` are lowered",
                node,
            )
        return self.for_generator(node, nxt, elem)

    def _field_type(self, name: str) -> str | None:
        for fname, ftype, _ in self.fields:
            if fname == name:
                return ftype
        return None

    def _vec_element_of(self, expr: Any) -> str | None:
        """Element type when the loop walks a `Vec` held in a frame slot."""
        if not isinstance(expr, Ident):
            return None
        field = self.lookup(expr.name)
        if field is None:
            return None
        ztype = self._field_type(field)
        if ztype is None or not ztype.startswith("PolyVec(") or not ztype.endswith(")"):
            return None
        return ztype[len("PolyVec(") : -1]

    def _element_of(self, expr: Any) -> str | None:
        if isinstance(expr, Ident) and expr.name in self.param_elems:
            return self.param_elems[expr.name]
        if isinstance(expr, Call) and isinstance(expr.func, Ident):
            if expr.func.name in self.b._generator_fns:
                return self.b._gen_elem_by_fn.get(expr.func.name, "i64")
            return None
        if isinstance(expr, Ident):
            return self.b._gen_elem_vars.get(expr.name)
        return None

    def for_range(self, node: For, nxt: int) -> int:
        pattern = node.pattern
        if not isinstance(pattern, PatIdent):
            raise ZigUnsupportedError(
                "a destructuring `for` pattern inside a generator body",
                node,
            )
        index = self.add_field(pattern.name, "usize")
        start = (
            self.b._emit_expr(node.iter.start) if node.iter.start is not None else "0"
        )
        end = self.b._emit_expr(node.iter.end) if node.iter.end is not None else "0"
        bound = "<=" if node.iter.inclusive else "<"
        cond_state = self.new_state([])
        step_state = self.new_state([f"frame.{index} += 1;", self.goto(cond_state)])
        self.scopes.append({pattern.name: index})
        self.loops.append((nxt, step_state, []))
        try:
            body = self.block(node.body, step_state)
        finally:
            self.loops.pop()
            self.scopes.pop()
        self.states[cond_state] = [
            f"if (frame.{index} {bound} {end}) {{",
            f"    frame.pc = {body};",
            "} else {",
            f"    frame.pc = {nxt};",
            "}",
        ]
        return self.new_state([f"frame.{index} = {start};", self.goto(cond_state)])

    def for_vec(self, node: For, nxt: int, elem: str) -> int:
        """`for x in local_vec` as states, borrowing the vector, not copying it."""
        pattern = node.pattern
        if not isinstance(pattern, PatIdent):
            raise ZigUnsupportedError(
                "a destructuring `for` pattern inside a generator body",
                node,
            )
        pointer = self.add_field("vec", f"*const PolyVec({elem})")
        index = self.add_field("i", "usize")
        item = self.add_field(pattern.name, elem)
        loop = self.new_state([])
        step = self.new_state([f"frame.{index} += 1;", self.goto(loop)])
        self.scopes.append({pattern.name: item})
        self.loops.append((nxt, step, []))
        try:
            body = self.block(node.body, step)
        finally:
            self.loops.pop()
            self.scopes.pop()
        self.states[loop] = [
            f"if (frame.{index} < frame.{pointer}.items().len) {{",
            f"    frame.{item} = frame.{pointer}.items()[frame.{index}];",
            f"    frame.pc = {body};",
            "} else {",
            f"    frame.pc = {nxt};",
            "}",
        ]
        return self.new_state(
            [
                f"frame.{pointer} = &frame.{self.lookup(node.iter.name)};",
                f"frame.{index} = 0;",
                self.goto(loop),
            ]
        )

    def for_generator(self, node: For, nxt: int, elem: str) -> int:
        pattern = node.pattern
        if not isinstance(pattern, PatIdent):
            raise ZigUnsupportedError(
                "a destructuring `for` pattern inside a generator body",
                node,
            )
        it = self.add_field("it", "*PgGen")
        slot = self.add_field("slot", self.slot_ztype())
        loop = self.new_state([])
        self.scopes.append({})
        try:
            body_field = self.add_field(pattern.name, elem)
            self.scopes[-1][pattern.name] = body_field
            dispose = [f"pg_gen_dispose(frame.{it});"]
            self.loops.append((nxt, loop, dispose))
            try:
                body = self.block(node.body, loop)
            finally:
                self.loops.pop()
        finally:
            self.scopes.pop()
        if elem == "[]const u8":
            advance = "pg_gen_next_str"
            decode = f"frame.{slot}"
        else:
            advance = "pg_gen_next"
            decode = self.b._gen_value_expr(f"frame.{slot}", elem)
        self.states[loop] = [
            f"if ({advance}(frame.{it}, &frame.{slot})) {{",
            f"    frame.{body_field} = {decode};",
            f"    frame.pc = {body};",
            "} else {",
            f"    pg_gen_dispose(frame.{it});",
            f"    frame.pc = {nxt};",
            "}",
        ]
        return self.new_state(
            [f"frame.{it} = {self.b._emit_expr(node.iter)};", self.goto(loop)]
        )

    def return_stmt(self, node: Return, nxt: int) -> int:
        lines: list[str] = []
        if node.value is not None:
            lines.append(f"_ = {self.b._emit_expr(node.value)};")
        lines.append(f"frame.pc = {self.done};")
        lines.append("return false;")
        return self.new_state(lines)

    def break_stmt(self, node: Break, nxt: int) -> int:
        if not self.loops:
            raise ZigUnsupportedError(
                "`break` outside a loop in a generator body", node
            )
        target, _, cleanup = self.loops[-1]
        return self.new_state(list(cleanup) + [self.goto(target)])

    def continue_stmt(self, node: Continue, nxt: int) -> int:
        if not self.loops:
            raise ZigUnsupportedError(
                "`continue` outside a loop in a generator body", node
            )
        _, target, _ = self.loops[-1]
        return self.new_state([self.goto(target)])


def _contains_yield(node: Any) -> bool:
    """True when a subtree holds a `yield`, which a plain Zig expression cannot."""
    if isinstance(node, (Yield, YieldFrom)):
        return True
    if isinstance(node, (list, tuple)):
        return any(_contains_yield(item) for item in node)
    if not hasattr(node, "__dict__"):
        return False
    return any(
        _contains_yield(value) for value in vars(node).values() if value is not node
    )


class ZigBackend(BackendBase):
    name = "zig"

    def __init__(
        self,
        cache_dir: str | Path | None = None,
        *,
        trusted: bool = True,
        scope: str | None = None,
        optimize: str = "ReleaseFast",
        incremental: bool = False,
        use_build_graph: bool = False,
    ) -> None:
        super().__init__(trusted=trusted)
        self.cache_dir = Path(
            cache_dir
            or os.environ.get("POLYGLOT_CACHE_DIR")
            or Path.home() / ".cache" / "polyglot-zig"
        )
        self.cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.scope = scope or "default"
        self.optimize = normalize_optimize(optimize)
        self.incremental = incremental
        self.use_build_graph = use_build_graph
        self.last_build: Any = None
        self.last_codegen: ZigCodegen | None = None

    def _ensure_library(
        self,
        zig_src: str,
        module_name: str,
        *,
        optimize: str | None = None,
        incremental: bool | None = None,
        scope: str | None = None,
        use_build_graph: bool | None = None,
        link_libs: list[str] | None = None,
        link_libc: bool = False,
    ) -> Path:
        """Build ``zig_src`` once and return the dynamic library path."""
        mode = normalize_optimize(optimize or self.optimize)
        want_incremental = self.incremental if incremental is None else incremental
        graph = self.use_build_graph if use_build_graph is None else use_build_graph
        build_scope = scope or self.scope
        try:
            if graph:
                result = build_dynamic_library(
                    zig_src,
                    module_name,
                    cache_root=self.cache_dir,
                    scope=build_scope,
                    optimize=mode,
                    incremental=want_incremental,
                    link_libs=tuple(link_libs or ()),
                    link_libc=link_libc,
                )
            else:
                result = build_dynamic_library_direct(
                    zig_src,
                    module_name,
                    cache_root=self.cache_dir,
                    scope=build_scope,
                    optimize=mode,
                    link_libc=link_libc,
                )
        except ZigBuildError as error:
            raise ZigCompileError(str(error)) from error
        self.last_build = result
        return result.artifact

    def build(
        self,
        program: Program,
        module_name: str = "polyglot_zig",
        *,
        incremental: bool = False,
        cache_scope: str | None = None,
        optimize: str | None = None,
        use_build_graph: bool | None = None,
        **_: Any,
    ) -> Path:
        self._check_trust()
        check_dyn_bound_ambiguity(program)
        codegen = ZigCodegen(module_name=module_name)
        zig_src = codegen.generate(program)
        self.last_codegen = codegen
        return self._ensure_library(
            zig_src,
            module_name,
            optimize=optimize,
            incremental=incremental,
            scope=cache_scope,
            use_build_graph=use_build_graph,
            link_libs=codegen._link_libs,
            link_libc=False,
        )

    def compile(
        self, program: Program, module_name: str = "polyglot_zig"
    ) -> dict[str, Any]:
        self._check_trust()
        check_dyn_bound_ambiguity(program)
        codegen = ZigCodegen(module_name=module_name)
        zig_src = codegen.generate(program)
        self.last_codegen = codegen
        dylib = self._ensure_library(
            zig_src,
            module_name,
            link_libs=codegen._link_libs,
            link_libc=False,
        )
        lib = ctypes.CDLL(str(dylib))
        namespace: dict[str, Any] = {"_zig_lib": lib}
        for name, params, ret, skip in codegen.exported_fns:
            if skip:
                continue
            if any(_cabi_type(ztype) is None for _, ztype in params):
                continue
            if _cabi_type(ret) is None:
                continue
            fn = getattr(lib, f"__cabi_{name}")
            fn.argtypes = [_ctypes_for(ztype) for _, ztype in params]
            fn.restype = _ctypes_for(ret)
            namespace[name] = fn
        if self.last_build is not None:
            namespace["__zig_build__"] = self.last_build.as_dict()
        return namespace


__all__ = [
    "ZigBackend",
    "ZigCodegen",
    "ZigCompileError",
    "zig_available",
]


_POLY_EXTRA_ZIG_HELPERS = r'''
fn _poly_str_chars(text: []const u8) PolyVec(u21) {
    var out = PolyVec(u21).init();
    var i: usize = 0;
    while (i < text.len) {
        const b = text[i];
        var cp: u21 = b;
        var len: usize = 1;
        if (b >= 0xC0) {
            if (b < 0xE0 and i + 1 < text.len) {
                cp = (@as(u21, b & 0x1F) << 6) | @as(u21, text[i + 1] & 0x3F);
                len = 2;
            } else if (b < 0xF0 and i + 2 < text.len) {
                cp = (@as(u21, b & 0x0F) << 12) | (@as(u21, text[i + 1] & 0x3F) << 6) | @as(u21, text[i + 2] & 0x3F);
                len = 3;
            } else if (i + 3 < text.len) {
                cp = (@as(u21, b & 0x07) << 18) | (@as(u21, text[i + 1] & 0x3F) << 12) | (@as(u21, text[i + 2] & 0x3F) << 6) | @as(u21, text[i + 3] & 0x3F);
                len = 4;
            }
        }
        out.push(cp);
        i += len;
    }
    return out;
}

fn _poly_char_to_string(c: u21) []const u8 {
    var buf: [4]u8 = undefined;
    const len = std.unicode.utf8Encode(c, &buf) catch 1;
    const out = _poly_alloc.alloc(u8, len) catch pg_oom("out of memory");
    @memcpy(out, buf[0..len]);
    return out;
}

fn _poly_ascii_upper(c: u21) u21 {
    if (c >= 'a' and c <= 'z') return c - 32;
    return c;
}

fn _poly_ascii_lower(c: u21) u21 {
    if (c >= 'A' and c <= 'Z') return c + 32;
    return c;
}

fn __time_now_ms() i64 {
    var ts: std.os.linux.timespec = undefined;
    _ = std.os.linux.clock_gettime(std.os.linux.CLOCK.REALTIME, &ts);
    return @as(i64, ts.sec) * 1000 + @divTrunc(@as(i64, ts.nsec), 1000000);
}

fn __time_now_ns() i64 {
    var ts: std.os.linux.timespec = undefined;
    _ = std.os.linux.clock_gettime(std.os.linux.CLOCK.REALTIME, &ts);
    return @as(i64, ts.sec) * 1000000000 + @as(i64, ts.nsec);
}

fn __time_monotonic_ms() i64 {
    return @divTrunc(__time_monotonic_ns(), 1000000);
}

fn __time_monotonic_ns() i64 {
    var ts: std.os.linux.timespec = undefined;
    _ = std.os.linux.clock_gettime(std.os.linux.CLOCK.MONOTONIC, &ts);
    return @as(i64, ts.sec) * 1000000000 + @as(i64, ts.nsec);
}

fn __time_sleep_ms(milliseconds: i64) void {
    const start = __time_monotonic_ms();
    while (__time_monotonic_ms() - start < milliseconds) {}
}

fn __chr(code: i64) u21 {
    if (code < 0 or code > 0x10FFFF) return 0;
    if (code >= 0xD800 and code <= 0xDFFF) return 0;
    return @intCast(code);
}

fn _poly_str_char_slice(s: []const u8, start: anytype, end: anytype) []const u8 {
    const st: usize = @intCast(start);
    const en: usize = @intCast(end);
    var chars = _poly_str_chars(s);
    if (st > chars.len) return _poly_alloc.dupe(u8, "") catch pg_oom("out of memory");
    const real_end = if (en > chars.len) chars.len else en;
    if (st >= real_end) return _poly_alloc.dupe(u8, "") catch pg_oom("out of memory");
    // byte offsets
    var bs: usize = 0;
    var i: usize = 0;
    while (i < st) : (i += 1) {
        bs += _poly_char_byte_len(chars.at(i));
    }
    var be = bs;
    i = st;
    while (i < real_end) : (i += 1) {
        be += _poly_char_byte_len(chars.at(i));
    }
    return _poly_alloc.dupe(u8, s[bs..be]) catch pg_oom("out of memory");
}

fn _poly_char_byte_len(c: u21) usize {
    if (c < 0x80) return 1;
    if (c < 0x800) return 2;
    if (c < 0x10000) return 3;
    return 4;
}

fn _poly_str_find(hay: []const u8, needle: []const u8) ?i64 {
    if (std.mem.indexOf(u8, hay, needle)) |i| return @as(i64, @intCast(i));
    return null;
}

fn _poly_str_rfind(hay: []const u8, needle: []const u8) ?i64 {
    if (std.mem.lastIndexOf(u8, hay, needle)) |i| return @as(i64, @intCast(i));
    return null;
}

fn _poly_str_to_lower(s: []const u8) []const u8 {
    const out = _poly_alloc.alloc(u8, s.len) catch pg_oom("out of memory");
    for (s, 0..) |c, i| {
        out[i] = if (c >= 'A' and c <= 'Z') c + 32 else c;
    }
    return out;
}

fn _poly_str_to_upper(s: []const u8) []const u8 {
    const out = _poly_alloc.alloc(u8, s.len) catch pg_oom("out of memory");
    for (s, 0..) |c, i| {
        out[i] = if (c >= 'a' and c <= 'z') c - 32 else c;
    }
    return out;
}

fn _poly_str_repeat(s: []const u8, times: anytype) []const u8 {
    const n: usize = @intCast(times);
    const out = _poly_alloc.alloc(u8, s.len * n) catch pg_oom("out of memory");
    var i: usize = 0;
    while (i < n) : (i += 1) {
        @memcpy(out[i * s.len .. (i + 1) * s.len], s);
    }
    return out;
}

fn _poly_str_replace(s: []const u8, old: []const u8, new: []const u8) []const u8 {
    return std.mem.replaceOwned(u8, _poly_alloc, s, old, new) catch pg_oom("out of memory");
}

fn _poly_str_replacen(s: []const u8, old: []const u8, new: []const u8, n: anytype) []const u8 {
    const _poly_count: usize = @intCast(n);
    if (_poly_count == 0 or old.len == 0) return _poly_alloc.dupe(u8, s) catch pg_oom("out of memory");
    const cap = s.len + _poly_count * new.len;
    const buf = _poly_alloc.alloc(u8, cap) catch pg_oom("out of memory");
    var len: usize = 0;
    var i: usize = 0;
    var replaced: usize = 0;
    while (i < s.len) {
        if (replaced < _poly_count and i + old.len <= s.len and std.mem.eql(u8, s[i .. i + old.len], old)) {
            @memcpy(buf[len .. len + new.len], new);
            len += new.len;
            i += old.len;
            replaced += 1;
        } else {
            buf[len] = s[i];
            len += 1;
            i += 1;
        }
    }
    const out = _poly_alloc.alloc(u8, len) catch pg_oom("out of memory");
    @memcpy(out, buf[0..len]);
    _poly_alloc.free(buf);
    return out;
}

fn _poly_str_lines(s: []const u8) PolyVec([]const u8) {
    var out = PolyVec([]const u8).init();
    var start: usize = 0;
    var i: usize = 0;
    while (i <= s.len) {
        if (i == s.len or s[i] == '\n') {
            out.push(s[start..i]);
            start = i + 1;
        }
        i += 1;
    }
    if (s.len == 0) {
        // empty input yields one empty line, matching Rust's lines()? 
    }
    return out;
}

fn _poly_str_split_whitespace(s: []const u8) PolyVec([]const u8) {
    var out = PolyVec([]const u8).init();
    var i: usize = 0;
    while (i < s.len) {
        while (i < s.len and (s[i] == ' ' or s[i] == '\t' or s[i] == '\n' or s[i] == '\r')) i += 1;
        if (i >= s.len) break;
        const start = i;
        while (i < s.len and !(s[i] == ' ' or s[i] == '\t' or s[i] == '\n' or s[i] == '\r')) i += 1;
        out.push(s[start..i]);
    }
    return out;
}

fn _poly_str_is_ascii(s: []const u8) bool {
    for (s) |c| {
        if (c >= 128) return false;
    }
    return true;
}
'''
