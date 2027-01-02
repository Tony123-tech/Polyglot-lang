"""The shared lowering IR: one node set every lane reads.

Phase 0-3 (`api/lowering.py`, `api/lowering_diff.py`) *observed* each lane's
own desugaring.  This package is Phase 4: the front end lowers the surface AST
once, into the node set below, and the lanes in :mod:`compiler.lowering.codegen`
emit text from it.  A backend that disagrees with the shared tree is a backend
bug, not a second opinion.

Two rules keep the tree honest:

* **Totality.**  Every AST node has an IR home.  A construct the lowering does
  not model yet becomes :class:`EUnsupported`/:class:`IUnsupported` carrying the
  AST class name.  The tree therefore never silently drops a node, and
  :func:`compiler.lowering.coverage.gaps` can name what is missing.
* **Explicit holes in lanes.**  A lane that cannot emit a node raises
  :class:`NotLowered` naming the node and the lane (E002, "no lowering").  It
  never guesses: a wrong guess is a silent drift, a refusal is a report.

Types live *on* the nodes (`Expr.ty`), filled by
:mod:`compiler.lowering.types` before any lane runs, so the typed facts are
computed once instead of re-derived per backend.  A lane reads `ty`; it does
not infer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from compiler.lowering.types import Ty


@dataclass(frozen=True)
class Loc:
    """Source position carried by every IR node (1-based, like the AST)."""

    line: int = 0
    col: int = 0

    def __str__(self) -> str:  # pragma: no cover - used in messages only
        return f"{self.line}:{self.col}"


@dataclass
class Node:
    loc: Loc = Loc()


# ---------------------------------------------------------------------------
# Types as they appear in source
# ---------------------------------------------------------------------------


@dataclass
class TypeText(Node):
    """A source type spelling plus the resolved :class:`Ty` when it is known."""

    text: str = ""
    ty: Ty | None = None


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------


@dataclass
class Pat(Node):
    ty: Ty | None = None


@dataclass
class PWild(Pat):
    pass


@dataclass
class PRest(Pat):
    pass


@dataclass
class PIdent(Pat):
    name: str = ""
    mutable: bool = False


@dataclass
class PLit(Pat):
    value: Expr = None  # type: ignore[assignment]


@dataclass
class PTuple(Pat):
    elems: list[Pat] = field(default_factory=list)


@dataclass
class PSlice(Pat):
    elems: list[Pat] = field(default_factory=list)


@dataclass
class PStruct(Pat):
    path: str = ""
    fields: list[tuple[str, Pat]] = field(default_factory=list)
    rest: bool = False


@dataclass
class PEnum(Pat):
    path: str = ""
    args: list[Pat] = field(default_factory=list)


@dataclass
class POr(Pat):
    alts: list[Pat] = field(default_factory=list)


@dataclass
class PRange(Pat):
    start: Expr | None = None
    end: Expr | None = None
    inclusive: bool = False


@dataclass
class PBind(Pat):
    name: str = ""
    inner: Pat = None  # type: ignore[assignment]


@dataclass
class PRef(Pat):
    mutable: bool = False
    inner: Pat = None  # type: ignore[assignment]


@dataclass
class PBox(Pat):
    inner: Pat = None  # type: ignore[assignment]


@dataclass
class PPath(Pat):
    path: str = ""


@dataclass
class PMacro(Pat):
    text: str = ""


# ---------------------------------------------------------------------------
# Expressions
# ---------------------------------------------------------------------------


@dataclass
class Expr(Node):
    """Base expression; ``ty`` is filled by the shared type pass."""

    ty: Ty | None = None


@dataclass
class EInt(Expr):
    value: int = 0
    raw: str = ""
    unit: str | None = None


@dataclass
class EFloat(Expr):
    value: float = 0.0
    raw: str = ""
    unit: str | None = None


@dataclass
class EStr(Expr):
    value: str = ""


@dataclass
class EChar(Expr):
    value: str = ""


@dataclass
class EBytes(Expr):
    value: str = ""


@dataclass
class EBool(Expr):
    value: bool = False


@dataclass
class EVar(Expr):
    name: str = ""


@dataclass
class EPath(Expr):
    segments: list[str] = field(default_factory=list)
    generics: list[TypeText] = field(default_factory=list)


@dataclass
class EUnary(Expr):
    op: str = ""
    operand: Expr = None  # type: ignore[assignment]
    mutable: bool = False


@dataclass
class EBinary(Expr):
    op: str = ""
    left: Expr = None  # type: ignore[assignment]
    right: Expr = None  # type: ignore[assignment]


@dataclass
class EAssign(Expr):
    target: Expr = None  # type: ignore[assignment]
    value: Expr = None  # type: ignore[assignment]


@dataclass
class ECompoundAssign(Expr):
    op: str = ""
    target: Expr = None  # type: ignore[assignment]
    value: Expr = None  # type: ignore[assignment]


@dataclass
class ECall(Expr):
    callee: Expr = None  # type: ignore[assignment]
    args: list[Expr] = field(default_factory=list)


@dataclass
class EMethod(Expr):
    receiver: Expr = None  # type: ignore[assignment]
    method: str = ""
    args: list[Expr] = field(default_factory=list)


@dataclass
class EField(Expr):
    receiver: Expr = None  # type: ignore[assignment]
    name: str = ""


@dataclass
class EIndex(Expr):
    receiver: Expr = None  # type: ignore[assignment]
    index: Expr = None  # type: ignore[assignment]


@dataclass
class EOptChain(Expr):
    """``a?.b?.m(x)?[i]``: the value at the first absent step is ``None``.

    Steps are ``("field", name)``, ``("call", (name, [args]))`` or
    ``("index", expr)``, in source order.
    """

    base: Expr = None  # type: ignore[assignment]
    steps: list[tuple[str, Any]] = field(default_factory=list)


@dataclass
class EStructInit(Expr):
    path: str = ""
    fields: list[tuple[str, Expr]] = field(default_factory=list)
    rest: Expr | None = None
    generics: list[TypeText] = field(default_factory=list)


@dataclass
class EStructUpdate(Expr):
    base: Expr = None  # type: ignore[assignment]
    fields: list[tuple[str, Expr]] = field(default_factory=list)


@dataclass
class ETuple(Expr):
    elems: list[Expr] = field(default_factory=list)


@dataclass
class EArray(Expr):
    elems: list[Expr] = field(default_factory=list)


@dataclass
class ERepeat(Expr):
    elem: Expr = None  # type: ignore[assignment]
    count: Expr = None  # type: ignore[assignment]


@dataclass
class ERange(Expr):
    start: Expr | None = None
    end: Expr | None = None
    inclusive: bool = False


@dataclass
class ECast(Expr):
    expr: Expr = None  # type: ignore[assignment]
    target: TypeText = None  # type: ignore[assignment]


@dataclass
class EClosure(Expr):
    params: list[tuple[Pat, TypeText | None]] = field(default_factory=list)
    body: Expr = None  # type: ignore[assignment]
    ret: TypeText | None = None
    move: bool = False


@dataclass
class EIf(Expr):
    cond: Expr = None  # type: ignore[assignment]
    then: Block = None  # type: ignore[assignment]
    els: Block | Expr | None = None


@dataclass
class EIfLet(Expr):
    pattern: Pat = None  # type: ignore[assignment]
    value: Expr = None  # type: ignore[assignment]
    then: Block = None  # type: ignore[assignment]
    els: Block | Expr | None = None


@dataclass
class Arm(Node):
    pattern: Pat = None  # type: ignore[assignment]
    guard: Expr | None = None
    body: Expr = None  # type: ignore[assignment]


@dataclass
class EMatch(Expr):
    scrutinee: Expr = None  # type: ignore[assignment]
    arms: list[Arm] = field(default_factory=list)


@dataclass
class EBlock(Expr):
    body: Block = None  # type: ignore[assignment]


@dataclass
class ELoop(Expr):
    body: Block = None  # type: ignore[assignment]
    label: str | None = None


@dataclass
class EWhile(Expr):
    cond: Expr = None  # type: ignore[assignment]
    body: Block = None  # type: ignore[assignment]
    label: str | None = None


@dataclass
class EWhileLet(Expr):
    pattern: Pat = None  # type: ignore[assignment]
    value: Expr = None  # type: ignore[assignment]
    body: Block = None  # type: ignore[assignment]
    guard: Expr | None = None
    label: str | None = None


@dataclass
class EFor(Expr):
    pattern: Pat = None  # type: ignore[assignment]
    iter: Expr = None  # type: ignore[assignment]
    body: Block = None  # type: ignore[assignment]
    label: str | None = None


@dataclass
class EReturn(Expr):
    value: Expr | None = None
    bang: bool = False


@dataclass
class EBreak(Expr):
    value: Expr | None = None
    label: str | None = None


@dataclass
class EContinue(Expr):
    label: str | None = None


@dataclass
class EMacro(Expr):
    path: str = ""
    args: list[Expr] = field(default_factory=list)
    raw: str | None = None
    #: `select!` arms parsed and typed by the shared pass: (name, future, handler).
    select_arms: list[tuple[str, Expr, Expr]] = field(default_factory=list)
    #: Why the raw `select!` arm text could not be parsed, empty when it parsed.
    select_error: str = ""


@dataclass
class EAwait(Expr):
    expr: Expr = None  # type: ignore[assignment]


@dataclass
class ETryOp(Expr):
    """The ``?`` operator."""

    expr: Expr = None  # type: ignore[assignment]


@dataclass
class ESome(Expr):
    value: Expr = None  # type: ignore[assignment]


@dataclass
class ENone(Expr):
    pass


@dataclass
class EOk(Expr):
    value: Expr = None  # type: ignore[assignment]


@dataclass
class EErr(Expr):
    value: Expr = None  # type: ignore[assignment]


@dataclass
class EMethodRef(Expr):
    name: str = ""


@dataclass
class ERaise(Expr):
    value: Expr = None  # type: ignore[assignment]


@dataclass
class EYield(Expr):
    """`yield value`: hand one value to the consumer and resume here."""

    value: Expr | None = None


@dataclass
class EYieldFrom(Expr):
    """`yield from inner`: forward every value of *inner*."""

    value: Expr = None  # type: ignore[assignment]


@dataclass
class EUnsupported(Expr):
    node: str = ""


# ---------------------------------------------------------------------------
# Statements and blocks
# ---------------------------------------------------------------------------


@dataclass
class Stmt(Node):
    pass


@dataclass
class SLet(Stmt):
    pattern: Pat = None  # type: ignore[assignment]
    ty: TypeText | None = None
    value: Expr | None = None
    mutable: bool = False
    else_block: Block | None = None
    bang: bool = False


@dataclass
class SExpr(Stmt):
    expr: Expr = None  # type: ignore[assignment]


@dataclass
class SGuardBind(Stmt):
    pattern: Pat = None  # type: ignore[assignment]
    value: Expr = None  # type: ignore[assignment]
    else_block: Block = None  # type: ignore[assignment]


@dataclass
class SGuardCheck(Stmt):
    cond: Expr = None  # type: ignore[assignment]
    else_block: Block = None  # type: ignore[assignment]


@dataclass
class SDefer(Stmt):
    body: Block | Expr = None  # type: ignore[assignment]


@dataclass
class SErrDefer(Stmt):
    body: Block | Expr = None  # type: ignore[assignment]


@dataclass
class SCatch(Stmt):
    body: Block = None  # type: ignore[assignment]
    name: str = ""
    ty: TypeText = None  # type: ignore[assignment]
    handler: Block = None  # type: ignore[assignment]


@dataclass
class SItem(Stmt):
    item: Item = None  # type: ignore[assignment]


@dataclass
class SUnsupported(Stmt):
    node: str = ""


@dataclass
class Block(Node):
    stmts: list[Stmt] = field(default_factory=list)
    tail: Expr | None = None


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------


@dataclass
class Item(Node):
    pass


@dataclass
class Param(Node):
    name: str = ""
    ty: TypeText = None  # type: ignore[assignment]
    owned: bool = False
    mutable: bool = False


@dataclass
class IFn(Item):
    name: str = ""
    params: list[Param] = field(default_factory=list)
    ret: TypeText | None = None
    body: Block | None = None
    attrs: list[str] = field(default_factory=list)
    public: bool = False
    is_const: bool = False
    is_async: bool = False
    abi: str | None = None


@dataclass
class IStruct(Item):
    name: str = ""
    fields: list[tuple[str, TypeText, bool]] = field(default_factory=list)
    generics: list[str] = field(default_factory=list)
    attrs: list[str] = field(default_factory=list)


@dataclass
class IEnum(Item):
    name: str = ""
    #: ``None`` marks a unit variant; a list holds the payload type spellings.
    variants: list[tuple[str, list[TypeText] | None]] = field(default_factory=list)


@dataclass
class IUnion(Item):
    name: str = ""
    fields: list[tuple[str, TypeText, bool]] = field(default_factory=list)


@dataclass
class IError(Item):
    """``exception Name { .. }``: a struct-shaped, catchable failure type."""

    name: str = ""
    fields: list[tuple[str, TypeText, bool]] = field(default_factory=list)


@dataclass
class ITrait(Item):
    name: str = ""
    methods: list[IFn] = field(default_factory=list)


@dataclass
class IImpl(Item):
    ty: TypeText = None  # type: ignore[assignment]
    trait: TypeText | None = None
    methods: list[IFn] = field(default_factory=list)
    #: `#[extend]`: methods added to a type another block owns.  Two extend
    #: blocks may not claim one name, which the lowering checks up front.
    extend: bool = False


@dataclass
class IConst(Item):
    name: str = ""
    ty: TypeText | None = None
    value: Expr | None = None
    static: bool = False
    mutable: bool = False


@dataclass
class ITypeAlias(Item):
    name: str = ""
    ty: TypeText = None  # type: ignore[assignment]


@dataclass
class IUse(Item):
    path: str = ""
    alias: str | None = None


@dataclass
class IImport(Item):
    name: str = ""
    explicit_file: bool = False


@dataclass
class IInclude(Item):
    path: str = ""


@dataclass
class IUnit(Item):
    name: str = ""
    scale: Expr | None = None
    base: str | None = None


@dataclass
class IMod(Item):
    name: str = ""
    items: list[Item] | None = None


@dataclass
class IUnsupported(Item):
    node: str = ""


@dataclass
class Module:
    """A lowered program: items in source order plus the original source."""

    items: list[Item] = field(default_factory=list)
    source: str = ""

    def functions(self) -> list[IFn]:
        """Top-level functions, in source order."""
        return [item for item in self.items if isinstance(item, IFn)]

    def structs(self) -> list[IStruct]:
        return [item for item in self.items if isinstance(item, IStruct)]

    def enums(self) -> list[IEnum]:
        return [item for item in self.items if isinstance(item, IEnum)]


# ---------------------------------------------------------------------------
# Traversal
# ---------------------------------------------------------------------------


def children(node: object) -> list[object]:
    """Direct IR children of *node*, in a stable order.

    Used by the type pass and the coverage report, so it walks the dataclass
    fields rather than a hand-written per-kind table: a node added without a
    case here still gets visited.
    """
    out: list[object] = []
    for value in vars(node).values() if hasattr(node, "__dict__") else ():
        if isinstance(value, Node):
            out.append(value)
        elif isinstance(value, tuple) and value and isinstance(value[0], Node):
            out.extend(item for item in value if isinstance(item, Node))
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, Node):
                    out.append(item)
                elif isinstance(item, tuple):
                    out.extend(sub for sub in item if isinstance(sub, Node))
        elif isinstance(value, tuple):
            for item in value:
                if isinstance(item, Node):
                    out.append(item)
                elif isinstance(item, (list, tuple)):
                    out.extend(sub for sub in item if isinstance(sub, Node))
    return out


def walk(node: object) -> list[Node]:
    """All IR nodes under *node*, node first, depth-first, deterministic."""
    seen: list[Node] = []
    stack: list[object] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, Node):
            seen.append(current)
            stack.extend(reversed(children(current)))
        elif isinstance(current, (list, tuple)):
            stack.extend(reversed(list(current)))
    return seen
