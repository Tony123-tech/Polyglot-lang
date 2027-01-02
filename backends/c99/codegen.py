"""Emit ISO C99 from the Polyglot AST for the experimental ``c99`` backend.

The backend exists to answer a narrow question: how much of the front end compiles
to something a C compiler accepts, and does it compute the same answers as the
Python backend? It is deliberately small. The supported slice is scalar numerics
(``i64``, ``f64``, ``bool``), ``String`` (``const char *`` literal, parameter,
return, equality and ``len``), a local ``Vec<i64>`` (literal, ``push``, indexing
and ``len``, kept inside one generated function), local scalar-field structs
(literal and field read/write), control flow
(``if``/``while``/``loop``/``for`` over a range, ``match`` on integers with
optional guards, ``break``/``continue``/``return``), user function calls and
casts between the two numeric types.

Anything outside that slice is refused by name, with the line it came from, rather
than emitted as something that compiles but means a different thing. A refusal is
cheap to read and cheap to fix; a silent miscompile is neither.

Two things make the emission less obvious than it looks:

* locals are renamed per scope (``v1_x``, ``v2_x``), because Rust allows shadowing
  in one block and C does not;
* a ``let`` without an annotation needs an inferred type, which only works for
  expressions whose type is decidable from literals, locals, calls and the
  arithmetic rules. Where it is not decidable the emitter refuses instead of
  defaulting to a type.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, ClassVar

from compiler.analysis.monomorph import monomorphize
from compiler.core import ast_nodes as A
from compiler.core.asm_spec import AsmError, parse_asm, require_assembler
from runtime.feature_gates import check_dyn_bound_ambiguity

#: Scalar types this backend can emit. Everything else is refused by name.
C_TYPES = {
    "i8": "int8_t",
    "i16": "int16_t",
    "i32": "int32_t",
    "i64": "long long",
    "isize": "ptrdiff_t",
    "u8": "uint8_t",
    "u16": "uint16_t",
    "u32": "uint32_t",
    "u64": "unsigned long long",
    "usize": "size_t",
    "f32": "float",
    "f64": "double",
    "bool": "int",
    "String": "const char *",
}

#: Declared integer widths below 64.  A C expression promotes them to `int`,
#: so a result owned by one of these has to be cast back to wrap like the
#: reference lane instead of widening past the type.
_NARROW_C_TYPES = frozenset(
    {"int8_t", "uint8_t", "int16_t", "uint16_t", "int32_t", "uint32_t"}
)

#: The arithmetic a narrow operand's width governs.  Comparisons answer a
#: bool, and a shift has its own width rule, so neither is in this set.
_WRAPPING_OPS = frozenset({"+", "-", "*", "/", "%", "&", "|", "^"})

#: Scalar payload types accepted inside an ``Option``/``Result`` instance.
SCALAR_C_TYPES = {name: ctype for name, ctype in C_TYPES.items() if name != "String"}

#: C type -> the suffix a decimal literal needs to keep that type.
_INT_LITERAL_SUFFIX = {
    "int8_t": "",
    "int16_t": "",
    "int32_t": "",
    "ptrdiff_t": "L",
    "long long": "LL",
    "uint8_t": "",
    "uint16_t": "",
    "uint32_t": "U",
    "unsigned long long": "ULL",
    "size_t": "ULL",
}

#: C types whose arithmetic is floating-point.
_FLOAT_C_TYPES = frozenset({"float", "double"})

#: Every scalar width the `as` and arithmetic rules accept.
_INT_C_TYPES = frozenset(_INT_LITERAL_SUFFIX)

#: Usual C arithmetic result for two integer operands of different widths.
_INT_PROMOTION = {
    "int8_t": "int32_t",
    "uint8_t": "int32_t",
    "int16_t": "int32_t",
    "uint16_t": "int32_t",
    "int32_t": "int32_t",
    "uint32_t": "uint32_t",
    "long long": "long long",
    "unsigned long long": "unsigned long long",
    "ptrdiff_t": "long long",
    "size_t": "size_t",
}

# `f64::PI` and friends are known at translation time, so the python lane turns
# them into literals; spelling them out here is the same answer without a
# runtime object, and it keeps the digits identical to the golden lane.
_F64_CONSTANTS: dict[str, str] = {
    "INFINITY": "INFINITY",
    "NEG_INFINITY": "(-INFINITY)",
    "NAN": "NAN",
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

# One-argument libm calls. `round` is deliberately absent: the python lane
# rounds half up (floor(x + 0.5)), while C `round` rounds half away from zero.
_F64_LIBM_CALLS: dict[str, str] = {
    "floor": "floor",
    "ceil": "ceil",
    "trunc": "trunc",
    "sqrt": "sqrt",
    "cbrt": "cbrt",
    "exp": "exp",
    "log": "log",
    "log2": "log2",
    "log10": "log10",
    "sin": "sin",
    "cos": "cos",
    "tan": "tan",
    "asin": "asin",
    "acos": "acos",
    "atan": "atan",
    "sinh": "sinh",
    "cosh": "cosh",
    "tanh": "tanh",
    "asinh": "asinh",
    "acosh": "acosh",
    "atanh": "atanh",
}

_BOUNDS_PRELUDE = (
    # Fixed-length arrays are C arrays, so `v[i]` reads whatever sits past the
    # end. The python lane raises `IndexError` and the rust lane panics; a C
    # program paginating through a stale heap tail is the one answer the
    # reference never gives, and the value it invents changes per platform.
    "static inline long long pg_check_index(long long len, long long i) {",
    "    if (i < 0) i += len;",
    "    if (i < 0 || i >= len) {",
    '        fprintf(stderr, "index out of bounds: len=%lld index=%lld\\n", len, i);',
    "        exit(1);",
    "    }",
    "    return i;",
    "}",
)

_MATH_PRELUDE = (
    "static double pg_num_round(double x) { return floor(x + 0.5); }",
    "static double pg_num_clamp_f64(double v, double lo, double hi) "
    "{ return v < lo ? lo : (v > hi ? hi : v); }",
    "static double pg_num_min_f64(double a, double b) { return a < b ? a : b; }",
    "static double pg_num_max_f64(double a, double b) { return a > b ? a : b; }",
    "static long long pg_num_abs_i64(long long v) { return v < 0 ? -v : v; }",
    "static inline const char *__poly_debug_str(const char *s) {",
    "    static char buffer[4096];",
    '    if (!s) s = "";',
    '    snprintf(buffer, sizeof(buffer), "\\"%s\\"", s);',
    "    return buffer;",
    "}",
    "static void pg_panic(const char *message) {",
    '    fprintf(stderr, "panic: %s\\n", message ? message : "panic");',
    "    abort();",
    "}",
)

#: Base scalar C type -> its pointer form, used for by-ref closure captures.
_SCALAR_PTR_TYPES: dict[str, str] = {ctype: f"{ctype} *" for ctype in _INT_C_TYPES} | {
    "double": "double *",
    "float": "float *",
    "int": "int *",
}

#: C type -> its short name, used to name a tagged-union instance struct.
_CT_NAME: dict[str, str] = {**{ct: name for name, ct in SCALAR_C_TYPES.items()}}

#: The C representation of a Polyglot ``String``. Kept separate so the emitter
#: can tell pointer-backed strings apart from the plain scalar types above.
STRING_C_TYPE = C_TYPES["String"]
_CT_NAME[STRING_C_TYPE] = "String"

#: The C struct backing a ``Vec<i64>`` local. The vector never crosses the FFI
#: boundary in this slice; it lives for the duration of one generated function.
VEC_C_TYPE = "pg_vec_i64"
VEC_ELEM_C_TYPE = "long long"
_CT_NAME[VEC_C_TYPE] = "vec_i64"

#: Element C type -> the slug suffixing its ``pg_vec_<slug>`` instantiation.
#: A ``Vec<String>`` stores borrowed element pointers, so its buffer is freed
#: but the elements are not; the owned element types are the scalar ones.
VEC_ELEM_SLUGS: dict[str, str] = {
    "long long": "i64",
    "int": "bool",
    "double": "f64",
    "const char *": "String",
}

#: C type -> the slug of its generated ``__poly_drop_<slug>`` primitive. A type
#: with no entry owns no heap resource and needs no drop call.
_DROP_SLUG: dict[str, str] = {STRING_C_TYPE: "String", VEC_C_TYPE: "vec_i64"}

#: Binary operators that map onto the same C operator with the same semantics.
BINARY_OPS = {
    "+": "+",
    "-": "-",
    "*": "*",
    "/": "/",
    "%": "%",
    "<": "<",
    "<=": "<=",
    ">": ">",
    ">=": ">=",
    "==": "==",
    "!=": "!=",
    "&&": "&&",
    "||": "||",
    "&": "&",
    "|": "|",
    "^": "^",
    "<<": "<<",
    ">>": ">>",
}

COMPARISON_OPS = {"<", "<=", ">", ">=", "==", "!=", "&&", "||"}
BITWISE_OPS = {"&", "|", "^", "<<", ">>"}


def _type_label(ty: A.Type) -> str:
    """Render a type for a refusal message, without mapping it to C."""
    if isinstance(ty, A.TypeName):
        if ty.args:
            return f"{ty.name}<{', '.join(_type_label(arg) for arg in ty.args)}>"
        return ty.name
    if isinstance(ty, A.TypeUnit):
        return "()"
    return type(ty).__name__


def _pattern_names(pat: A.Pattern) -> list[str]:
    """Collect the identifiers a pattern binds, in pattern order."""
    names: list[str] = []

    def walk(p: A.Pattern) -> None:
        if isinstance(p, A.PatIdent):
            names.append(p.name)
        elif isinstance(p, A.PatBinding):
            names.append(p.name)
            walk(p.inner)
        elif isinstance(p, A.PatRef):
            walk(p.inner)
        elif isinstance(p, A.PatTuple):
            for elem in p.elems:
                walk(elem)
        elif isinstance(p, A.PatStruct):
            for _, field_pat in p.fields:
                walk(field_pat)
        elif isinstance(p, A.PatEnum):
            for arg in p.args:
                walk(arg)
        elif isinstance(p, A.PatOr):
            for alt in p.alts:
                walk(alt)
        elif isinstance(p, A.PatSlice):
            for elem in p.elems:
                walk(elem)

    walk(pat)
    return names


def _is_allocating_concat(node) -> bool:
    import compiler.core.ast_nodes as A

    return (
        isinstance(node, A.Binary)
        and node.op == "+"
        and not (isinstance(node.left, A.LitStr) and isinstance(node.right, A.LitStr))
    )




def _c_string_literal(value: str) -> str:
    """Render ``value`` as a C99 string literal with escaped C metacharacters.

    Non-ASCII text is emitted as raw UTF-8 bytes rather than ``\\uXXXX``: C99
    has no universal character escape in string literals the way C11/Python do,
    and the generated source is written UTF-8 on disk.
    """
    out = ['"']
    for ch in value:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\x{code:02x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


#: Constructs whose node class name is not the word a reader would use.
_EXPR_LABELS = {
    "IfLet": "`if let`",
    "WhileLet": "`while let`",
    "MethodCall": "method call",
    "TupleExpr": "tuple",
    "RepeatArray": "repeat array literal",
    "Closure": "closure",
    "Range": "range expression",
    "MacroCall": "macro call",
    "Await": "`await`",
    "LitChar": "char literal",
    "OptionSome": "`Some`",
    "OptionNone": "`None`",
    "ResultOk": "`Ok`",
    "ResultErr": "`Err`",
}


#: C types a union field may have: shared storage needs a fixed byte width.
_UNION_FIELD_C_TYPES = frozenset(
    {
        "signed char",
        "short",
        "int",
        "long long",
        "unsigned char",
        "unsigned short",
        "unsigned int",
        "unsigned long long",
        "float",
        "double",  # bool lowers to int on this backend
        *sorted(_INT_C_TYPES),
    }
)


class C99UnsupportedError(NotImplementedError):
    """The AST contains a construct this backend does not emit.

    The message names the construct rather than the node class, because the
    message is read by the person holding the source file. The code is E003
    (`translation error (unsupported construct)`) — the same meaning it has on
    the python lane: the source is fine, this lane cannot express it. The
    matrix in `docs/backend-matrix.md` and SPEC 14.9 promise a code, so the
    class has to carry one (`api/cli.py` prints it).
    """

    code = "E003"

    def __init__(self, feature: str, line: int = 0) -> None:
        self.feature = feature
        self.line = line
        where = f" at line {line}" if line else ""
        super().__init__(
            f"the c99 backend does not support {feature}{where}; "
            "supported: i64/f64/bool/String scalars, if/while/loop, "
            "break/continue/return, user function calls and numeric casts"
        )


@dataclass
class _Var:
    c_name: str
    c_type: str
    #: True when the value was moved into another binding, so this slot no
    #: longer owns its heap resource and must not be dropped at scope exit.
    moved: bool = False
    #: True when this String slot owns the malloc'd result of a concatenation.
    owned_string: bool = False
    #: True when this slot owns a returned `Vec` transferred across the call.
    owned_vec: bool = False
    #: True when the C value is a borrowed pointer (`const pg_vec_* *`).
    borrowed_ref: bool = False
    #: True when the C value is a mutable pointer (`pg_vec_* *`).
    mut_ref: bool = False
    #: True when the binding may be assigned to (`let mut` or a `mut` pattern).
    mutable: bool = False
    #: True when the slot is a C pointer to a scalar borrowed from the caller.
    scalar_ref: bool = False
    #: Generator element C type when this slot holds `pg_gen *`.
    gen_elem: str | None = None
    #: Source function that created this generator, for typed resume/send.
    gen_fn: str | None = None
    #: Source-level type name, kept for diagnostics (`Option`, `Result`, ...).
    type_name: str = ""


@dataclass
class _Capture:
    """One value a closure references from its enclosing scope.

    k1 only classifies the capture; the capture struct, static helper and
    invocation land in M3k-2/3. ``kind`` is ``"by_value"`` for a scalar the
    closure copies in; by-ref captures are classified in M3k-4.
    """

    name: str
    c_name: str
    c_type: str
    kind: str = "by_value"


@dataclass
class _ClosureHelper:
    """One closure lowered to a static callback plus its capture struct.

    The helper takes the captured scalars as leading parameters, then the
    closure's explicit parameters. The fat struct (function pointer + captured
    fields) is what a closure value will carry once invocation lands in
    M3k-3; k2 registers and emits the type and the callback body.
    """

    struct_name: str
    helper_name: str
    captures: list[_Capture]
    param_names: list[str]
    param_types: list[str]
    ret_type: str
    body: A.Closure


@dataclass
class _EnumVariant:
    name: str
    #: C payload types per field; empty means a unit variant.
    payload: list[str] = field(default_factory=list)


@dataclass
class _FnSig:
    c_name: str
    param_types: list[str]
    ret_type: str
    #: True when the function returns a String it allocated and transfers out.
    owned_ret: bool = False
    #: Parameter indexes declared `own`: the callee destroys those Strings.
    owned_params: tuple[int, ...] = ()
    #: True when the function returns a `Vec` it transfers to the caller.
    owned_vec: bool = False
    #: Parameter indexes declared `&Vec<T>`: passed as a borrowed C pointer.
    ptr_params: tuple[int, ...] = ()
    #: Parameter indexes declared `&mut Vec<T>`: non-const C pointer.
    mut_ptr_params: tuple[int, ...] = ()
    #: Parameter indexes declared `&T`/`&mut T` over a scalar: C pointer to T.
    scalar_ref_params: tuple[int, ...] = ()


def _is_self_param(param: A.FnParam) -> bool:
    """True for a `self`, `&self` or `&mut self` receiver."""
    pat = param.pattern
    if isinstance(pat, A.PatRef):
        pat = pat.inner
    return isinstance(pat, A.PatIdent) and pat.name == "self"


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
        if name in {"line", "col", "span", "from_stdlib"}:
            continue
        yield from _walk_ast(getattr(node, name, None))


@dataclass
class CCodeGen:
    """Translate one ``Program`` into a single C translation unit."""

    program: A.Program
    #: Emitted declarations, in source order.
    declarations: list[str] = field(default_factory=list)
    _sigs: dict[str, _FnSig] = field(default_factory=dict)
    #: Source generator function -> its element C type.
    _gen_elem_by_fn: dict[str, str] = field(default_factory=dict)
    #: Key C type -> the ``pg_hashmap_<key>_i64`` struct instantiated for it.
    _maps: dict[str, str] = field(default_factory=dict)
    #: Element C type -> the ``pg_hashset_<elem>`` struct instantiated for it.
    _sets: dict[str, str] = field(default_factory=dict)
    #: Annotation-driven container type for a bare `HashMap::new()` in this `let`.
    _container_hint: str | None = None

    #: Element C type -> the ``pg_vec_<slug>`` struct instantiated for it.
    _vecs: dict[str, str] = field(default_factory=dict)
    _collected: bool = False
    _structs: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    _packed_structs: set[str] = field(default_factory=set)
    #: Union declarations, kept in their own map because their fields overlap.
    _unions: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    _skipped_types: set[str] = field(default_factory=set)
    #: Skipped stdlib helper -> the reason it could not be emitted.
    _skipped_reasons: dict[str, C99UnsupportedError] = field(default_factory=dict)
    _foreign_names: set[str] = field(default_factory=set)
    #: Top-level enums, mapped to their variants in declaration order. A unit
    #: enum renders a plain C ``typedef enum``; an enum with a payload variant
    #: renders a tag enum plus a tagged struct. Payload variants carry one
    #: scalar field only; aggregates and multi-field variants are refused.
    _enums: dict[str, list[_EnumVariant]] = field(default_factory=dict)
    #: ``(vec_type, method)`` pairs whose helper must be emitted after the
    #: Option typedefs, because the helper returns a tagged Option struct.
    _vec_methods: dict[tuple[str, str], str] = field(default_factory=dict)
    #: ``(result_struct, "ok"|"err")`` pairs whose helper returns an Option
    #: struct, emitted after both the Option and Result typedefs exist.
    _result_methods: dict[tuple[str, str], str] = field(default_factory=dict)
    #: ``Option<T>`` instances by payload C type, mapped to their struct name.
    #: Only scalar payloads are registered; the tagged struct stays local.
    _options: dict[str, str] = field(default_factory=dict)
    #: ``Result<T, E>`` instances mapped to their struct name and ``(ok, err)``
    #: C member types. Both sides are scalar; the tagged struct stays local.
    _results: dict[str, tuple[str, str]] = field(default_factory=dict)
    #: Top-level `const` items, in declaration order. They become file-scope
    #: objects so a function body can read them without a parameter.
    _consts: dict[str, _Var] = field(default_factory=dict)
    _const_items: dict[str, A.ConstDecl] = field(default_factory=dict)
    _const_order: list[str] = field(default_factory=list)
    #: Constants already emitted when a constant initialiser is rendered, so a
    #: forward reference is refused here rather than by the C compiler.
    _visible_consts: set[str] = field(default_factory=set)
    _scopes: list[dict[str, _Var]] = field(default_factory=list)
    #: Owned locals introduced in each scope, in declaration order. Parallel
    #: to :attr:`_scopes`; a scope with no heap-owning binding keeps an empty
    #: list. Locals that were moved out are skipped when the scope exits.
    _owned: list[list[_Var]] = field(default_factory=list)
    #: Kind of each scope, parallel to :attr:`_scopes`, so an early exit can
    #: tell how far up the stack it must release owned locals.
    _scope_kinds: list[str] = field(default_factory=list)
    #: Whether a scope's normal-exit drop has been made unreachable by a
    #: ``return``/``break`` that already released its locals. Parallel to
    #: :attr:`_scopes`; ``continue`` does not set this, because the loop body
    #: re-enters on the next iteration and its normal-end drop still matters.
    _terminated: list[bool] = field(default_factory=list)
    #: Analysed captures per closure node, keyed by node id. k1 only records
    #: the classification; the capture struct and helper are emitted in M3k-2.
    _captures: dict[int, list[_Capture]] = field(default_factory=dict)
    #: Per-closure static callbacks and their capture structs, in encounter order.
    _closure_helpers: list[_ClosureHelper] = field(default_factory=list)
    #: Specs keyed by closure node id, so repeated visits reuse one registration.
    _closure_specs: dict[int, _ClosureHelper] = field(default_factory=dict)
    #: Capture struct type name -> spec, to resolve a closure-valued call.
    _closure_by_struct: dict[str, _ClosureHelper] = field(default_factory=dict)
    _clo_counter: int = 0
    #: Name of the top-level function currently being emitted, used to name
    #: closure helpers after their enclosing function.
    _current_fn: str = ""
    #: True while the body of a `Iterator<i64>` function is being emitted.
    _generator: bool = False
    #: C type carried by the generator currently being emitted.
    _generator_elem_ct: str = "long long"
    #: Source function whose body is being emitted as a generator.
    _generator_fn_name: str = ""
    #: C name of the frame pointer inside a generator body.
    _generator_var: str = "g"
    _counter: int = 0
    _lines: list[str] = field(default_factory=list)
    _ret_type: str = "void"
    _current_ret_ty: Any = None
    #: Annotation-driven `Vec` type for an empty `vec![]` in this `let`.
    _vec_hint: str | None = None
    _in_loop: int = 0
    #: Active loops: (user label or None, break label, continue label,
    #: body-scope index). A labelled `break`/`continue` searches this stack
    #: (Tier 2.2).
    _loop_frames: list[dict[str, object]] = field(default_factory=list)
    _label_counter: int = 0
    #: Trait name -> its object-safe method signatures, in declaration order.
    #: Only `&self` methods with no parameters and a scalar result are kept;
    #: anything richer is refused when the definition is read.
    _traits: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    #: Trait name -> concrete structs that implement it, in source order.
    _dyn_targets: dict[str, list[str]] = field(default_factory=dict)
    #: `impl <Trait> for <Struct>` methods, synthesised into ordinary
    #: top-level functions whose first parameter is the receiver by value.
    _method_fns: list[A.FnDecl] = field(default_factory=list)
    #: (struct name, method name) -> synthesised C function name for inherent impls.
    _inherent_methods: dict[tuple[str, str], str] = field(default_factory=dict)
    #: (struct name, method name) -> whether the method takes a `self` receiver.
    _inherent_method_self: dict[tuple[str, str], bool] = field(default_factory=dict)

    # ---- entry -------------------------------------------------------------

    def emit(self) -> str:
        self._reject_thread_layer()
        self._reject_lane_layer()
        # `Vec<i64>` instantiates unconditionally: empty literals resolve to it.
        self._vecs = {VEC_ELEM_C_TYPE: VEC_C_TYPE}
        self._collect_signatures()
        body_lines: list[str] = []
        # An unsupported stdlib function is left out, which can strand its
        # stdlib callers. Re-emit until a pass drops nothing so those callers
        # are left out too. A user function that fails is raised immediately.
        changed = True
        while changed:
            changed = False
            body_lines = []
            for fn in self._method_fns:
                if self._skip_unsupported_fn(fn):
                    continue
                if fn.name not in self._sigs:
                    continue
                try:
                    _emitted = self._emit_fn(fn)
                except C99UnsupportedError as exc:
                    if not fn.from_stdlib:
                        raise
                    self._skipped_reasons.setdefault(fn.name, exc)
                    self._sigs.pop(fn.name, None)
                    changed = True
                    continue
                body_lines.extend(_emitted)
                body_lines.append("")
            for item in self.program.items:
                if isinstance(item, A.FnDecl):
                    if item.body is None:
                        continue
                    if self._skip_unsupported_fn(item):
                        continue
                    if item.name not in self._sigs:
                        continue
                    try:
                        _emitted = self._emit_fn(item)
                    except C99UnsupportedError as exc:
                        if not item.from_stdlib:
                            raise
                        self._skipped_reasons.setdefault(item.name, exc)
                        self._sigs.pop(item.name, None)
                        changed = True
                        continue
                    body_lines.extend(_emitted)
                    body_lines.append("")
                elif isinstance(
                    item,
                    (
                        A.StructDecl,
                        A.UnionDecl,
                        A.ConstDecl,
                        A.EnumDecl,
                        A.TraitDecl,
                        A.ImplBlock,
                        A.TypeAlias,
                    ),
                ):
                    continue
                else:
                    raise C99UnsupportedError(
                        f"item {type(item).__name__} (only `fn`, `struct`, `const`, "
                        "`enum`, `trait` and trait impls)",
                        item.line,
                    )
        for spec in self._closure_helpers:
            body_lines.extend(self._emit_closure_helper(spec))
            body_lines.append("")
        header = [
            "/* generated by the polyglot c99 backend; do not edit */",
            "#ifndef _POSIX_C_SOURCE",
            "#define _POSIX_C_SOURCE 200809L",
            "#endif",
            "#include <stdint.h>",
            "#include <stdlib.h>",
            "#include <string.h>",
            "#include <stdio.h>",
            "#include <math.h>",
            "",
            *_MATH_PRELUDE,
            "",
            *_BOUNDS_PRELUDE,
            "",
            *self._vec_prelude(),
        ]
        for name, fields in self._unions.items():
            members = "; ".join(f"{ctype} {fname}" for fname, ctype in fields)
            header.append(f"typedef union {{ {members}; }} pg_{name};")
            header.append("")
        for name, fields in self._structs.items():
            members = "; ".join(f"{ctype} {fname}" for fname, ctype in fields)
            packed = " __attribute__((packed))" if name in self._packed_structs else ""
            header.append(f"typedef struct{packed} {{ {members}; }} pg_{name};")
            header.append("")
            if self._struct_owns_heap(f"pg_{name}", 0):
                header.extend(self._struct_drop_body(name, fields))
                header.append("")
        header.extend(self._emit_dyn_types())
        header.extend(self._emit_enums())
        # The generator prelude names `pg_option_i64` for `resume`/`send`, so
        # the layout has to exist even when only `yield` is used.
        self._options.setdefault("long long", "pg_option_i64")
        header.extend(self._emit_options())
        header.extend(self._emit_generator_prelude())
        header.extend(self._emit_containers())
        header.extend(self._emit_results())
        header.extend(self._emit_result_methods())
        header.extend(self._emit_vec_methods())
        header.extend(self._emit_closure_structs())
        header.extend(self._emit_drop_primitives())
        header.extend(self._emit_string_helpers())
        header.extend(self._emit_time_helpers())
        header.extend(self._emit_drops())
        header.extend(self._emit_consts())
        protos = [
            f"{'char *' if sig.owned_ret else sig.ret_type} "
            f"{sig.c_name}({self._param_list(sig)});"
            for sig in self._sigs.values()
        ]
        closure_protos = [
            f"static {spec.ret_type} {spec.helper_name}"
            f"({self._closure_arg_list(spec)});"
            for spec in self._closure_helpers
        ]
        return (
            "\n".join(header + protos + closure_protos + [""] + body_lines).rstrip()
            + "\n"
        )

    # ---- signatures --------------------------------------------------------

    def signatures(self) -> list[tuple[str, str, list[str], str]]:
        """Return ``(name, c_name, param_types, ret_type)`` for every function
        that ctypes can express.

        A union or a struct passed by value is a perfectly good C value and
        stays callable from C, but there is no ``ctypes`` type for it, so it is
        left out of the Python binding instead of failing at load time. A
        foreign declaration is left out too: its definition lives in the host.
        """
        self._collect_signatures()
        return [
            (
                name,
                self._sigs[name].c_name,
                list(self._sigs[name].param_types),
                self._sigs[name].ret_type,
            )
            for name in self._sigs
            if name not in self._foreign_names and self._is_bindable(self._sigs[name])
        ]

    def _is_bindable(self, sig: _FnSig) -> bool:
        from backends.c99.compiler import _CTYPES

        return all(c_type in _CTYPES for c_type in [*sig.param_types, sig.ret_type])

    # ---- trait objects -----------------------------------------------------

    def _collect_traits(self) -> None:
        """Read `trait` declarations into their object-safe signature list.

        A C translation unit has no method table of its own. A trait impl
        therefore becomes two artefacts derived from one `FnDecl`: an ordinary
        function per method, taking the receiver by value, and one entry in the
        vtable emitted per trait. Deriving both from the same body is what keeps
        `b.area()` and `Sq__area(s)` from disagreeing.

        Object safety is enforced here rather than discovered later: a method
        with parameters or a non-scalar result has no thunk this emitter can
        build, so it is refused at the definition and named.
        """
        for item in self.program.items:
            if not isinstance(item, A.TraitDecl):
                continue
            if item.generics:
                raise C99UnsupportedError("generic trait", item.line)
            methods: list[tuple[str, str]] = []
            for entry in item.items:
                fn = entry.fn
                if fn is None:
                    raise C99UnsupportedError("associated type in a trait", item.line)
                if fn.body is not None:
                    raise C99UnsupportedError(
                        f"default method `{fn.name}` in a trait (a vtable entry "
                        "needs exactly one concrete body)",
                        fn.line or item.line,
                    )
                if fn.generics or fn.is_async or fn.is_unsafe:
                    raise C99UnsupportedError(
                        f"trait method `{fn.name}` that is generic, async or unsafe",
                        fn.line or item.line,
                    )
                if self._method_extra_params(fn, fn.line):
                    raise C99UnsupportedError(
                        f"trait method `{fn.name}` with parameters", fn.line
                    )
                ret = self._type_of(fn.ret, fn.line) if fn.ret is not None else "void"
                if ret not in C_TYPES.values():
                    raise C99UnsupportedError(
                        f"trait method `{fn.name}` returning `{_type_label(fn.ret)}` "
                        "(only scalar results fit a C vtable entry)",
                        fn.line,
                    )
                self._check_self_receiver(fn, fn.line)
                methods.append((fn.name, ret))
            self._traits[item.name] = methods

    def _collect_impls(self) -> None:
        """Bind `impl Trait for Struct` into synthesised receiver-first functions."""
        for item in self.program.items:
            if not isinstance(item, A.ImplBlock):
                continue
            if item.generics:
                raise C99UnsupportedError("generic impl block", item.line)
            if not isinstance(item.ty, A.TypeName) or item.ty.args:
                raise C99UnsupportedError(
                    "trait impl for a type that is not a plain struct", item.line
                )
            target = item.ty.name
            if item.trait is None:
                if target in self._skipped_types:
                    if not item.from_stdlib:
                        raise C99UnsupportedError(
                            f"trait impl for skipped type `{target}`", item.line
                        )
                    continue
                if target not in self._structs:
                    raise C99UnsupportedError(
                        f"trait impl for unknown struct `{target}`", item.line
                    )
                self._collect_inherent_impl(item, target)
                continue
            if item.generics:
                raise C99UnsupportedError("generic impl block", item.line)
            if not isinstance(item.ty, A.TypeName) or item.ty.args:
                raise C99UnsupportedError(
                    "trait impl for a type that is not a plain struct", item.line
                )
            trait = item.trait.name if isinstance(item.trait, A.TypeName) else None
            if trait is None or trait not in self._traits:
                raise C99UnsupportedError("trait impl of an unknown trait", item.line)
            target = item.ty.name
            if target in self._skipped_types:
                if not item.from_stdlib:
                    raise C99UnsupportedError(
                        f"trait impl for skipped type `{target}`", item.line
                    )
                continue
            if target not in self._structs:
                raise C99UnsupportedError(
                    f"trait impl for unknown struct `{target}`", item.line
                )
            # The boxed object is a malloc'd copy of the receiver. A shallow
            # copy of an owning field would alias one buffer into two drops.
            if self._struct_owns_heap(f"pg_{target}", item.line):
                raise C99UnsupportedError(
                    f"trait impl for `{target}`, which owns a heap field "
                    "(a boxed copy would alias its buffer)",
                    item.line,
                )
            trait_methods = dict(self._traits[trait])
            bodies: list[A.FnDecl] = []
            for entry in item.items:
                if not isinstance(entry, A.FnDecl):
                    raise C99UnsupportedError(
                        "non-function item in a trait impl", entry.line or item.line
                    )
                if entry.name not in trait_methods:
                    raise C99UnsupportedError(
                        f"method `{entry.name}` that `{trait}` does not declare",
                        entry.line or item.line,
                    )
                if self._method_extra_params(entry, entry.line):
                    raise C99UnsupportedError(
                        f"trait impl method `{entry.name}` with parameters",
                        entry.line,
                    )
                self._check_self_receiver(entry, entry.line)
                ret = (
                    self._type_of(entry.ret, entry.line)
                    if entry.ret is not None
                    else "void"
                )
                if ret != trait_methods[entry.name]:
                    raise C99UnsupportedError(
                        f"trait impl method `{entry.name}` returning `{ret}`, "
                        f"but `{trait}` declares "
                        f"`{trait_methods[entry.name]}`",
                        entry.line or item.line,
                    )
                if entry.body is None:
                    raise C99UnsupportedError(
                        f"trait impl method `{entry.name}` without a body",
                        entry.line or item.line,
                    )
                method_fn = A.FnDecl(
                    name=f"{target}__{entry.name}",
                    params=[
                        A.FnParam(
                            pattern=A.PatIdent(name="self", line=entry.line, col=0),
                            ty=A.TypeName(name=target, line=entry.line, col=0),
                            line=entry.line,
                            col=0,
                        )
                    ],
                    ret=entry.ret,
                    body=entry.body,
                    line=entry.line,
                    col=0,
                )
                method_fn.from_stdlib = bool(getattr(entry, "from_stdlib", False)) or bool(
                    getattr(item, "from_stdlib", False)
                )
                bodies.append(method_fn)
            missing = sorted(
                set(trait_methods) - {fn.name.split("__")[-1] for fn in bodies}
            )
            if missing:
                raise C99UnsupportedError(
                    f"`impl {trait} for {target}` missing "
                    + ", ".join(f"`{name}`" for name in missing)
                    + " (a vtable needs one slot per method)",
                    item.line,
                )
            self._method_fns.extend(bodies)
            self._dyn_targets.setdefault(trait, []).append(target)

    def _method_extra_params(self, fn: A.FnDecl, line: int) -> list[A.FnParam] | None:
        """Return the parameters beyond the receiver, or None when there is a receiver."""
        extras: list[A.FnParam] = []
        for param in fn.params:
            if _is_self_param(param):
                continue
            extras.append(param)
        return extras

    def _check_self_receiver(self, fn: A.FnDecl, line: int) -> None:
        """Require `&self`: a by-value copy could not write back, and `&mut` needs a real pointer."""
        receiver = None
        for param in fn.params:
            if _is_self_param(param):
                receiver = param
                break
        if receiver is None:
            raise C99UnsupportedError(
                f"method `{fn.name}` without a `self` receiver", fn.line or line
            )
        borrowed = isinstance(receiver.pattern, A.PatRef)
        if not borrowed:
            raise C99UnsupportedError(
                f"method `{fn.name}` whose receiver is not borrowed", fn.line or line
            )
        if receiver.pattern.mutable:
            raise C99UnsupportedError(
                f"method `{fn.name}` with `&mut self` (a boxed copy carries no "
                "pointer back to the caller's value)",
                fn.line or line,
            )

    def _dyn_type_of(self, ty: A.Type | None, line: int) -> str | None:
        """The C type of `Box<dyn A + B>`, or None when `ty` is something else."""
        if not isinstance(ty, A.TypeName) or ty.name != "Box" or len(ty.args) != 1:
            return None
        inner = ty.args[0]
        if not isinstance(inner, A.TypeDynTrait):
            return None
        traits = tuple(sorted(bound.name for bound in inner.bounds))
        if not traits:
            raise C99UnsupportedError("`dyn` with no bounds", inner.line or line)
        for trait in traits:
            if trait not in self._dyn_targets:
                raise C99UnsupportedError(
                    f"trait object over `{trait}`, which no struct implements", line
                )
        return "pg_dyn_" + "__".join(traits)

    @staticmethod
    def _dyn_traits(dyn_type: str) -> tuple[str, ...]:
        return tuple(dyn_type[len("pg_dyn_") :].split("__"))

    def _dyn_methods(self, traits: tuple[str, ...], line: int) -> list[tuple[str, str]]:
        methods: dict[str, str] = {}
        for trait in traits:
            for name, ret in self._traits[trait]:
                previous = methods.get(name)
                if previous is not None and previous != ret:
                    raise C99UnsupportedError(
                        f"traits in `dyn {' + '.join(traits)}` disagree on "
                        f"`{name}`'s return type",
                        line,
                    )
                methods[name] = ret
        return list(methods.items())

    def _dyn_specs(
        self,
    ) -> list[tuple[tuple[str, ...], list[str], list[tuple[str, str]]]]:
        """Every single trait plus combinations implemented by one struct."""
        target_traits: dict[str, set[str]] = {}
        for trait, targets in self._dyn_targets.items():
            for target in targets:
                target_traits.setdefault(target, set()).add(trait)
        specs: list[tuple[tuple[str, ...], list[str], list[tuple[str, str]]]] = []
        seen: set[tuple[str, ...]] = set()
        for trait in sorted(self._dyn_targets):
            traits = (trait,)
            methods = self._dyn_methods(traits, 0)
            specs.append((traits, list(self._dyn_targets[trait]), methods))
            seen.add(traits)
        for target, traits_set in sorted(target_traits.items()):
            if len(traits_set) < 2:
                continue
            traits = tuple(sorted(traits_set))
            if traits in seen:
                continue
            targets = [
                candidate
                for candidate in sorted(target_traits)
                if all(candidate in self._dyn_targets[trait] for trait in traits)
            ]
            specs.append((traits, targets, self._dyn_methods(traits, 0)))
            seen.add(traits)
        return specs

    def _emit_dyn_types(self) -> list[str]:
        """Render vtables, boxed pairs, constructors and drops."""
        lines: list[str] = []
        for traits, targets, methods in self._dyn_specs():
            key = "__".join(traits)
            dyn = f"pg_dyn_{key}"
            vtable = f"pg_vt_{key}"
            lines.append("typedef struct {")
            for name, ret in methods:
                lines.append(f"    {ret} (*{name})(void *);")
            lines.append(f"}} {vtable};")
            lines.append("")
            lines.append(f"typedef struct {{ void *self; const {vtable} *vt; }} {dyn};")
            lines.append("")
            for target in targets:
                implementing = {
                    trait for trait in traits if target in self._dyn_targets[trait]
                }
                if len(implementing) != len(traits):
                    continue
                for name, ret in methods:
                    lines.append(f"{ret} pg_{target}__{name}(pg_{target});")
                for name, ret in methods:
                    lines.append(
                        f"static {ret} pg_vt_{key}_{target}_{name}(void *__self) {{"
                    )
                    lines.append(
                        f"    return pg_{target}__{name}(*(pg_{target} *)__self);"
                    )
                    lines.append("}")
                entries = ", ".join(
                    f"pg_vt_{key}_{target}_{name}" for name, _ret in methods
                )
                lines.append(
                    f"static const {vtable} pg_vt_{key}_{target} = {{ {entries} }};"
                )
                lines.append("")
                lines.append(f"static {dyn} {dyn}_from_{target}(pg_{target} value) {{")
                lines.append(
                    f"    pg_{target} *owned = (pg_{target} *)malloc(sizeof(pg_{target}));"
                )
                lines.append("    *owned = value;")
                lines.append(f"    {dyn} boxed;")
                lines.append("    boxed.self = owned;")
                lines.append(f"    boxed.vt = &pg_vt_{key}_{target};")
                lines.append("    return boxed;")
                lines.append("}")
                lines.append("")
            lines.append(f"static void __poly_drop_{dyn}({dyn} *value) {{")
            lines.append("    free(value->self);")
            lines.append("    value->self = 0;")
            lines.append("    value->vt = 0;")
            lines.append("}")
            lines.append("")
        return lines

    #: The synchronisation layer runs on the two backends that have a thread
    #: model (Python and native Rust). Naming it up front beats the generic
    #: "unknown enum variant `Condvar::new`" the emitter would otherwise raise.
    _THREAD_LAYER_NAMES: ClassVar[frozenset[str]] = frozenset(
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

    def _reject_lane_layer(self) -> None:
        """Refuse lanes and inline asm before the emitter misreads them.

        The c99 backend has no fixed-length lane struct, so the lane layer is
        named here instead of failing inside `cc`; `asm!` is supported because
        gcc speaks the same AT&T dialect.
        """
        for item in self.program.items:
            for node in _walk_ast(item):
                if isinstance(node, (A.TypeVector, A.TypeMask)):
                    label = "Vector::" if isinstance(node, A.TypeVector) else "Mask::"
                    raise C99UnsupportedError(f"the lane layer (`{label}…`)", node.line)

    def _reject_thread_layer(self) -> None:
        for item in self.program.items:
            for node in _walk_ast(item):
                if not isinstance(node, A.Path) or not node.segments:
                    continue
                head = node.segments[0]
                if head in self._THREAD_LAYER_NAMES or (
                    head == "thread" and len(node.segments) > 1
                ):
                    raise C99UnsupportedError(
                        "the thread and lock layer "
                        f"(`{'::'.join(node.segments)}`): only the python and "
                        "native backends have a thread model",
                        getattr(node, "line", 0),
                    )

    def _collect_signatures(self) -> None:
        if self._collected:
            return
        self._collect_traits()
        for item in self.program.items:
            if isinstance(item, A.StructDecl):
                try:
                    if item.generics:
                        raise C99UnsupportedError("generic struct", item.line)
                    fields = [
                        (fname, self._type_of(fty, item.line))
                        for fname, fty, _pub in item.fields
                    ]
                    if any(self._is_array_type(ct) for _f, ct in fields):
                        raise C99UnsupportedError(
                            f"struct `{item.name}` with an array field", item.line
                        )
                except C99UnsupportedError:
                    if not item.from_stdlib:
                        raise
                    self._skipped_types.add(item.name)
                    continue
                self._structs[item.name] = fields
                _CT_NAME[f"pg_{item.name}"] = item.name
                if any(
                    attr.name == "repr"
                    and "packed"
                    in {part.strip() for part in (attr.args or "").split(",")}
                    for attr in item.attributes
                ):
                    self._packed_structs.add(item.name)
            elif isinstance(item, A.UnionDecl):
                unions: list[tuple[str, str]] = []
                try:
                    for fname, fty, _pub in item.fields:
                        ctype = self._type_of(fty, item.line)
                        if ctype not in _UNION_FIELD_C_TYPES:
                            raise C99UnsupportedError(
                                f"union field `{fname}` of type `{_type_label(fty)}` "
                                "(a union field must be an integer, float or bool)",
                                item.line,
                            )
                        unions.append((fname, ctype))
                except C99UnsupportedError:
                    if not item.from_stdlib:
                        raise
                    self._skipped_types.add(item.name)
                    continue
                self._unions[item.name] = unions
            elif isinstance(item, A.EnumDecl):
                if item.generics:
                    raise C99UnsupportedError("generic enum", item.line)
                if any(
                    attr.name == "repr" and (attr.args or "").strip().lower() == "c"
                    for attr in item.attributes
                ) and any(variant.fields is not None for variant in item.variants):
                    raise C99UnsupportedError(
                        "`#[repr(C)]` enum with a payload (a C enum has only "
                        "unit variants)",
                        item.line,
                    )
                variants: list[_EnumVariant] = []
                for variant in item.variants:
                    if variant.fields is None:
                        variants.append(_EnumVariant(variant.name))
                        continue
                    payload_cts = [
                        self._type_of(field, item.line) for field in variant.fields
                    ]
                    for payload_ct in payload_cts:
                        if self._is_struct_type(payload_ct):
                            raise C99UnsupportedError(
                                "enum payload of an aggregate type", item.line
                            )
                        if len(payload_cts) > 1 and self._is_vec_type(payload_ct):
                            raise C99UnsupportedError(
                                "`Vec` field in a multi-field enum variant",
                                item.line,
                            )
                    variants.append(_EnumVariant(variant.name, payload_cts))
                self._enums[item.name] = variants
                _CT_NAME[f"pg_{item.name}"] = item.name
        self._collect_impls()
        self._collect_consts()
        for item in [*self.program.items, *self._method_fns]:
            if not isinstance(item, A.FnDecl):
                continue
            if self._skip_unsupported_fn(item):
                continue
            try:
                if item.generics:
                    raise C99UnsupportedError("generic function", item.line)
                if item.is_async or item.is_unsafe:
                    raise C99UnsupportedError("async/unsafe function", item.line)
                is_foreign = item.body is None
                if is_foreign:
                    self._foreign_names.add(item.name)
                if is_foreign and item.abi is None:
                    raise C99UnsupportedError("function without a body", item.line)
                params: list[str] = []
                ptr_params: list[int] = []
                mut_ptr: list[int] = []
                scalar_ref: list[int] = []
                for index, param in enumerate(item.params):
                    if isinstance(param.ty, A.TypeRef):
                        inner = self._type_of(param.ty.inner, item.line)
                        if self._is_vec_type(inner):
                            params.append(inner)
                            if param.ty.mutable:
                                mut_ptr.append(index)
                            else:
                                ptr_params.append(index)
                        elif inner in SCALAR_C_TYPES.values() or inner == STRING_C_TYPE:
                            params.append(inner)
                            scalar_ref.append(index)
                            if param.ty.mutable:
                                mut_ptr.append(index)
                            else:
                                ptr_params.append(index)
                        else:
                            raise C99UnsupportedError(
                                "`&` parameter that is not a `Vec` or scalar",
                                item.line,
                            )
                    else:
                        params.append(self._type_of(param.ty, item.line))
                owned_params = tuple(
                    index
                    for index, param in enumerate(item.params)
                    if getattr(param, "is_owned", False)
                )
                for index in owned_params:
                    if params[index] != STRING_C_TYPE:
                        raise C99UnsupportedError(
                            "`own` parameter that is not a String", item.line
                        )
                    params[index] = "char *"
                ret = self._type_of(item.ret, item.line) if item.ret is not None else "void"
                if self._is_array_type(ret):
                    raise C99UnsupportedError("array return value", item.line)
                owned_ret = ret == STRING_C_TYPE and self._returns_allocated_string(item.body)
                owned_vec = self._is_vec_type(ret)
                # A C `typedef enum` is a plain integer: unit enums cross the
                # function boundary like any scalar (Tier 2.4).
                for candidate in params:
                    if self._is_struct_type(candidate) and self._struct_owns_heap(
                        candidate, item.line
                    ):
                        raise C99UnsupportedError(
                            "struct parameter with an owning field", item.line
                        )

                # `#[no_mangle]` and `extern "C"` both mean "this symbol is part of
                # the C ABI": the name is used verbatim so another translation unit
                # can find it (SPEC 8.23.15).
                exports_c = item.abi is not None or any(
                    attr.name == "no_mangle" for attr in item.attributes
                )
                wanted = item.name if exports_c else f"pg_{item.name}"
                upstream = next(
                    (
                        other
                        for other_name, other in self._sigs.items()
                        if other_name != item.name and other.c_name == wanted
                    ),
                    None,
                )
                if upstream is not None:
                    raise C99UnsupportedError(
                        f"symbol `{upstream.c_name}` is claimed twice; "
                        "rename one of the functions",
                        item.line,
                    )
                self._sigs[item.name] = _FnSig(
                    c_name=item.name if exports_c else f"pg_{item.name}",
                    param_types=params,
                    ret_type=ret,
                    owned_ret=owned_ret,
                    owned_vec=owned_vec,
                    owned_params=owned_params,
                    ptr_params=tuple(ptr_params),
                    mut_ptr_params=tuple(mut_ptr),
                    scalar_ref_params=tuple(scalar_ref),
                )
                if (
                    isinstance(item.ret, A.TypeName)
                    and item.ret.name
                    in {
                        "Iterator",
                        "Generator",
                    }
                    and len(item.ret.args) == 1
                ):
                    elem = item.ret.args[0]
                    self._gen_elem_by_fn[item.name] = self._type_of(elem, item.line)
                if item.body is not None and any(
                    isinstance(node, (A.Yield, A.YieldFrom))
                    for node in _walk_ast(item.body)
                ):
                    # `send`/`resume` hand back an `Option` of the element type.
                    self._options.setdefault("long long", "pg_option_i64")
            except C99UnsupportedError as exc:
                if not item.from_stdlib:
                    raise
                self._skipped_reasons.setdefault(item.name, exc)
                continue
        self._collected = True

    def _collect_inherent_impl(self, item: A.ImplBlock, target: str) -> None:
        """Lower an inherent `impl Struct { ... }` into `Struct__method` fns."""
        for entry in item.items:
            if not isinstance(entry, A.FnDecl):
                raise C99UnsupportedError(
                    "non-function item in an impl block", entry.line or item.line
                )
            if entry.generics:
                raise C99UnsupportedError("generic method", entry.line or item.line)
            if entry.is_async or entry.is_unsafe:
                raise C99UnsupportedError("async/unsafe method", entry.line or item.line)
            if entry.body is None:
                raise C99UnsupportedError(
                    "method without a body", entry.line or item.line
                )
            # Determine whether this is an associated function or a method.
            self_param_index = None
            for idx, param in enumerate(entry.params):
                if _is_self_param(param):
                    self_param_index = idx
                    break
            has_self = self_param_index is not None
            if has_self:
                sp = entry.params[self_param_index]
                pat = sp.pattern
                if isinstance(pat, A.PatRef):
                    pat = pat.inner
                mutable = isinstance(sp.pattern, A.PatRef) and getattr(
                    sp.pattern, "mutable", False
                )
                if mutable:
                    if not entry.from_stdlib:
                        raise C99UnsupportedError(
                            f"method `{entry.name}` with `&mut self`", entry.line
                        )
                    self._skipped_reasons.setdefault(
                        entry.name,
                        C99UnsupportedError(
                            f"method `{entry.name}` with `&mut self`", entry.line
                        ),
                    )
                    continue
            # Build new params: replace self with by-value struct.
            new_params = []
            for idx, param in enumerate(entry.params):
                if idx == self_param_index:
                    new_params.append(
                        A.FnParam(
                            pattern=A.PatIdent(
                                name="self", line=param.line, col=param.col
                            ),
                            ty=A.TypeName(
                                name=target, line=param.line, col=param.col
                            ),
                            line=param.line,
                            col=param.col,
                        )
                    )
                else:
                    new_params.append(param)
            method_fn = A.FnDecl(
                name=f"{target}__{entry.name}",
                params=new_params,
                ret=entry.ret,
                body=entry.body,
                line=entry.line,
                col=entry.col,
            )
            method_fn.from_stdlib = bool(getattr(entry, "from_stdlib", False)) or bool(
                getattr(item, "from_stdlib", False)
            )
            self._method_fns.append(method_fn)
            self._inherent_methods[(target, entry.name)] = method_fn.name
            self._inherent_method_self[(target, entry.name)] = has_self

    def _collect_consts(self) -> None:
        """Record top-level `const` items and settle each one's C type.

        An annotated constant takes its annotation. An unannotated one is
        inferred from its value, retrying until no constant can be typed any
        further, so `const B = A` works when `A` is declared first and a cycle
        ends in a refusal rather than in a `const` with no type.
        """
        unresolved: list[A.ConstDecl] = []
        for item in self.program.items:
            if not isinstance(item, A.ConstDecl):
                continue
            if item.is_static and item.is_mut and item.ty is None:
                raise C99UnsupportedError(
                    "`static mut` without a type annotation", item.line
                )
            if item.ty is not None:
                self._register_const(item, self._type_of(item.ty, item.line))
            else:
                unresolved.append(item)
        while unresolved:
            remaining: list[A.ConstDecl] = []
            for item in unresolved:
                c_type = self._infer(item.value)
                if c_type is None:
                    remaining.append(item)
                    continue
                self._register_const(item, c_type)
            if len(remaining) == len(unresolved):
                raise C99UnsupportedError(
                    "`const` without an annotation whose type cannot be inferred",
                    remaining[0].line,
                )
            unresolved = remaining

    def _register_const(self, item: A.ConstDecl, c_type: str) -> None:
        if (
            c_type == "void"
            or self._is_vec_type(c_type)
            or self._is_struct_type(c_type)
        ):
            raise C99UnsupportedError("`const` of an aggregate type", item.line)
        self._consts[item.name] = _Var(c_name=f"pg_const_{item.name}", c_type=c_type)
        self._const_items[item.name] = item
        self._const_order.append(item.name)

    def _is_unit_enum(self, enum_name: str) -> bool:
        variants = self._enums.get(enum_name)
        return variants is not None and all(not v.payload for v in variants)

    def _variant(self, enum_name: str, variant_name: str, line: int) -> _EnumVariant:
        variants = self._enums.get(enum_name)
        if variants is not None:
            for variant in variants:
                if variant.name == variant_name:
                    return variant
        raise C99UnsupportedError(
            f"unknown enum variant `{enum_name}::{variant_name}`", line
        )

    def _emit_enums(self) -> list[str]:
        """Render each enum: a plain tag enum, or a tag enum plus tagged struct."""
        lines: list[str] = []
        for name, variants in self._enums.items():
            constants = ", ".join(f"pg_{name}_{v.name}" for v in variants)
            if self._is_unit_enum(name):
                lines.append(f"typedef enum {{ {constants} }} pg_{name};")
            else:
                lines.append(f"typedef enum {{ {constants} }} pg_{name}_tag;")
                payloads = " ".join(
                    (
                        f"{v.payload[0]} {v.name};"
                        if len(v.payload) == 1
                        else "struct { "
                        + " ".join(
                            f"{ct} f{index};" for index, ct in enumerate(v.payload)
                        )
                        + f" }} {v.name};"
                    )
                    for v in variants
                    if v.payload
                )
                lines.append(
                    f"typedef struct {{ pg_{name}_tag tag; "
                    f"union {{ {payloads} }} payload; }} pg_{name};"
                )
            lines.append("")
        return lines

    def _enum_variant(self, segments: list[str], line: int) -> str:
        if len(segments) != 2:
            raise C99UnsupportedError(
                f"unknown enum variant `{'::'.join(segments)}`", line
            )
        self._variant(segments[0], segments[1], line)
        return f"pg_{segments[0]}_{segments[1]}"

    def _is_enum_type(self, c_type: str) -> bool:
        return (
            c_type.startswith("pg_")
            and not self._is_vec_type(c_type)
            and c_type[3:] in self._enums
        )

    def _tagged_payload_ct(self, ty: A.Type, line: int, label: str) -> str:
        if isinstance(ty, A.TypeName):
            if ty.name in SCALAR_C_TYPES:
                return SCALAR_C_TYPES[ty.name]
            if ty.name == "String":
                return STRING_C_TYPE
            if ty.name in self._enums:
                return f"pg_{ty.name}"
            if ty.name in self._structs:
                return f"pg_{ty.name}"
            if (
                ty.name == "Vec"
                and len(ty.args) == 1
                and isinstance(ty.args[0], A.TypeName)
                and ty.args[0].name in C_TYPES
            ):
                return self._vec_c_type(C_TYPES[ty.args[0].name])
        raise C99UnsupportedError(f"{label} payload `{_type_label(ty)}`", line)

    def _register_option(self, arg_ty: A.Type, line: int) -> str:
        payload_ct = self._tagged_payload_ct(arg_ty, line, "Option")
        struct = f"pg_option_{_CT_NAME[payload_ct]}"
        self._options.setdefault(payload_ct, struct)
        return struct

    def _is_option_type(self, c_type: str) -> bool:
        return c_type in self._options.values()

    def _option_payload_ct(self, struct: str) -> str:
        for payload_ct, name in self._options.items():
            if name == struct:
                return payload_ct
        raise KeyError(struct)

    def _emit_generator_prelude(self) -> list[str]:
        """Stackful `Iterator` runtime built on `ucontext` or Win32 fibers.

        POSIX keeps the generator body on its own guarded stack; Windows uses
        a fiber per generator. Both let the body keep ordinary control flow and
        `yield` swap back to the caller. The element is carried as 64 bits so
        the runtime stays element-agnostic; the typed layer is emitted by the
        generator wrapper.
        """
        lines = [
            "#if !defined(_WIN32) && !defined(__APPLE__) && !defined(_XOPEN_SOURCE)",
            "#define _XOPEN_SOURCE 700",
            "#endif",
            "#include <stdint.h>",
            "#include <stddef.h>",
            "#include <stdlib.h>",
            "#define PG_GEN_STACK_BYTES (512u * 1024u)",
            "static long long pg_gen_f64_bits(double value) {",
            "    long long bits = 0;",
            "    memcpy(&bits, &value, sizeof bits);",
            "    return bits;",
            "}",
            "static double pg_gen_bits_f64(long long bits) {",
            "    double value = 0.0;",
            "    memcpy(&value, &bits, sizeof value);",
            "    return value;",
            "}",
            "#if defined(_WIN32)",
            "#include <windows.h>",
            "typedef struct pg_gen pg_gen;",
            "struct pg_gen {",
            "    void *fiber;",
            "    void *caller;",
            "    void *args;",
            "    int done;",
            "    long long value;",
            "    long long sent;",
            "    void (*start)(pg_gen *g);",
            "};",
            "static void pg_gen_trampoline(void *param) {",
            "    pg_gen *g = (pg_gen *)param;",
            "    g->start(g);",
            "    free(g->args);",
            "    g->args = NULL;",
            "    g->done = 1;",
            "}",
            "static pg_gen *pg_gen_new(void) {",
            "    return (pg_gen *)calloc(1, sizeof(pg_gen));",
            "}",
            "static void pg_gen_dispose(pg_gen *g) {",
            "    if (g == NULL) return;",
            "    if (g->fiber != NULL) DeleteFiber(g->fiber);",
            "    free(g->args);",
            "    free(g);",
            "}",
            "static long long pg_gen_yield(pg_gen *g, long long value) {",
            "    g->value = value;",
            "    SwitchToFiber(g->caller);",
            "    return g->sent;",
            "}",
            "static void pg_gen_set_sent(pg_gen *g, long long value) {",
            "    g->sent = value;",
            "}",
            "static int pg_gen_advance(pg_gen *g, long long *out) {",
            "    if (g == NULL || g->done) return 0;",
            "    g->caller = GetCurrentFiber();",
            "    SwitchToFiber(g->fiber);",
            "    if (g->done) return 0;",
            "    if (out != NULL) *out = g->value;",
            "    return 1;",
            "}",
            "#elif defined(__APPLE__)",
            "#include <pthread.h>",
            "typedef struct pg_gen pg_gen;",
            "struct pg_gen {",
            "    pthread_t thread;",
            "    pthread_mutex_t mutex;",
            "    pthread_cond_t cond;",
            "    void *args;",
            "    void (*start)(pg_gen *g);",
            "    int done;",
            "    int thread_started;",
            "    unsigned long long produced;",
            "    unsigned long long taken;",
            "    unsigned long long resumed;",
            "    long long value;",
            "    long long sent;",
            "};",
            "",
            "static void *pg_gen_thread_entry(void *param) {",
            "    pg_gen *g = (pg_gen *)param;",
            "    void *args;",
            "    g->start(g);",
            "    // The frame's arguments belong to whoever takes them first: the",
            "    // thread that just finished, or `pg_gen_dispose` after the join.",
            "    pthread_mutex_lock(&g->mutex);",
            "    args = g->args;",
            "    g->args = NULL;",
            "    g->done = 1;",
            "    pthread_cond_broadcast(&g->cond);",
            "    pthread_mutex_unlock(&g->mutex);",
            "    free(args);",
            "    return NULL;",
            "}",
            "",
            "static pg_gen *pg_gen_new(void) {",
            "    pg_gen *g = (pg_gen *)calloc(1, sizeof(pg_gen));",
            "    if (g == NULL) return NULL;",
            "    if (pthread_mutex_init(&g->mutex, NULL) != 0) { free(g); return NULL; }",
            "    if (pthread_cond_init(&g->cond, NULL) != 0) {",
            "        pthread_mutex_destroy(&g->mutex);",
            "        free(g);",
            "        return NULL;",
            "    }",
            "    return g;",
            "}",
            "",
            "static void pg_gen_dispose(pg_gen *g) {",
            "    if (g == NULL) return;",
            "    pthread_mutex_lock(&g->mutex);",
            "    g->done = 1;",
            "    pthread_cond_broadcast(&g->cond);",
            "    pthread_mutex_unlock(&g->mutex);",
            "    if (g->thread_started) pthread_join(g->thread, NULL);",
            "    pthread_cond_destroy(&g->cond);",
            "    pthread_mutex_destroy(&g->mutex);",
            "    free(g->args);",
            "    free(g);",
            "}",
            "",
            "// Three counters, never a flag. `produced` is how many values the",
            "// body has yielded, `taken` how many the caller has read, `resumed`",
            "// how many resumes the caller has staged (each carries one `sent`).",
            "//",
            "// The body must not run past a `yield` on its own: a `pthread` body",
            "// keeps running as soon as its value is taken, and `let got = yield",
            "// x;` would then read a `sent` that the caller has not written yet —",
            "// a `send(7)` would arrive one step late. A `yield` is the value of",
            "// the *next* resume, so it returns only once that resume exists:",
            "// `resumed > produced`, not `>=`, because the resume that took this",
            "// value is the one that already happened. That is the suspension",
            "// `swapcontext` gives the ucontext path for free.",
            "static long long pg_gen_yield(pg_gen *g, long long value) {",
            "    long long sent;",
            "    pthread_mutex_lock(&g->mutex);",
            "    if (g->done) {",
            "        free(g->args);",
            "        g->args = NULL;",
            "        pthread_mutex_unlock(&g->mutex);",
            "        pthread_exit(NULL);",
            "        return 0;",
            "    }",
            "    g->value = value;",
            "    g->produced += 1;",
            "    pthread_cond_broadcast(&g->cond);",
            "    while (!(g->taken == g->produced && g->resumed > g->produced) && !g->done)",
            "        pthread_cond_wait(&g->cond, &g->mutex);",
            "    if (g->done) {",
            "        free(g->args);",
            "        g->args = NULL;",
            "        pthread_mutex_unlock(&g->mutex);",
            "        pthread_exit(NULL);",
            "        return 0;",
            "    }",
            "    sent = g->sent;",
            "    pthread_mutex_unlock(&g->mutex);",
            "    return sent;",
            "}",
            "",
            "static void pg_gen_set_sent(pg_gen *g, long long value) {",
            "    pthread_mutex_lock(&g->mutex);",
            "    g->sent = value;",
            "    g->resumed += 1;",
            "    pthread_cond_broadcast(&g->cond);",
            "    pthread_mutex_unlock(&g->mutex);",
            "}",
            "",
            "static int pg_gen_advance(pg_gen *g, long long *out) {",
            "    if (g == NULL) return 0;",
            "    pthread_mutex_lock(&g->mutex);",
            "    while (g->taken == g->produced && !g->done)",
            "        pthread_cond_wait(&g->cond, &g->mutex);",
            "    if (g->taken == g->produced) {",
            "        pthread_mutex_unlock(&g->mutex);",
            "        return 0;",
            "    }",
            "    if (out != NULL) *out = g->value;",
            "    g->taken += 1;",
            "    pthread_cond_broadcast(&g->cond);",
            "    pthread_mutex_unlock(&g->mutex);",
            "    return 1;",
            "}",
            "#else",
            "#include <ucontext.h>",
            "#include <unistd.h>",
            "#include <sys/mman.h>",
            "#if defined(MAP_ANONYMOUS)",
            "#define PG_GEN_MAP_FLAGS MAP_ANONYMOUS",
            "#elif defined(MAP_ANON)",
            "#define PG_GEN_MAP_FLAGS MAP_ANON",
            "#endif",
            "typedef struct pg_gen {",
            "    ucontext_t ctx;",
            "    ucontext_t caller;",
            "    char *stack;",
            "    char *stack_base;",
            "    size_t stack_bytes;",
            "    int stack_mmap;",
            "    void *args;",
            "    int done;",
            "    long long value;",
            "    long long sent;",
            "} pg_gen;",
            "",
            "static pg_gen *pg_gen_new(void) {",
            "    pg_gen *g = (pg_gen *)calloc(1, sizeof(pg_gen));",
            "    long page = 4096;",
            "    if (g == NULL) return NULL;",
            "#if defined(MAP_ANONYMOUS) || defined(MAP_ANON)",
            "    page = sysconf(_SC_PAGESIZE);",
            "    if (page <= 0) page = 4096;",
            "    g->stack_bytes = PG_GEN_STACK_BYTES + (size_t)page;",
            "    g->stack_base = (char *)mmap(NULL, g->stack_bytes,",
            "        PROT_READ | PROT_WRITE, MAP_PRIVATE | PG_GEN_MAP_FLAGS, -1, 0);",
            "    if (g->stack_base != MAP_FAILED) {",
            "        if (mprotect(g->stack_base, (size_t)page, PROT_NONE) == 0) {",
            "            g->stack = g->stack_base + page;",
            "            g->stack_mmap = 1;",
            "        } else {",
            "            munmap(g->stack_base, g->stack_bytes);",
            "            g->stack_base = NULL;",
            "        }",
            "    } else {",
            "        g->stack_base = NULL;",
            "    }",
            "#endif",
            "    if (g->stack == NULL) {",
            "        g->stack = (char *)malloc(PG_GEN_STACK_BYTES);",
            "        g->stack_bytes = PG_GEN_STACK_BYTES;",
            "        g->stack_mmap = 0;",
            "    }",
            "    if (g->stack == NULL) { free(g); return NULL; }",
            "    return g;",
            "}",
            "",
            "static void pg_gen_dispose(pg_gen *g) {",
            "    if (g == NULL) return;",
            "    if (g->stack_mmap && g->stack_base != NULL)",
            "        munmap(g->stack_base, g->stack_bytes);",
            "    else",
            "        free(g->stack);",
            "    free(g->args);",
            "    free(g);",
            "}",
            "",
            "static long long pg_gen_yield(pg_gen *g, long long value) {",
            "    g->value = value;",
            "    if (swapcontext(&g->ctx, &g->caller) != 0) {",
            "        g->done = 1;",
            "        return 0;",
            "    }",
            "    return g->sent;",
            "}",
            "",
            "static void pg_gen_set_sent(pg_gen *g, long long value) {",
            "    g->sent = value;",
            "}",
            "",
            "static int pg_gen_advance(pg_gen *g, long long *out) {",
            "    if (g == NULL || g->done) return 0;",
            "    if (swapcontext(&g->caller, &g->ctx) != 0) {",
            "        g->done = 1;",
            "        return 0;",
            "    }",
            "    if (g->done) return 0;",
            "    if (out != NULL) *out = g->value;",
            "    return 1;",
            "}",
            "#endif",
            "",
            "static int pg_gen_next(pg_gen *g, long long *out) {",
            "    if (g == NULL) return 0;",
            "    pg_gen_set_sent(g, 0);",
            "    return pg_gen_advance(g, out);",
            "}",
            "",
            "static int pg_gen_send(pg_gen *g, long long value, long long *out) {",
            "    if (g == NULL) return 0;",
            "    pg_gen_set_sent(g, value);",
            "    return pg_gen_advance(g, out);",
            "}",
            "",
            "static int pg_gen_yield_from(pg_gen *outer, pg_gen *inner) {",
            "    long long slot = 0;",
            "    if (!pg_gen_next(inner, &slot)) return 0;",
            "    while (!outer->done) {",
            "        long long sent = pg_gen_yield(outer, slot);",
            "        if (!pg_gen_send(inner, sent, &slot)) return 1;",
            "    }",
            "    return 0;",
            "}",
            "",
            "static pg_option_i64 pg_gen_resume(pg_gen *g) {",
            "    long long value = 0;",
            "    if (pg_gen_next(g, &value))",
            "        return (pg_option_i64){ pg_option_i64_some, { value } };",
            "    return (pg_option_i64){ pg_option_i64_none, { 0 } };",
            "}",
            "",
            "static pg_option_i64 pg_gen_send_step(pg_gen *g, long long value) {",
            "    long long out = 0;",
            "    if (pg_gen_send(g, value, &out))",
            "        return (pg_option_i64){ pg_option_i64_some, { out } };",
            "    return (pg_option_i64){ pg_option_i64_none, { 0 } };",
            "}",
            "",
        ]
        return lines

    def _emit_options(self) -> list[str]:
        lines: list[str] = []
        for payload_ct, struct in self._options.items():
            lines.append(
                f"typedef enum {{ {struct}_some, {struct}_none }} {struct}_tag;"
            )
            lines.append(
                f"typedef struct {{ {struct}_tag tag; union {{ {payload_ct} some; }} payload; }} "
                f"{struct};"
            )
            lines.append("")
            lines.extend(
                [
                    f"static inline {struct} {struct}_take({struct} *o) {{",
                    f"    {struct} old = *o;",
                    f"    *o = ({struct}){{ {struct}_none, {{ 0 }} }};",
                    "    return old;",
                    "}",
                    "",
                    f"static inline {payload_ct} {struct}_unwrap_or("
                    f"{struct} o, {payload_ct} d) {{",
                    f"    return o.tag == {struct}_some ? o.payload.some : d;",
                    "}",
                    "",
                ]
            )
        return lines

    def _register_result(self, ok_ty: A.Type, err_ty: A.Type, line: int) -> str:
        ok_ct = self._tagged_payload_ct(ok_ty, line, "Result ok")
        err_ct = self._tagged_payload_ct(err_ty, line, "Result err")
        struct = f"pg_result_{_CT_NAME[ok_ct]}_{_CT_NAME[err_ct]}"
        self._results.setdefault(struct, (ok_ct, err_ct))
        return struct

    def _register_tuple_cts(self, cts: list, line: int) -> str:
        parts = []
        for ct in cts:
            token = None
            for k, v in _CT_NAME.items():
                if k == ct:
                    token = v
                    break
            if token is None:
                token = ct.replace(" ", "").replace("*", "p").replace("pg_", "")
            parts.append(token)
        name = "tuple_" + "_".join(parts)
        if name not in self._structs:
            self._structs[name] = [(f"f{i}", ct) for i, ct in enumerate(cts)]
            _CT_NAME[f"pg_{name}"] = name
        return f"pg_{name}"

    def _register_tuple(self, elems: list, line: int) -> str:
        cts = [self._type_of(e, line) for e in elems]
        return self._register_tuple_cts(cts, line)

    def _is_result_type(self, c_type: str) -> bool:
        return c_type in self._results

    def _result_member_cts(self, struct: str) -> tuple[str, str]:
        return self._results[struct]

    def _result_struct_for(self, ct: str, side: str, line: int) -> str:
        matches = [
            struct
            for struct, (ok_ct, err_ct) in self._results.items()
            if (ok_ct if side == "ok" else err_ct) == ct
        ]
        if len(matches) != 1:
            # Try to disambiguate using the current function's return type.
            ret = getattr(self, "_current_ret_ty", None)
            if isinstance(ret, A.TypeName) and ret.name == "Result" and len(ret.args) == 2:
                try:
                    want_ok = self._type_of(ret.args[0], line)
                    want_err = self._type_of(ret.args[1], line)
                except C99UnsupportedError:
                    want_ok = want_err = None
                for struct, (ok_ct, err_ct) in self._results.items():
                    if side == "ok" and ok_ct == ct and ok_ct == want_ok and err_ct == want_err:
                        return struct
                    if side == "err" and err_ct == ct and ok_ct == want_ok and err_ct == want_err:
                        return struct
            if len(matches) == 0:
                raise C99UnsupportedError(
                    "annotate the Result constructor with its `Result<ok, err>` type",
                    line,
                )
            # Fall back to first match when multiple (best effort).
            return matches[0]
        return matches[0]

    def _emit_results(self) -> list[str]:
        lines: list[str] = []
        for struct, (ok_ct, err_ct) in self._results.items():
            lines.append(f"typedef enum {{ {struct}_ok, {struct}_err }} {struct}_tag;")
            lines.append(
                f"typedef struct {{ {struct}_tag tag; union {{ {ok_ct} ok; {err_ct} err; }} "
                f"payload; }} {struct};"
            )
            lines.append(
                f"static inline {ok_ct} {struct}_unwrap_or({struct} r, {ok_ct} d) {{"
            )
            lines.append(f"    return r.tag == {struct}_ok ? r.payload.ok : d;")
            lines.append("}")
            lines.append("")
        return lines

    @staticmethod
    def _emit_string_helpers() -> list[str]:
        """Predicates over borrowed `String` values."""
        return [
            "static inline int pg_string_starts_with(const char *s, const char *p) {",
            "    return strncmp(s, p, strlen(p)) == 0;",
            "}",
            "",
            "static inline int pg_string_ends_with(const char *s, const char *p) {",
            "    size_t n = strlen(s), m = strlen(p);",
            "    return m <= n && strcmp(s + (n - m), p) == 0;",
            "}",
            "",
            "static inline int pg_string_contains(const char *s, const char *p) {",
            "    return strstr(s, p) != 0;",
            "}",
            "",
            "static inline long long pg_string_index_of(const char *s, const char *p) {",
            "    const char *hit = strstr(s, p);",
            "    return hit ? (long long)(hit - s) : -1;",
            "}",
            "",
            "static inline long long pg_string_last_index_of(const char *s, const char *p) {",
            "    long long n = (long long)strlen(s), m = (long long)strlen(p), best = -1;",
            "    if (m == 0) return n;",
            "    for (long long i = 0; i + m <= n; i++) {",
            "        if (memcmp(s + i, p, (size_t)m) == 0) best = i;",
            "    }",
            "    return best;",
            "}",
            "",
        ]

    @staticmethod
    def _emit_drop_primitives() -> list[str]:
        """Per-type drop primitives, emitted before any tagged-union drop."""
        return [
            # A Polyglot String is a borrowed static literal in this slice; it
            # owns no heap, so the primitive is a deliberate no-op.
            "static inline void __poly_drop_String(const char **v) { (void)v; }",
            "static inline void __poly_drop_owned_String(char **v) { free(*v); *v = 0; }",
            "static inline char *pg_string_concat(const char *a, const char *b) {",
            "    size_t la = strlen(a), lb = strlen(b);",
            "    char *out = malloc(la + lb + 1);",
            "    memcpy(out, a, la);",
            "    memcpy(out + la, b, lb + 1);",
            "    return out;",
            "}",
            "",
        ]

    def _node_allocates_string(self, node) -> bool:
        """True when ``node`` evaluates to a heap-owned String."""
        import compiler.core.ast_nodes as A

        if node is None:
            return False
        if (
            isinstance(node, A.Binary)
            and node.op == "+"
            and not (
                isinstance(node.left, A.LitStr)
                and isinstance(node.right, A.LitStr)
            )
        ):
            return True
        if isinstance(node, A.MacroCall) and node.path == "format":
            return True
        if isinstance(node, A.Call) and isinstance(node.func, A.Ident):
            sig = self._sigs.get(node.func.name)
            if sig is not None and getattr(sig, "owned_ret", False):
                return True
        return False

    def _returns_allocated_string(self, body) -> bool:
        import compiler.core.ast_nodes as A

        if body is None:
            return False
        # Track locals bound to an allocating expression, so a function that
        # returns such a local is treated as owning its result.
        owned_locals: set[str] = set()
        for stmt in body.stmts:
            if isinstance(stmt, A.LetStmt) and stmt.pattern is not None and getattr(
                stmt.pattern, "name", None
            ) and self._node_allocates_string(stmt.value):
                owned_locals.add(stmt.pattern.name)
        if body.tail is not None:
            if self._node_allocates_string(body.tail):
                return True
            if isinstance(body.tail, A.Ident) and body.tail.name in owned_locals:
                return True
        for stmt in body.stmts:
            if isinstance(stmt, A.Return):
                if self._node_allocates_string(stmt.value):
                    return True
                if isinstance(stmt.value, A.Ident) and stmt.value.name in owned_locals:
                    return True
        return False

    def _owns_heap_ct(self, ct: str) -> bool:
        if ct.startswith(("pg_hashmap_", "pg_hashset_")):
            return True
        """True when a value of ``ct`` owns a heap resource a drop releases.

        A borrowed ``String`` is a no-op and owns nothing here; scalars and
        pure-scalar tagged unions own nothing either.
        """
        if self._is_vec_type(ct):
            return True
        slug = _DROP_SLUG.get(ct)
        if slug is not None:
            return slug != "String"

        def releases(payload_ct: str) -> bool:
            member_slug = _DROP_SLUG.get(payload_ct)
            return member_slug is not None and member_slug != "String"

        if ct in self._options.values():
            return releases(self._option_payload_ct(ct))
        if ct in self._results:
            ok_ct, err_ct = self._results[ct]
            return releases(ok_ct) or releases(err_ct)
        if ct.startswith("pg_") and ct[3:] in self._enums:
            return any(
                v.payload and any(releases(ct) for ct in v.payload)
                for v in self._enums[ct[3:]]
            )
        return False

    def _drop_fn_name(self, ct: str) -> str | None:
        if ct.startswith(("pg_hashmap_", "pg_hashset_")):
            return f"__poly_drop_{ct[3:]}"
        """Name of the generated drop primitive for ``ct``, or ``None``."""
        if ct.startswith("pg_gen") and ct.rstrip().endswith("*"):
            return "pg_gen_dispose"
        if ct.startswith("pg_dyn_"):
            return f"__poly_drop_{ct}"
        if self._is_vec_type(ct):
            return f"__poly_drop_{ct[3:]}"
        slug = _DROP_SLUG.get(ct)
        if slug is not None:
            return None if slug == "String" else f"__poly_drop_{slug}"
        if (
            ct in self._options.values()
            or ct in self._results
            or (ct.startswith("pg_") and ct[3:] in self._enums)
        ):
            return f"__poly_drop_{ct}" if self._owns_heap_ct(ct) else None
        if ct.startswith("pg_") and ct[3:] in self._structs:
            return f"__poly_drop_{ct[3:]}" if self._struct_owns_heap(ct, 0) else None
        return None

    def _drop_call(self, var: _Var) -> str | None:
        """One drop statement for ``var`` at scope exit, or ``None`` to skip."""
        if var.moved:
            return None
        if var.c_type.startswith("pg_gen") and var.c_type.rstrip().endswith("*"):
            return f"pg_gen_dispose({var.c_name}); {var.c_name} = NULL;"
        if var.owned_string:
            return f"__poly_drop_owned_String(&{var.c_name});"
        if var.owned_vec:
            return f"{self._drop_fn_name(var.c_type)}(&{var.c_name});"
        fn = self._drop_fn_name(var.c_type)
        return None if fn is None else f"{fn}(&{var.c_name});"

    def _push_scope(self, kind: str) -> None:
        self._scopes.append({})
        self._owned.append([])
        self._scope_kinds.append(kind)
        self._terminated.append(False)

    def _pop_scope(self) -> None:
        self._scopes.pop()
        self._owned.pop()
        self._scope_kinds.pop()
        self._terminated.pop()

    def _drops_in_scope(self, index: int, indent: str) -> list[str]:
        """Release the owned locals of one scope, newest first."""
        if self._terminated[index]:
            return []
        lines: list[str] = []
        for var in reversed(self._owned[index]):
            call = self._drop_call(var)
            if call is not None:
                lines.append(f"{indent}{call}")
        return lines

    def _mark_terminated(self, upto: int) -> None:
        """Flag scopes ``upto..top`` as exited, so their normal-exit drops skip.

        Used after a ``return``/``break`` has already released those locals;
        the trailing drop at the normal exit of those scopes is unreachable.
        """
        for index in range(len(self._scopes) - 1, upto - 1, -1):
            self._terminated[index] = True

    def _drop_scope(self, indent: str) -> list[str]:
        """Release the owned locals of the current scope, newest first."""
        return self._drops_in_scope(len(self._scopes) - 1, indent)

    def _drops_from(self, upto: int, indent: str) -> list[str]:
        """Drop owned locals from the innermost scope down to ``upto`` inclusive.

        Scopes are released inner-to-outer, mirroring C++/Rust RAII order.
        """
        lines: list[str] = []
        for index in range(len(self._scopes) - 1, upto - 1, -1):
            lines.extend(self._drops_in_scope(index, indent))
        return lines

    def _innermost_loop_body(self) -> int:
        """Stack index of the innermost loop-body scope, or ``-1``."""
        for index in range(len(self._scope_kinds) - 1, -1, -1):
            if self._scope_kinds[index] == "loop_body":
                return index
        return -1

    def _refuse_owned_reassign(self, target: A.Expr, line: int) -> None:
        if not isinstance(target, A.Ident):
            return
        for scope in reversed(self._scopes):
            if target.name in scope:
                var = scope[target.name]
                if not var.moved and self._drop_fn_name(var.c_type) is not None:
                    raise C99UnsupportedError("reassignment of an owned value", line)
                return

    def _emit_result_methods(self) -> list[str]:
        """`Result::ok`/`err` helpers, emitted after the Result typedefs."""
        lines: list[str] = []
        for (struct, side), opt in sorted(self._result_methods.items()):
            member = "ok" if side == "ok" else "err"
            lines.extend(
                [
                    f"static inline {opt} {struct}_as_{side}(const {struct} *r) {{",
                    f"    if (r->tag == {struct}_{side})",
                    f"        return ({opt}){{ {opt}_some, "
                    f"{{ .some = r->payload.{member} }} }};",
                    f"    return ({opt}){{ {opt}_none, {{ 0 }} }};",
                    "}",
                    "",
                ]
            )
        return lines

    def _emit_vec_methods(self) -> list[str]:
        """`pop`/`first`/`last` helpers, emitted after the Option typedefs."""
        lines: list[str] = []
        for (vec_type, method), opt in sorted(self._vec_methods.items()):
            elem_ct = next(ct for ct, name in self._vecs.items() if name == vec_type)
            if method == "pop":
                lines.extend(
                    [
                        f"static inline {opt} {vec_type}_pop({vec_type} *v) {{",
                        f"    if (v->len == 0) "
                        f"return ({opt}){{ {opt}_none, {{ 0 }} }};",
                        f"    {elem_ct} x = v->data[--v->len];",
                        f"    return ({opt}){{ {opt}_some, {{ .some = x }} }};",
                        "}",
                        "",
                    ]
                )
            elif method == "get":
                lines.extend(
                    [
                        f"static inline {opt} {vec_type}_get"
                        f"(const {vec_type} *v, long long i) {{",
                        f"    if (i < 0LL || (unsigned long long)i >= "
                        f"(unsigned long long)v->len) "
                        f"return ({opt}){{ {opt}_none, {{ 0 }} }};",
                        f"    return ({opt}){{ {opt}_some, {{ .some = v->data[i] }} }};",
                        "}",
                        "",
                    ]
                )
            else:
                index = "v->data[0]" if method == "first" else "v->data[v->len - 1]"
                lines.extend(
                    [
                        f"static inline {opt} {vec_type}_{method}"
                        f"(const {vec_type} *v) {{",
                        f"    if (v->len == 0) "
                        f"return ({opt}){{ {opt}_none, {{ 0 }} }};",
                        f"    return ({opt}){{ {opt}_some, {{ .some = {index} }} }};",
                        "}",
                        "",
                    ]
                )
        return lines

    def _struct_drop_body(self, name: str, fields: list[tuple[str, str]]) -> list[str]:
        """One ``__poly_drop_<Name>`` per struct that owns a buffer.

        The value owns its fields, so releasing them in field order is the
        whole job; a borrowed `String` field needs no call and is skipped.
        """
        lines = [f"static inline void __poly_drop_{name}(pg_{name} *v) {{"]
        released = False
        for fname, ctype in fields:
            fn = self._drop_fn_name(ctype)
            if fn is None:
                continue
            lines.append(f"    {fn}(&v->{fname});")
            released = True
        if not released:
            lines.append("    (void)v;")
        lines.append("}")
        return lines

    @staticmethod
    def _emit_time_helpers() -> list[str]:
        return [
            "#ifndef _POSIX_C_SOURCE",
            "#define _POSIX_C_SOURCE 200809L",
            "#endif",
            "#include <time.h>",
            "",
            "static long long __time_now_ms(void) {",
            "    struct timespec ts;",
            "    clock_gettime(CLOCK_REALTIME, &ts);",
            "    return (long long)ts.tv_sec * 1000LL + ts.tv_nsec / 1000000LL;",
            "}",
            "",
            "static long long __time_now_ns(void) {",
            "    struct timespec ts;",
            "    clock_gettime(CLOCK_REALTIME, &ts);",
            "    return (long long)ts.tv_sec * 1000000000LL + ts.tv_nsec;",
            "}",
            "",
            "static long long __time_monotonic_ns(void) {",
            "    struct timespec ts;",
            "    clock_gettime(CLOCK_MONOTONIC, &ts);",
            "    return (long long)ts.tv_sec * 1000000000LL + ts.tv_nsec;",
            "}",
            "",
            "static long long __time_monotonic_ms(void) {",
            "    return __time_monotonic_ns() / 1000000LL;",
            "}",
            "",
            "static void __time_sleep_ms(long long millis) {",
            "    if (millis > 0) {",
            "        struct timespec ts;",
            "        ts.tv_sec = millis / 1000;",
            "        ts.tv_nsec = (millis % 1000) * 1000000LL;",
            "        nanosleep(&ts, 0);",
            "    }",
            "}",
            "",
        ]

    def _emit_drops(self) -> list[str]:
        """Render one ``__poly_drop_<struct>`` per tagged union with a heap member.

        The drop switches on the tag and releases only the active variant's
        member; scalar members need no call. This slice generates the drop
        functions but does not yet insert calls at scope exits (2d-2).
        """
        drops: list[tuple[str, list[tuple[str, str, str]]]] = []
        for name, variants in self._enums.items():
            struct = f"pg_{name}"
            arms = [
                (
                    f"pg_{name}_{variant.name}",
                    (
                        variant.name
                        if len(variant.payload) == 1
                        else f"{variant.name}.f{index}"
                    ),
                    ct,
                )
                for variant in variants
                if variant.payload
                for index, ct in enumerate(variant.payload)
            ]
            drops.append((struct, arms))
        for payload_ct, struct in self._options.items():
            drops.append((struct, [(f"{struct}_some", "some", payload_ct)]))
        for struct, (ok_ct, err_ct) in self._results.items():
            drops.append(
                (
                    struct,
                    [
                        (f"{struct}_ok", "ok", ok_ct),
                        (f"{struct}_err", "err", err_ct),
                    ],
                )
            )

        lines: list[str] = []
        for struct, arms in drops:
            calls: list[str] = []
            for tag, member, ct in arms:
                slug = _DROP_SLUG.get(ct)
                if slug is None:
                    continue
                calls.append(
                    f"    if (v->tag == {tag}) {{ "
                    f"__poly_drop_{slug}(&v->payload.{member}); }}"
                )
            if not calls:
                continue
            lines.append(f"static inline void __poly_drop_{struct}({struct} *v) {{")
            lines.extend(calls)
            lines.append("}")
            lines.append("")
        return lines

    def _emit_consts(self) -> list[str]:
        """Render every constant as a file-scope object, in declaration order."""
        lines: list[str] = []
        for name in self._const_order:
            item = self._const_items[name]
            var = self._consts[name]
            text, value_type = self._const_expr(item.value)
            if value_type == STRING_C_TYPE != var.c_type:
                raise C99UnsupportedError(
                    f"`const` `{name}` declares `{var.c_type}` but holds a String",
                    item.line,
                )
            # A pointer type already carries `const` on the pointee; adding
            # another before it would be a duplicate qualifier. A mutable
            # static is the one file-scope object that stays writable.
            if item.is_static and item.is_mut:
                storage = "static"
            else:
                storage = "static" if var.c_type == STRING_C_TYPE else "static const"
            lines.append(f"{storage} {var.c_type} {var.c_name} = {text};")
            self._visible_consts.add(name)
            lines.append("")
        return lines

    @staticmethod
    def _raw_suffix(node: A.Expr) -> str | None:
        """The width suffix the source wrote after a literal, if any."""
        raw = getattr(node, "raw", "") or ""
        for suffix in (
            "i128",
            "u128",
            "isize",
            "usize",
            "i16",
            "i32",
            "i64",
            "i8",
            "u16",
            "u32",
            "u64",
            "u8",
        ):
            if raw.endswith(suffix):
                return suffix
        return None

    def _int_literal(self, node: A.LitInt) -> tuple[str, str]:
        suffix = self._raw_suffix(node)
        if suffix in {"i128", "u128"}:
            raise C99UnsupportedError("128-bit integer literal", node.line)
        ctype = C_TYPES.get(suffix or "", C_TYPES["i64"])
        literal_suffix = _INT_LITERAL_SUFFIX.get(ctype, "LL")
        return f"{node.value}{literal_suffix}", ctype

    def _float_literal(self, node: A.LitFloat) -> tuple[str, str]:
        text = repr(float(node.value))
        if "." not in text and "e" not in text:
            text += ".0"
        if self._raw_suffix(node) == "f32":
            return text + "F", C_TYPES["f32"]
        return text, C_TYPES["f64"]

    def _const_expr(self, node: A.Expr) -> tuple[str, str]:
        """Render a constant initialiser, or refuse what C cannot initialise.

        Only forms C accepts in a static initialiser pass: literals, previously
        declared constants, parentheses, `-`/`!`, arithmetic/comparison operators
        and casts. A call, a `Vec`, a struct literal or a String operation would
        need a run-time initialiser, which this emitter does not build.
        """
        if isinstance(node, A.LitInt):
            return self._int_literal(node)
        if isinstance(node, A.LitFloat):
            return self._float_literal(node)
        if isinstance(node, A.LitBool):
            return ("1" if node.value else "0"), C_TYPES["bool"]
        if isinstance(node, A.LitStr):
            return _c_string_literal(node.value), STRING_C_TYPE
        if isinstance(node, A.Ident):
            if node.name in self._visible_consts:
                var = self._consts[node.name]
                return var.c_name, var.c_type
            if node.name in self._consts:
                raise C99UnsupportedError(
                    f"`const` `{node.name}` referenced before its declaration",
                    node.line,
                )
            raise C99UnsupportedError(
                f"`const` value reads `{node.name}`, which is not a constant",
                node.line,
            )
        if isinstance(node, A.Paren):
            text, c_type = self._const_expr(node.inner)
            return f"({text})", c_type
        if isinstance(node, A.Unary):
            if node.op in ("-", "!"):
                text, c_type = self._const_expr(node.operand)
                if c_type == STRING_C_TYPE:
                    raise C99UnsupportedError(
                        f"`const` value applies `{node.op}` to a String", node.line
                    )
                result = C_TYPES["bool"] if node.op == "!" else c_type
                return f"({node.op}{text})", result
            raise C99UnsupportedError(
                f"`const` value uses unary operator `{node.op}`", node.line
            )
        if isinstance(node, A.Binary):
            c_op = BINARY_OPS.get(node.op)
            if c_op is None:
                raise C99UnsupportedError(
                    f"`const` value uses operator `{node.op}`", node.line
                )
            left_text, left_type = self._const_expr(node.left)
            right_text, right_type = self._const_expr(node.right)
            if STRING_C_TYPE in (left_type, right_type):
                raise C99UnsupportedError(
                    f"`const` value uses `{node.op}` on a String", node.line
                )
            result = C_TYPES["bool"] if node.op in COMPARISON_OPS else left_type
            return f"({left_text} {c_op} {right_text})", result
        if isinstance(node, A.Cast):
            text, _source = self._const_expr(node.expr)
            target = self._type_of(node.ty, node.line)
            return f"(({target})({text}))", target
        raise C99UnsupportedError(
            f"`const` value {type(node).__name__} (not a compile-time expression)",
            getattr(node, "line", 0),
        )

    @staticmethod
    @staticmethod
    def _is_vec_new(value: Any) -> bool:
        """True for a `Vec::new()`/`Vec::with_capacity(..)` call."""
        return (
            isinstance(value, A.Call)
            and isinstance(value.func, A.Path)
            and value.func.segments[:1] == ["Vec"]
            and value.func.segments[-1] in {"new", "with_capacity"}
        )

    @staticmethod
    def _is_vec_type(c_type: str | None) -> bool:
        return bool(c_type) and c_type.startswith("pg_vec_")

    @classmethod
    def _is_struct_type(cls, c_type: str) -> bool:
        return c_type.startswith("pg_") and not cls._is_vec_type(c_type)

    # ---- hash containers ---------------------------------------------------

    #: Key C type -> the slug used in a ``pg_hashmap_<key>_i64`` name.
    _KEY_SLUGS: ClassVar[dict[str, str]] = {
        "long long": "i64",
        "const char *": "String",
    }

    def _container_c_type(self, ty: A.TypeName, line: int) -> str:
        """Register the C struct behind one ``HashMap``/``HashSet`` instantiation."""
        if ty.name in {"HashMap", "Map"}:
            if len(ty.args) != 2:
                raise C99UnsupportedError("`HashMap` needs two type arguments", line)
            key_ct = self._type_of(ty.args[0], line)
            value_ct = self._type_of(ty.args[1], line)
            if value_ct != C_TYPES["i64"]:
                raise C99UnsupportedError(
                    "`HashMap` with a value type other than i64", line
                )
            return self._hashmap_c_type(key_ct)
        elem_ct = self._type_of(ty.args[0], line) if len(ty.args) == 1 else None
        if elem_ct is None:
            raise C99UnsupportedError("`HashSet` needs one type argument", line)
        return self._hashset_c_type(elem_ct)

    def _hashmap_c_type(self, key_ct: str) -> str:
        slug = self._KEY_SLUGS.get(key_ct)
        if slug is None:
            raise C99UnsupportedError(
                f"`HashMap` keyed by C type {key_ct} (keys are i64 or String)",
                0,
            )
        name = f"pg_hashmap_{slug}_i64"
        self._maps.setdefault(key_ct, name)
        self._options.setdefault(C_TYPES["i64"], "pg_option_i64")
        return name

    def _hashset_c_type(self, elem_ct: str) -> str:
        slug = self._KEY_SLUGS.get(elem_ct)
        if slug is None:
            raise C99UnsupportedError(
                f"`HashSet` of C type {elem_ct} (elements are i64 or String)", 0
            )
        name = f"pg_hashset_{slug}"
        self._sets.setdefault(elem_ct, name)
        return name

    def _container_of(self, c_type: str | None) -> tuple[str, str, str] | None:
        """``(kind, name, key_ct)`` for a container C type, else ``None``."""
        if not c_type:
            return None
        for key_ct, name in self._maps.items():
            if name == c_type:
                return ("map", name, key_ct)
        for key_ct, name in self._sets.items():
            if name == c_type:
                return ("set", name, key_ct)
        return None

    def _emit_containers(self) -> list[str]:
        """Structs and helpers for every registered ``HashMap``/``HashSet``."""
        if not self._maps and not self._sets:
            return []
        lines = [
            "static inline void _container_copy_string(const char **dst, "
            "const char *src) {",
            "    size_t n = strlen(src) + 1;",
            "    char *copy = (char *)malloc(n);",
            "    memcpy(copy, src, n);",
            "    *dst = copy;",
            "}",
            "",
        ]
        for key_ct, name in sorted(self._maps.items(), key=lambda kv: kv[1]):
            lines.extend(self._map_block(key_ct, name))
        for key_ct, name in sorted(self._sets.items(), key=lambda kv: kv[1]):
            lines.extend(self._set_block(key_ct, name))
        return lines

    def _map_block(self, key_ct: str, name: str) -> list[str]:
        is_str = key_ct == STRING_C_TYPE
        param = "const char *" if is_str else "long long"
        eq = "strcmp(m->slots[j].key, key) == 0" if is_str else "m->slots[j].key == key"
        dup = (
            "_container_copy_string(&m->slots[j].key, key);"
            if is_str
            else "m->slots[j].key = key;"
        )
        free_key = "free((void *)m->slots[i].key);" if is_str else ""
        free_on_remove = (
            "free((void *)m->slots[j].key); m->slots[j].key = 0;"
            if is_str
            else "(void)0;"
        )
        hash = (
            [
                f"static inline unsigned long long {name}_hash({param} key) {{",
                "    unsigned long long h = 1469598103934665603ULL;",
                "    for (const unsigned char *p = (const unsigned char *)key; *p; p++) {",
                "        h ^= (unsigned long long)*p;",
                "        h *= 1099511628211ULL;",
                "    }",
                "    return h;",
                "}",
            ]
            if is_str
            else [
                f"static inline unsigned long long {name}_hash({param} key) {{",
                "    unsigned long long h = (unsigned long long)key;",
                "    h ^= h >> 33; h *= 0xff51afd7ed558ccdULL; h ^= h >> 33;",
                "    return h;",
                "}",
            ]
        )
        return [
            f"typedef struct {{ {param} key; long long value; unsigned char state; }} "
            f"{name}_slot;",
            f"typedef struct {{ {name}_slot *slots; long long cap; long long len; "
            f"long long used; }} {name};",
            "",
            *hash,
            "",
            f"static inline long long {name}_probe({name} *m, {param} key, "
            "int for_insert);",
            "",
            f"static inline void {name}_grow({name} *m, long long want) {{",
            "    long long ncap = m->cap ? m->cap : 8;",
            "    while (ncap < want * 2) ncap *= 2;",
            f"    {name}_slot *old = m->slots;",
            "    long long oldcap = m->cap;",
            f"    m->slots = ({name}_slot *)calloc((size_t)ncap, sizeof({name}_slot));",
            "    m->cap = ncap;",
            "    m->used = 0;",
            "    for (long long i = 0; i < oldcap; i++) {",
            "        if (old[i].state != 1) continue;",
            f"        long long j = {name}_probe(m, old[i].key, 1);",
            "        m->slots[j] = old[i];",
            "        m->slots[j].state = 1;",
            "        m->used++;",
            "    }",
            "    free(old);",
            "}",
            "",
            f"static inline long long {name}_probe({name} *m, {param} key, "
            "int for_insert) {",
            "    if (m->cap == 0) return -1;",
            f"    unsigned long long h = {name}_hash(key);",
            "    long long mask = m->cap - 1;",
            "    long long start = (long long)(h & (unsigned long long)mask);",
            "    long long spare = -1;",
            "    for (long long step = 0; step < m->cap; step++) {",
            "        long long j = (start + step) & mask;",
            "        if (m->slots[j].state == 0) {",
            "            return for_insert && spare >= 0 ? spare : (for_insert ? j : -1);",
            "        }",
            "        if (m->slots[j].state == 2) {",
            "            if (spare < 0) spare = j;",
            "            continue;",
            "        }",
            f"        if ({eq}) return j;",
            "    }",
            "    return for_insert ? spare : -1;",
            "}",
            "",
            f"static inline long long {name}_len(const {name} *m) {{ return m->len; }}",
            f"static inline int {name}_is_empty(const {name} *m) "
            "{ return m->len == 0; }",
            "",
            f"static inline int {name}_contains_key(const {name} *m, {param} key) {{",
            f"    long long j = {name}_probe(({name} *)m, key, 0);",
            "    return j >= 0;",
            "}",
            "",
            f"static inline pg_option_i64 {name}_get(const {name} *m, {param} key) {{",
            f"    long long j = {name}_probe(({name} *)m, key, 0);",
            "    if (j < 0) {",
            "        return (pg_option_i64){ .tag = pg_option_i64_none, "
            ".payload = { .some = 0 } };",
            "    }",
            "    return (pg_option_i64){ .tag = pg_option_i64_some, "
            ".payload = { .some = m->slots[j].value } };",
            "}",
            "",
            f"static inline pg_option_i64 {name}_insert({name} *m, {param} key, "
            "long long value) {",
            "    if (m->cap == 0 || (m->used + 1) * 4 >= m->cap * 3) {",
            f"        {name}_grow(m, m->len + 1);",
            "    }",
            f"    long long j = {name}_probe(m, key, 1);",
            "    if (j >= 0 && m->slots[j].state == 1) {",
            "        long long old = m->slots[j].value;",
            "        m->slots[j].value = value;",
            "        return (pg_option_i64){ .tag = pg_option_i64_some, "
            ".payload = { .some = old } };",
            "    }",
            "    if (m->slots[j].state == 0) m->used++;",
            f"    {dup}",
            "    m->slots[j].value = value;",
            "    m->slots[j].state = 1;",
            "    m->len++;",
            "    return (pg_option_i64){ .tag = pg_option_i64_none, "
            ".payload = { .some = 0 } };",
            "}",
            "",
            f"static inline pg_option_i64 {name}_remove({name} *m, {param} key) {{",
            f"    long long j = {name}_probe(m, key, 0);",
            "    if (j < 0) {",
            "        return (pg_option_i64){ .tag = pg_option_i64_none, "
            ".payload = { .some = 0 } };",
            "    }",
            "    long long old = m->slots[j].value;",
            f"    {free_on_remove}",
            "    m->slots[j].state = 2;",
            "    m->len--;",
            "    return (pg_option_i64){ .tag = pg_option_i64_some, "
            ".payload = { .some = old } };",
            "}",
            "",
            f"static void __poly_drop_{name[3:]}({name} *m) {{",
            "    for (long long i = 0; i < m->cap; i++) {",
            "        if (m->slots[i].state != 1) continue;",
            f"        {free_key}",
            "    }",
            "    free(m->slots);",
            "    m->slots = 0;",
            "    m->cap = 0;",
            "    m->len = 0;",
            "    m->used = 0;",
            "}",
            "",
        ]

    def _set_block(self, elem_ct: str, name: str) -> list[str]:
        is_str = elem_ct == STRING_C_TYPE
        param = "const char *" if is_str else "long long"
        eq = (
            "strcmp(m->slots[j].value, value) == 0"
            if is_str
            else "m->slots[j].value == value"
        )
        copy = (
            "_container_copy_string(&m->slots[j].value, value);"
            if is_str
            else "m->slots[j].value = value;"
        )
        free_elem = "free((void *)m->slots[i].value);" if is_str else ""
        return [
            f"typedef struct {{ {param} value; unsigned char state; }} {name}_slot;",
            f"typedef struct {{ {name}_slot *slots; long long cap; long long len; "
            f"long long used; }} {name};",
            "",
            f"static inline unsigned long long {name}_hash({param} value) {{",
            "    unsigned long long h = (unsigned long long)value;",
            "    h ^= h >> 33; h *= 0xff51afd7ed558ccdULL; h ^= h >> 33;",
            "    return h;",
            "}",
            "",
            f"static inline long long {name}_probe({name} *m, {param} value, "
            "int for_insert);",
            "",
            f"static inline void {name}_grow({name} *m, long long want) {{",
            "    long long ncap = m->cap ? m->cap : 8;",
            "    while (ncap < want * 2) ncap *= 2;",
            f"    {name}_slot *old = m->slots;",
            "    long long oldcap = m->cap;",
            f"    m->slots = ({name}_slot *)calloc((size_t)ncap, sizeof({name}_slot));",
            "    m->cap = ncap;",
            "    m->used = 0;",
            "    for (long long i = 0; i < oldcap; i++) {",
            "        if (old[i].state != 1) continue;",
            f"        long long j = {name}_probe(m, old[i].value, 1);",
            "        m->slots[j] = old[i];",
            "        m->slots[j].state = 1;",
            "        m->used++;",
            "    }",
            "    free(old);",
            "}",
            "",
            f"static inline long long {name}_probe({name} *m, {param} value, "
            "int for_insert) {",
            "    if (m->cap == 0) return -1;",
            f"    unsigned long long h = {name}_hash(value);",
            "    long long mask = m->cap - 1;",
            "    long long start = (long long)(h & (unsigned long long)mask);",
            "    long long spare = -1;",
            "    for (long long step = 0; step < m->cap; step++) {",
            "        long long j = (start + step) & mask;",
            "        if (m->slots[j].state == 0) {",
            "            return for_insert && spare >= 0 ? spare : (for_insert ? j : -1);",
            "        }",
            "        if (m->slots[j].state == 2) {",
            "            if (spare < 0) spare = j;",
            "            continue;",
            "        }",
            f"        if ({eq}) return j;",
            "    }",
            "    return for_insert ? spare : -1;",
            "}",
            "",
            f"static inline long long {name}_len(const {name} *m) {{ return m->len; }}",
            f"static inline int {name}_is_empty(const {name} *m) "
            "{ return m->len == 0; }",
            "",
            f"static inline int {name}_contains(const {name} *m, {param} value) {{",
            f"    long long j = {name}_probe(({name} *)m, value, 0);",
            "    return j >= 0;",
            "}",
            "",
            f"static inline int {name}_insert({name} *m, {param} value) {{",
            "    if (m->cap == 0 || (m->used + 1) * 4 >= m->cap * 3) {",
            f"        {name}_grow(m, m->len + 1);",
            "    }",
            f"    long long j = {name}_probe(m, value, 1);",
            "    if (j >= 0 && m->slots[j].state == 1) return 0;",
            "    if (m->slots[j].state == 0) m->used++;",
            f"    {copy}",
            "    m->slots[j].state = 1;",
            "    m->len++;",
            "    return 1;",
            "}",
            "",
            f"static inline int {name}_remove({name} *m, {param} value) {{",
            f"    long long j = {name}_probe(m, value, 0);",
            "    if (j < 0) return 0;",
            "    m->slots[j].state = 2;",
            "    m->len--;",
            "    return 1;",
            "}",
            "",
            f"static void __poly_drop_{name[3:]}({name} *m) {{",
            "    for (long long i = 0; i < m->cap; i++) {",
            "        if (m->slots[i].state != 1) continue;",
            f"        {free_elem}",
            "    }",
            "    free(m->slots);",
            "    m->slots = 0;",
            "    m->cap = 0;",
            "    m->len = 0;",
            "    m->used = 0;",
            "}",
            "",
        ]

    def _vec_c_type(self, elem_ct: str) -> str:
        """Name the ``pg_vec_<slug>`` instantiation for one element type."""
        slug = VEC_ELEM_SLUGS.get(elem_ct)
        if slug is None:
            raise C99UnsupportedError(f"`Vec` of C type {elem_ct}", 0)
        name = f"pg_vec_{slug}"
        _CT_NAME[name] = f"vec_{slug}"
        self._vecs[elem_ct] = name
        return name

    def _vec_prelude(self) -> list[str]:
        """Struct, ``from`` and ``push`` for every instantiated ``Vec``."""
        lines: list[str] = []
        for elem_ct, name in sorted(self._vecs.items(), key=lambda kv: kv[1]):
            arr_const = "" if elem_ct.startswith("const ") else "const "
            lines.extend(
                [
                    f"typedef struct {{ {elem_ct} *data; long long len; "
                    f"long long cap; }} {name};",
                    "",
                    f"static inline {name} {name}_from({arr_const}{elem_ct} *arr, "
                    "long long n) {",
                    f"    {name} v;",
                    "    v.len = n;",
                    "    v.cap = n;",
                    f"    v.data = n ? ({elem_ct} *)malloc((size_t)n * "
                    f"sizeof({elem_ct})) : 0;",
                    "    for (long long i = 0; i < n; i++) v.data[i] = arr[i];",
                    "    return v;",
                    "}",
                    "",
                    f"static inline long long {name}_index(const {name} v, "
                    "long long i) {",
                    "    if (i < 0) i += v.len;",
                    "    if (i < 0 || i >= v.len) {",
                    '        fprintf(stderr, "index out of bounds: len=%lld '
                    'index=%lld\\n", v.len, i);',
                    "        exit(1);",
                    "    }",
                    "    return i;",
                    "}",
                    "",
                    f"static inline void {name}_push({name} *v, {elem_ct} x) {{",
                    "    if (v->len == v->cap) {",
                    "        long long ncap = v->cap ? v->cap * 2 : 4;",
                    f"        v->data = ({elem_ct} *)realloc(",
                    f"            v->data, (size_t)ncap * sizeof({elem_ct}));",
                    "        v->cap = ncap;",
                    "    }",
                    "    v->data[v->len++] = x;",
                    "}",
                    "",
                    (
                        "static inline int "
                        f"{name}_contains(const {name} *v, {elem_ct} x) {{"
                    ),
                    (
                        "    for (long long i = 0; i < v->len; i++) "
                        "if (strcmp(v->data[i], x) == 0) return 1;"
                        if elem_ct.startswith("const char")
                        else "    for (long long i = 0; i < v->len; i++) "
                        "if (v->data[i] == x) return 1;"
                    ),
                    "    return 0;",
                    "}",
                    "",
                    f"static inline void {name}_swap({name} *v, long long i, "
                    "long long j) {",
                    "    if (i < 0LL || (unsigned long long)i >= "
                    "(unsigned long long)v->len || j < 0LL || "
                    "(unsigned long long)j >= (unsigned long long)v->len) "
                    "abort();",
                    f"    {elem_ct} t = v->data[i];",
                    "    v->data[i] = v->data[j];",
                    "    v->data[j] = t;",
                    "}",
                    "",
                    f"static inline void {name}_insert({name} *v, long long i, "
                    f"{elem_ct} x) {{",
                    "    if (i < 0LL || (unsigned long long)i > "
                    "(unsigned long long)v->len) abort();",
                    "    if (v->len == v->cap) {",
                    "        long long ncap = v->cap ? v->cap * 2 : 4;",
                    f"        v->data = ({elem_ct} *)realloc(",
                    f"            v->data, (size_t)ncap * sizeof({elem_ct}));",
                    "        v->cap = ncap;",
                    "    }",
                    "    memmove(&v->data[i + 1], &v->data[i], "
                    f"(size_t)(v->len - i) * sizeof({elem_ct}));",
                    "    v->data[i] = x;",
                    "    v->len++;",
                    "}",
                    "",
                    f"static inline {elem_ct} {name}_remove({name} *v, long long i) {{",
                    "    if (i < 0LL || (unsigned long long)i >= "
                    "(unsigned long long)v->len) abort();",
                    f"    {elem_ct} x = v->data[i];",
                    "    memmove(&v->data[i], &v->data[i + 1], "
                    f"(size_t)(v->len - i - 1) * sizeof({elem_ct}));",
                    "    v->len--;",
                    "    return x;",
                    "}",
                    "",
                    f"static inline void {name}_reverse({name} *v) {{",
                    "    for (long long i = 0, j = v->len - 1; i < j; i++, j--) {",
                    f"        {elem_ct} t = v->data[i];",
                    "        v->data[i] = v->data[j];",
                    "        v->data[j] = t;",
                    "    }",
                    "}",
                    "",
                    f"static inline void {name}_rotate_left({name} *v, long long n) {{",
                    "    if (n < 0LL || (unsigned long long)n > "
                    "(unsigned long long)v->len) abort();",
                    "    if (n == 0LL || n == v->len) return;",
                    f"    {elem_ct} *tmp = ({elem_ct} *)malloc("
                    f"(size_t)n * sizeof({elem_ct}));",
                    f"    memmove(tmp, v->data, (size_t)n * sizeof({elem_ct}));",
                    "    memmove(v->data, v->data + n, "
                    f"(size_t)(v->len - n) * sizeof({elem_ct}));",
                    "    memmove(v->data + (v->len - n), tmp, "
                    f"(size_t)n * sizeof({elem_ct}));",
                    "    free(tmp);",
                    "}",
                    "",
                    f"static inline void {name}_rotate_right({name} *v, "
                    "long long n) {",
                    "    if (n < 0LL || (unsigned long long)n > "
                    "(unsigned long long)v->len) abort();",
                    "    if (n == 0LL || n == v->len) return;",
                    f"    {name}_rotate_left(v, v->len - n);",
                    "}",
                    "",
                    f"static inline void {name}_sort({name} *v) {{",
                    "    for (long long i = 1; i < v->len; i++) {",
                    f"        {elem_ct} x = v->data[i];",
                    "        long long j = i - 1;",
                    (
                        "        while (j >= 0 && strcmp(v->data[j], x) > 0) {"
                        if elem_ct.startswith("const char")
                        else "        while (j >= 0 && v->data[j] > x) {"
                    ),
                    "            v->data[j + 1] = v->data[j];",
                    "            j--;",
                    "        }",
                    "        v->data[j + 1] = x;",
                    "    }",
                    "}",
                    "",
                    f"static inline void __poly_drop_{name[3:]}({name} *v) {{",
                    "    free(v->data);",
                    "    v->data = 0;",
                    "    v->len = 0;",
                    "    v->cap = 0;",
                    "}",
                    "",
                ]
            )
        return lines

    @staticmethod
    def _param_list(sig: _FnSig) -> str:
        if not sig.param_types:
            return "void"
        return ", ".join(
            f"const {type_} *a{index}"
            if index in sig.ptr_params
            else f"{type_} *a{index}"
            if index in sig.mut_ptr_params
            else (
                CCodeGen._decl(type_, f"a{index}")
                if CCodeGen._is_array_type(type_)
                else type_.replace("(*)", f"(*a{index})")
                if "(*)" in type_
                else f"{type_} a{index}"
            )
            for index, type_ in enumerate(sig.param_types)
        )

    @staticmethod
    def _is_array_type(c_type: str | None) -> bool:
        return bool(c_type) and "[" in c_type and "]" in c_type

    @staticmethod
    def _array_element_type(c_type: str) -> str:
        return c_type.split("[", 1)[0]

    @staticmethod
    def _array_length_of(c_type: str) -> int:
        return int(c_type.split("[", 1)[1].rstrip("]"))

    def _array_length(self, ty: A.TypeArray, line: int) -> int:
        size = ty.size
        if not isinstance(size, A.LitInt) or size.value <= 0:
            raise C99UnsupportedError(
                "array length must be a positive integer literal", line
            )
        return size.value

    def _type_of(self, ty: A.Type | None, line: int) -> str:
        """Map a Polyglot type onto a C type, or refuse."""
        if ty is None:
            return "void"
        dyn_type = self._dyn_type_of(ty, line)
        if dyn_type is not None:
            return dyn_type
        if isinstance(ty, A.TypeUnit):
            return "void"
        if isinstance(ty, A.TypeTuple):
            return self._register_tuple(ty.elems, ty.line or line)
        if isinstance(ty, A.TypeArray):
            base = self._type_of(ty.inner, line)
            if "[" in base or base == "void":
                raise C99UnsupportedError("array element type", line)
            return f"{base}[{self._array_length(ty, line)}]"
        if isinstance(ty, A.TypeFn):
            params = [self._type_of(p, line) for p in ty.params]
            ret = self._type_of(ty.ret, line) if ty.ret is not None else "void"
            if ret == "void" or any(p == "void" for p in params):
                raise C99UnsupportedError(
                    "function pointer over an unsupported type", line
                )
            return f"{ret} (*)({', '.join(params) if params else 'void'})"
        if isinstance(ty, A.TypeName):
            if ty.name in self._skipped_types:
                raise C99UnsupportedError(
                    f"skipped type `{ty.name}`", line
                )
            if ty.name in self._unions:
                return f"pg_{ty.name}"
            if ty.name in self._structs:
                return f"pg_{ty.name}"
            if ty.name in self._enums:
                return f"pg_{ty.name}"
            if ty.name in {"Iterator", "Generator"}:
                if len(ty.args) != 1 or not isinstance(ty.args[0], A.TypeName):
                    rendered = (
                        f"{ty.name}<{', '.join(_type_label(a) for a in ty.args)}>"
                    )
                    raise C99UnsupportedError(
                        f"generator element type `{rendered}`",
                        ty.line or line,
                    )
                elem_name = ty.args[0].name
                if elem_name not in {"i64", "f64", "bool", "String"}:
                    rendered = (
                        f"{ty.name}<{', '.join(_type_label(a) for a in ty.args)}>"
                    )
                    raise C99UnsupportedError(
                        f"generator element type `{rendered}` "
                        "(only i64, f64, bool and String scalars travel through "
                        "the suspended frame)",
                        ty.line or line,
                    )
                self._register_option(ty.args[0], ty.line or line)
                return "pg_gen *"
            if ty.name == "Option":
                if len(ty.args) != 1:
                    raise C99UnsupportedError(
                        f"type `Option<{', '.join(_type_label(a) for a in ty.args)}>`",
                        ty.line or line,
                    )
                return self._register_option(ty.args[0], ty.line or line)
            if ty.name == "Result":
                if len(ty.args) != 2:
                    raise C99UnsupportedError(
                        f"type `Result<{', '.join(_type_label(a) for a in ty.args)}>`",
                        ty.line or line,
                    )
                return self._register_result(ty.args[0], ty.args[1], ty.line or line)
            if not ty.args and ty.name in C_TYPES:
                return C_TYPES[ty.name]
            if ty.name in {"HashMap", "Map", "HashSet", "Set"}:
                return self._container_c_type(ty, ty.line or line)
            if ty.name == "Vec":
                if (
                    len(ty.args) == 1
                    and isinstance(ty.args[0], A.TypeName)
                    and ty.args[0].name in C_TYPES
                ):
                    return self._vec_c_type(C_TYPES[ty.args[0].name])
                rendered = f"Vec<{', '.join(_type_label(arg) for arg in ty.args)}>"
                raise C99UnsupportedError(f"type `{rendered}`", ty.line or line)
            rendered = ty.name
            if ty.args:
                rendered = (
                    f"{ty.name}<{', '.join(_type_label(arg) for arg in ty.args)}>"
                )
            raise C99UnsupportedError(f"type `{rendered}`", ty.line or line)
        raise C99UnsupportedError(f"type {type(ty).__name__}", ty.line or line)

    # ---- functions ---------------------------------------------------------

    @staticmethod
    def _fn_uses_i128(fn: A.FnDecl) -> bool:
        """Whether *fn* mentions a 128-bit integer type the C99 lane cannot spell."""
        for node in _walk_ast(fn):
            if isinstance(node, A.LitInt):
                raw = getattr(node, "raw", "") or ""
                if raw.endswith("i128") or raw.endswith("u128"):
                    return True
            if isinstance(node, A.TypeName):
                if node.name in {"i128", "u128"}:
                    return True
            if isinstance(node, A.Cast):
                target = getattr(node, "ty", None)
                if isinstance(target, A.TypeName) and target.name in {"i128", "u128"}:
                    return True
                if isinstance(target, A.Type) and "i128" in str(target):
                    return True
        return False

    def _unsupported_type_node(self, fn: A.FnDecl) -> A.Node | None:
        """First type node in *fn* that the c99 emitter cannot represent."""
        for node in _walk_ast(fn):
            if isinstance(node, A.TypeName):
                if node.name in self._skipped_types:
                    return node
                if node.name in {"i128", "u128", "char"}:
                    return node
                if node.name == "Vec" and node.args:
                    arg = node.args[0]
                    if isinstance(arg, A.TypeName) and (
                        arg.name not in C_TYPES
                        or C_TYPES[arg.name] not in VEC_ELEM_SLUGS
                    ):
                        return node
            elif isinstance(node, A.TypeUnit):
                return node
        # A reference to a user aggregate is also outside the lane.
        for node in _walk_ast(fn):
            if isinstance(node, A.TypeRef) and isinstance(node.inner, A.TypeName):
                if (
                    node.inner.name in self._structs
                    or node.inner.name in self._unions
                    or node.inner.name in self._enums
                ):
                    return node.inner
        return None

    @staticmethod
    def _unsupported_type_reason(node: A.Node) -> str:
        if isinstance(node, A.TypeName):
            label = _type_label(node)
            if node.name == "Vec" or node.name in {"i128", "u128", "char"}:
                return f"type `{label}`"
            return f"skipped type `{label}`"
        if isinstance(node, A.TypeTuple):
            return "tuple type"
        if isinstance(node, A.TypeUnit):
            return "unit type"
        return f"type {type(node).__name__}"

    def _fn_uses_skipped_type(self, fn: A.FnDecl) -> bool:
        """Whether *fn* mentions a struct/union type that was skipped."""
        return self._unsupported_type_node(fn) is not None

    def _skip_unsupported_fn(self, fn: A.FnDecl) -> bool:
        """Skip an unsupported stdlib helper and remember why."""
        if not fn.from_stdlib:
            return False
        reason: C99UnsupportedError | None = None
        if self._fn_uses_i128(fn):
            reason = C99UnsupportedError("128-bit integer type", fn.line)
        else:
            node = self._unsupported_type_node(fn)
            if node is not None:
                reason = C99UnsupportedError(
                    self._unsupported_type_reason(node), node.line or fn.line
                )
        if reason is None:
            return False
        self._skipped_reasons.setdefault(fn.name, reason)
        return True

    def _emit_fn(self, fn: A.FnDecl) -> list[str]:
        if any(isinstance(node, (A.Yield, A.YieldFrom)) for node in _walk_ast(fn.body)):
            return self._emit_generator_fn(fn)
        sig = self._sigs[fn.name]
        self._current_fn = fn.name
        self._ret_type = "char *" if sig.owned_ret else sig.ret_type
        self._current_ret_ty = fn.ret
        self._scopes = [{}]
        self._owned = [[]]
        self._scope_kinds = ["param"]
        self._terminated = [False]
        self._counter = 0
        for index, param in enumerate(fn.params):
            pattern = param.pattern
            if not isinstance(pattern, A.PatIdent):
                raise C99UnsupportedError(
                    "destructuring parameter", param.line or fn.line
                )
            var = _Var(
                c_name=f"a{index}",
                c_type=sig.param_types[index],
                owned_string=index in sig.owned_params,
                borrowed_ref=index in sig.ptr_params,
                mut_ref=index in sig.mut_ptr_params,
                scalar_ref=index in sig.scalar_ref_params,
            )
            self._scopes[0][pattern.name] = var
            if var.owned_string:
                self._owned[0].append(var)
        assert fn.body is not None
        lines = [
            f"{'char *' if sig.owned_ret else sig.ret_type} "
            f"{sig.c_name}({self._param_list(sig)}) {{",
        ]
        allowed_concat = getattr(self, "_allow_concat", False)
        self._allow_concat = sig.owned_ret
        try:
            lines.extend(
                self._emit_block(
                    fn.body, indent="    ", as_void_tail=False, drops_to_params=True
                )
            )
            if not self._terminated[0]:
                lines.extend(self._drops_in_scope(0, "    "))
        finally:
            self._allow_concat = allowed_concat
        lines.append("}")
        return lines

    @staticmethod
    def _gen_bits_expr(value: str, elem_ct: str) -> str:
        """Pack a generator element into the 64-bit frame slot."""
        if elem_ct in {"char *", "const char *"}:
            return f"(long long)(intptr_t)({value})"
        if elem_ct == "double":
            return f"pg_gen_f64_bits({value})"
        if elem_ct == "int":
            return f"(long long)({value})"
        return value

    @staticmethod
    def _gen_value_expr(bits: str, elem_ct: str) -> str:
        """Unpack a 64-bit frame slot into the element C type."""
        if elem_ct in {"char *", "const char *"}:
            return f"(char *)(intptr_t)({bits})"
        if elem_ct == "double":
            return f"pg_gen_bits_f64({bits})"
        if elem_ct == "int":
            return f"((int)({bits}))"
        return bits

    def _gen_elem_for(self, iter_expr: A.Expr) -> str:
        """Resolve the element C type of a `for ... in` generator expression."""
        if isinstance(iter_expr, A.Call) and isinstance(iter_expr.func, A.Ident):
            elem = self._gen_elem_by_fn.get(iter_expr.func.name)
            if elem is not None:
                return elem
        if isinstance(iter_expr, A.Ident):
            var = self._lookup_local(iter_expr.name)
            if var is not None and var.gen_elem is not None:
                return var.gen_elem
        return "long long"

    def _emit_generator_fn(self, fn: A.FnDecl) -> list[str]:
        """Emit an `Iterator<i64>` function as a stackful coroutine.

        The exported symbol allocates a frame and returns it immediately. Its
        context starts in the matching `_start` trampoline, which runs the
        ordinary body on the frame's own stack. `yield` swaps back to the
        caller; `next`/`send` swap in again.
        """
        sig = self._sigs[fn.name]
        elem_ast = (
            fn.ret.args[0]
            if isinstance(fn.ret, A.TypeName)
            and fn.ret.name in {"Iterator", "Generator"}
            and len(fn.ret.args) == 1
            else None
        )
        elem_ct = (
            self._type_of(elem_ast, fn.line) if elem_ast is not None else "long long"
        )
        elem_option = self._register_option(
            elem_ast
            if elem_ast is not None
            else A.TypeName(line=fn.line, col=fn.col, name="i64", args=[]),
            fn.line,
        )
        self._current_fn = fn.name
        self._generator_fn_name = fn.name
        self._generator_elem_ct = elem_ct
        self._ret_type = "void"
        self._generator = True
        self._generator_var = "g"
        self._scopes = [{}]
        self._owned = [[]]
        self._scope_kinds = ["param"]
        self._terminated = [False]
        self._counter = 0
        param_fields = [
            f"{sig.param_types[index]} a{index}" for index in range(len(fn.params))
        ]
        for index, param in enumerate(fn.params):
            pattern = param.pattern
            if not isinstance(pattern, A.PatIdent):
                raise C99UnsupportedError(
                    "destructuring parameter", param.line or fn.line
                )
            self._scopes[0][pattern.name] = _Var(
                c_name=f"a{index}",
                c_type=sig.param_types[index],
                owned_string=index in sig.owned_params,
                borrowed_ref=index in sig.ptr_params,
                mut_ref=index in sig.mut_ptr_params,
                scalar_ref=index in sig.scalar_ref_params,
            )
        args_type = f"pg_{fn.name}_args"
        body_name = f"pg_{fn.name}_body"
        start_name = f"pg_{fn.name}_start"
        body_params = (
            "pg_gen *g"
            if not sig.param_types
            else f"pg_gen *g, {self._param_list(sig)}"
        )
        lines = [
            f"typedef struct {{ {'; '.join(param_fields)}; }} {args_type};"
            if param_fields
            else f"typedef struct {{ char unused; }} {args_type};",
            "",
            f"static void {body_name}({body_params}) {{",
        ]
        assert fn.body is not None
        saved_generator = self._generator
        allowed_concat = getattr(self, "_allow_concat", False)
        self._allow_concat = False
        try:
            lines.extend(
                self._emit_block(
                    fn.body, indent="    ", as_void_tail=True, drops_to_params=True
                )
            )
        finally:
            self._allow_concat = allowed_concat
            self._generator = saved_generator
        lines.extend(["}", "", f"static void {start_name}(int lo, int hi) {{"])
        lines.append(
            "    uint64_t bits = (uint64_t)(uint32_t)lo | "
            "((uint64_t)(uint32_t)hi << 32);"
        )
        lines.append("    pg_gen *g = (pg_gen *)(uintptr_t)bits;")
        lines.append(f"    {args_type} *args = ({args_type} *)g->args;")
        call_args = ", ".join(f"args->a{index}" for index in range(len(fn.params)))
        lines.append(
            f"    {body_name}(g, {call_args});" if call_args else f"    {body_name}(g);"
        )
        lines.append("    free(g->args);")
        lines.append("    g->args = NULL;")
        lines.append("    g->done = 1;")
        lines.append("}")
        lines.append("")
        lines.append("#if defined(_WIN32) || defined(__APPLE__)")
        lines.append(f"static void {start_name}_fiber(pg_gen *g) {{")
        lines.append(f"    {args_type} *args = ({args_type} *)g->args;")
        lines.append(
            f"    {body_name}(g, {call_args});" if call_args else f"    {body_name}(g);"
        )
        lines.append("}")
        lines.append("#endif")
        lines.append("")
        lines.append(f"pg_gen *{sig.c_name}({self._param_list(sig)}) {{")
        lines.append("    pg_gen *g = pg_gen_new();")
        lines.append(f"    {args_type} *args;")
        lines.append("    if (g == NULL) return NULL;")
        lines.append(f"    args = ({args_type} *)malloc(sizeof({args_type}));")
        lines.append("    if (args == NULL) { pg_gen_dispose(g); return NULL; }")
        for index in range(len(fn.params)):
            lines.append(f"    args->a{index} = a{index};")
        lines.append("    g->args = args;")
        lines.append("#if defined(_WIN32)")
        lines.append(f"    g->start = {start_name}_fiber;")
        lines.append(
            "    g->fiber = CreateFiber(PG_GEN_STACK_BYTES, "
            "(LPFIBER_START_ROUTINE)pg_gen_trampoline, g);"
        )
        lines.append("    if (g->fiber == NULL) { pg_gen_dispose(g); return NULL; }")
        lines.append("#elif defined(__APPLE__)")
        lines.append(f"    g->start = {start_name}_fiber;")
        lines.append(
            "    if (pthread_create(&g->thread, NULL, pg_gen_thread_entry, g) != 0) {"
        )
        lines.append("        pg_gen_dispose(g);")
        lines.append("        return NULL;")
        lines.append("    }")
        lines.append("    g->thread_started = 1;")
        lines.append("#else")
        lines.append("    getcontext(&g->ctx);")
        lines.append("    g->ctx.uc_stack.ss_sp = g->stack;")
        lines.append("    g->ctx.uc_stack.ss_size = PG_GEN_STACK_BYTES;")
        lines.append("    g->ctx.uc_stack.ss_flags = 0;")
        lines.append("    g->ctx.uc_link = &g->caller;")
        lines.append(
            f"    makecontext(&g->ctx, (void (*)(void)){start_name}, 2, "
            "(int)(uint32_t)(uintptr_t)g, (int)(uint32_t)((uint64_t)(uintptr_t)g >> 32));"
        )
        lines.append("#endif")
        lines.append("    return g;")
        lines.append("}")
        resume_name = f"{sig.c_name}_resume"
        send_name = f"{sig.c_name}_send"
        bits_to_value = self._gen_value_expr("bits", elem_ct)
        value_to_bits = self._gen_bits_expr("value", elem_ct)
        lines.extend(
            [
                "",
                f"static {elem_option} {resume_name}(pg_gen *g) {{",
                "    long long bits = 0;",
                "    if (pg_gen_next(g, &bits))",
                f"        return ({elem_option}){{ {elem_option}_some, "
                f"{{ .some = {bits_to_value} }} }};",
                f"    return ({elem_option}){{ {elem_option}_none, {{ 0 }} }};",
                "}",
                "",
                f"static {elem_option} {send_name}(pg_gen *g, {elem_ct} value) {{",
                "    long long bits = 0;",
                "    long long out = 0;",
                f"    bits = {value_to_bits};",
                "    if (pg_gen_send(g, bits, &out))",
                f"        return ({elem_option}){{ {elem_option}_some, "
                f"{{ .some = {self._gen_value_expr('out', elem_ct)} }} }};",
                f"    return ({elem_option}){{ {elem_option}_none, {{ 0 }} }};",
                "}",
            ]
        )
        self._generator = False
        self._ret_type = "void"
        return lines

    def _emit_block(
        self,
        block: A.Block,
        *,
        indent: str,
        as_void_tail: bool,
        scope_kind: str = "block",
        drops_to_params: int = False,
    ) -> list[str]:
        self._push_scope(scope_kind)
        lines: list[str] = []
        try:
            for stmt in block.stmts:
                lines.extend(self._emit_stmt(stmt, indent=indent))
            if block.tail is not None:
                if isinstance(block.tail, A.Ident):
                    tail_var = self._lookup_local(block.tail.name)
                    if (
                        tail_var is not None
                        and not tail_var.borrowed_ref
                        and not tail_var.mut_ref
                        and (
                            tail_var.owned_string
                            or tail_var.owned_vec
                            or self._is_vec_type(tail_var.c_type)
                            or self._drop_fn_name(tail_var.c_type) is not None
                        )
                    ):
                        tail_var.moved = True
                        for owned_list in self._owned:
                            if tail_var in owned_list:
                                owned_list.remove(tail_var)
                expr = self._expr(block.tail)
                if drops_to_params:
                    drops = self._drops_from(0, indent)
                    self._mark_terminated(0)
                else:
                    drops = self._drop_scope(indent)
                if as_void_tail or self._ret_type == "void":
                    lines.append(f"{indent}(void)({expr});")
                    lines.extend(drops)
                elif drops:
                    # Evaluate the tail (which may borrow an owned local) into a
                    # temp, release the owned locals, then return the temp.
                    self._counter += 1
                    tmp = f"v{self._counter}_ret"
                    lines.append(f"{indent}{self._ret_type} {tmp} = {expr};")
                    lines.extend(drops)
                    lines.append(f"{indent}return {tmp};")
                else:
                    lines.append(f"{indent}return {expr};")
            else:
                lines.extend(self._drop_scope(indent))
            return lines
        finally:
            self._pop_scope()

    def _emit_stmt(self, stmt: A.Stmt, *, indent: str) -> list[str]:
        if isinstance(stmt, A.LetStmt):
            return self._emit_let(stmt, indent=indent)
        if isinstance(stmt, A.ExprStmt) and isinstance(stmt.expr, A.YieldFrom):
            if not self._generator:
                raise C99UnsupportedError("`yield from` outside a generator", stmt.line)
            self._counter += 1
            sub = f"v{self._counter}_sub"
            self._counter += 1
            slot = f"v{self._counter}_slot"
            return [
                f"{indent}{{",
                f"{indent}    pg_gen *{sub} = {self._expr(stmt.expr.value)};",
                f"{indent}    long long {slot};",
                f"{indent}    (void){slot};",
                f"{indent}    pg_gen_yield_from({self._generator_var}, {sub});",
                f"{indent}    pg_gen_dispose({sub});",
                f"{indent}}}",
            ]
        if isinstance(stmt, A.ExprStmt):
            return self._emit_expr_stmt(stmt, indent=indent)
        if isinstance(stmt, A.Assign):
            self._refuse_owned_reassign(stmt.target, stmt.line)
            # Free the previous owned String on reassignment to avoid leaks
            # (e.g. to_iso_string's conditional result).
            free_old = ""
            if isinstance(stmt.target, A.Ident):
                var = self._lookup_local(stmt.target.name)
                if var is not None and var.owned_string and not var.moved:
                    free_old = f"__poly_drop_owned_String(&{var.c_name}); "
            return [f"{indent}{free_old}{self._lvalue(stmt.target)} = {self._expr(stmt.value)};"]
        if isinstance(stmt, A.CompoundAssign):
            op = stmt.op[:-1]
            if op not in {"+", "-", "*", "/", "%"}:
                raise C99UnsupportedError(f"compound assignment `{stmt.op}`", stmt.line)
            self._refuse_owned_reassign(stmt.target, stmt.line)
            return [
                f"{indent}{self._lvalue(stmt.target)} {op}= {self._expr(stmt.value)};"
            ]
        if isinstance(stmt, A.Return):
            if self._generator:
                drops = self._drops_from(0, indent)
                lines = []
                if stmt.value is not None:
                    lines.append(f"{indent}(void)({self._expr(stmt.value)});")
                lines.extend(drops)
                lines.append(f"{indent}return;")
                return lines
            # Release every owned local still in scope, evaluating the returned
            # value first when one is present. Returning an owned name moves it
            # out of the frame instead of releasing it.
            if isinstance(stmt.value, A.Ident):
                var = self._lookup_local(stmt.value.name)
                if (
                    var is not None
                    and not var.borrowed_ref
                    and not var.mut_ref
                    and (
                        var.owned_string
                        or var.owned_vec
                        or self._is_vec_type(var.c_type)
                        or self._drop_fn_name(var.c_type) is not None
                    )
                ):
                    var.moved = True
                    for owned_list in self._owned:
                        if var in owned_list:
                            owned_list.remove(var)
            drops = self._drops_from(0, indent)
            self._mark_terminated(0)
            if stmt.value is None:
                return [*drops, f"{indent}return;"]
            if self._ret_type == "void":
                raise C99UnsupportedError(
                    "`return value` in a unit function", stmt.line
                )
            expr = self._expr(stmt.value)
            if drops:
                self._counter += 1
                tmp = f"v{self._counter}_ret"
                return [
                    f"{indent}{self._ret_type} {tmp} = {expr};",
                    *drops,
                    f"{indent}return {tmp};",
                ]
            return [f"{indent}return {expr};"]
        if isinstance(stmt, A.Break):
            if stmt.value is not None:
                raise C99UnsupportedError("`break` with a value", stmt.line)
            if not self._in_loop:
                raise C99UnsupportedError("`break` outside a loop", stmt.line)
            if stmt.label is not None:
                frame = self._loop_frame(stmt.label, stmt.line)
                loop_body = int(frame["body_index"])
                drops = self._drops_from(loop_body, indent)
                self._mark_terminated(loop_body)
                return [*drops, f"{indent}goto {frame['break_label']};"]
            loop_body = self._innermost_loop_body()
            drops = self._drops_from(loop_body, indent) if loop_body >= 0 else []
            if loop_body >= 0:
                self._mark_terminated(loop_body)
            return [*drops, f"{indent}break;"]
        if isinstance(stmt, A.Continue):
            if not self._in_loop:
                raise C99UnsupportedError("`continue` outside a loop", stmt.line)
            if stmt.label is not None:
                frame = self._loop_frame(stmt.label, stmt.line)
                loop_body = int(frame["body_index"])
                drops = self._drops_from(loop_body, indent)
                self._mark_terminated(loop_body + 1)
                return [*drops, f"{indent}goto {frame['continue_label']};"]
            loop_body = self._innermost_loop_body()
            drops = self._drops_from(loop_body, indent) if loop_body >= 0 else []
            # Nested blocks entered this iteration are exited too, but the loop
            # body re-enters next iteration, so its normal-end drop stays live.
            if loop_body >= 0:
                self._mark_terminated(loop_body + 1)
            return [*drops, f"{indent}continue;"]
        if isinstance(stmt, A.ItemStmt):
            raise C99UnsupportedError(
                f"nested item {type(stmt.item).__name__}", stmt.line
            )
        if isinstance(stmt, (A.DeferStmt, A.ErrDeferStmt)):
            raise C99UnsupportedError("`defer`", stmt.line)
        raise C99UnsupportedError(f"statement {type(stmt).__name__}", stmt.line)

    def _emit_let(self, stmt: A.LetStmt, *, indent: str) -> list[str]:
        dyn_type = (
            self._dyn_type_of(stmt.ty, stmt.line) if stmt.ty is not None else None
        )
        if dyn_type is not None:
            return self._emit_let_dyn(stmt, dyn_type, indent=indent)
        if not isinstance(stmt.pattern, A.PatIdent):
            if isinstance(stmt.pattern, A.PatStruct):
                return self._emit_let_struct(stmt, indent=indent)
            if isinstance(stmt.pattern, A.PatTuple):
                return self._emit_let_tuple(stmt, indent=indent)
            raise C99UnsupportedError("destructuring `let`", stmt.line)
        if stmt.else_branch is not None:
            raise C99UnsupportedError("`let ... else`", stmt.line)
        if stmt.ty is not None:
            c_type = self._type_of(stmt.ty, stmt.line)
        elif stmt.value is not None:
            c_type = self._infer(stmt.value)
        else:
            c_type = None
        concat_string = (
            c_type == STRING_C_TYPE
            and isinstance(stmt.value, A.Binary)
            and stmt.value.op == "+"
            and not (
                isinstance(stmt.value.left, A.LitStr)
                and isinstance(stmt.value.right, A.LitStr)
            )
        )
        format_macro_string = (
            c_type == STRING_C_TYPE
            and isinstance(stmt.value, A.MacroCall)
            and stmt.value.path == "format"
        )
        call_sig = (
            self._sigs.get(stmt.value.func.name)
            if isinstance(stmt.value, A.Call) and isinstance(stmt.value.func, A.Ident)
            else None
        )
        owned_ret_call = getattr(call_sig, "owned_ret", False)
        owned_vec_call = getattr(call_sig, "owned_vec", False)
        owned_call = owned_ret_call or owned_vec_call
        previous_flag = getattr(self, "_allow_concat", False)
        self._allow_concat = concat_string
        self._allow_owned_call = owned_call
        hint = None
        container_hint = None
        empty_literal = isinstance(stmt.value, A.ArrayExpr) and not stmt.value.elems
        if empty_literal or self._is_vec_new(stmt.value):
            annotated = (
                self._type_of(stmt.ty, stmt.line) if stmt.ty is not None else None
            )
            hint = annotated if self._is_vec_type(annotated) else None
        if stmt.ty is not None:
            annotated = self._type_of(stmt.ty, stmt.line)
            if self._container_of(annotated) is not None:
                container_hint = annotated
        self._vec_hint = hint
        self._container_hint = container_hint
        try:
            value = self._expr(stmt.value) if stmt.value is not None else None
        finally:
            self._allow_concat = previous_flag
            self._allow_owned_call = False
            self._vec_hint = None
            self._container_hint = None
        if c_type is None:
            raise C99UnsupportedError(
                "`let` without an annotation whose type cannot be inferred", stmt.line
            )
        if c_type == "void":
            raise C99UnsupportedError("`let` bound to a unit value", stmt.line)
        # `let y = x` moves an owned value: the source slot no longer owns the
        # heap, so it must not be dropped when its scope exits. The shared
        # move checker has already ruled out a later use of `x`.
        source_var = None
        if isinstance(stmt.value, A.Ident):
            for scope in reversed(self._scopes):
                if stmt.value.name in scope:
                    source_var = scope[stmt.value.name]
                    break
        if source_var is not None and self._drop_fn_name(source_var.c_type) is not None:
            source_var.moved = True
            for owned_list in self._owned:
                if source_var in owned_list:
                    owned_list.remove(source_var)
        self._counter += 1
        c_name = f"v{self._counter}_{stmt.pattern.name}"
        if self._is_array_type(c_type):
            if not isinstance(stmt.value, A.ArrayExpr):
                raise C99UnsupportedError(
                    "array binding must be initialised by an array literal",
                    stmt.line,
                )
            expected = self._array_element_type(c_type)
            if len(stmt.value.elems) != self._array_length_of(c_type):
                raise C99UnsupportedError(
                    "array literal length does not match its annotation",
                    stmt.line,
                )
            for elem in stmt.value.elems:
                if self._infer(elem) != expected:
                    raise C99UnsupportedError("array literal element type", stmt.line)
            rendered = ", ".join(self._expr(elem) for elem in stmt.value.elems)
            new_var = _Var(c_name=c_name, c_type=c_type)
            self._scopes[-1][stmt.pattern.name] = new_var
            decl = self._local_decl(c_type, c_name)
            return [f"{indent}{decl} = {{ {rendered} }};"]
        owned_string = concat_string or owned_ret_call or format_macro_string
        owned_vec = owned_vec_call
        decl_type = "char *" if owned_string else c_type
        gen_elem = None
        gen_fn = None
        if c_type == "pg_gen *":
            if (
                isinstance(stmt.ty, A.TypeName)
                and stmt.ty.name
                in {
                    "Iterator",
                    "Generator",
                }
                and len(stmt.ty.args) == 1
            ):
                gen_elem = self._type_of(stmt.ty.args[0], stmt.line)
            if isinstance(stmt.value, A.Call) and isinstance(stmt.value.func, A.Ident):
                gen_fn = stmt.value.func.name
                if gen_elem is None:
                    gen_elem = self._gen_elem_by_fn.get(gen_fn)
        new_var = _Var(
            c_name=c_name,
            c_type=c_type,
            owned_string=owned_string,
            owned_vec=owned_vec,
            gen_elem=gen_elem,
            gen_fn=gen_fn,
        )
        self._scopes[-1][stmt.pattern.name] = new_var
        if (
            self._owns_heap_ct(c_type)
            or owned_string
            or self._drop_fn_name(c_type) is not None
        ):
            self._owned[-1].append(new_var)
        if value is None:
            # C has no uninitialised-but-declared form worth relying on; `= 0`
            # keeps the emitted code deterministic under -O2 and under valgrind.
            decl = self._local_decl(decl_type, c_name)
            return [f"{indent}{decl} = 0;"]
        decl = self._local_decl(decl_type, c_name)
        return [f"{indent}{decl} = {value};"]

    def _emit_let_dyn(
        self, stmt: A.LetStmt, dyn_type: str, *, indent: str
    ) -> list[str]:
        """`let b: Box<dyn T> = Box::new(S { .. });` becomes a malloc'd boxed pair.

        The constructor takes the struct by value, copies it onto the heap and
        pairs the copy with the vtable for its concrete type. The local owns the
        copy, so the scope exit of this `let` frees it through the same drop
        registry every other owning local uses.
        """
        traits = self._dyn_traits(dyn_type)
        if not isinstance(stmt.pattern, A.PatIdent):
            raise C99UnsupportedError("destructuring a trait object", stmt.line)
        source = stmt.value
        if (
            isinstance(source, A.Call)
            and isinstance(source.func, A.Path)
            and source.func.segments[-2:] == ["Box", "new"]
            and len(source.args) == 1
        ):
            source = source.args[0]
        if not isinstance(source, A.StructLiteral):
            raise C99UnsupportedError(
                f"`Box<dyn {' + '.join(traits)}>` from this expression "
                "(only `Box::new(Struct { .. })` allocates one)",
                stmt.line,
            )
        target = source.path
        if any(target not in self._dyn_targets.get(trait, []) for trait in traits):
            raise C99UnsupportedError(
                f"`{target}` does not implement `dyn {' + '.join(traits)}`",
                stmt.line,
            )
        self._counter += 1
        c_name = f"v{self._counter}_{stmt.pattern.name}"
        var = _Var(c_name=c_name, c_type=dyn_type)
        self._scopes[-1][stmt.pattern.name] = var
        self._owned[-1].append(var)
        init = f"{dyn_type}_from_{target}({self._struct_literal(source)})"
        return [f"{indent}{dyn_type} {c_name} = {init};"]

    def _dyn_method_call(self, node: A.MethodCall, dyn_type: str) -> str:
        """`b.area()` on a trait object dispatches through the vtable slot.

        The receiver must be a local name: the emitted call reads it twice
        (`b.vt->area(b.self)`), so an arbitrary expression would be evaluated
        twice.
        """
        traits = self._dyn_traits(dyn_type)
        if not isinstance(node.receiver, A.Ident):
            raise C99UnsupportedError(
                f"`Box<dyn {' + '.join(traits)}>` dispatch on a value that is not "
                "a local binding",
                node.line,
            )
        methods = dict(self._dyn_methods(traits, node.line))
        if node.method not in methods:
            raise C99UnsupportedError(
                f"`dyn {' + '.join(traits)}` has no method `{node.method}`",
                node.line,
            )
        if node.args:
            raise C99UnsupportedError(
                f"`dyn {' + '.join(traits)}::{node.method}` with arguments",
                node.line,
            )
        receiver = self._expr(node.receiver)
        return f"(({receiver}).vt->{node.method}(({receiver}).self))"

    def _emit_let_struct(self, stmt: A.LetStmt, *, indent: str) -> list[str]:
        """`let Pt { x, y } = p;` copies the scalar/borrowed fields out.

        The struct value is materialised into one temporary, then each bound
        field becomes its own local. A field that owns a buffer is refused: a
        shallow copy would duplicate the pointer and free it twice.
        """
        pat = stmt.pattern
        fields = self._structs.get(pat.path)
        if fields is None:
            raise C99UnsupportedError(f"unknown struct `{pat.path}`", stmt.line)
        field_map = dict(fields)
        for fname, fpat in pat.fields:
            if fname not in field_map:
                raise C99UnsupportedError(f"field `{pat.path}.{fname}`", stmt.line)
            if not isinstance(fpat, (A.PatIdent, A.PatWildcard)):
                raise C99UnsupportedError("nested destructuring pattern", stmt.line)
            if self._drop_fn_name(field_map[fname]) is not None:
                raise C99UnsupportedError(
                    f"destructuring a struct that owns field `{fname}` "
                    "(copy the scalar fields instead)",
                    stmt.line,
                )
        value = self._expr(stmt.value)
        self._counter += 1
        tmp = f"v{self._counter}_{pat.path.lower()}"
        lines = [f"{indent}pg_{pat.path} {tmp} = {value};"]
        for fname, fpat in pat.fields:
            if isinstance(fpat, A.PatWildcard):
                continue
            ct = field_map[fname]
            self._counter += 1
            local_name = f"v{self._counter}_{fpat.name}"
            self._scopes[-1][fpat.name] = _Var(c_name=local_name, c_type=ct)
            lines.append(f"{indent}{ct} {local_name} = {tmp}.{fname};")
        return lines

    def _emit_let_tuple(self, stmt: A.LetStmt, *, indent: str) -> list[str]:
        pat = stmt.pattern
        value = self._expr(stmt.value)
        ct = self._infer(stmt.value)
        if ct is None or not ct.startswith("pg_tuple_"):
            raise C99UnsupportedError("tuple destructuring", stmt.line)
        struct_name = ct[3:]
        fields = self._structs[struct_name]
        if len(pat.elems) != len(fields):
            raise C99UnsupportedError("tuple arity mismatch", stmt.line)
        self._counter += 1
        tmp = f"v{self._counter}_tuple"
        lines = [f"{indent}{ct} {tmp} = {value};"]
        for i, elem_pat in enumerate(pat.elems):
            if isinstance(elem_pat, A.PatWildcard):
                continue
            if not isinstance(elem_pat, A.PatIdent):
                raise C99UnsupportedError("nested tuple destructuring", stmt.line)
            fct = fields[i][1]
            self._counter += 1
            local_name = f"v{self._counter}_{elem_pat.name}"
            self._scopes[-1][elem_pat.name] = _Var(c_name=local_name, c_type=fct)
            lines.append(f"{indent}{fct} {local_name} = {tmp}.f{i};")
        return lines

    def _emit_expr_stmt(self, stmt: A.ExprStmt, *, indent: str) -> list[str]:
        expr = stmt.expr
        if isinstance(expr, A.MethodCall) and expr.method == "push":
            vec_type = self._infer(expr.receiver)
            if self._is_vec_type(vec_type):
                if len(expr.args) != 1:
                    raise C99UnsupportedError("`push` with one argument", expr.line)
                if self._vec_ref_kind(expr.receiver) == "const":
                    raise C99UnsupportedError("`push` on a borrowed `Vec`", expr.line)
                receiver = self._expr(expr.receiver)
                target = (
                    receiver
                    if self._vec_ref_kind(expr.receiver) is not None
                    else f"&{receiver}"
                )
                return [
                    f"{indent}{vec_type}_push({target}, {self._expr(expr.args[0])});"
                ]
        if isinstance(expr, A.MethodCall) and expr.method == "swap":
            vec_type = self._infer(expr.receiver)
            if self._is_vec_type(vec_type):
                if len(expr.args) != 2:
                    raise C99UnsupportedError("`swap` with two arguments", expr.line)
                if self._vec_ref_kind(expr.receiver) == "const":
                    raise C99UnsupportedError("`swap` on a borrowed `Vec`", expr.line)
                receiver = self._expr(expr.receiver)
                target = (
                    receiver
                    if self._vec_ref_kind(expr.receiver) is not None
                    else f"&{receiver}"
                )
                return [
                    f"{indent}{vec_type}_swap({target}, {self._expr(expr.args[0])}, "
                    f"{self._expr(expr.args[1])});"
                ]
        if isinstance(expr, A.MethodCall) and expr.method in (
            "insert",
            "reverse",
            "sort",
            "rotate_left",
            "rotate_right",
        ):
            vec_type = self._infer(expr.receiver)
            if self._is_vec_type(vec_type):
                if self._vec_ref_kind(expr.receiver) == "const":
                    raise C99UnsupportedError(
                        f"`{expr.method}` on a borrowed `Vec`", expr.line
                    )
                if expr.method == "insert" and len(expr.args) != 2:
                    raise C99UnsupportedError("`insert` with two arguments", expr.line)
                if expr.method in ("reverse", "sort") and expr.args:
                    raise C99UnsupportedError(
                        f"`{expr.method}` takes no arguments", expr.line
                    )
                if (
                    expr.method in ("rotate_left", "rotate_right")
                    and len(expr.args) != 1
                ):
                    raise C99UnsupportedError(
                        f"`{expr.method}` takes one count", expr.line
                    )
                receiver = self._expr(expr.receiver)
                target = (
                    receiver
                    if self._vec_ref_kind(expr.receiver) is not None
                    else f"&{receiver}"
                )
                if expr.method in ("reverse", "sort"):
                    return [f"{indent}{vec_type}_{expr.method}({target});"]
                if expr.method in ("rotate_left", "rotate_right"):
                    return [
                        f"{indent}{vec_type}_{expr.method}({target}, "
                        f"{self._expr(expr.args[0])});"
                    ]
                return [
                    f"{indent}{vec_type}_insert({target}, "
                    f"{self._expr(expr.args[0])}, {self._expr(expr.args[1])});"
                ]
        if isinstance(expr, A.IfExpr):
            return self._emit_if(expr, indent=indent, as_value=False)
        if isinstance(expr, A.For):
            return self._emit_for(expr, indent=indent)
        if isinstance(expr, (A.WhileLet, A.IfLet)):
            raise C99UnsupportedError(
                {
                    "WhileLet": "`while let`",
                    "IfLet": "`if let`",
                }[type(expr).__name__],
                expr.line,
            )
        if isinstance(expr, A.While):
            return self._emit_while(expr, indent=indent)
        if isinstance(expr, A.Loop):
            return self._emit_loop(expr, indent=indent)
        if isinstance(expr, A.Break):
            return self._emit_stmt(expr, indent=indent)
        if isinstance(expr, A.Continue):
            return self._emit_stmt(expr, indent=indent)
        if isinstance(expr, A.Return):
            return self._emit_stmt(expr, indent=indent)
        if isinstance(expr, A.Assign):
            self._refuse_owned_reassign(expr.target, expr.line)
            return [f"{indent}{self._lvalue(expr.target)} = {self._expr(expr.value)};"]
        if isinstance(expr, A.CompoundAssign):
            op = expr.op[:-1]
            if op not in {"+", "-", "*", "/", "%"}:
                raise C99UnsupportedError(f"compound assignment `{expr.op}`", expr.line)
            self._refuse_owned_reassign(expr.target, expr.line)
            return [
                f"{indent}{self._lvalue(expr.target)} {op}= {self._expr(expr.value)};"
            ]
        if isinstance(expr, A.MacroCall) and expr.path == "asm":
            # `__asm__` is a statement in C, not an expression, so it cannot be
            # wrapped in the usual `(void)(...)` discard.
            return [f"{indent}{self._asm(expr)};"]
        return [f"{indent}(void)({self._expr(expr)});"]

    # ---- control flow ------------------------------------------------------

    def _emit_if(self, node: A.IfExpr, *, indent: str, as_value: bool) -> list[str]:
        if as_value:
            raise C99UnsupportedError(
                "`if` used as a value inside a statement", node.line
            )
        cond = self._expr(node.cond)
        if cond.startswith("(") and cond.endswith(")"):
            cond = cond[1:-1]
        lines = [f"{indent}if ({cond}) {{"]
        lines.extend(
            self._emit_block(node.then_block, indent=indent + "    ", as_void_tail=True)
        )
        lines.append(f"{indent}}}")
        else_branch = node.else_branch
        if else_branch is None:
            return lines
        lines[-1] += " else {"
        if isinstance(else_branch, A.IfExpr):
            # `else if` chains keep their nesting instead of growing a block per
            # level.
            nested = self._emit_if(else_branch, indent=indent + "    ", as_value=False)
            lines.extend(nested)
            lines.append(f"{indent}}}")
            return lines
        if isinstance(else_branch, A.Block):
            lines.extend(
                self._emit_block(else_branch, indent=indent + "    ", as_void_tail=True)
            )
            lines.append(f"{indent}}}")
            return lines
        raise C99UnsupportedError("`else` branch that is not a block", node.line)

    def _loop_frame(self, label: str | None, line: int) -> dict[str, object]:
        if label is None:
            if not self._loop_frames:
                raise C99UnsupportedError("`break`/`continue` outside a loop", line)
            return self._loop_frames[-1]
        for frame in reversed(self._loop_frames):
            if frame["label"] == label:
                return frame
        raise C99UnsupportedError(f"unknown loop label `'{label}`", line)

    def _begin_loop_frame(
        self, node: A.Loop | A.While | A.For
    ) -> dict[str, object] | None:
        if node.label is None:
            return None
        self._label_counter += 1
        key = f"{node.label}_{self._label_counter}"
        frame = {
            "label": node.label,
            "break_label": f"__pg_break_{key}",
            "continue_label": f"__pg_continue_{key}",
        }
        self._loop_frames.append(frame)
        return frame

    def _end_loop_frame(self, frame: dict[str, object] | None) -> None:
        if frame is not None:
            self._loop_frames.pop()

    def _emit_while(self, node: A.While, *, indent: str) -> list[str]:
        frame = self._begin_loop_frame(node)
        if frame is not None:
            frame["body_index"] = len(self._scopes)
        cond = self._expr(node.cond)
        if cond.startswith("(") and cond.endswith(")"):
            cond = cond[1:-1]
        lines = [f"{indent}while ({cond}) {{"]
        self._in_loop += 1
        try:
            lines.extend(
                self._emit_block(
                    node.body,
                    indent=indent + "    ",
                    as_void_tail=True,
                    scope_kind="loop_body",
                )
            )
        finally:
            self._in_loop -= 1
        if frame is not None:
            lines.append(f"{indent}    {frame['continue_label']}: ;")
            lines.append(f"{indent}}}")
            lines.append(f"{indent}{frame['break_label']}: ;")
            self._end_loop_frame(frame)
        else:
            lines.append(f"{indent}}}")
        return lines

    def _emit_for_vec(self, node: A.For, var: _Var, *, indent: str) -> list[str]:
        """`for x in v` over a by-value `Vec<i64>` parameter or local."""
        frame = self._begin_loop_frame(node)
        if frame is not None:
            frame["body_index"] = len(self._scopes) + 1
        if var.c_type != self._vec_c_type("long long"):
            raise C99UnsupportedError("`for` over a non-i64 `Vec`", node.line)
        self._counter += 1
        index = f"v{self._counter}_index"
        self._counter += 1
        value = f"v{self._counter}_{node.pattern.name}"
        self._push_scope("loop_var")
        self._scopes[-1][node.pattern.name] = _Var(value, "long long")
        self._in_loop += 1
        lines = [
            f"{indent}for (long long {index} = 0; {index} < {var.c_name}.len; "
            f"{index} += 1) {{",
            f"{indent}    long long {value} = {var.c_name}.data[{index}];",
            f"{indent}    {{",
        ]
        try:
            lines.extend(
                self._emit_block(
                    node.body,
                    indent=indent + "        ",
                    as_void_tail=True,
                    scope_kind="loop_body",
                )
            )
        finally:
            self._in_loop -= 1
            self._pop_scope()
        lines.append(f"{indent}    }}")
        if frame is not None:
            lines.append(f"{indent}    {frame['continue_label']}: ;")
            lines.append(f"{indent}}}")
            lines.append(f"{indent}{frame['break_label']}: ;")
            self._end_loop_frame(frame)
        else:
            lines.append(f"{indent}}}")
        return lines

    def _emit_loop(self, node: A.Loop, *, indent: str) -> list[str]:
        frame = self._begin_loop_frame(node)
        if frame is not None:
            frame["body_index"] = len(self._scopes)
        lines = [f"{indent}while (1) {{"]
        self._in_loop += 1
        try:
            lines.extend(
                self._emit_block(
                    node.body,
                    indent=indent + "    ",
                    as_void_tail=True,
                    scope_kind="loop_body",
                )
            )
        finally:
            self._in_loop -= 1
        if frame is not None:
            lines.append(f"{indent}    {frame['continue_label']}: ;")
            lines.append(f"{indent}}}")
            lines.append(f"{indent}{frame['break_label']}: ;")
            self._end_loop_frame(frame)
        else:
            lines.append(f"{indent}}}")
        return lines

    def _emit_for_gen(self, node: A.For, expression: str, *, indent: str) -> list[str]:
        """`for x in generator()` over the `pg_gen *` runtime."""
        frame = self._begin_loop_frame(node)
        if frame is not None:
            frame["body_index"] = len(self._scopes) + 1
        if isinstance(node.iter, A.Ident):
            bound = self._lookup_local(node.iter.name)
            if bound is not None and bound.c_type.startswith("pg_gen"):
                # `for value in g` consumes and disposes the handle, so the
                # binding must not also release it at scope exit.
                bound.moved = True
        self._counter += 1
        gen = f"v{self._counter}_gen"
        self._counter += 1
        slot = f"v{self._counter}_slot"
        self._counter += 1
        value = f"v{self._counter}_{node.pattern.name}"
        elem_ct = self._gen_elem_for(node.iter)
        elem_value = self._gen_value_expr(slot, elem_ct)
        self._push_scope("loop_var")
        self._scopes[-1][node.pattern.name] = _Var(value, elem_ct)
        self._in_loop += 1
        lines = [
            f"{indent}{{",
            f"{indent}    pg_gen *{gen} = {expression};",
            f"{indent}    long long {slot};",
            f"{indent}    while (pg_gen_next({gen}, &{slot})) {{",
            f"{indent}        {elem_ct} {value} = {elem_value};",
            f"{indent}        {{",
        ]
        try:
            lines.extend(
                self._emit_block(
                    node.body,
                    indent=indent + "            ",
                    as_void_tail=True,
                    scope_kind="loop_body",
                )
            )
        finally:
            self._in_loop -= 1
            self._pop_scope()
        lines.append(f"{indent}        }}")
        if frame is not None:
            lines.append(f"{indent}        {frame['continue_label']}: ;")
            lines.append(f"{indent}    }}")
            lines.append(f"{indent}    {frame['break_label']}: ;")
            self._end_loop_frame(frame)
        else:
            lines.append(f"{indent}    }}")
        lines.append(f"{indent}    pg_gen_dispose({gen});")
        lines.append(f"{indent}}}")
        return lines

    def _emit_for(self, node: A.For, *, indent: str) -> list[str]:
        if isinstance(node.iter, A.Call):
            name = (
                node.iter.func.name
                if isinstance(node.iter.func, A.Ident)
                else "::".join(node.iter.func.segments)
                if isinstance(node.iter.func, A.Path)
                else ""
            )
            sig = self._sigs.get(name)
            if sig is not None and sig.ret_type == "pg_gen *":
                return self._emit_for_gen(node, self._expr(node.iter), indent=indent)
        if isinstance(node.iter, A.Ident):
            for scope in reversed(self._scopes):
                if node.iter.name in scope:
                    var = scope[node.iter.name]
                    if var.c_type == "pg_gen *":
                        return self._emit_for_gen(node, var.c_name, indent=indent)
                    break
        frame = self._begin_loop_frame(node)
        if frame is not None:
            frame["body_index"] = len(self._scopes)
        if not isinstance(node.pattern, A.PatIdent):
            raise C99UnsupportedError("destructuring loop pattern", node.line)
        if isinstance(node.iter, A.Ident):
            for scope in reversed(self._scopes):
                if node.iter.name in scope:
                    var = scope[node.iter.name]
                    if self._is_vec_type(var.c_type):
                        return self._emit_for_vec(node, var, indent=indent)
                    break
        if not isinstance(node.iter, A.Range):
            raise C99UnsupportedError("`for` over a non-range iterator", node.line)
        rng = node.iter
        if rng.start is None or rng.end is None:
            raise C99UnsupportedError("open range", node.line)
        start = self._expr(rng.start)
        end = self._expr(rng.end)
        cmp = "<=" if rng.inclusive else "<"
        self._counter += 1
        c_name = f"v{self._counter}_{node.pattern.name}"
        self._push_scope("loop_var")
        self._scopes[-1][node.pattern.name] = _Var(c_name, C_TYPES["i64"])
        self._in_loop += 1
        lines = [
            f"{indent}for (long long {c_name} = {start}; "
            f"{c_name} {cmp} {end}; {c_name} += 1) {{"
        ]
        try:
            lines.extend(
                self._emit_block(
                    node.body,
                    indent=indent + "    ",
                    as_void_tail=True,
                    scope_kind="loop_body",
                )
            )
        finally:
            self._in_loop -= 1
            self._pop_scope()
        if frame is not None:
            lines.append(f"{indent}    {frame['continue_label']}: ;")
            lines.append(f"{indent}}}")
            lines.append(f"{indent}{frame['break_label']}: ;")
            self._end_loop_frame(frame)
        else:
            lines.append(f"{indent}}}")
        return lines

    # ---- expressions -------------------------------------------------------

    def _lvalue(self, node: A.Expr) -> str:
        if isinstance(node, A.Ident):
            if node.name in self._consts and not any(
                node.name in scope for scope in self._scopes
            ):
                const = self._const_items.get(node.name)
                if const is None or not (const.is_static and const.is_mut):
                    raise C99UnsupportedError(
                        f"assignment to `const` `{node.name}`", node.line
                    )
            var = self._lookup(node.name, node.line)
            return f"(*{var.c_name})" if var.scalar_ref else var.c_name
        if isinstance(node, A.Index):
            vec_type = self._infer(node.receiver)
            if self._is_array_type(vec_type):
                return f"({self._expr(node.receiver)}[{self._expr(node.index)}])"
            if self._vec_ref_kind(node.receiver) == "const":
                raise C99UnsupportedError(
                    "assignment through a borrowed `Vec`", node.line
                )
            if self._is_vec_type(vec_type):
                access = "->" if self._vec_ref_kind(node.receiver) else "."
                return (
                    f"({self._expr(node.receiver)}{access}"
                    f"data[{self._expr(node.index)}])"
                )
            raise C99UnsupportedError("indexing assignment target", node.line)
        if isinstance(node, A.Field):
            self._struct_name(self._infer(node.receiver), node.line)
            return f"({self._expr(node.receiver)}.{node.name})"
        if (
            isinstance(node, A.Unary)
            and node.op == "*"
            and isinstance(node.operand, A.Ident)
        ):
            var = self._lookup_local(node.operand.name)
            if var is not None and var.scalar_ref:
                return f"(*{var.c_name})"
        raise C99UnsupportedError(
            f"assignment target {type(node).__name__}", getattr(node, "line", 0)
        )

    def _lookup(self, name: str, line: int) -> _Var:
        for scope in reversed(self._scopes):
            if name in scope:
                return scope[name]
        if name in self._consts:
            return self._consts[name]
        if name in self._sigs:
            raise C99UnsupportedError(
                f"function `{name}` used as a value (function pointers)", line
            )
        raise C99UnsupportedError(f"unknown name `{name}`", line)

    def _lookup_local(self, name: str) -> _Var | None:
        """Resolve a name against locals only; consts and functions are skipped.

        A closure does not need a slot for a top-level ``const`` (a file-scope
        object the helper can read directly) or a referenced function name.
        """
        for scope in reversed(self._scopes):
            if name in scope:
                return scope[name]
        return None

    # ---- closure capture analysis (M3k-1) --------------------------------

    def _closure_free_vars(self, closure: A.Closure) -> tuple[list[str], set[str]]:
        """Return ``(free names, mutated free names)`` for ``closure``.

        The walk tracks parameters, ``let``/``for``/pattern bindings and match
        arms. A nested closure is skipped: its own free variables are resolved
        when that nested closure is analysed, not here. A free name assigned to
        (directly or through a compound assignment) is marked mutated, so it is
        captured by reference rather than by value.
        """
        bound: set[str] = set()
        for pattern, _ty in closure.params:
            bound.update(_pattern_names(pattern))
        free: list[str] = []
        seen: set[str] = set()
        mutated: set[str] = set()

        def visit_field(value: Any, env: set[str]) -> None:
            if isinstance(value, (list, tuple)):
                for item in value:
                    visit_field(item, env)
            elif isinstance(value, A.Node):
                visit(value, env)

        def visit(node: Any, env: set[str]) -> None:
            if node is None:
                return
            if isinstance(node, A.Ident):
                if node.name not in env and node.name not in seen:
                    seen.add(node.name)
                    free.append(node.name)
                return
            if isinstance(node, A.Closure):
                # Nested closure: its internals are not free in this closure.
                return
            if isinstance(node, (A.Assign, A.CompoundAssign)):
                if isinstance(node.target, A.Ident) and node.target.name not in env:
                    mutated.add(node.target.name)
                visit_field(node.value, env)
                return
            if isinstance(node, A.LetStmt):
                visit_field(node.value, env)
                if node.else_branch is not None:
                    visit(node.else_branch, env)
                return
            if isinstance(node, A.Block):
                cur = env
                for stmt in node.stmts:
                    visit(stmt, cur)
                    if isinstance(stmt, A.LetStmt):
                        cur = cur | set(_pattern_names(stmt.pattern))
                visit_field(node.tail, cur)
                return
            if isinstance(node, A.For):
                visit_field(node.iter, env)
                visit(node.body, env | set(_pattern_names(node.pattern)))
                return
            if isinstance(node, A.MatchExpr):
                visit(node.scrutinee, env)
                for arm in node.arms:
                    arm_env = env | set(_pattern_names(arm.pattern))
                    visit(arm.guard, arm_env)
                    visit(arm.body, arm_env)
                return
            if isinstance(node, A.IfLet):
                visit(node.value, env)
                visit(node.then_block, env | set(_pattern_names(node.pattern)))
                visit(node.else_branch, env)
                return
            if isinstance(node, A.WhileLet):
                visit(node.value, env)
                visit(node.body, env | set(_pattern_names(node.pattern)))
                return
            for f in node.__dataclass_fields__.values():
                visit_field(getattr(node, f.name, None), env)

        visit(closure.body, bound)
        return free, mutated

    def _closure_member_ct(
        self, ty: A.Type | None, label: str, name: str, line: int
    ) -> str:
        """Map a closure parameter/return type to a C type, refusing aggregates."""
        ct = self._type_of(ty, line)
        return self._closure_member_ct_ct(ct, label, name, line)

    def _closure_member_ct_ct(self, ct: str, label: str, name: str, line: int) -> str:
        if ct in SCALAR_C_TYPES.values() or ct == STRING_C_TYPE:
            return ct
        rendered = _CT_NAME.get(ct, ct)
        raise C99UnsupportedError(
            f"closure {label} of an unsupported type `{rendered}` (`{name}`)", line
        )

    def _analyze_closure(self, node: A.Closure) -> _ClosureHelper:
        """Classify captures and register the closure's static callback spec.

        Non-scalar captures are refused by name. A scalar the closure mutates
        is captured by reference (pointer field + pointer callback parameter);
        every other scalar is captured by value. Parameters and returns must be
        scalar/``String``; the struct typedef and callback body are emitted by
        :meth:`_emit_closure_structs` / :meth:`_emit_closure_helper`, and the
        fat closure value is constructed where the closure expression is used.
        """
        if id(node) in self._closure_specs:
            return self._closure_specs[id(node)]

        captures: list[_Capture] = []
        free, mutated = self._closure_free_vars(node)
        for name in free:
            var = self._lookup_local(name)
            if var is None:
                continue
            if var.c_type not in SCALAR_C_TYPES.values():
                label = _CT_NAME.get(var.c_type, var.c_type)
                raise C99UnsupportedError(
                    f"closure captures a non-scalar value of type `{label}` (`{name}`)",
                    node.line,
                )
            kind = "by_ref" if name in mutated else "by_value"
            captures.append(_Capture(name, var.c_name, var.c_type, kind))

        param_names: list[str] = []
        param_types: list[str] = []
        for pattern, ty in node.params:
            if not isinstance(pattern, A.PatIdent):
                raise C99UnsupportedError(
                    "closure destructuring parameter", pattern.line or node.line
                )
            if ty is None:
                raise C99UnsupportedError(
                    f"closure parameter `{pattern.name}` needs a type annotation",
                    pattern.line or node.line,
                )
            param_names.append(pattern.name)
            param_types.append(
                self._closure_member_ct(ty, "parameter", pattern.name, node.line)
            )

        if node.ret is not None:
            ret_type = self._closure_member_ct(
                node.ret, "return value", "<return>", node.line
            )
        else:
            inferred = self._infer(node.body)
            if inferred is None:
                raise C99UnsupportedError("closure return type annotation", node.line)
            ret_type = self._closure_member_ct_ct(
                inferred, "return value", "<return>", node.line
            )

        self._clo_counter += 1
        index = self._clo_counter
        fn_base = self._current_fn or "clo"
        spec = _ClosureHelper(
            struct_name=f"pg_{fn_base}_closure{index}_s",
            helper_name=f"pg_{fn_base}_closure{index}",
            captures=captures,
            param_names=param_names,
            param_types=param_types,
            ret_type=ret_type,
            body=node,
        )
        self._captures[id(node)] = captures
        self._closure_helpers.append(spec)
        self._closure_specs[id(node)] = spec
        self._closure_by_struct[spec.struct_name] = spec
        return spec

    # ---- closure helpers (M3k-2) ------------------------------------------

    @staticmethod
    def _cap_field_ct(cap: _Capture) -> str:
        """C type of a capture as stored in the fat struct / callback parameter."""
        if cap.kind == "by_ref":
            return _SCALAR_PTR_TYPES[cap.c_type]
        return cap.c_type

    @staticmethod
    def _local_decl(ct: str, name: str) -> str:
        """Declare a local, keeping the lane's spaced `char * name` spelling.

        Only arrays and function pointers need the declarator rewritten; other
        types are rendered as `<type> <name>` exactly as the rest of the file
        expects.
        """
        if "[" in ct or "(*)" in ct:
            return CCodeGen._decl(ct, name)
        return f"{ct} {name}"

    @staticmethod
    def _decl(ct: str, name: str) -> str:
        """Render a declaration, attaching any trailing ``*`` to the name.

        An array type is spelled `base name[N]`: C puts the dimension on the
        declarator, not on the base type.
        """
        if "[" in ct:
            base, dims = ct.split("[", 1)
            return f"{base} {name}[{dims}"
        if "(*)" in ct:
            return ct.replace("(*)", f"(*{name})")
        if ct.endswith("*"):
            return f"{ct[:-1].rstrip()} *{name}"
        return f"{ct} {name}"

    def _closure_arg_list(self, spec: _ClosureHelper) -> str:
        parts = [
            self._decl(self._cap_field_ct(cap), f"cap{i}")
            for i, cap in enumerate(spec.captures)
        ]
        parts += [f"{ct} a{i}" for i, ct in enumerate(spec.param_types)]
        return ", ".join(parts) if parts else "void"

    def _closure_initializer(self, spec: _ClosureHelper) -> str:
        """Fat struct initializer for the closure value at its use site."""
        fields = [f"&{spec.helper_name}"]
        for cap in spec.captures:
            fields.append(f"&{cap.c_name}" if cap.kind == "by_ref" else cap.c_name)
        return f"({spec.struct_name}){{ {', '.join(fields)} }}"

    def _emit_closure_structs(self) -> list[str]:
        lines: list[str] = []
        for spec in self._closure_helpers:
            arg_cts = [self._cap_field_ct(cap) for cap in spec.captures]
            arg_cts += spec.param_types
            args = ", ".join(arg_cts) if arg_cts else "void"
            fields = [f"{spec.ret_type} (*fn)({args})"]
            fields += [
                self._decl(self._cap_field_ct(cap), cap.name) for cap in spec.captures
            ]
            lines.append(
                f"typedef struct {{ {'; '.join(fields)}; }} {spec.struct_name};"
            )
            lines.append("")
        return lines

    def _emit_closure_helper(self, spec: _ClosureHelper) -> list[str]:
        """Lower the closure body into its static callback in an isolated scope."""
        saved = (
            self._scopes,
            self._owned,
            self._scope_kinds,
            self._terminated,
            self._counter,
            self._ret_type,
            self._in_loop,
        )
        try:
            self._scopes = [{}]
            self._owned = [[]]
            self._scope_kinds = ["param"]
            self._terminated = [False]
            self._counter = 0
            self._ret_type = spec.ret_type
            self._in_loop = 0
            for i, cap in enumerate(spec.captures):
                if cap.kind == "by_ref":
                    # The callback receives a pointer; reads and writes go
                    # through the dereference so the outer scalar is updated.
                    c_name = f"(*cap{i})"
                else:
                    c_name = f"cap{i}"
                self._scopes[0][cap.name] = _Var(c_name=c_name, c_type=cap.c_type)
            for i, name in enumerate(spec.param_names):
                self._scopes[0][name] = _Var(c_name=f"a{i}", c_type=spec.param_types[i])
            lines = [
                f"static {spec.ret_type} {spec.helper_name}("
                f"{self._closure_arg_list(spec)}) {{"
            ]
            body = spec.body.body
            if isinstance(body, A.Block):
                lines.extend(
                    self._emit_block(
                        body, indent="    ", as_void_tail=(spec.ret_type == "void")
                    )
                )
            else:
                expr = self._expr(body)
                if spec.ret_type == "void":
                    lines.append(f"    (void)({expr});")
                else:
                    lines.append(f"    return {expr};")
            lines.append("}")
            return lines
        finally:
            (
                self._scopes,
                self._owned,
                self._scope_kinds,
                self._terminated,
                self._counter,
                self._ret_type,
                self._in_loop,
            ) = saved

    def _expr(self, node: A.Expr) -> str:
        if isinstance(node, A.Yield):
            if not self._generator:
                raise C99UnsupportedError("`yield` outside a generator", node.line)
            value = self._expr(node.value) if node.value is not None else "0"
            bits = self._gen_bits_expr(value, self._generator_elem_ct)
            call = f"pg_gen_yield({self._generator_var}, {bits})"
            return self._gen_value_expr(call, self._generator_elem_ct)
        if isinstance(node, A.LitInt):
            return self._int_literal(node)[0]
        if isinstance(node, A.LitFloat):
            return self._float_literal(node)[0]
        if isinstance(node, A.LitBool):
            return "1" if node.value else "0"
        if isinstance(node, A.LitStr):
            return _c_string_literal(node.value)
        if isinstance(node, A.MacroCall):
            if node.path == "asm":
                return self._asm(node)
            if node.path == "format":
                return self._format_macro(node)
            raise C99UnsupportedError(f"`{node.path}!` macro", node.line)
        if isinstance(node, A.MethodCall):
            return self._method_call(node)
        if isinstance(node, A.ArrayExpr):
            return self._vec_literal(node)
        if isinstance(node, A.TupleExpr):
            return self._tuple_expr(node)
        if isinstance(node, A.Index):
            return self._vec_index(node)
        if isinstance(node, A.StructLiteral):
            return self._struct_literal(node)
        if isinstance(node, A.Field):
            return self._field(node)
        if isinstance(node, A.Ident):
            local = self._lookup_local(node.name)
            if local is None and node.name in self._sigs:
                return self._sigs[node.name].c_name
            var = self._lookup(node.name, node.line)
            return f"(*{var.c_name})" if var.scalar_ref else var.c_name
        if isinstance(node, A.Path):
            constant = self._f64_constant(node)
            if constant is not None:
                return constant
            return self._enum_path_value(node)
        if isinstance(node, A.OptionSome):
            return self._option_some(node)
        if isinstance(node, A.OptionNone):
            return self._option_none(node)
        if isinstance(node, A.ResultOk):
            return self._result_ok(node)
        if isinstance(node, A.ResultErr):
            return self._result_err(node)
        if isinstance(node, A.Paren):
            return f"({self._expr(node.inner)})"
        if isinstance(node, A.Unary):
            return self._unary(node)
        if isinstance(node, A.Binary):
            return self._binary(node)
        if isinstance(node, A.Call):
            return self._call(node)
        if isinstance(node, A.Cast):
            return self._cast(node)
        if isinstance(node, A.MatchExpr):
            return self._match_expr(node)
        if isinstance(node, A.IfExpr):
            return self._if_value(node)
        if isinstance(node, A.Closure):
            spec = self._analyze_closure(node)
            return self._closure_initializer(spec)
        if isinstance(node, A.Try):
            return self._try_expr(node)
        named = _EXPR_LABELS.get(type(node).__name__)
        if named is not None:
            raise C99UnsupportedError(named, node.line)
        raise C99UnsupportedError(f"expression {type(node).__name__}", node.line)

    def _unary(self, node: A.Unary) -> str:
        if node.op == "-":
            return f"(-{self._expr(node.operand)})"
        if node.op == "!":
            return f"(!{self._expr(node.operand)})"
        if node.op in {"&", "&mut"}:
            if isinstance(node.operand, A.Ident):
                var = self._lookup_local(node.operand.name)
                if var is not None and var.scalar_ref:
                    return var.c_name
            raise C99UnsupportedError(f"reference operator `{node.op}`", node.line)
        if node.op == "*":
            if isinstance(node.operand, A.Ident):
                var = self._lookup_local(node.operand.name)
                if var is not None and var.scalar_ref:
                    return f"(*{var.c_name})"
            raise C99UnsupportedError("dereference of a non-reference", node.line)
        raise C99UnsupportedError(f"unary operator `{node.op}`", node.line)

    def _binary(self, node: A.Binary) -> str:
        left_ty = self._infer(node.left)
        right_ty = self._infer(node.right)
        if STRING_C_TYPE in (left_ty, right_ty):
            cmp = f"strcmp({self._expr(node.left)}, {self._expr(node.right)})"
            if node.op in ("==", "!="):
                return f"({cmp}{' == 0' if node.op == '==' else ' != 0'})"
            if node.op in ("<", "<=", ">", ">="):
                relation = {"<": "< 0", "<=": "<= 0", ">": "> 0", ">=": ">= 0"}[node.op]
                return f"({cmp} {relation})"
            if node.op == "+":
                if isinstance(node.left, A.LitStr) and isinstance(node.right, A.LitStr):
                    return _c_string_literal(node.left.value + node.right.value)
                if getattr(self, "_allow_concat", False):
                    return f"pg_string_concat({self._expr(node.left)}, {self._expr(node.right)})"
                raise C99UnsupportedError(
                    "string concatenation outside `let` needs ownership rules",
                    node.line,
                )
            raise C99UnsupportedError("string concatenation", node.line)
        c_op = BINARY_OPS.get(node.op)
        if c_op is None:
            raise C99UnsupportedError(f"binary operator `{node.op}`", node.line)
        code = f"({self._expr(node.left)} {c_op} {self._expr(node.right)})"
        if node.op in _WRAPPING_OPS:
            # `int8_t a = 127; a + 1` is 128 in C once the operands promote.
            # The operand that declares a narrow width owns the result, left
            # first, which is the rule the reference lane applies.
            for side in (left_ty, right_ty):
                if side in _NARROW_C_TYPES:
                    return f"(({side})({code}))"
        return code

    def _f64_constant(self, node: A.Path) -> str | None:
        """`f64::PI` and the rest of the constant table, as a C literal."""
        segments = node.segments
        if len(segments) != 2 or segments[0] not in ("f64", "f32"):
            return None
        return _F64_CONSTANTS.get(segments[1])

    def _numeric_method(
        self, node: A.MethodCall, receiver: str, receiver_type: str | None
    ) -> str | None:
        """The numeric surface both lanes agree on, written as C calls."""
        if receiver_type not in ("double", "long long", "float"):
            return None
        method = node.method
        args = [self._expr(arg) for arg in node.args]
        is_float = receiver_type in _FLOAT_C_TYPES
        if is_float and method in _F64_LIBM_CALLS and not args:
            return f"{_F64_LIBM_CALLS[method]}({receiver})"
        if method == "round" and not args:
            if not is_float:
                raise C99UnsupportedError("`round()` on an integer", node.line)
            return f"pg_num_round({receiver})"
        if method == "abs" and not args:
            return f"fabs({receiver})" if is_float else f"pg_num_abs_i64({receiver})"
        if method == "clamp" and len(args) == 2:
            if not is_float:
                raise C99UnsupportedError("`clamp()` on an integer", node.line)
            return f"pg_num_clamp_f64({receiver}, {args[0]}, {args[1]})"
        if method == "pow" and len(args) == 1:
            if not is_float:
                raise C99UnsupportedError("`pow()` on an integer", node.line)
            return f"pow({receiver}, {args[0]})"
        if method == "hypot" and len(args) == 1:
            if not is_float:
                raise C99UnsupportedError("`hypot()` on an integer", node.line)
            return f"hypot({receiver}, {args[0]})"
        if method in ("min", "max") and len(args) == 1:
            if not is_float:
                raise C99UnsupportedError(f"`{method}()` on an integer", node.line)
            helper = "pg_num_min_f64" if method == "min" else "pg_num_max_f64"
            return f"{helper}({receiver}, {args[0]})"
        return None

    def _method_call(self, node: A.MethodCall) -> str:
        if isinstance(node.receiver, A.Ident):
            slot = self._lookup_local(node.receiver.name)
            if slot is not None and slot.c_type == "pg_gen *":
                helper = (
                    f"{self._sigs[slot.gen_fn].c_name}_resume"
                    if slot.gen_fn in self._sigs
                    else "pg_gen_resume"
                )
                send_helper = (
                    f"{self._sigs[slot.gen_fn].c_name}_send"
                    if slot.gen_fn in self._sigs
                    else "pg_gen_send_step"
                )
                if node.method in ("resume", "next") and not node.args:
                    return f"{helper}({slot.c_name})"
                if node.method == "send" and len(node.args) == 1:
                    return f"{send_helper}({slot.c_name}, {self._expr(node.args[0])})"
                raise C99UnsupportedError(
                    f"`{node.method}()` on a generator", node.line
                )
        receiver_type = self._infer(node.receiver)
        if receiver_type is not None and receiver_type.startswith("pg_dyn_"):
            return self._dyn_method_call(node, receiver_type)
        receiver = self._expr(node.receiver)
        numeric = self._numeric_method(node, receiver, receiver_type)
        if numeric is not None:
            return numeric
        container = self._container_of(receiver_type)
        if container is not None:
            kind, name, key_ct = container
            rendered = self._container_method(node, receiver, kind, name, key_ct)
            if rendered is None:
                raise C99UnsupportedError(f"`{node.method}()` on `{kind}`", node.line)
            return rendered
        if receiver_type == STRING_C_TYPE:
            if node.method == "to_string" and not node.args:
                return receiver
            if node.method == "as_bytes" and not node.args:
                return receiver
            if node.method == "clone" and not node.args:
                return receiver
            if node.method == "len" and not node.args:
                return f"strlen({receiver})"
            if (
                node.method in ("index_of", "last_index_of", "find")
                and len(node.args) == 1
            ):
                mapped = {
                    "index_of": "index_of",
                    "find": "index_of",
                    "last_index_of": "last_index_of",
                }[node.method]
                return f"pg_string_{mapped}({receiver}, {self._expr(node.args[0])})"
            if (
                node.method in ("starts_with", "ends_with", "contains")
                and len(node.args) == 1
            ):
                return (
                    f"pg_string_{node.method}({receiver}, {self._expr(node.args[0])})"
                )
        elif self._is_vec_type(receiver_type):
            if node.method == "len" and not node.args:
                access = "->" if self._vec_ref_kind(node.receiver) is not None else "."
                return f"({receiver}{access}len)"
            if node.method == "is_empty" and not node.args:
                access = "->" if self._vec_ref_kind(node.receiver) is not None else "."
                return f"({receiver}{access}len == 0)"
            if node.method == "contains" and len(node.args) == 1:
                target = (
                    receiver
                    if self._vec_ref_kind(node.receiver) is not None
                    else f"&{receiver}"
                )
                return f"{receiver_type}_contains({target}, {self._expr(node.args[0])})"
            if node.method == "get":
                elem_ct = next(
                    ct for ct, name in self._vecs.items() if name == receiver_type
                )
                if elem_ct not in _CT_NAME:
                    raise C99UnsupportedError(
                        "`Vec::get()` over this element type", node.line
                    )
                if len(node.args) != 1:
                    raise C99UnsupportedError("`Vec::get()` takes one index", node.line)
                opt = self._options.setdefault(
                    elem_ct, f"pg_option_{_CT_NAME[elem_ct]}"
                )
                self._vec_methods[(receiver_type, "get")] = opt
                target = (
                    receiver
                    if self._vec_ref_kind(node.receiver) is not None
                    else f"&{receiver}"
                )
                return f"{receiver_type}_get({target}, {self._expr(node.args[0])})"
            if node.method in ("pop", "first", "last"):
                elem_ct = next(
                    ct for ct, name in self._vecs.items() if name == receiver_type
                )
                if elem_ct not in _CT_NAME:
                    raise C99UnsupportedError(
                        f"`Vec::{node.method}()` over this element type", node.line
                    )
                opt = self._options.setdefault(
                    elem_ct, f"pg_option_{_CT_NAME[elem_ct]}"
                )
                self._vec_methods[(receiver_type, node.method)] = opt
                if node.args:
                    raise C99UnsupportedError(
                        f"`Vec::{node.method}()` takes no arguments", node.line
                    )
                if node.method == "pop":
                    kind = self._vec_ref_kind(node.receiver)
                    if kind == "const":
                        raise C99UnsupportedError(
                            "`pop` on a borrowed `Vec`", node.line
                        )
                    target = receiver if kind == "mut" else f"&{receiver}"
                    return f"{receiver_type}_pop({target})"
                target = (
                    receiver
                    if self._vec_ref_kind(node.receiver) is not None
                    else f"&{receiver}"
                )
                return f"{receiver_type}_{node.method}({target})"
            if node.method == "remove":
                if len(node.args) != 1:
                    raise C99UnsupportedError("`remove` takes one index", node.line)
                if self._vec_ref_kind(node.receiver) == "const":
                    raise C99UnsupportedError("`remove` on a borrowed `Vec`", node.line)
                elem_ct = next(
                    ct for ct, name in self._vecs.items() if name == receiver_type
                )
                target = (
                    receiver
                    if self._vec_ref_kind(node.receiver) is not None
                    else f"&{receiver}"
                )
                return f"{receiver_type}_remove({target}, {self._expr(node.args[0])})"
            if node.method in ("push", "swap"):
                raise C99UnsupportedError(
                    f"`{node.method}` used in expression position", node.line
                )
        elif self._is_option_type(receiver_type):
            if node.method == "is_some" and not node.args:
                return f"({receiver}.tag == {receiver_type}_some)"
            if node.method == "is_none" and not node.args:
                return f"({receiver}.tag == {receiver_type}_none)"
            if node.method == "unwrap_or" and len(node.args) == 1:
                # A helper call, not a ternary: the receiver is evaluated once,
                # so `m.remove(k).unwrap_or(d)` does not remove twice.
                return (
                    f"{receiver_type}_unwrap_or({receiver}, {self._expr(node.args[0])})"
                )
            if node.method == "take" and not node.args:
                if not isinstance(node.receiver, A.Ident):
                    raise C99UnsupportedError(
                        "`Option::take()` needs a named receiver", node.line
                    )
                var = self._lookup_local(node.receiver.name)
                if var is not None and (var.borrowed_ref or var.mut_ref):
                    raise C99UnsupportedError(
                        "`Option::take()` on a borrowed `Option`", node.line
                    )
                return f"{receiver_type}_take(&{receiver})"
        elif self._is_result_type(receiver_type):
            if node.method == "is_ok" and not node.args:
                return f"({receiver}.tag == {receiver_type}_ok)"
            if node.method == "is_err" and not node.args:
                return f"({receiver}.tag == {receiver_type}_err)"
            if node.method == "unwrap_or" and len(node.args) == 1:
                return (
                    f"{receiver_type}_unwrap_or({receiver}, {self._expr(node.args[0])})"
                )
            if node.method in ("ok", "err") and not node.args:
                if not isinstance(node.receiver, A.Ident):
                    raise C99UnsupportedError(
                        f"`Result::{node.method}()` needs a named receiver",
                        node.line,
                    )
                ok_ct, err_ct = self._result_member_cts(receiver_type)
                ct = ok_ct if node.method == "ok" else err_ct
                if ct not in _CT_NAME:
                    raise C99UnsupportedError(
                        f"`Result::{node.method}()` over this payload type",
                        node.line,
                    )
                opt = self._options.setdefault(ct, f"pg_option_{_CT_NAME[ct]}")
                self._result_methods[(receiver_type, node.method)] = opt
                return f"{receiver_type}_as_{node.method}(&{receiver})"
        # Inherent impl methods on a struct value.
        struct_name = receiver_type[3:] if receiver_type.startswith("pg_") else None
        if struct_name is not None and struct_name in self._structs:
            fn_name = self._inherent_methods.get((struct_name, node.method))
            if fn_name is not None and fn_name in self._sigs:
                sig = self._sigs[fn_name]
                takes_self = self._inherent_method_self.get(
                    (struct_name, node.method), False
                )
                args = [self._expr(arg) for arg in node.args]
                if takes_self:
                    args = [receiver] + args
                if len(args) != len(sig.param_types):
                    raise C99UnsupportedError(
                        f"`{struct_name}::{node.method}()` argument count", node.line
                    )
                return f"{sig.c_name}({', '.join(args)})"
        raise C99UnsupportedError("method call", node.line)

    def _vec_ref_kind(self, receiver: A.Expr) -> str | None:
        """`const`/`mut` when the receiver is a Vec reference parameter."""
        if isinstance(receiver, A.Ident):
            var = self._lookup_local(receiver.name)
            if var is not None:
                if var.mut_ref:
                    return "mut"
                if var.borrowed_ref:
                    return "const"
        return None

    def _vec_literal(self, node: A.ArrayExpr) -> str:
        if not node.elems:
            return f"({self._vec_hint or VEC_C_TYPE}){{ 0, 0, 0 }}"
        elem_ct = self._infer(node.elems[0])
        if elem_ct not in VEC_ELEM_SLUGS:
            raise C99UnsupportedError("`Vec` element", node.line)
        for elem in node.elems[1:]:
            if self._infer(elem) != elem_ct:
                raise C99UnsupportedError("`Vec` element types", node.line)
        vec_type = self._vec_c_type(elem_ct)
        rendered = ", ".join(self._expr(elem) for elem in node.elems)
        count = len(node.elems)
        return f"{vec_type}_from(({elem_ct}[]){{ {rendered} }}, {count})"

    def _asm(self, node: A.MacroCall) -> str:
        """One `asm!` statement: gcc speaks the same AT&T dialect as the rest."""
        try:
            require_assembler()
            form = parse_asm(node)
        except AsmError as exc:
            raise C99UnsupportedError(exc.message, exc.line or node.line) from None
        outs = ", ".join(f'"+r"({self._expr(o)})' for o in form.outputs)
        ins = ", ".join(f'"r"({self._expr(o)})' for o in form.inputs)
        # gcc separates the three sections with colons; an empty one is legal.
        sections = [f": {outs}" if outs else ":", f": {ins}" if ins else ":"]
        if form.clobbers:
            sections.append(": " + ", ".join(f'"{c}"' for c in form.clobbers))
        outs_in = " ".join(sections)
        # gcc numbers operands `%0`, `%1`, … in the same order the language
        # does, so the shared `{k}` template only needs the sigil changed.
        template = form.template_with(lambda index: f"%{index}")
        return f'__asm__ volatile ("{template}" {outs_in})'

    def _vec_index(self, node: A.Index) -> str:
        receiver_type = self._infer(node.receiver)
        if receiver_type == STRING_C_TYPE:
            receiver = self._expr(node.receiver)
            idx = self._expr(node.index)
            return f"((long long)(unsigned char)({receiver}[{idx}]))"
        if self._is_array_type(receiver_type):
            length = self._array_length_of(receiver_type)
            receiver = self._expr(node.receiver)
            # A literal inside the declared length is already known to be in
            # range, and keeping the direct spelling keeps the emitted C of the
            # many `a[0]`/`a[1]` accesses readable. Anything else -- a dynamic
            # index, or a literal that falls off the end -- goes through the
            # same check the Vec path uses, because a raw C read past the array
            # returns whatever followed it in memory.
            if isinstance(node.index, A.LitInt) and 0 <= node.index.value < length:
                return f"({receiver}[{self._expr(node.index)}])"
            return f"({receiver}[pg_check_index({length}LL, {self._expr(node.index)})])"
        if not self._is_vec_type(receiver_type):
            raise C99UnsupportedError("indexing", node.line)
        vec_name = receiver_type
        access = "->" if self._vec_ref_kind(node.receiver) is not None else "."
        receiver = self._expr(node.receiver)
        # Every index goes through the check, including a literal one. A
        # `v[3]` on a three-element `Vec` used to be emitted as `data[3LL]`
        # because a non-negative literal was assumed to be in range; it read
        # the heap tail instead, and the number it returned changed with the
        # allocator (3206 on one machine, 11 on another, 0 on a third). A
        # dynamic or negative index counts from the end, like the Python lane,
        # and is bounded on both sides.
        call_receiver = f"(*{receiver})" if access == "->" else receiver
        return (
            f"({receiver}{access}data["
            f"{vec_name}_index({call_receiver}, {self._expr(node.index)})])"
        )

    def _struct_owns_heap(self, c_type: str, line: int, seen=None) -> bool:
        """True when a struct field owns a buffer that must be released.

        Nested structs are walked, so `struct Q { b: B }` reports true when
        `B` holds a `Vec`. ``seen`` stops a malformed recursive definition from
        looping; a struct cannot contain itself in this language.
        """
        name = self._struct_name(c_type, line)
        seen = set() if seen is None else seen
        if name in seen:
            return False
        seen.add(name)
        for _fname, field_type in self._structs.get(name, ()):
            if self._is_vec_type(field_type) or self._owns_heap_ct(field_type):
                return True
            if self._is_struct_type(field_type) and self._struct_owns_heap(
                field_type, line, seen
            ):
                return True
        return False

    def _struct_name(self, c_type: str | None, line: int) -> str:
        if c_type and c_type.startswith("pg_") and not self._is_vec_type(c_type):
            if c_type in self._closure_by_struct:
                # A closure's fields are the capture slots and the callback
                # pointer; the language has no syntax that reads them directly.
                raise C99UnsupportedError("field access on a closure value", line)
            return c_type[3:]
        raise C99UnsupportedError("field access on a non-struct", line)

    def _struct_literal(self, node: A.StructLiteral) -> str:
        union_fields = self._unions.get(node.path)
        if union_fields is not None:
            if len(node.fields) != 1:
                raise C99UnsupportedError(
                    f"union {node.path} literal with {len(node.fields)} fields "
                    "(a union literal names exactly one field)",
                    node.line,
                )
            fname, expr = node.fields[0]
            if fname not in dict(union_fields):
                raise C99UnsupportedError(f"field `{node.path}.{fname}`", node.line)
            return f"((pg_{node.path}){{ .{fname} = {self._expr(expr)} }})"
        fields = self._structs.get(node.path)
        if fields is None:
            raise C99UnsupportedError(f"unknown struct `{node.path}`", node.line)
        known = dict(fields)
        rendered: list[str] = []
        for fname, expr in node.fields:
            if fname not in known:
                raise C99UnsupportedError(f"field `{node.path}.{fname}`", node.line)
            if isinstance(expr, A.Ident):
                source = self._lookup_local(expr.name)
                if source is not None and self._drop_fn_name(source.c_type) is not None:
                    raise C99UnsupportedError(
                        f"moving `{expr.name}` into the field `{fname}` of "
                        f"`{node.path}` (build the field in place instead)",
                        node.line,
                    )
            rendered.append(f".{fname} = {self._expr(expr)}")
        return f"(pg_{node.path}){{ {', '.join(rendered)} }}"

    def _tuple_expr(self, node: A.TupleExpr) -> str:
        elems = [self._expr(e) for e in node.elems]
        # Infer the tuple type to get/register the struct.
        ct = self._infer(node)
        if ct is None or not ct.startswith("pg_tuple_"):
            raise C99UnsupportedError("tuple expression", node.line if hasattr(node, "line") else 0)
        name = ct[3:]
        fields = self._structs[name]
        inits = ", ".join(f".f{i} = {e}" for i, e in enumerate(elems))
        return f"(({ct}){{ {inits} }})"

    def _format_macro(self, node: A.MacroCall) -> str:
        if not node.args or not isinstance(node.args[0], A.LitStr):
            raise C99UnsupportedError("`format!` with a non-literal format string", node.line)
        template = node.args[0].value
        args = node.args[1:]
        # Escape percent signs so snprintf treats them as literals.
        template = template.replace("%", "%%")
        specifiers: list[str] = []
        for arg in args:
            ct = self._infer(arg)
            if ct == "long long" or ct in SCALAR_C_TYPES.values():
                if ct == "double" or ct == "float":
                    specifiers.append("%g")
                elif ct == "_Bool":
                    specifiers.append("%d")
                else:
                    specifiers.append("%lld")
            elif ct == STRING_C_TYPE:
                specifiers.append("%s")
            else:
                raise C99UnsupportedError(
                    f"`format!` argument of unsupported type `{ct}`", node.line
                )
        parts = template.split("{}")
        if len(parts) - 1 != len(specifiers):
            raise C99UnsupportedError(
                "`format!` placeholder/argument count mismatch", node.line
            )
        fmt_parts: list[str] = []
        for i, part in enumerate(parts):
            fmt_parts.append(part)
            if i < len(specifiers):
                fmt_parts.append(specifiers[i])
        c_fmt = "".join(fmt_parts)
        self._counter += 1
        tmp = f"_fmt{self._counter}"
        # Owned string arguments (e.g. pad2 results) are evaluated into
        # temporaries and freed after use, so they do not leak.
        owned_temps: list[tuple[str, str]] = []
        rendered_args: list[str] = []
        for i, arg in enumerate(args):
            expr = self._expr(arg)
            if self._node_allocates_string(arg):
                tname = f"_fa{self._counter}_{i}"
                owned_temps.append((tname, expr))
                rendered_args.append(tname)
            else:
                rendered_args.append(expr)
        args_str = (", " + ", ".join(rendered_args)) if rendered_args else ""
        # Correctly sized allocation: measure first, then allocate exactly.
        # Returned buffer is owned by the caller (freed at scope exit when bound
        # to a `let`).
        decls = "".join(f"char *{t} = {e}; " for t, e in owned_temps)
        frees = "".join(f"free({t}); " for t, _ in owned_temps)
        return (
            f"({{ "
            f"{decls}"
            f"int {tmp}_n = snprintf(NULL, 0, {_c_string_literal(c_fmt)}{args_str}); "
            f"if ({tmp}_n < 0) {tmp}_n = 0; "
            f"char *{tmp} = (char *)malloc((size_t){tmp}_n + 1); "
            f"snprintf({tmp}, (size_t){tmp}_n + 1, {_c_string_literal(c_fmt)}{args_str}); "
            f"{frees}"
            f"{tmp}; "
            f"}})"
        )

    def _field(self, node: A.Field) -> str:
        receiver_type = self._infer(node.receiver)
        struct_name = self._struct_name(receiver_type, node.line)
        if struct_name in self._unions:
            if node.name not in dict(self._unions[struct_name]):
                raise C99UnsupportedError(
                    f"field `{struct_name}.{node.name}`", node.line
                )
            return f"({self._expr(node.receiver)}.{node.name})"
        # Tuple field access: `.0`, `.1`, ... map to `f0`, `f1`, ...
        field_name = node.name
        if struct_name.startswith("tuple_") and node.name.isdigit():
            field_name = f"f{node.name}"
        fields = dict(self._structs[struct_name])
        if field_name not in fields:
            raise C99UnsupportedError(f"field `{struct_name}.{node.name}`", node.line)
        return f"({self._expr(node.receiver)}.{field_name})"

    def _match_pattern(self, pat: A.Pattern, scrut: str, line: int) -> str | None:
        if isinstance(pat, A.PatWildcard):
            return None
        if isinstance(pat, A.PatOr):
            tests: list[str] = []
            for alt in pat.alts:
                test = self._match_pattern(alt, scrut, line)
                if test is None:
                    return None
                tests.append(f"({test})")
            return "(" + " || ".join(tests) + ")"
        if isinstance(pat, A.PatRange):
            comparisons: list[str] = []
            if pat.start is not None:
                comparisons.append(f"{scrut} >= {self._expr(pat.start)}")
            if pat.end is not None:
                operator = "<=" if pat.inclusive else "<"
                comparisons.append(f"{scrut} {operator} {self._expr(pat.end)}")
            return " && ".join(comparisons) if comparisons else None
        if isinstance(pat, A.PatBinding):
            inner = self._match_pattern(pat.inner, scrut, line)
            return inner
        if isinstance(pat, A.PatLiteral) and isinstance(pat.value, A.LitInt):
            return f"{scrut} == {self._expr(pat.value)}"
        if isinstance(pat, A.PatPath):
            segments = pat.path.split("::")
            constant = self._enum_variant(segments, line)
            if len(segments) == 2 and not self._is_unit_enum(segments[0]):
                return f"{scrut}.tag == {constant}"
            return f"{scrut} == {constant}"
        raise C99UnsupportedError("`match` pattern", line)

    def _match_struct_pattern(
        self, pat: A.Pattern, scrut: str, c_type: str | None, line: int
    ) -> tuple[str | None, list[tuple[str, _Var]]]:
        """Lower a struct pattern (possibly nested) to one C condition.

        Every field pattern is evaluated against `scrut.<field>` and bindings
        name those member slots directly, so a nested pattern needs no
        temporary storage.
        """
        if isinstance(pat, A.PatWildcard):
            return None, []
        if isinstance(pat, A.PatIdent):
            if c_type is None:
                raise C99UnsupportedError("binding a pattern of unknown type", line)
            return None, [(pat.name, _Var(scrut, c_type))]
        if isinstance(pat, A.PatBinding):
            test, _ = self._match_struct_pattern(pat.inner, scrut, c_type, line)
            if c_type is None:
                raise C99UnsupportedError("binding a pattern of unknown type", line)
            return test, [(pat.name, _Var(scrut, c_type))]
        if isinstance(pat, A.PatLiteral):
            if isinstance(pat.value, A.LitInt):
                return f"{scrut} == {self._expr(pat.value)}", []
            if isinstance(pat.value, A.LitBool):
                value = "1" if pat.value.value else "0"
                return f"{scrut} == {value}", []
            if isinstance(pat.value, A.LitStr):
                return f"strcmp({scrut}, {self._expr(pat.value)}) == 0", []
            raise C99UnsupportedError("struct field literal pattern", line)
        if isinstance(pat, A.PatOr):
            tests: list[str] = []
            for alt in pat.alts:
                test, bindings = self._match_struct_pattern(alt, scrut, c_type, line)
                if bindings:
                    raise C99UnsupportedError(
                        "or-pattern alternatives that bind names", line
                    )
                if test is None:
                    return None, []
                tests.append(f"({test})")
            return "(" + " || ".join(tests) + ")", []
        if isinstance(pat, A.PatStruct):
            if c_type is None:
                raise C99UnsupportedError("struct pattern over an unknown type", line)
            struct_name = self._struct_name(c_type, line)
            fields = dict(self._structs.get(struct_name, []))
            tests: list[str] = []
            bindings: list[tuple[str, _Var]] = []
            for fname, field_pat in pat.fields:
                if fname not in fields:
                    raise C99UnsupportedError(
                        f"field `{struct_name}.{fname}` in a pattern", line
                    )
                test, nested = self._match_struct_pattern(
                    field_pat, f"({scrut}.{fname})", fields[fname], line
                )
                if test is not None:
                    tests.append(f"({test})")
                bindings.extend(nested)
            if not tests:
                return None, bindings
            return "(" + " && ".join(tests) + ")", bindings
        if isinstance(pat, A.PatRange):
            comparisons: list[str] = []
            if pat.start is not None:
                comparisons.append(f"{scrut} >= {self._expr(pat.start)}")
            if pat.end is not None:
                operator = "<=" if pat.inclusive else "<"
                comparisons.append(f"{scrut} {operator} {self._expr(pat.end)}")
            return " && ".join(comparisons) if comparisons else None, []
        raise C99UnsupportedError("struct field pattern", line)

    def _match_enum_pattern(
        self, pat: A.PatEnum, scrut: str, line: int
    ) -> tuple[str, list[tuple[str, _Var]]]:
        segments = pat.path.split("::")
        constant = self._enum_variant(segments, line)
        variant = self._variant(segments[0], segments[1], line)
        bindings: list[tuple[str, _Var]] = []
        if variant.payload:
            if len(pat.args) != len(variant.payload):
                raise C99UnsupportedError("enum destructuring pattern", line)
            for index, arg in enumerate(pat.args):
                if isinstance(arg, A.PatWildcard):
                    continue
                if not isinstance(arg, A.PatIdent):
                    raise C99UnsupportedError("enum destructuring pattern", line)
                member = (
                    f"{scrut}.payload.{variant.name}"
                    if len(variant.payload) == 1
                    else f"{scrut}.payload.{variant.name}.f{index}"
                )
                bindings.append((arg.name, _Var(member, variant.payload[index])))
        elif pat.args:
            raise C99UnsupportedError("unit variant matched with arguments", line)
        return f"{scrut}.tag == {constant}", bindings

    def _match_option_pattern(
        self, pat: A.Pattern, scrut: str, struct: str, line: int
    ) -> tuple[str, list[tuple[str, _Var]]]:
        payload_ct = self._option_payload_ct(struct)
        if isinstance(pat, A.PatEnum) and pat.path == "Some":
            if len(pat.args) != 1 or not isinstance(
                pat.args[0], (A.PatIdent, A.PatWildcard)
            ):
                raise C99UnsupportedError("Option destructuring pattern", line)
            bindings = []
            if isinstance(pat.args[0], A.PatIdent):
                bindings.append(
                    (pat.args[0].name, _Var(f"{scrut}.payload.some", payload_ct))
                )
            return f"{scrut}.tag == {struct}_some", bindings
        if isinstance(pat, A.PatPath) and pat.path == "None":
            return f"{scrut}.tag == {struct}_none", []
        raise C99UnsupportedError("`match` pattern", line)

    def _match_result_pattern(
        self, pat: A.Pattern, scrut: str, struct: str, line: int
    ) -> tuple[str, list[tuple[str, _Var]]]:
        ok_ct, err_ct = self._result_member_cts(struct)
        if isinstance(pat, A.PatEnum) and pat.path == "Ok":
            if len(pat.args) != 1 or not isinstance(
                pat.args[0], (A.PatIdent, A.PatWildcard)
            ):
                raise C99UnsupportedError("Result destructuring pattern", line)
            bindings = []
            if isinstance(pat.args[0], A.PatIdent):
                bindings.append((pat.args[0].name, _Var(f"{scrut}.payload.ok", ok_ct)))
            return f"{scrut}.tag == {struct}_ok", bindings
        if isinstance(pat, A.PatEnum) and pat.path == "Err":
            if len(pat.args) != 1 or not isinstance(
                pat.args[0], (A.PatIdent, A.PatWildcard)
            ):
                raise C99UnsupportedError("Result destructuring pattern", line)
            bindings = []
            if isinstance(pat.args[0], A.PatIdent):
                bindings.append(
                    (pat.args[0].name, _Var(f"{scrut}.payload.err", err_ct))
                )
            return f"{scrut}.tag == {struct}_err", bindings
        raise C99UnsupportedError("`match` pattern", line)

    def _match_expr(self, node: A.MatchExpr) -> str:
        scrut = self._expr(node.scrutinee)
        scrut_type = self._infer(node.scrutinee)
        exhaustive_variants: set[str] | None = None
        if scrut_type is not None and self._is_enum_type(scrut_type):
            exhaustive_variants = {v.name for v in self._enums[scrut_type[3:]]}
        elif scrut_type is not None and self._is_option_type(scrut_type):
            exhaustive_variants = {"some", "none"}
        elif scrut_type is not None and self._is_result_type(scrut_type):
            exhaustive_variants = {"ok", "err"}
        covered: set[str] = set()
        branches: list[tuple[str, str]] = []
        fallback: str | None = None
        for arm in node.arms:
            bindings: list[tuple[str, _Var]] = []
            if scrut_type is not None and self._is_option_type(scrut_type):
                pattern_test, bindings = self._match_option_pattern(
                    arm.pattern, scrut, scrut_type, node.line
                )
                covered.add("some" if isinstance(arm.pattern, A.PatEnum) else "none")
            elif scrut_type is not None and self._is_result_type(scrut_type):
                pattern_test, bindings = self._match_result_pattern(
                    arm.pattern, scrut, scrut_type, node.line
                )
                covered.add(
                    "ok"
                    if isinstance(arm.pattern, A.PatEnum) and arm.pattern.path == "Ok"
                    else "err"
                )
            elif isinstance(arm.pattern, A.PatStruct):
                pattern_test, bindings = self._match_struct_pattern(
                    arm.pattern, scrut, scrut_type, node.line
                )
            elif isinstance(arm.pattern, A.PatEnum):
                pattern_test, bindings = self._match_enum_pattern(
                    arm.pattern, scrut, node.line
                )
                segments = arm.pattern.path.split("::")
                if len(segments) == 2:
                    covered.add(segments[1])
            elif isinstance(arm.pattern, A.PatTuple):
                raise C99UnsupportedError(
                    "tuple `match` patterns are not supported on the C99 lane", node.line
                )
            elif isinstance(arm.pattern, A.PatSlice):
                raise C99UnsupportedError(
                    "slice `match` patterns are not supported on the C99 lane", node.line
                )
            elif isinstance(arm.pattern, A.PatIdent):
                pattern_test = None
                bindings = [
                    (
                        arm.pattern.name,
                        _Var(scrut, scrut_type or C_TYPES["i64"]),
                    )
                ]
            elif isinstance(arm.pattern, A.PatBinding):
                inner = arm.pattern.inner
                if isinstance(inner, A.PatWildcard):
                    pattern_test = None
                else:
                    pattern_test = self._match_pattern(inner, scrut, node.line)
                bindings = [
                    (
                        arm.pattern.name,
                        _Var(scrut, scrut_type or C_TYPES["i64"]),
                    )
                ]
                # Also collect inner binding if PatIdent inner
                if isinstance(inner, A.PatIdent) and inner.name not in {"_", ""}:
                    bindings.append(
                        (
                            inner.name,
                            _Var(scrut, scrut_type or C_TYPES["i64"]),
                        )
                    )
            else:
                pattern_test = self._match_pattern(arm.pattern, scrut, node.line)
                if isinstance(arm.pattern, A.PatPath):
                    segments = arm.pattern.path.split("::")
                    if len(segments) == 2:
                        covered.add(segments[1])
                elif isinstance(arm.pattern, A.PatOr):
                    for alt in arm.pattern.alts:
                        if isinstance(alt, A.PatPath):
                            segments = alt.path.split("::")
                            if len(segments) == 2:
                                covered.add(segments[1])
            self._push_scope("arm")
            # Match bindings alias the scrutinee's members; they own no storage
            # of their own, so this scope keeps an empty owned list.
            self._scopes[-1].update(bindings)
            try:
                guard = self._expr(arm.guard) if arm.guard is not None else None
                if pattern_test is not None and guard is not None:
                    condition = f"({pattern_test} && {guard})"
                elif pattern_test is not None:
                    condition = pattern_test
                elif guard is not None:
                    # A guarded wildcard can fail its guard, so it is a branch
                    # rather than the unconditional fallback.
                    condition = guard
                else:
                    condition = None
                body = self._expr(arm.body)
            finally:
                self._pop_scope()
            if condition is None:
                fallback = body
            else:
                branches.append((condition, body))
        if fallback is None:
            if exhaustive_variants is not None and covered == exhaustive_variants:
                result = branches[-1][1]
                branches = branches[:-1]
            else:
                raise C99UnsupportedError("non-exhaustive `match`", node.line)
        else:
            result = fallback
        for condition, body in reversed(branches):
            result = f"({condition} ? {body} : {result})"
        return result

    def _option_some(self, node: A.OptionSome) -> str:
        ct = self._infer(node.value)
        if ct not in _CT_NAME:
            raise C99UnsupportedError(
                "Option payload of an unsupported type", node.line
            )
        struct = self._options.setdefault(ct, f"pg_option_{_CT_NAME[ct]}")
        if self._ret_type and self._is_option_type(self._ret_type):
            struct = self._ret_type
            payload_ct = self._option_payload_ct(struct)
            arg = self._expr(node.value)
            if ct != payload_ct:
                arg = f"(({payload_ct})({arg}))"
            return f"({struct}){{ {struct}_some, {{ .some = {arg} }} }}"
        arg = self._expr(node.value)
        return f"({struct}){{ {struct}_some, {{ .some = {arg} }} }}"

    def _option_none(self, node: A.OptionNone) -> str:
        if self._ret_type and self._is_option_type(self._ret_type):
            struct = self._ret_type
            return f"({struct}){{ {struct}_none, {{ 0 }} }}"
        if len(self._options) != 1:
            raise C99UnsupportedError(
                "annotate the `None` constructor with its Option type", node.line
            )
        struct = next(iter(self._options.values()))
        return f"({struct}){{ {struct}_none, {{ 0 }} }}"

    def _result_ok(self, node: A.ResultOk) -> str:
        ct = self._infer(node.value)
        if ct not in _CT_NAME:
            raise C99UnsupportedError(
                "Result ok payload of an unsupported type", node.line
            )
        struct = self._result_struct_for(ct, "ok", node.line)
        arg = self._expr(node.value)
        return f"({struct}){{ {struct}_ok, {{ .ok = {arg} }} }}"

    def _result_err(self, node: A.ResultErr) -> str:
        ct = self._infer(node.value)
        if ct not in _CT_NAME:
            raise C99UnsupportedError(
                "Result err payload of an unsupported type", node.line
            )
        struct = self._result_struct_for(ct, "err", node.line)
        arg = self._expr(node.value)
        return f"({struct}){{ {struct}_err, {{ .err = {arg} }} }}"

    def _try_expr(self, node: A.Try) -> str:
        # `expr?` on a Result: evaluate, propagate Err by early return,
        # otherwise yield the Ok payload. Uses a GNU statement expression,
        # which the C99 lane's gcc/clang toolchain accepts under -std=c99.
        result_ct = self._infer(node.expr)
        if result_ct is None or result_ct not in self._results:
            raise C99UnsupportedError("`?` on a non-Result value", node.line)
        ok_ct, err_ct = self._results[result_ct]
        ret_ct = self._ret_type
        self._counter += 1
        tmp = f"_try{self._counter}"
        expr = self._expr(node.expr)
        if ret_ct == result_ct or ret_ct not in self._results:
            early = f"return {tmp};"
        else:
            early = f"return ({ret_ct}){{ {ret_ct}_err, {{ .err = {tmp}.payload.err }} }};"
        return (
            f"({{ {result_ct} {tmp} = {expr}; "
            f"if ({tmp}.tag == {result_ct}_err) {{ {early} }} "
            f"{tmp}.payload.ok; }})"
        )

    def _enum_path_value(self, node: A.Path) -> str:
        segments = node.segments
        if len(segments) != 2 or segments[0] not in self._enums:
            raise C99UnsupportedError(
                f"unknown enum variant `{'::'.join(segments)}`", node.line
            )
        enum_name, variant_name = segments
        variant = self._variant(enum_name, variant_name, node.line)
        constant = f"pg_{enum_name}_{variant_name}"
        if not variant.payload and self._is_unit_enum(enum_name):
            return constant
        return f"(pg_{enum_name}){{ {constant}, {{ 0 }} }}"

    def _enum_ctor(self, node: A.Call) -> str:
        segments = node.func.segments
        if len(segments) != 2:
            raise C99UnsupportedError(
                f"unknown enum variant `{'::'.join(segments)}`", node.line
            )
        enum_name, variant_name = segments
        variant = self._variant(enum_name, variant_name, node.line)
        constant = f"pg_{enum_name}_{variant_name}"
        if not variant.payload:
            if node.args:
                raise C99UnsupportedError(
                    "unit variant called with arguments", node.line
                )
            if self._is_unit_enum(enum_name):
                return constant
            return f"(pg_{enum_name}){{ {constant}, {{ 0 }} }}"
        if len(node.args) != len(variant.payload):
            raise C99UnsupportedError(
                f"payload variant expects {len(variant.payload)} argument(s)", node.line
            )
        args = [self._expr(arg) for arg in node.args]
        if len(args) == 1:
            return (
                f"(pg_{enum_name}){{ {constant}, {{ .{variant_name} = {args[0]} }} }}"
            )
        members = ", ".join(f".f{index} = {arg}" for index, arg in enumerate(args))
        return (
            f"(pg_{enum_name}){{ {constant}, {{ .{variant_name} = {{ {members} }} }} }}"
        )

    def _container_literal(self, node: A.Call) -> str | None:
        """`HashMap::new()` and `HashSet::new()`, typed by hint or by its own args."""
        segments = node.func.segments
        if len(segments) != 2 or segments[1] not in {"new", "with_capacity"}:
            return None
        root = segments[0]
        if root == "Vec":
            # `Vec::new()` is the same value an empty `vec![]` is; the element
            # type comes from the binding's annotation, which reaches the
            # emitter as `_vec_hint`. Without one there is nothing to spell:
            # this lane has no generic vector to fall back on.
            c_type = self._vec_hint
            if c_type is None:
                raise C99UnsupportedError(
                    "`Vec::new()` without an annotation to pin its element type",
                    node.line,
                )
            return f"({c_type}){{ 0, 0, 0 }}"
        if root not in {"HashMap", "Map", "HashSet", "Set"}:
            return None
        c_type = None
        if node.func.generic_args:
            c_type = self._container_c_type(
                A.TypeName(
                    name=root,
                    args=list(node.func.generic_args),
                    line=node.line,
                    col=getattr(node, "col", 0),
                ),
                node.line,
            )
        if c_type is None:
            c_type = self._container_hint
        if c_type is None:
            raise C99UnsupportedError(
                f"`{root}::new()` without a type annotation to pin its arguments",
                node.line,
            )
        return f"({c_type}){{0}}"

    def _container_method(
        self, node: A.MethodCall, receiver: str, kind: str, name: str, key_ct: str
    ) -> str | None:
        """Map/set methods, written as calls into the generated helpers."""
        method = node.method
        args = [self._expr(arg) for arg in node.args]
        kind_of_ref = self._vec_ref_kind(node.receiver)
        target = receiver if kind_of_ref is not None else f"&{receiver}"
        if kind == "map":
            if method == "insert" and len(args) == 2:
                return f"{name}_insert({target}, {args[0]}, {args[1]})"
            if method in {"get", "remove"} and len(args) == 1:
                return f"{name}_{method}({target}, {args[0]})"
            if method == "contains_key" and len(args) == 1:
                return f"{name}_contains_key({target}, {args[0]})"
            if method == "len" and not args:
                return f"{name}_len({target})"
            if method == "is_empty" and not args:
                return f"{name}_is_empty({target})"
            return None
        if method == "insert" and len(args) == 1:
            return f"{name}_insert({target}, {args[0]})"
        if method == "contains" and len(args) == 1:
            return f"{name}_contains({target}, {args[0]})"
        if method == "remove" and len(args) == 1:
            return f"{name}_remove({target}, {args[0]})"
        if method == "len" and not args:
            return f"{name}_len({target})"
        if method == "is_empty" and not args:
            return f"{name}_is_empty({target})"
        return None

    _PRINT_BUILTINS: ClassVar[dict[str, tuple[bool, bool]]] = {
        "print": (False, False),
        "println": (False, False),
        "eprint": (True, False),
        "eprintln": (True, False),
        "print_debug": (False, True),
    }

    def _print_arg(self, arg: A.Expr, debug: bool) -> tuple[str, str]:
        """Return the C format specifier and expression for one print value."""
        if isinstance(arg, A.LitStr):
            return ('"%s"' if debug else "%s"), _c_string_literal(arg.value)
        if isinstance(arg, A.LitBool):
            truth = "1" if arg.value else "0"
            return "%s", f'({truth} ? "true" : "false")'
        if isinstance(arg, A.LitInt):
            return "%lld", self._expr(arg)
        if isinstance(arg, A.LitFloat):
            return "%g", self._expr(arg)
        if isinstance(arg, A.Binary) and arg.op in {
            "==",
            "!=",
            "<",
            "<=",
            ">",
            ">=",
            "&&",
            "||",
        }:
            return "%s", f'(({self._expr(arg)}) ? "true" : "false")'
        if isinstance(arg, A.Binary):
            ct = self._infer(arg)
            if ct in {"long long", "int", "short", "char"}:
                return "%lld", f"((long long){self._expr(arg)})"
            if ct in {"double", "float"}:
                return "%g", f"((double){self._expr(arg)})"
        if isinstance(arg, A.Ident):
            local = self._lookup_local(arg.name)
            if local is not None:
                c_type = local.c_type
                if c_type == "const char *":
                    value = self._expr(arg)
                    if debug:
                        return "%s", f"__poly_debug_str({value})"
                    return "%s", value
                if c_type == "bool":
                    return "%s", f'({self._expr(arg)} ? "true" : "false")'
                if c_type in {"long long", "int", "short", "char"}:
                    return "%lld", f"((long long){self._expr(arg)})"
                if c_type in {"double", "float"}:
                    return "%g", f"((double){self._expr(arg)})"
        raise C99UnsupportedError(
            "print value on the c99 backend (only scalars and strings are "
            "supported; use the python or native lane for aggregates)",
            getattr(arg, "line", 0),
        )

    def _print_builtin(self, node: A.Call) -> str | None:
        assert isinstance(node.func, A.Ident)
        if node.func.name in {"try_print", "try_eprint"}:
            raise C99UnsupportedError(
                "`try_print`/`try_eprint` on the c99 lane; the WASI-style "
                "stdout stream has no recoverable write error here",
                node.line,
            )
        kind = self._PRINT_BUILTINS.get(node.func.name)
        if kind is None:
            return None
        stderr, debug = kind
        values: list[A.Expr] = []
        sep = " "
        end = "\n"
        names = list(node.arg_names) + [None] * (len(node.args) - len(node.arg_names))
        for name, arg in zip(names, node.args):
            if name is None:
                values.append(arg)
            elif isinstance(arg, A.LitStr):
                if name == "sep":
                    sep = arg.value
                elif name == "end":
                    end = arg.value
            else:
                raise C99UnsupportedError(
                    "`sep`/`end` must be string literals", node.line
                )
        specs: list[str] = []
        rendered: list[str] = []
        if getattr(node, "inline_format", False) and isinstance(node.args[0], A.LitStr):
            template = node.args[0].value
            pieces = template.split("{}")
            body = [pieces[0].replace("%", "%%")]
            hole_args = [arg for name, arg in zip(names, node.args) if name is None][1:]
            for arg, literal in zip(hole_args, pieces[1:]):
                spec, text = self._print_arg(arg, debug)
                body.append(spec)
                body.append(literal.replace("%", "%%"))
                rendered.append(text)
            fmt = _c_string_literal("".join(body) + end)
            target = "stderr" if stderr else "stdout"
            call = f"fprintf({target}, {fmt}"
            if rendered:
                call += ", " + ", ".join(rendered)
            call += ")"
            if end != "\n":
                return f"(fflush({target}), {call})"
            return call
        for arg in values:
            spec, text = self._print_arg(arg, debug)
            specs.append(spec)
            rendered.append(text)
        pieces: list[str] = []
        for index, (spec, _text) in enumerate(zip(specs, rendered)):
            if index:
                pieces.append(sep.replace("%", "%%"))
            pieces.append(spec)
        pieces.append(end)
        fmt = _c_string_literal("".join(pieces))
        target = "stderr" if stderr else "stdout"
        call = f"fprintf({target}, {fmt}"
        if rendered:
            call += ", " + ", ".join(rendered)
        call += ")"
        if end != "\n":
            return f"(fflush({target}), {call})"
        return call

    def _call(self, node: A.Call) -> str:
        if isinstance(node.func, A.Ident):
            printed = self._print_builtin(node)
            if printed is not None:
                return printed
        if isinstance(node.func, A.Path):
            segments = node.func.segments
            if segments in (["std", "cmp", "max"], ["std", "cmp", "min"]):
                if len(node.args) != 2:
                    raise C99UnsupportedError(
                        f"`{'::'.join(segments)}` needs two arguments", node.line
                    )
                left, right = (self._expr(arg) for arg in node.args)
                if segments[-1] == "max":
                    return f"(({left}) > ({right}) ? ({left}) : ({right}))"
                return f"(({left}) < ({right}) ? ({left}) : ({right}))"
            container = self._container_literal(node)
            if container is not None:
                return container
            # Inherent associated function / method call by path: `Struct::method(...)`.
            if len(segments) == 2 and segments[0] in self._structs:
                fn_name = self._inherent_methods.get((segments[0], segments[1]))
                if fn_name is not None and fn_name in self._sigs:
                    sig = self._sigs[fn_name]
                    takes_self = self._inherent_method_self.get(
                        (segments[0], segments[1]), False
                    )
                    # Associated functions don't take self; method-by-path is not
                    # supported (receiver unknown), so only associated fns here.
                    if not takes_self:
                        args = [
                            self._call_arg(fn_name, sig, i, arg)
                            for i, arg in enumerate(node.args)
                        ]
                        if len(args) != len(sig.param_types):
                            raise C99UnsupportedError(
                                f"`{'::'.join(segments)}` argument count", node.line
                            )
                        return f"{sig.c_name}({', '.join(args)})"
            return self._enum_ctor(node)
        if not isinstance(node.func, A.Ident):
            raise C99UnsupportedError("call to a non-name", node.line)
        name = node.func.name
        if name in {
            "__time_now_ms",
            "__time_now_ns",
            "__time_monotonic_ms",
            "__time_monotonic_ns",
        }:
            args = [self._expr(arg) for arg in node.args]
            return f"{name}({', '.join(args)})"
        if name == "__time_sleep_ms":
            args = [self._expr(arg) for arg in node.args]
            return f"{name}({', '.join(args)})"
        if name == "panic":
            if len(node.args) != 1:
                raise C99UnsupportedError(
                    f"`panic` with {len(node.args)} arguments (expected one message)",
                    node.line,
                )
            return f"pg_panic({self._expr(node.args[0])})"
        local = self._lookup_local(name)
        if local is not None and "(*)" in local.c_type:
            args = [self._expr(arg) for arg in node.args]
            return f"{local.c_name}({', '.join(args)})"
        if local is not None and local.c_type in self._closure_by_struct:
            spec = self._closure_by_struct[local.c_type]
            if len(node.args) != len(spec.param_types):
                raise C99UnsupportedError(
                    f"call to closure `{name}` with {len(node.args)} arguments "
                    f"(declared with {len(spec.param_types)})",
                    node.line,
                )
            cap_fields = [f"{local.c_name}.{cap.name}" for cap in spec.captures]
            args = [self._expr(arg) for arg in node.args]
            return f"{local.c_name}.fn({', '.join(cap_fields + args)})"
        sig = self._sigs.get(name)
        if sig is None:
            skipped = self._skipped_reasons.get(name)
            if skipped is not None:
                raise C99UnsupportedError(
                    f"call to skipped stdlib function `{name}`: {skipped.feature}",
                    node.line,
                )
            raise C99UnsupportedError(
                f"call to `{name}` (only functions declared in this program)", node.line
            )
        if len(node.args) != len(sig.param_types):
            raise C99UnsupportedError(
                f"call to `{name}` with {len(node.args)} arguments "
                f"(declared with {len(sig.param_types)})",
                node.line,
            )
        args = [
            self._call_arg(name, sig, index, arg) for index, arg in enumerate(node.args)
        ]
        return f"{sig.c_name}({', '.join(args)})"

    def _call_arg(self, name: str, sig: _FnSig, index: int, arg: A.Expr) -> str:
        """Emit one argument; an `own` parameter takes the buffer over."""
        if index in sig.ptr_params or index in sig.mut_ptr_params:
            if (
                isinstance(arg, A.Unary)
                and arg.op == "&"
                and index in sig.mut_ptr_params
            ):
                raise C99UnsupportedError(
                    f"passing an immutable borrow to the `&mut` parameter of `{name}`",
                    arg.line,
                )
            if (
                isinstance(arg, A.Unary)
                and arg.op == "&mut"
                and index in sig.ptr_params
            ):
                raise C99UnsupportedError(
                    f"passing a mutable borrow to the `&` parameter of `{name}`",
                    arg.line,
                )
            target = (
                arg.operand
                if isinstance(arg, A.Unary) and arg.op in ("&", "&mut")
                else arg
            )
            if isinstance(target, A.Ident):
                var = self._lookup_local(target.name)
                if var is not None and var.scalar_ref:
                    return var.c_name
                if var is not None and self._is_vec_type(var.c_type):
                    if var.mut_ref or var.borrowed_ref:
                        return var.c_name
                    if isinstance(arg, A.Unary):
                        return f"&{var.c_name}"
                    raise C99UnsupportedError(
                        f"passing `{target.name}` by move to the borrowed "
                        f"parameter of `{name}`",
                        arg.line,
                    )
                if var is not None and (
                    var.c_type in SCALAR_C_TYPES.values()
                    or var.c_type == STRING_C_TYPE
                ):
                    if not isinstance(arg, A.Unary):
                        raise C99UnsupportedError(
                            f"passing `{target.name}` by move to the borrowed "
                            f"parameter of `{name}`",
                            arg.line,
                        )
                    return f"&{var.c_name}"
            raise C99UnsupportedError(
                f"passing a temporary to the borrowed parameter of `{name}`",
                arg.line,
            )
        if "(*)" in sig.param_types[index]:
            if isinstance(arg, A.Ident):
                target = self._lookup_local(arg.name)
                if target is not None:
                    return target.c_name
                if arg.name in self._sigs:
                    return self._sigs[arg.name].c_name
            raise C99UnsupportedError(
                f"passing a temporary to the function-pointer parameter of `{name}`",
                arg.line,
            )
        if index not in sig.owned_params:
            return self._expr(arg)
        if isinstance(arg, A.Ident):
            var = self._lookup_local(arg.name)
            if var is not None and var.owned_string and not var.moved:
                var.moved = True
                for owned_list in self._owned:
                    if var in owned_list:
                        owned_list.remove(var)
                return var.c_name
            raise C99UnsupportedError(
                f"passing a borrowed String to the `own` parameter of `{name}`",
                arg.line,
            )
        if (
            isinstance(arg, A.Call)
            and isinstance(arg.func, A.Ident)
            and getattr(self._sigs.get(arg.func.name), "owned_ret", False)
        ):
            allowed = getattr(self, "_allow_owned_call", False)
            self._allow_owned_call = True
            try:
                return self._expr(arg)
            finally:
                self._allow_owned_call = allowed
        raise C99UnsupportedError(
            f"passing a borrowed String to the `own` parameter of `{name}`",
            arg.line,
        )

    def _cast(self, node: A.Cast) -> str:
        target = self._type_of(node.ty, node.line)
        if target == "void":
            raise C99UnsupportedError("cast to `()`", node.line)
        return f"(({target})({self._expr(node.expr)}))"

    def _if_value(self, node: A.IfExpr) -> str:
        """`if` in value position, as a C conditional expression.

        Only the shape ``if c { a } else { b }`` where both branches are a bare
        tail expression is representable; anything with statements in the branch
        would need a temporary and a statement form, which this emitter does not
        build.
        """
        if node.then_block.stmts:
            raise C99UnsupportedError(
                "`if` used as a value with statements in the branch", node.line
            )
        then_tail = node.then_block.tail
        if then_tail is None:
            raise C99UnsupportedError(
                "`if` used as a value with a unit branch", node.line
            )
        else_branch = node.else_branch
        if isinstance(else_branch, A.Block):
            if else_branch.stmts or else_branch.tail is None:
                raise C99UnsupportedError(
                    "`if` used as a value with statements in the branch", node.line
                )
            else_expr = self._expr(else_branch.tail)
        elif else_branch is None:
            raise C99UnsupportedError("`if` used as a value without `else`", node.line)
        else:
            else_expr = self._expr(else_branch)
        return f"({self._expr(node.cond)} ? {self._expr(then_tail)} : {else_expr})"

    # ---- inference ---------------------------------------------------------

    def _infer(self, node: A.Expr | None) -> str | None:
        """Best-effort C type of an expression, or None when undecidable."""
        if node is None:
            return None
        if isinstance(node, A.Try):
            result_ct = self._infer(node.expr)
            if result_ct is not None and result_ct in self._results:
                return self._results[result_ct][0]
            return None
        if isinstance(node, A.MacroCall):
            if node.path == "format":
                return STRING_C_TYPE
            return None
        if isinstance(node, A.Yield):
            return C_TYPES["i64"]
        if (
            isinstance(node, A.MethodCall)
            and isinstance(node.receiver, A.Ident)
            and node.method in ("resume", "next", "send")
        ):
            slot = self._lookup_local(node.receiver.name)
            if slot is not None and slot.c_type == "pg_gen *":
                return "pg_option_i64"
        if isinstance(node, (A.LitInt,)):
            return self._int_literal(node)[1]
        if isinstance(node, A.LitFloat):
            return self._float_literal(node)[1]
        if isinstance(node, A.LitBool):
            return C_TYPES["bool"]
        if isinstance(node, A.LitStr):
            return STRING_C_TYPE
        if isinstance(node, A.Closure):
            return self._analyze_closure(node).struct_name
        if isinstance(node, A.MethodCall):
            if node.method == "to_string" and not node.args:
                return STRING_C_TYPE
            if node.method == "as_bytes" and not node.args:
                recv = self._infer(node.receiver)
                if recv == STRING_C_TYPE:
                    return STRING_C_TYPE
            if node.method == "clone" and not node.args:
                recv = self._infer(node.receiver)
                if recv == STRING_C_TYPE:
                    return STRING_C_TYPE
            receiver_type = self._infer(node.receiver)
            container = self._container_of(receiver_type)
            if container is not None:
                kind, _name, _key = container
                if node.method == "len" and not node.args:
                    return C_TYPES["i64"]
                if node.method in {"is_empty", "contains", "contains_key"}:
                    return C_TYPES["bool"]
                if kind == "map" and node.method in {"get", "remove", "insert"}:
                    return "pg_option_i64"
                if kind == "set" and node.method in {"insert", "remove"}:
                    return C_TYPES["bool"]
            if node.method == "len" and not node.args:
                return C_TYPES["i64"]
            if node.method == "is_empty" and not node.args:
                return C_TYPES["bool"]
            if node.method in ("contains", "starts_with", "ends_with") and (
                len(node.args) == 1
            ):
                return C_TYPES["bool"]
            if node.method in ("pop", "first", "last", "get") and (
                not node.args if node.method != "get" else len(node.args) == 1
            ):
                receiver_type = self._infer(node.receiver)
                if receiver_type in self._vecs.values():
                    elem_ct = next(
                        ct for ct, name in self._vecs.items() if name == receiver_type
                    )
                    return f"pg_option_{_CT_NAME[elem_ct]}"
            if node.method == "remove" and len(node.args) == 1:
                receiver_type = self._infer(node.receiver)
                if receiver_type in self._vecs.values():
                    return next(
                        ct for ct, name in self._vecs.items() if name == receiver_type
                    )
            receiver_type = self._infer(node.receiver)
            if self._is_option_type(receiver_type):
                if node.method in ("is_some", "is_none") and not node.args:
                    return C_TYPES["bool"]
                if node.method == "take" and not node.args:
                    return receiver_type
                if node.method == "unwrap_or" and len(node.args) == 1:
                    return self._option_payload_ct(receiver_type)
            if self._is_result_type(receiver_type):
                if node.method in ("is_ok", "is_err") and not node.args:
                    return C_TYPES["bool"]
                if node.method == "unwrap_or" and len(node.args) == 1:
                    return self._result_member_cts(receiver_type)[0]
                if node.method in ("ok", "err") and not node.args:
                    ok_ct, err_ct = self._result_member_cts(receiver_type)
                    ct = ok_ct if node.method == "ok" else err_ct
                    if ct in _CT_NAME:
                        return self._options.setdefault(ct, f"pg_option_{_CT_NAME[ct]}")
                    return None
            # Inherent methods on a struct value.
            struct_name = (
                receiver_type[3:] if (receiver_type or "").startswith("pg_") else None
            )
            if struct_name is not None and struct_name in self._structs:
                fn_name = self._inherent_methods.get((struct_name, node.method))
                if fn_name is not None and fn_name in self._sigs:
                    return self._sigs[fn_name].ret_type
            return None
        if isinstance(node, A.ArrayExpr):
            if not node.elems:
                return VEC_C_TYPE
            elem_ct = self._infer(node.elems[0])
            if elem_ct in VEC_ELEM_SLUGS and all(
                self._infer(elem) == elem_ct for elem in node.elems
            ):
                return self._vec_c_type(elem_ct)
            return None
        if isinstance(node, A.Index):
            return C_TYPES["i64"]
        if isinstance(node, A.StructLiteral):
            if node.path in self._structs or node.path in self._unions:
                return f"pg_{node.path}"
            return None
        if isinstance(node, A.TupleExpr):
            elems = [self._infer(e) for e in node.elems]
            if all(e is not None for e in elems):
                return self._register_tuple_cts(elems, node.line if hasattr(node, "line") else 0)
            return None
        if isinstance(node, A.Field):
            receiver_type = self._infer(node.receiver)
            if (
                receiver_type
                and receiver_type.startswith("pg_")
                and not self._is_vec_type(receiver_type)
                and receiver_type not in self._closure_by_struct
            ):
                fields = dict(self._structs[receiver_type[3:]])
                field_name = node.name
                if receiver_type[3:].startswith("tuple_") and node.name.isdigit():
                    field_name = f"f{node.name}"
                return fields.get(field_name)
            return None
        if isinstance(node, A.Ident):
            for scope in reversed(self._scopes):
                if node.name in scope:
                    return scope[node.name].c_type
            if node.name in self._consts:
                return self._consts[node.name].c_type
            return None
        if isinstance(node, A.Path):
            if len(node.segments) == 2 and node.segments[0] in self._enums:
                return f"pg_{node.segments[0]}"
            return None
        if isinstance(node, A.OptionSome):
            ct = self._infer(node.value)
            if ct in _CT_NAME:
                struct = f"pg_option_{_CT_NAME[ct]}"
                self._options.setdefault(ct, struct)
                return struct
            return None
        if isinstance(node, A.OptionNone):
            return None
        if isinstance(node, A.ResultOk):
            ct = self._infer(node.value)
            matches = [s for s, (ok_ct, _) in self._results.items() if ok_ct == ct]
            return matches[0] if len(matches) == 1 else None
        if isinstance(node, A.ResultErr):
            ct = self._infer(node.value)
            matches = [s for s, (_, err_ct) in self._results.items() if err_ct == ct]
            return matches[0] if len(matches) == 1 else None
        if isinstance(node, A.Paren):
            return self._infer(node.inner)
        if isinstance(node, A.Cast):
            try:
                return self._type_of(node.ty, node.line)
            except C99UnsupportedError:
                return None
        if isinstance(node, A.Call):
            if isinstance(node.func, A.Path):
                segments = node.func.segments
                if segments in (["std", "cmp", "max"], ["std", "cmp", "min"]):
                    return self._infer(node.args[0]) if node.args else C_TYPES["i64"]
                if len(segments) == 2:
                    enum_name = segments[0]
                    if enum_name in self._enums:
                        return f"pg_{enum_name}"
                    fn_name = self._inherent_methods.get((segments[0], segments[1]))
                    if fn_name is not None and fn_name in self._sigs:
                        return self._sigs[fn_name].ret_type
            if isinstance(node.func, A.Ident) and node.func.name in self._sigs:
                return self._sigs[node.func.name].ret_type
            if isinstance(node.func, A.Ident) and node.func.name in {
                "__time_now_ms",
                "__time_now_ns",
                "__time_monotonic_ms",
                "__time_monotonic_ns",
            }:
                return C_TYPES["i64"]
            if isinstance(node.func, A.Ident) and node.func.name == "__time_sleep_ms":
                return "void"
            return None
        if isinstance(node, A.Unary):
            if node.op == "!":
                return C_TYPES["bool"]
            if node.op == "-":
                return self._infer(node.operand)
            return None
        if isinstance(node, A.Binary):
            if node.op in COMPARISON_OPS:
                return C_TYPES["bool"]
            left = self._infer(node.left)
            right = self._infer(node.right)
            if left is None or right is None:
                return None
            if node.op == "+" and STRING_C_TYPE in (left, right):
                return STRING_C_TYPE
            if left in _FLOAT_C_TYPES or right in _FLOAT_C_TYPES:
                if node.op in BITWISE_OPS:
                    return None
                if C_TYPES["f64"] in (left, right):
                    return C_TYPES["f64"]
                return C_TYPES["f32"]
            if left == C_TYPES["bool"] and right == C_TYPES["bool"]:
                return None
            if left in _INT_C_TYPES and right in _INT_C_TYPES:
                return max(_INT_PROMOTION[left], _INT_PROMOTION[right])
            return C_TYPES["i64"]
        if isinstance(node, A.IfExpr) and not node.then_block.stmts:
            then_type = self._infer(node.then_block.tail)
            else_branch = node.else_branch
            if isinstance(else_branch, A.Block) and not else_branch.stmts:
                else_type = self._infer(else_branch.tail)
            elif else_branch is not None and not isinstance(else_branch, A.Block):
                else_type = self._infer(else_branch)
            else:
                return None
            if then_type is not None and then_type == else_type:
                return then_type
            return None
        return None


def emit(program: A.Program) -> str:
    """Return the C translation unit for ``program``.

    Generic functions and structs are monomorphized first, so the emitter only
    ever sees concrete declarations: ``max<T>`` reaches it as ``max_i64`` and
    ``max_f64`` rather than as a type parameter it cannot represent.
    """
    check_dyn_bound_ambiguity(program)
    return CCodeGen(program=monomorphize(program)).emit()


__all__ = ["BINARY_OPS", "C_TYPES", "C99UnsupportedError", "CCodeGen", "emit"]
