"""The shared type facts every lane reads.

The type pass (this module's :func:`annotate`) walks the shared IR once and
stores a :class:`Ty` on every expression and pattern.  Lanes do not infer: the
Python lane erases types, the C and Zig lanes need them for declarations, and
neither is allowed to guess.  When the pass cannot settle a type it stores
``UNKNOWN``; a lane that needs a real type there reports the node instead of
defaulting to ``i64``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# The type itself
# ---------------------------------------------------------------------------

SCALARS = frozenset({"i64", "f64", "bool", "char", "str", "bytes", "unit"})
INTEGERS = frozenset({"i64"})

#: Declared width and signedness for the fixed-width integer spellings.
#: The arithmetic whose result wraps at a narrow operand's width.
_WRAPPING_OPS = frozenset({"+", "-", "*", "/", "%", "&", "|", "^", "<<"})

INT_WIDTHS: dict[str, tuple[int, bool]] = {
    "i8": (8, True),
    "i16": (16, True),
    "i32": (32, True),
    "i64": (64, True),
    "u8": (8, False),
    "u16": (16, False),
    "u32": (32, False),
    "u64": (64, False),
}


@dataclass(frozen=True)
class Ty:
    """A resolved type.

    ``kind`` names the shape; ``args`` holds element/parameter types; ``name``
    carries the struct or nominal type name.  ``unknown`` keeps the spelling the
    front end could not resolve so a report can quote it.
    """

    kind: str
    args: tuple[Ty, ...] = ()
    name: str = ""
    mutable: bool = False
    #: The unit annotation the source wrote (`f64<km>` -> ``"km"``).  The
    #: lanes erase it, but a cast between two units needs it to recover the
    #: scale factor, so it survives parsing here.
    unit: str | None = None
    #: Declared integer width and signedness.  Neither takes part in equality:
    #: every lane still stores an integer in 64 bits and a check for `ty == I64`
    #: means "this is an integer".  What they change is the arithmetic a lane
    #: has to emit — a narrow integer wraps at its own width, and a lane that
    #: only sees `i64` cannot tell `i8` from `i64` and emits the wrong one.
    bits: int = field(default=64, compare=False)
    signed: bool = field(default=True, compare=False)

    @property
    def int_spelling(self) -> str:
        """The width the source declared, as the spelling it wrote."""
        if self.kind != "i64":
            return self.kind
        return f"{'i' if self.signed else 'u'}{self.bits}"

    @property
    def wraps(self) -> bool:
        """A narrow integer wraps at its width; i64/u64 keep 64-bit semantics.

        This mirrors the reference lane exactly: it wraps the result of an
        arithmetic op when the operand's declared width is below 64, and leaves
        `i64` and `usize` at arbitrary precision (SPEC 8.1.1).
        """
        return self.kind == "i64" and self.bits < 64

    @property
    def modulus(self) -> int:
        """`2 ** bits`, the value a wrapping op reduces modulo."""
        return 1 << self.bits

    @property
    def text(self) -> str:
        if self.kind == "opt":
            return f"Option<{self.args[0].text}>"
        if self.kind == "result":
            return f"Result<{self.args[0].text}, {self.args[1].text}>"
        if self.kind == "task":
            return f"Task<{self.args[0].text}>" if self.args else "Task"
        if self.kind == "vec":
            return f"Vec<{self.args[0].text}>"
        if self.kind == "arr":
            return f"[{self.args[0].text}]"
        if self.kind == "tuple":
            return "(" + ", ".join(arg.text for arg in self.args) + ")"
        if self.kind == "ref":
            return f"&{'mut ' if self.mutable else ''}{self.args[0].text}"
        if self.kind == "range":
            return "Range"
        if self.kind == "struct":
            return self.name
        if self.kind == "named":
            return self.name
        if self.kind == "i64":
            return self.int_spelling
        return self.kind

    @property
    def is_numeric(self) -> bool:
        return self.kind in INTEGERS or self.kind == "f64"

    @property
    def is_known(self) -> bool:
        return self.kind != "unknown"


UNIT = Ty("unit")
I64 = Ty("i64")
F64 = Ty("f64")
BOOL = Ty("bool")
CHAR = Ty("char")
STR = Ty("str")
BYTES = Ty("bytes")
UNKNOWN = Ty("unknown", name="?")
RANGE = Ty("range")


def opt(inner: Ty) -> Ty:
    """``Option<inner>``."""
    return Ty("opt", (inner,))


def result(inner: Ty, error: Ty = I64) -> Ty:
    """``Result<inner, error>``."""
    return Ty("result", (inner, error))


def vec(inner: Ty) -> Ty:
    return Ty("vec", (inner,))


def arr(inner: Ty) -> Ty:
    return Ty("arr", (inner,))


def named(name: str) -> Ty:
    return Ty("struct", name=name)


def ref(inner: Ty, mutable: bool = False) -> Ty:
    return Ty("ref", (inner,), mutable=mutable)


def unknown(name: str = "?") -> Ty:
    return Ty("unknown", name=name)


# ---------------------------------------------------------------------------
# Parsing a source type spelling
# ---------------------------------------------------------------------------


def parse_type(text: str) -> Ty:
    """Turn a source type spelling into a :class:`Ty`.

    The grammar is deliberately small: it covers what the lanes can emit and
    answers ``unknown`` for the rest, so an exotic annotation degrades to a
    report instead of a crash.
    """
    text = (text or "").strip()
    unit = None
    if "<" in text and text.endswith(">"):
        head, _, tail = text.partition("<")
        if head.strip() in UNIT_BEARING:
            unit = tail[:-1].strip() or None
            text = head.strip()
    ty = _parse_base_type(text)
    if unit is None:
        return ty
    return Ty(ty.kind, ty.args, ty.name, ty.mutable, unit=unit)


#: Scalar types that may carry a `<unit>` suffix.
UNIT_BEARING = frozenset(
    {
        "i8",
        "i16",
        "i32",
        "i64",
        "isize",
        "u8",
        "u16",
        "u32",
        "u64",
        "usize",
        "f32",
        "f64",
    }
)


def _parse_base_type(text: str) -> Ty:
    """The unit-free half of :func:`parse_type`."""
    if not text:
        return UNIT
    if text.startswith("&"):
        rest = text[1:].strip()
        if rest.startswith("mut "):
            return ref(parse_type(rest[4:]), mutable=True)
        return ref(parse_type(rest))
    if text.startswith("Option<") and text.endswith(">"):
        return opt(parse_type(text[len("Option<") : -1]))
    if text.startswith("Vec<") and text.endswith(">"):
        return vec(parse_type(text[len("Vec<") : -1]))
    if text.startswith("Result<") and text.endswith(">"):
        inner = text[len("Result<") : -1]
        parts = _split_top(inner)
        if len(parts) == 2:
            return result(parse_type(parts[0]), parse_type(parts[1]))
        return result(parse_type(inner))
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1]
        if ";" in inner:
            inner = inner.split(";", 1)[0]
        return arr(parse_type(inner))
    if text.startswith("(") and text.endswith(")"):
        inner = text[1:-1].strip()
        if not inner:
            return UNIT
        parts = _split_top(inner)
        if len(parts) == 1:
            return parse_type(parts[0])
        return Ty("tuple", tuple(parse_type(part) for part in parts))
    spec = INT_WIDTHS.get(text)
    if spec is not None:
        bits, signed = spec
        return Ty("i64", bits=bits, signed=signed)
    if text in {"isize", "usize"}:
        # Pointer-width integers stay 64-bit and do not wrap, the same rule the
        # reference lane applies.
        return I64
    if text in {"f32", "f64"}:
        return F64
    if text == "bool":
        return BOOL
    if text == "char":
        return CHAR
    if text == "String":
        return STR
    if text == "str":
        return STR
    if text == "()":
        return UNIT
    if text == "!":
        return UNKNOWN
    if text.startswith("Range"):
        return RANGE
    return named(text)


def _split_top(text: str) -> list[str]:
    """Split on top-level commas, ignoring those inside ``<>``/``()``/``[]``."""
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in text:
        if char in "<([":
            depth += 1
        elif char in ">)]":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    if current:
        parts.append("".join(current).strip())
    return parts


def _select_split(text: str, sep: str) -> list[str]:
    """Split *text* on *sep* at paren/brace/bracket depth zero."""
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char in "({[":
            depth += 1
            current.append(char)
        elif char in ")}]":
            depth = max(0, depth - 1)
            current.append(char)
        elif depth == 0 and text.startswith(sep, index):
            parts.append("".join(current))
            current = []
            index += len(sep)
            continue
        else:
            current.append(char)
        index += 1
    if current:
        parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def select_arm_texts(raw: object) -> list[tuple[str, str, str]]:
    """Split raw ``select!`` token text into (name, future, handler) strands."""
    if not isinstance(raw, str):
        raise ValueError(
            "`select!` takes braces: `select! { name = future => handler }`"
        )
    arms: list[tuple[str, str, str]] = []
    for arm in _select_split(raw, ","):
        halves = _select_split(arm, "=>")
        if len(halves) != 2:
            raise ValueError(f"`select!` arm `{arm}` has no `=>` handler")
        binding_parts = _select_split(halves[0], "=")
        if len(binding_parts) != 2:
            raise ValueError(
                f"`select!` arm `{arm}` must bind a name: `name = future => ...`"
            )
        name = binding_parts[0].strip()
        if not name.isidentifier():
            raise ValueError(f"`select!` arm `{arm}` must bind an identifier")
        future_text = binding_parts[1].strip()
        handler_text = halves[1].strip()
        if not future_text or not handler_text:
            raise ValueError(f"`select!` arm `{arm}` has an empty future or handler")
        arms.append((name, future_text, handler_text))
    if not arms:
        raise ValueError("`select!` needs at least one arm")
    return arms


def select_fragment(text: str):
    """Lower one Polyglot expression fragment to a shared IR node."""
    from compiler.core.lexer import Lexer
    from compiler.core.parser import Parser
    from compiler.lowering import lower as _lower

    tokens = Lexer(text).lex()
    parser = Parser(tokens)
    return _lower._expr(parser.parse_expr())


def common(left: Ty, right: Ty) -> Ty:
    """The type two branches agree on, without inventing a coercion."""
    if left == right:
        return left
    if left.kind == "unknown":
        return right
    if right.kind == "unknown":
        return left
    if left.is_numeric and right.is_numeric:
        return F64 if "f64" in {left.kind, right.kind} else I64
    # `Some(4)` and `None` join to one `Option<i64>`: the container shape
    # agrees, only the payload was unknown on one side.
    if (
        left.kind == right.kind
        and left.kind in {"opt", "result", "vec", "arr", "ref"}
        and len(left.args) == len(right.args)
        and left.args
    ):
        merged = tuple(
            common(left_arg, right_arg)
            for left_arg, right_arg in zip(left.args, right.args)
        )
        return Ty(left.kind, merged, mutable=left.mutable)

    if left.kind == "unit":
        return right
    if right.kind == "unit":
        return left
    return UNKNOWN


# ---------------------------------------------------------------------------
# Annotation
# ---------------------------------------------------------------------------


class _Env:
    """A scope chain of name -> Ty, with struct/enum facts attached to the module."""

    def __init__(
        self, structs: dict[str, Ty], enums: dict[str, list[str]], funcs: dict[str, Ty]
    ):
        self.scopes: list[dict[str, Ty]] = [{}]
        self.structs = structs
        self.enums = enums
        self.funcs = funcs

    def push(self) -> None:
        self.scopes.append({})

    def pop(self) -> None:
        if len(self.scopes) > 1:
            self.scopes.pop()

    def bind(self, name: str, ty: Ty) -> None:
        self.scopes[-1][name] = ty

    def lookup(self, name: str) -> Ty:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return UNKNOWN


def annotate(module: object) -> None:
    """Fill ``.ty`` on every expression and pattern of *module*, in place.

    Struct, enum and function facts come from the module itself, so no
    external symbol table is needed: one program, one pass.
    """
    from compiler.lowering import ir as irl

    structs: dict[str, Ty] = {}
    for item in module.items:  # type: ignore[attr-defined]
        if isinstance(item, (irl.IStruct, irl.IError)):
            structs[item.name] = named(item.name)
    fields: dict[str, dict[str, Ty]] = {
        item.name: {name: parse_type(ty.text) for name, ty, _ in item.fields}
        for item in module.items  # type: ignore[attr-defined]
        if isinstance(item, (irl.IStruct, irl.IError))
    }
    enums: dict[str, list[str]] = {
        item.name: [variant[0] for variant in item.variants]
        for item in module.items  # type: ignore[attr-defined]
        if isinstance(item, irl.IEnum)
    }
    funcs: dict[str, Ty] = {}
    for item in module.items:  # type: ignore[attr-defined]
        if isinstance(item, irl.IFn):
            funcs[item.name] = parse_type(item.ret.text) if item.ret else UNIT
    constants: dict[str, Ty] = {
        item.name: (
            item.ty.ty
            if item.ty is not None and item.ty.ty is not None
            else (
                item.value.ty
                if item.value is not None and item.value.ty is not None
                else UNKNOWN
            )
        )
        for item in module.items  # type: ignore[attr-defined]
        if isinstance(item, irl.IConst)
    }
    methods: dict[str, dict[str, Ty]] = {}
    for item in module.items:  # type: ignore[attr-defined]
        if isinstance(item, irl.IImpl) and item.ty.ty is not None:
            table = methods.setdefault(item.ty.ty.name, {})
            for method in item.methods:
                table[method.name] = parse_type(method.ret.text) if method.ret else UNIT

    def field_ty(struct: Ty, name: str) -> Ty:
        table = fields.get(struct.name, {})
        return table.get(name, UNKNOWN)

    def infer(expr: irl.Expr | None, env: _Env) -> Ty:
        if expr is None:
            return UNIT
        ty = _infer(expr, env)
        expr.ty = ty
        return ty

    def _infer(expr: irl.Expr, env: _Env) -> Ty:
        kind = type(expr)
        if kind is irl.EInt:
            return I64
        if kind is irl.EFloat:
            return F64
        if kind is irl.EStr:
            return STR
        if kind is irl.EChar:
            return CHAR
        if kind is irl.EBytes:
            return BYTES
        if kind is irl.EBool:
            return BOOL
        if kind is irl.EVar:
            found = env.lookup(expr.name)  # type: ignore[attr-defined]
            if found.kind != "unknown":
                return found
            return constants.get(expr.name, found)  # type: ignore[attr-defined]
        if kind is irl.EPath:
            name = "::".join(expr.segments)  # type: ignore[attr-defined]
            leaf = expr.segments[-1] if expr.segments else ""  # type: ignore[attr-defined]
            if leaf in {"Some", "Ok", "Err", "None"}:
                return UNKNOWN
            if name in funcs:
                return funcs[name]
            return named(name)
        if kind is irl.ESome:
            return opt(infer(expr.value, env))  # type: ignore[attr-defined]
        if kind is irl.ENone:
            return opt(UNKNOWN)
        if kind is irl.EOk:
            return result(infer(expr.value, env))  # type: ignore[attr-defined]
        if kind is irl.EErr:
            return result(UNKNOWN, infer(expr.value, env))  # type: ignore[attr-defined]
        if kind is irl.EUnary:
            operand = infer(expr.operand, env)  # type: ignore[attr-defined]
            if expr.op == "!":  # type: ignore[attr-defined]
                return BOOL
            if expr.op in {"&", "&mut"}:  # type: ignore[attr-defined]
                return ref(operand, mutable=expr.op == "&mut")  # type: ignore[attr-defined]
            return operand
        if kind is irl.EBinary:
            left = infer(expr.left, env)  # type: ignore[attr-defined]
            right = infer(expr.right, env)  # type: ignore[attr-defined]
            op = expr.op  # type: ignore[attr-defined]
            if op in {"==", "!=", "<", "<=", ">", ">=", "&&", "||"}:
                return BOOL
            if op == "+" and {left.kind, right.kind} <= {"str", "char"}:
                return STR
            if op in _WRAPPING_OPS:
                # A result keeps the declared width of the operand that has one,
                # left first, which is the rule the reference lane applies.  The
                # lane then knows whether to emit a wrapping op or a plain one.
                for side in (left, right):
                    if side.wraps:
                        return side
            return common(left, right)
        if kind is irl.EAssign:
            # The value is a real expression: a lane emitting `x = <value>`
            # needs `<value>.ty`, so an assignment cannot stop the pass.
            infer(expr.target, env)  # type: ignore[attr-defined]
            infer(expr.value, env)  # type: ignore[attr-defined]
            return UNIT
        if kind is irl.ECompoundAssign:
            infer(expr.target, env)  # type: ignore[attr-defined]
            infer(expr.value, env)  # type: ignore[attr-defined]
            return UNIT
        if kind is irl.ECall:
            callee = infer(expr.callee, env)  # type: ignore[attr-defined]
            for arg in expr.args:  # type: ignore[attr-defined]
                infer(arg, env)
            name = _callee_name(expr.callee)  # type: ignore[attr-defined]
            if name in {"Some"}:
                return opt(infer(expr.args[0], env) if expr.args else UNKNOWN)  # type: ignore[attr-defined]
            if name in {"None"}:
                return opt(UNKNOWN)
            if name == "Ok":
                return result(infer(expr.args[0], env) if expr.args else UNKNOWN)  # type: ignore[attr-defined]
            if name == "Err":
                return result(
                    UNKNOWN, infer(expr.args[0], env) if expr.args else UNKNOWN
                )  # type: ignore[attr-defined]
            if name in {"print", "println"}:
                return UNIT
            if name == "block_on" and len(expr.args) == 1:  # type: ignore[attr-defined]
                return infer(expr.args[0], env)  # type: ignore[attr-defined]
            if name == "sleep_ms" and len(expr.args) == 1:  # type: ignore[attr-defined]
                infer(expr.args[0], env)  # type: ignore[attr-defined]
                return UNIT
            if name == "timeout" and len(expr.args) == 2:  # type: ignore[attr-defined]
                future_ty = infer(expr.args[1], env)  # type: ignore[attr-defined]
                inner = future_ty.args[0] if (future_ty.kind in {"result", "opt"} and future_ty.args) else future_ty
                return result(inner, STR)
            if name == "spawn" and len(expr.args) == 1:  # type: ignore[attr-defined]
                return Ty("task", (infer(expr.args[0], env),))  # type: ignore[attr-defined]
            if name in {"int", "float"} and len(expr.args) == 1:  # type: ignore[attr-defined]
                # A conversion answers a number of its own kind: without this the
                # lanes saw an unknown type and printed it with the integer
                # specifier, so `println!("{}", float(n))` printed garbage.
                return I64 if name == "int" else F64
            if name in funcs:
                return funcs[name]
            if callee.kind == "struct":
                return callee
            return UNKNOWN
        if kind is irl.EMethod:
            receiver = infer(expr.receiver, env)  # type: ignore[attr-defined]
            for arg in expr.args:  # type: ignore[attr-defined]
                infer(arg, env)
            return _method_ty(receiver, expr.method, expr.args, env)  # type: ignore[attr-defined]
        if kind is irl.EField:
            receiver = infer(expr.receiver, env)  # type: ignore[attr-defined]
            return field_ty(receiver, expr.name)  # type: ignore[attr-defined]
        if kind is irl.EIndex:
            receiver = infer(expr.receiver, env)  # type: ignore[attr-defined]
            infer(expr.index, env)  # type: ignore[attr-defined]
            if receiver.kind in {"vec", "arr"}:
                return receiver.args[0]
            if receiver.kind == "str":
                return CHAR
            return UNKNOWN
        if kind is irl.EOptChain:
            base = infer(expr.base, env)  # type: ignore[attr-defined]
            inner = base.args[0] if base.kind == "opt" else base
            current = inner
            for step, payload in expr.steps:  # type: ignore[attr-defined]
                if step == "field":
                    current = field_ty(current, payload)
                elif step == "index":
                    infer(payload, env)
                    current = (
                        current.args[0] if current.kind in {"vec", "arr"} else UNKNOWN
                    )
                else:
                    name, args = payload
                    for arg in args:
                        infer(arg, env)
                    current = _method_ty(current, name, args, env)
            return opt(current)
        if kind is irl.EStructInit:
            for _, value in expr.fields:  # type: ignore[attr-defined]
                infer(value, env)
            if expr.rest is not None:  # type: ignore[attr-defined]
                infer(expr.rest, env)  # type: ignore[attr-defined]
            return named(expr.path)  # type: ignore[attr-defined]
        if kind is irl.EStructUpdate:
            base = infer(expr.base, env)  # type: ignore[attr-defined]
            for _, value in expr.fields:  # type: ignore[attr-defined]
                infer(value, env)
            return base
        if kind is irl.ETuple:
            return Ty("tuple", tuple(infer(item, env) for item in expr.elems))  # type: ignore[attr-defined]
        if kind is irl.EArray:
            elements = [infer(item, env) for item in expr.elems]  # type: ignore[attr-defined]
            return arr(elements[0] if elements else UNKNOWN)
        if kind is irl.ERepeat:
            inner = infer(expr.elem, env)  # type: ignore[attr-defined]
            infer(expr.count, env)  # type: ignore[attr-defined]
            return arr(inner)
        if kind is irl.ERange:
            if expr.start is not None:  # type: ignore[attr-defined]
                infer(expr.start, env)  # type: ignore[attr-defined]
            if expr.end is not None:  # type: ignore[attr-defined]
                infer(expr.end, env)  # type: ignore[attr-defined]
            return RANGE
        if kind is irl.ECast:
            infer(expr.expr, env)  # type: ignore[attr-defined]
            return expr.target.ty or parse_type(expr.target.text)  # type: ignore[attr-defined]
        if kind is irl.EClosure:
            return UNKNOWN
        if kind is irl.EIf:
            infer(expr.cond, env)  # type: ignore[attr-defined]
            then = block_ty(expr.then, env)  # type: ignore[attr-defined]
            other = expr.els  # type: ignore[attr-defined]
            if other is None:
                return then
            if isinstance(other, irl.Block):
                return common(then, block_ty(other, env))
            return common(then, infer(other, env))
        if kind is irl.EIfLet:
            infer(expr.value, env)  # type: ignore[attr-defined]
            env.push()
            bind_pattern(expr.pattern, expr.value.ty, env)  # type: ignore[attr-defined]
            then = block_ty(expr.then, env)  # type: ignore[attr-defined]
            env.pop()
            other = expr.els  # type: ignore[attr-defined]
            if other is None:
                return then
            if isinstance(other, irl.Block):
                return common(then, block_ty(other, env))
            return common(then, infer(other, env))
        if kind is irl.EMatch:
            inner = infer(expr.scrutinee, env)  # type: ignore[attr-defined]
            arms = []
            for arm in expr.arms:  # type: ignore[attr-defined]
                env.push()
                bind_pattern(arm.pattern, inner, env)
                if arm.guard is not None:
                    infer(arm.guard, env)
                arms.append(infer(arm.body, env))
                env.pop()
            out = UNKNOWN
            for arm_ty in arms:
                out = common(out, arm_ty)
            return out
        if kind is irl.EBlock:
            return block_ty(expr.body, env)  # type: ignore[attr-defined]
        if kind in {irl.ELoop, irl.EWhile, irl.EWhileLet, irl.EFor}:
            if kind is irl.EWhile:
                infer(expr.cond, env)  # type: ignore[attr-defined]
            if kind is irl.EWhileLet:
                infer(expr.value, env)  # type: ignore[attr-defined]
            if kind is irl.EFor:
                infer(expr.iter, env)  # type: ignore[attr-defined]
            env.push()
            if kind is irl.EFor:
                iter_ty = expr.iter.ty  # type: ignore[attr-defined]
                elem = (
                    iter_ty.args[0]
                    if iter_ty and iter_ty.kind in {"vec", "arr"} and iter_ty.args
                    else I64
                )
                bind_pattern(expr.pattern, elem, env)  # type: ignore[attr-defined]
            elif kind is irl.EWhileLet:
                bind_pattern(expr.pattern, expr.value.ty, env)  # type: ignore[attr-defined]
            block_ty(expr.body, env)  # type: ignore[attr-defined]
            env.pop()
            return UNIT
        if kind is irl.EReturn:
            if expr.value is not None:  # type: ignore[attr-defined]
                infer(expr.value, env)  # type: ignore[attr-defined]
            return UNIT
        if kind is irl.EBreak:
            if expr.value is not None:  # type: ignore[attr-defined]
                infer(expr.value, env)  # type: ignore[attr-defined]
            return UNIT
        if kind is irl.EContinue:
            return UNIT
        if kind is irl.EMacro:
            if expr.path.rstrip("!") == "select":  # type: ignore[attr-defined]
                try:
                    specs = select_arm_texts(expr.raw)  # type: ignore[attr-defined]
                except ValueError as error:
                    expr.select_error = str(error)  # type: ignore[attr-defined]
                    return UNKNOWN
                arms: list[tuple[str, irl.Expr, irl.Expr]] = []
                arm_types: list[Ty] = []
                for binding, future_text, handler_text in specs:
                    try:
                        future_ir = select_fragment(future_text)
                        handler_ir = select_fragment(handler_text)
                    except Exception as error:  # malformed arm: lane reports it
                        expr.select_error = (  # type: ignore[attr-defined]
                            f"`select!` arm `{binding}` has no lowerable form: {error}"
                        )
                        return UNKNOWN
                    future_ty = infer(future_ir, env)
                    payload = (
                        future_ty.args[0]
                        if future_ty.kind == "task" and future_ty.args
                        else future_ty
                    )
                    env.push()
                    env.bind(binding, payload)
                    handler_ty = infer(handler_ir, env)
                    env.pop()
                    arms.append((binding, future_ir, handler_ir))
                    arm_types.append(handler_ty)
                expr.select_arms = arms  # type: ignore[attr-defined]
                out = UNKNOWN
                for arm_ty in arm_types:
                    out = common(out, arm_ty)
                return out
            for arg in expr.args:  # type: ignore[attr-defined]
                infer(arg, env)
            return UNIT
        if kind is irl.EAwait:
            inner = infer(expr.expr, env)  # type: ignore[attr-defined]
            if inner.kind == "task" and inner.args:
                return inner.args[0]
            return inner
        if kind is irl.ETryOp:
            inner = infer(expr.expr, env)  # type: ignore[attr-defined]
            if inner.kind in {"result", "opt"} and inner.args:
                return inner.args[0]
            return UNKNOWN
        if kind is irl.EMethodRef:
            return UNKNOWN
        if kind is irl.ERaise:
            infer(expr.value, env)  # type: ignore[attr-defined]
            return UNIT
        return UNKNOWN

    def _method_ty(receiver: Ty, method: str, args, env: _Env) -> Ty:
        if receiver.kind == "opt":
            inner = receiver.args[0]
            if method in {"unwrap", "expect"}:
                return inner
            if method == "unwrap_or":
                return inner if inner.kind != "unknown" else (args[0].ty or UNKNOWN)
            if method in {"is_some", "is_none"}:
                return BOOL
            if method == "map":
                return UNKNOWN
            if method == "clone":
                return receiver
            if method == "ok_or":
                return result(inner, args[0].ty if args else I64)
            return UNKNOWN
        if receiver.kind == "result":
            if method in {"unwrap", "expect"}:
                return receiver.args[0]
            if method == "is_ok":
                return BOOL
            if method == "is_err":
                return BOOL
            if method == "unwrap_or":
                return receiver.args[0]
            if method == "ok":
                return opt(receiver.args[0])
            return UNKNOWN
        if receiver.kind == "str":
            if method in {"len", "count"}:
                return I64
            if method in {
                "to_upper",
                "to_lower",
                "trim",
                "clone",
                "to_owned",
                "to_string",
                "replace",
            }:
                return STR
            if method in {"contains", "starts_with", "ends_with"}:
                return BOOL
            if method == "chars":
                return vec(CHAR)
            if method == "split":
                return vec(STR)
            return UNKNOWN
        if receiver.kind in {"vec", "arr"}:
            inner = receiver.args[0] if receiver.args else UNKNOWN
            if method == "len":
                return I64
            if method == "push":
                return UNIT
            if method in {"pop", "first", "last"}:
                return opt(inner)
            if method == "get":
                return opt(inner)
            if method in {"clone", "into_iter", "iter"}:
                return receiver
            # The adapters answer another sequence and keep the element type
            # where they can: `iter()` and `clone()` are the only ones this
            # lane can type exactly, and a mapping may change it.
            if method in {
                "map",
                "filter",
                "skip",
                "take",
                "rev",
                "chain",
                "zip",
                "enumerate",
                "flat_map",
                "intersperse",
            }:
                return receiver
            if method == "collect":
                return receiver
            if method == "fold":
                return args[0].ty if args and args[0].ty is not None else UNKNOWN
            if method == "sum":
                return inner
            if method == "count":
                return I64
            if method in {"any", "all"}:
                return BOOL
            return UNKNOWN
        if receiver.kind == "struct":
            impl_table = methods.get(receiver.name, {})
            if method in impl_table:
                return impl_table[method]
            table = fields.get(receiver.name, {})
            if method in table:
                return table[method]
        return UNKNOWN

    def block_ty(block: irl.Block, env: _Env) -> Ty:
        env.push()
        for stmt in block.stmts:
            stmt_ty(stmt, env)
        tail = infer(block.tail, env)
        env.pop()
        return UNIT if block.tail is None else tail

    def stmt_ty(stmt: irl.Stmt, env: _Env) -> None:
        if isinstance(stmt, irl.SLet):
            if stmt.value is not None:
                infer(stmt.value, env)
            declared = stmt.ty.ty if stmt.ty is not None and stmt.ty.ty else None
            ty = (
                declared
                or (stmt.value.ty if stmt.value is not None else UNKNOWN)
                or UNKNOWN
            )
            bind_pattern(stmt.pattern, ty, env)
            if stmt.else_block is not None:
                block_ty(stmt.else_block, env)
        elif isinstance(stmt, irl.SExpr):
            infer(stmt.expr, env)
        elif isinstance(stmt, irl.SGuardBind):
            infer(stmt.value, env)
            block_ty(stmt.else_block, env)
            bind_pattern(stmt.pattern, stmt.value.ty or UNKNOWN, env, strict=True)
        elif isinstance(stmt, irl.SGuardCheck):
            infer(stmt.cond, env)
            block_ty(stmt.else_block, env)
        elif isinstance(stmt, (irl.SDefer, irl.SErrDefer)):
            body = stmt.body
            if isinstance(body, irl.Block):
                block_ty(body, env)
            else:
                infer(body, env)
        elif isinstance(stmt, irl.SCatch):
            block_ty(stmt.body, env)
            env.push()
            env.bind(stmt.name, parse_type(stmt.ty.text if stmt.ty else ""))
            block_ty(stmt.handler, env)
            env.pop()

    def bind_pattern(pattern: irl.Pat, ty: Ty, env: _Env, strict: bool = False) -> None:
        if pattern is None:
            return
        if isinstance(pattern, irl.PIdent):
            pattern.ty = ty
            env.bind(pattern.name, ty)
            return
        if isinstance(pattern, irl.PBind):
            pattern.ty = ty
            env.bind(pattern.name, ty)
            bind_pattern(pattern.inner, ty, env)
            return
        if isinstance(pattern, irl.PTuple):
            pattern.ty = ty
            parts = ty.args if ty.kind == "tuple" else ()
            for index, elem in enumerate(pattern.elems):
                bind_pattern(elem, parts[index] if index < len(parts) else UNKNOWN, env)
            return
        if isinstance(pattern, irl.PEnum):
            # A payload pattern binds the payload type, not the container: the
            # arm is entered only when the variant matched.
            payload = (
                ty.args[0] if ty.kind in {"opt", "result"} and ty.args else UNKNOWN
            )
            pattern.ty = ty
            for arg in pattern.args:
                bind_pattern(arg, payload, env)
            return
        if isinstance(pattern, irl.PStruct):
            pattern.ty = ty
            for field_name, sub in pattern.fields:
                bind_pattern(sub, field_ty(ty, field_name), env)
            return
        if isinstance(pattern, (irl.PLit, irl.PRange)):
            # A literal or a range pattern holds real expressions: a lane
            # comparing `n` to the bound must be able to type them.
            pattern.ty = ty
            for expr in (
                pattern.value if isinstance(pattern, irl.PLit) else None,
                getattr(pattern, "start", None),
                getattr(pattern, "end", None),
            ):
                if expr is not None:
                    infer(expr, env)
            return
        if isinstance(pattern, irl.POr):
            for alt in pattern.alts:
                bind_pattern(alt, ty, env)
            return
        if isinstance(pattern, (irl.PRef, irl.PBox)):
            bind_pattern(pattern.inner, ty, env)
            return
        if isinstance(pattern, irl.PSlice):
            for elem in pattern.elems:
                bind_pattern(elem, ty.args[0] if ty.args else UNKNOWN, env)
            return
        pattern.ty = ty

    env = _Env(structs, enums, funcs)
    for item in module.items:  # type: ignore[attr-defined]
        if isinstance(item, irl.IFn):
            env.push()
            for param in item.params:
                env.bind(param.name, parse_type(param.ty.text if param.ty else ""))
            if item.body is not None:
                block_ty(item.body, env)
            env.pop()
        elif isinstance(item, irl.IConst):
            infer(item.value, env)
        elif isinstance(item, irl.IImpl):
            for method in item.methods:
                env.push()
                for param in method.params:
                    env.bind(param.name, parse_type(param.ty.text if param.ty else ""))
                if method.body is not None:
                    block_ty(method.body, env)
                env.pop()


def _callee_name(callee: object) -> str:
    from compiler.lowering import ir as irl

    if isinstance(callee, irl.EVar):
        return callee.name
    if isinstance(callee, irl.EPath):
        return callee.segments[-1] if callee.segments else ""
    return ""
