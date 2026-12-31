"""
AST node definitions for Polyglot.

All nodes carry `line` and `col` so later layers (translator, runtime,
error handling) can map back to source location.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# ast_nodes.py — at the bottom

__all__ = [
    "ArrayExpr",
    "Assign",
    "Attr",
    "Await",
    "Binary",
    "Block",
    "Break",
    "Call",
    "Cast",
    "Closure",
    "CompoundAssign",
    "ConstDecl",
    "Continue",
    "DeferStmt",
    "EnumDecl",
    "EnumVariant",
    "ErrDeferStmt",
    "Expr",
    "ExprStmt",
    "Field",
    "FnDecl",
    "FnParam",
    "For",
    "GenericParam",
    "Ident",
    "IfExpr",
    "IfLet",
    "ImplBlock",
    "ImportDecl",
    "IncludeDecl",
    "Index",
    "Item",
    "ItemStmt",
    "LetStmt",
    "LitBool",
    "LitBytes",
    "LitChar",
    "LitFloat",
    "LitInt",
    "LitStr",
    "Loop",
    "MacroCall",
    "MatchArm",
    "MatchExpr",
    "MethodCall",
    "ModDecl",
    "Node",
    "Paren",
    "PatBinding",
    "PatBox",
    "PatConst",
    "PatEnum",
    "PatIdent",
    "PatLiteral",
    "PatMacro",
    "PatOr",
    "PatPath",
    "PatRange",
    "PatRef",
    "PatRest",
    "PatSlice",
    "PatStruct",
    "PatTuple",
    "PatWildcard",
    "Path",
    "Pattern",
    "Program",
    "Range",
    "RepeatArray",
    "Return",
    "Stmt",
    "StructDecl",
    "StructLiteral",
    "TraitDecl",
    "TraitItem",
    "Try",
    "TupleExpr",
    "Type",
    "TypeAlias",
    "TypeArray",
    "TypeDynTrait",
    "TypeFn",
    "TypeImplTrait",
    "TypeName",
    "TypeRef",
    "TypeSlice",
    "TypeTuple",
    "TypeUnit",
    "Unary",
    "UnionDecl",
    "UseDecl",
    "While",
    "WhileLet",
    "Yield",
    "YieldFrom",
    "is_i64_type",
    "is_isize_type",
    "is_usize_type",
    "type_display_name",
]

# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------


@dataclass
class Node:
    line: int
    col: int
    span: tuple[int, int] | None = field(default=None, kw_only=True)
    #: True when this node was read from an included `std:` module. A backend
    #: that supports only part of the stdlib uses this to skip unsupported
    #: library items without hiding the same error in the user's own code.
    from_stdlib: bool = field(default=False, kw_only=True)


# ---------------------------------------------------------------------------
# Program
# ---------------------------------------------------------------------------


@dataclass
class Program(Node):
    items: list[Item]
    source_lines: dict[int, str] = field(default_factory=dict)
    modules: dict[int, str] = field(default_factory=dict)
    symbols: dict[str, str] = field(default_factory=dict)
    #: Names `#[cfg(...)]` removed from this program. A call site inside a
    #: branch that `cfg!` folded away still spells one of them, so the lanes
    #: treat it as a known name (10.202 decides which items exist, not which
    #: references are legal).
    cfg_dropped: frozenset[str] = frozenset()


# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------


@dataclass
class TypeName(Node):
    """A named type, possibly with generic arguments: i64, Vec<T>, HashMap<K, V>."""

    name: str
    args: list[Type] = field(default_factory=list)
    #: Unit of measure on a numeric primitive, e.g. `f64<m/s>` (R1-4).
    #: Erased before code generation; `f64<m>` lowers exactly like `f64`.
    unit: str | None = None


@dataclass
class TypeRef(Node):
    """Reference type: &T, &mut T, &'a T or &'a mut T."""

    inner: Type
    mutable: bool = False
    #: Explicit lifetime token such as ``"'a"``; None means elided.
    lifetime: str | None = None


@dataclass
class TypeSlice(Node):
    """Slice type: [T]."""

    inner: Type


@dataclass
class TypeArray(Node):
    """Array type: [T; N]."""

    inner: Type
    size: Expr


@dataclass
class TypeVector(Node):
    """Lane type: `Vector<T, N>` — N lanes of T (SPEC 8.23.17)."""

    elem: Type
    size: Expr


@dataclass
class TypeMask(Node):
    """Per-lane predicate: `Mask<N>` — N booleans, one per lane (SPEC 8.23.17)."""

    size: Expr


@dataclass
class TypeTuple(Node):
    """Tuple type: (A, B)."""

    elems: list[Type]


@dataclass
class TypeFn(Node):
    """Function pointer type: fn(A, B) -> C."""

    params: list[Type]
    ret: Type | None


@dataclass
class TypeHigherRanked(Node):
    """Higher-ranked type: for<'a> Fn(&'a T) -> U."""

    lifetimes: list[str]
    inner: Type


@dataclass
class TypeBoundFn(Node):
    """Call-trait sugar: Fn(A, B) -> C, FnMut(...), FnOnce(...)."""

    name: str
    params: list[Type]
    ret: Type | None


@dataclass
class TypeImplTrait(Node):
    """impl Trait."""

    bounds: list[TypeName]


@dataclass
class TypeDynTrait(Node):
    """dyn Trait."""

    bounds: list[TypeName]


@dataclass
class TypeUnit(Node):
    """The unit type ()."""


Type = (
    TypeName
    | TypeRef
    | TypeSlice
    | TypeArray
    | TypeTuple
    | TypeFn
    | TypeHigherRanked
    | TypeBoundFn
    | TypeImplTrait
    | TypeDynTrait
    | TypeUnit
)


def is_usize_type(ty: Type | None) -> bool:
    return isinstance(ty, TypeName) and ty.name == "usize"


def is_isize_type(ty: Type | None) -> bool:
    return isinstance(ty, TypeName) and ty.name == "isize"


def is_i64_type(ty: Type | None) -> bool:
    return isinstance(ty, TypeName) and ty.name == "i64"


def type_display_name(ty: Type | None) -> str:
    if ty is None:
        return "()"
    if isinstance(ty, TypeName):
        if ty.unit:
            return f"{ty.name}<{ty.unit}>"
        if not ty.args:
            return ty.name
        args = ", ".join(type_display_name(arg) for arg in ty.args)
        return f"{ty.name}<{args}>"
    if isinstance(ty, TypeRef):
        life = f"{ty.lifetime} " if ty.lifetime else ""
        return f"&{life}{'mut ' if ty.mutable else ''}{type_display_name(ty.inner)}"
    if isinstance(ty, TypeSlice):
        return f"[{type_display_name(ty.inner)}]"
    if isinstance(ty, TypeArray):
        size = (
            ty.size.raw
            if isinstance(ty.size, LitInt)
            else ty.size.name
            if isinstance(ty.size, Ident)
            else "..."
        )
        return f"[{type_display_name(ty.inner)}; {size}]"
    if isinstance(ty, TypeTuple):
        elements = ", ".join(type_display_name(item) for item in ty.elems)
        if len(ty.elems) == 1:
            elements += ","
        return f"({elements})"
    if isinstance(ty, TypeFn):
        params = ", ".join(type_display_name(item) for item in ty.params)
        result = type_display_name(ty.ret) if ty.ret is not None else "()"
        return f"fn({params}) -> {result}"
    if isinstance(ty, TypeHigherRanked):
        binders = ", ".join(ty.lifetimes)
        return f"for<{binders}> {type_display_name(ty.inner)}"
    if isinstance(ty, TypeBoundFn):
        params = ", ".join(type_display_name(item) for item in ty.params)
        result = type_display_name(ty.ret) if ty.ret is not None else "()"
        return f"{ty.name}({params}) -> {result}"
    if isinstance(ty, TypeImplTrait):
        return "impl " + " + ".join(bound.name for bound in ty.bounds)
    if isinstance(ty, TypeDynTrait):
        return "dyn " + " + ".join(bound.name for bound in ty.bounds)
    if isinstance(ty, TypeUnit):
        return "()"
    raise TypeError(f"unsupported type node {type(ty).__name__}")


# ---------------------------------------------------------------------------
# Patterns (for match, let, fn params)
# ---------------------------------------------------------------------------


@dataclass
class PatWildcard(Node):
    """_"""


@dataclass
class PatIdent(Node):
    """x or mut x"""

    name: str
    mutable: bool = False


@dataclass
class PatLiteral(Node):
    """Numeric / string / char / bool literal pattern."""

    value: Any


@dataclass
class PatTuple(Node):
    elems: list[Pattern]


@dataclass
class PatStruct(Node):
    path: str
    fields: list[tuple[str, Pattern]]
    rest: bool = False


@dataclass
class PatEnum(Node):
    path: str
    args: list[Pattern] = field(default_factory=list)


@dataclass
class PatOr(Node):
    alts: list[Pattern]


@dataclass
class PatRange(Node):
    start: Expr | None
    end: Expr | None
    inclusive: bool


@dataclass
class PatBinding(Node):
    """x @ pat"""

    name: str
    inner: Pattern


@dataclass
class PatRef(Node):
    """&pat or &mut pat"""

    inner: Pattern
    mutable: bool = False


@dataclass
class PatRest(Node):
    """A `..` rest pattern, optionally bound by an enclosing PatBinding."""


@dataclass
class PatBox(Node):
    inner: Pattern


@dataclass
class PatConst(Node):
    path: str


@dataclass
class PatMacro(Node):
    path: str
    tokens: str
    delimiter: str = "()"


@dataclass
class PatPath(Node):
    path: str


@dataclass
class PatSlice(Node):
    elems: list[Pattern]


Pattern = (
    PatWildcard
    | PatIdent
    | PatLiteral
    | PatTuple
    | PatStruct
    | PatEnum
    | PatOr
    | PatRange
    | PatBinding
    | PatRef
    | PatSlice
    | PatRest
    | PatBox
    | PatConst
    | PatMacro
    | PatPath
)


# ---------------------------------------------------------------------------
# Expressions
# ---------------------------------------------------------------------------


@dataclass
class LitInt(Node):
    value: int
    raw: str
    #: Unit suffix such as `ms` in `10_ms` (R1-4); None means dimensionless.
    unit: str | None = None


@dataclass
class LitFloat(Node):
    value: float
    raw: str
    #: Unit suffix such as `km` in `12.5_km` (R1-4); None means dimensionless.
    unit: str | None = None


@dataclass
class LitStr(Node):
    value: str


@dataclass
class LitBytes(Node):
    """Byte string literal: the decoded text, encoded as UTF-8 by the pass."""

    value: str


@dataclass
class LitChar(Node):
    value: str


@dataclass
class LitBool(Node):
    value: bool


@dataclass
class Ident(Node):
    name: str


@dataclass
class Path(Node):
    """A::B::C, optionally with turbofish type arguments."""

    segments: list[str]
    generic_args: list[Type] = field(default_factory=list)


@dataclass
class Unary(Node):
    op: str  # "-", "!", "*", "&", "&mut"
    operand: Expr
    mutable: bool = False


@dataclass
class Binary(Node):
    op: str
    left: Expr
    right: Expr


@dataclass
class Assign(Node):
    target: Expr
    value: Expr


@dataclass
class CompoundAssign(Node):
    op: str  # "+=", "-=", "*=", "/="
    target: Expr
    value: Expr


@dataclass
class Call(Node):
    func: Expr
    args: list[Expr]
    #: `f(a = 1, b = 2)`: one entry per argument, ``None`` for positional.
    arg_names: list[str | None] = field(default_factory=list)


@dataclass
class MethodCall(Node):
    receiver: Expr
    method: str
    args: list[Expr]
    generic_args: list[Type] = field(default_factory=list)


@dataclass
class Field(Node):
    receiver: Expr
    name: str


@dataclass
class Index(Node):
    receiver: Expr
    index: Expr


@dataclass
class OptChain(Node):
    """`a?.b?.c` / `a?.m(..)` / `a?[i]`: `None` at the first absent step.

    Steps are `("field", name)`, `("call", (name, args))` or
    `("index", expr)`. A call step runs the method on the value reached so far;
    a method that answers `Option` is unwrapped like an `Option`-valued field,
    so `a?.first()?.x` short-circuits at either hop.
    """

    base: Expr
    steps: list[tuple[str, object]]


@dataclass
class MethodRef(Node):
    """`&.name`: a one-argument callable that invokes `name` on its argument."""

    name: str


@dataclass
class StructUpdate(Node):
    """`expr with { field: value, .. }`: a new value, listed fields replaced."""

    base: Expr
    fields: list[tuple[str, Expr]]


@dataclass
class TupleExpr(Node):
    elems: list[Expr]


@dataclass
class ArrayExpr(Node):
    elems: list[Expr]


@dataclass
class RepeatArray(Node):
    """[expr; n]"""

    elem: Expr
    count: Expr


@dataclass
class StructLiteral(Node):
    path: str
    fields: list[tuple[str, Expr]]
    rest: Expr | None = None
    generic_args: list[Type] = field(default_factory=list)


@dataclass
class IfExpr(Node):
    cond: Expr
    then_block: Block
    else_branch: Expr | Block | IfExpr | IfLet | None


@dataclass
class IfLet(Node):
    pattern: Pattern
    value: Expr
    then_block: Block
    else_branch: Expr | Block | IfExpr | IfLet | None


@dataclass
class MatchExpr(Node):
    scrutinee: Expr
    arms: list[MatchArm]


@dataclass
class MatchArm(Node):
    pattern: Pattern
    guard: Expr | None
    body: Expr


@dataclass
class Block(Node):
    stmts: list[Stmt]
    tail: Expr | None = None
    # A labelled block `'name: { ... }` carries the source label and a unique
    # internal id. `return 'name value` stores the id, so two blocks may reuse
    # the same spelling without capturing each other's exits.
    label: str | None = None
    label_id: str | None = None


@dataclass
class Raise(Node):
    """`raise err;`: leave the current frame with a thrown exception value."""

    value: Expr


@dataclass
class CatchBlock(Node):
    """`catch { .. } handle e: T { .. }`: run the body, catch one error type."""

    body: Block
    name: str
    ty: Type
    handler: Block


@dataclass
class TryBlock(Node):
    """`try { ... }`: a block whose `?` returns `Err` from the block itself.

    The value of the block is `Result<T, E>`, so `try { f()? }` is `Ok(v)` on
    success and `Err(e)` where `f()` failed, instead of leaving the enclosing
    function.
    """

    block: Block


@dataclass
class Loop(Node):
    body: Block
    label: str | None = None


@dataclass
class While(Node):
    cond: Expr
    body: Block
    label: str | None = None


@dataclass
class WhileLet(Node):
    """`while let PATTERN = VALUE { ... }`."""

    pattern: Pattern
    value: Expr
    body: Block
    label: str | None = None
    guard: Expr | None = None


@dataclass
class For(Node):
    pattern: Pattern
    iter: Expr
    body: Block
    label: str | None = None


@dataclass
class Closure(Node):
    params: list[tuple[Pattern, Type | None]]
    body: Expr
    ret: Type | None = None
    is_move: bool = False


@dataclass
class Range(Node):
    start: Expr | None
    end: Expr | None
    inclusive: bool


@dataclass
class Cast(Node):
    expr: Expr
    ty: Type


@dataclass
class Return(Node):
    value: Expr | None
    # `return!` inside a `result`/`option` scope yields the value as the scope's
    # result instead of returning from the function (R2-1). The parser rejects
    # this flag outside a scope, and inside one only as the last statement.
    bang: bool = False
    # `return 'label value` leaves the named labelled block, not the function.
    # `label` is the spelling the programmer wrote; `label_id` is the unique
    # block instance resolved by the parser.
    label: str | None = None
    label_id: str | None = None


@dataclass
class Yield(Node):
    value: Expr | None
    # A `yield` suspends the current generator frame. Python uses a native
    # generator, C99/Zig use a stackful carrier, WASM a suspended frame, and
    # the native Rust lane a thread-backed carrier (SPEC 10.297, 10.301).


@dataclass
class YieldFrom(Node):
    value: Expr
    # `yield from inner` forwards every value of `inner` and, when it finishes,
    # its return value becomes the value of the `yield from` expression.
    # The native Rust lane lowers it by driving the child's resume/send loop.


@dataclass
class Break(Node):
    value: Expr | None = None
    label: str | None = None


@dataclass
class Continue(Node):
    label: str | None = None


@dataclass
class MacroCall(Node):
    path: str
    args: list[Expr] | str  # str for opaque token stream
    raw: str | None = None  # source text between the delimiters, for stringify!


@dataclass
class Await(Node):
    expr: Expr


@dataclass
class Try(Node):
    """The ? operator."""

    expr: Expr


@dataclass
class Paren(Node):
    inner: Expr


@dataclass
class OptionSome(Node):
    value: Expr


@dataclass
class OptionNone(Node):
    pass


@dataclass
class ResultOk(Node):
    value: Expr


@dataclass
class ResultErr(Node):
    value: Expr


Expr = (
    LitInt
    | LitFloat
    | LitStr
    | LitChar
    | LitBool
    | Ident
    | Path
    | Unary
    | Binary
    | Assign
    | CompoundAssign
    | Call
    | MethodCall
    | Field
    | Index
    | OptChain
    | MethodRef
    | StructUpdate
    | TupleExpr
    | ArrayExpr
    | RepeatArray
    | StructLiteral
    | IfExpr
    | IfLet
    | MatchExpr
    | Block
    | Loop
    | While
    | WhileLet
    | For
    | Closure
    | Range
    | Cast
    | Return
    | Break
    | Continue
    | MacroCall
    | Await
    | Try
    | Paren
    | OptionSome
    | OptionNone
    | ResultOk
    | ResultErr
)


# ---------------------------------------------------------------------------
# Statements
# ---------------------------------------------------------------------------


@dataclass
class LetStmt(Node):
    pattern: Pattern
    ty: Type | None
    value: Expr | None
    mutable: bool = False
    else_branch: Block | None = None
    # `let! PAT = EXPR` binds the payload of `Ok`/`Some` and carries the rest of
    # the scope as the success continuation (R2-1). Valid only inside a scope.
    bang: bool = False


@dataclass
class ExprStmt(Node):
    expr: Expr


@dataclass
class ItemStmt(Node):
    item: Item


@dataclass
class ErrDeferStmt(Node):
    """Zig-style errdefer: runs cleanup only when the enclosing function returns Err."""

    body: Block | Expr


@dataclass
class DeferStmt(Node):
    """Zig-style defer: runs cleanup when the enclosing scope exits."""

    body: Block | Expr


@dataclass
class GuardLet(Node):
    """`guard let PAT = EXPR else BLOCK`: bind, or leave the enclosing scope."""

    pattern: Pattern
    value: Expr
    else_block: Block


@dataclass
class GuardCond(Node):
    """`guard COND else BLOCK`: continue when COND holds, else leave the scope."""

    cond: Expr
    else_block: Block


Stmt = (
    LetStmt
    | ExprStmt
    | ItemStmt
    | ErrDeferStmt
    | DeferStmt
    | CatchBlock
    | GuardLet
    | GuardCond
)


# ---------------------------------------------------------------------------
# Items (top-level declarations)
# ---------------------------------------------------------------------------


@dataclass
class FnParam(Node):
    pattern: Pattern
    ty: Type | None
    #: True for `own s: String`: the callee takes ownership and destroys it.
    is_owned: bool = False
    #: `x: i64 = 1`: the value a call may omit. Only trailing parameters carry
    #: one, and the parser accepts literals only, so no name resolution is
    #: needed to fold it.
    default: Expr | None = None


@dataclass
class FnDecl(Node):
    name: str
    params: list[FnParam]
    ret: Type | None
    body: Block | None
    generics: list[GenericParam] = field(default_factory=list)
    is_pub: bool = False
    is_async: bool = False
    is_unsafe: bool = False
    terminates: bool = False
    attributes: list[Attr] = field(default_factory=list)
    # `extern "C" fn`: the ABI string. A declaration with no body is a foreign
    # import, a declaration with a body is a C-ABI export (SPEC 8.23.15).
    abi: str | None = None
    # `const fn`: the body is a constant expression, so a call whose arguments
    # are literals folds at translation time (SPEC 8.23.27).
    is_const: bool = False


@dataclass
class StructDecl(Node):
    name: str
    fields: list[tuple[str, Type, bool]]  # (name, type, is_pub)
    generics: list[GenericParam] = field(default_factory=list)
    is_pub: bool = False
    # Attributes are kept on the declaration so a backend can honour
    # `#[packed]` without a parser-side special case (SPEC 8.12.16).
    attributes: list[Attr] = field(default_factory=list)


@dataclass
class ExceptionDecl(Node):
    """`exception Name { field: Type, .. }`: a catchable failure type.

    It has the same shape as a struct on purpose: constructing one is an
    ordinary struct literal, and `raise` only adds the transfer of control.
    """

    name: str
    fields: list[tuple[str, Type, bool]]


@dataclass
class UnionDecl(Node):
    """A C-style union: every field starts at offset 0 (SPEC 8.23.14).

    Fields are scalar-only, so the storage has no drop story and Python can
    emulate the overlap with a byte buffer instead of pretending the values
    are independent.
    """

    name: str
    fields: list[tuple[str, Type, bool]]  # (name, type, is_pub)
    is_pub: bool = False
    attributes: list[Attr] = field(default_factory=list)


@dataclass
class EnumVariant(Node):
    name: str
    fields: list[Type] | None  # None = unit, list = tuple-like, or named fields


@dataclass
class EnumDecl(Node):
    name: str
    variants: list[EnumVariant]
    generics: list[GenericParam] = field(default_factory=list)
    is_pub: bool = False
    #: Declaration attributes, including `#[non_exhaustive]`.
    attributes: list[Attr] = field(default_factory=list)


@dataclass
class ImplBlock(Node):
    ty: Type
    trait: Type | None
    items: list[Item]
    generics: list[GenericParam] = field(default_factory=list)
    #: `#[extend]` is the only attribute an impl block takes today.
    attributes: list[Attr] = field(default_factory=list)


@dataclass
class TraitItem(Node):
    """A signature, default method, or associated type inside a trait."""

    fn: FnDecl | None
    ty: Type | None
    #: Associated type name for `type Item;` / `type Item = T;`, else None.
    name: str | None = None
    #: Generic parameters for a GAT such as `type Item<'a, T>;`.
    generics: list[GenericParam] = field(default_factory=list)


@dataclass
class TraitDecl(Node):
    name: str
    items: list[TraitItem]
    generics: list[GenericParam] = field(default_factory=list)
    is_pub: bool = False


@dataclass
class UseDecl(Node):
    path: str
    #: `use utils::parse as p;` binds `p`; None means the leaf name.
    alias: str | None = None
    #: `pub use outer::Thing;` makes the name visible to importers of this
    #: module, not just to this file (Tier 2.7).
    is_pub: bool = False


@dataclass
class ModDecl(Node):
    name: str
    items: list[Item] | None


@dataclass
class ConstDecl(Node):
    name: str
    ty: Type | None
    value: Expr
    is_static: bool = False
    is_pub: bool = False
    is_mut: bool = False


@dataclass
class TypeAlias(Node):
    name: str
    ty: Type
    generics: list[GenericParam] = field(default_factory=list)
    is_pub: bool = False


@dataclass
class IncludeDecl(Node):
    path: str


@dataclass
class ImportDecl(Node):
    """``import name`` or ``import name.poly`` without quotation marks."""

    name: str
    explicit_file: bool = False


@dataclass
class GenericParam(Node):
    name: str
    bounds: list[TypeName] = field(default_factory=list)
    #: ``"type"`` or ``"lifetime"``; lifetime names keep their leading quote.
    kind: str = "type"
    #: Higher-ranked bounds written as ``F: for<'a> Fn(&'a T)``.
    hrtb_bounds: list[TypeHigherRanked] = field(default_factory=list)


@dataclass
class Attr(Node):
    """#[derive(...)] or #[cfg(...)]"""

    name: str
    args: str | None
    keyed: bool = False


@dataclass
class UnitDecl(Node):
    """`unit ms;` or `unit ms = 0.001 s;` — a unit of measure (R1-4).

    `scale` is the literal factor relative to `base`; a base unit has both
    fields set to None and defines its own dimension.
    """

    name: str
    scale: Expr | None = None
    base: str | None = None


Item = (
    FnDecl
    | StructDecl
    | ExceptionDecl
    | UnionDecl
    | EnumDecl
    | ImplBlock
    | TraitDecl
    | UseDecl
    | ModDecl
    | ConstDecl
    | TypeAlias
    | IncludeDecl
    | ImportDecl
    | UnitDecl
)
