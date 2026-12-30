"""IR -> bytecode for the bytecode backend (phase 5: tracing).

The input is the *shared* lowering IR (``compiler.lowering.ir``), the same tree
the python / c99 / zig lanes consume, so this backend sees types after the type
pass without re-deriving them.

Phase 1 (base): ``i64``/``bool``/``String`` literals, ``let`` and assignment to
locals, binary and unary operators, ``if``/``else``, struct construction and
field reads, enum / ``Option`` / ``Result`` construction, calls, ``return``.

Phase 2: function values — closures capture by reference (a shared cell) or by
value (``move``), a named function is a value, a struct field holding a closure
is called through the field.

Phase 3, this file's addition:

* **loops** — ``while``, ``loop``, ``for i in a..b`` and ``for v in gen()``,
  with ``break`` / ``continue``;
* **defer** — a deferred statement is compiled *once*, out of line, and every
  exit path names the scopes it leaves; a scope exit is a ``RUN_DEFERS``.  The
  order was measured on the reference lane, not guessed: plain exits are
  last-in-first-out, an error exit runs the ``errdefer`` group first and then
  the ``defer`` group, and the return value is computed *before* the defers run
  (so ``defer n = n + 1; return n`` answers the old ``n``);
* **``?``** — an error value leaves the function after the error exits run;
* **generators** — a function declared ``Iterator<T>`` is a generator even with
  no ``yield`` in it; ``yield`` parks the frame, ``yield from`` forwards
  ``resume``/``send`` to the child, and ``resume``/``send`` are method calls on
  the generator value.

Phase 4, this file's addition: **host calls**.  A reserved name from
``backends/errors.HOST_CALL_ARITIES`` is not a user function, so a call to it
becomes ``CALL_HOST`` and the callable is looked up in the VM's host table
(``bytecode.host``).  Only the five ``std:time`` hooks are wired; the rest of
the table is refused by name, and a bare host name used as a value becomes
``LOAD_HOST`` (the reference lane allows ``let f = __time_now_ms;``).

Phase 11 adds the two containers: `VecDeque<T>` (`push_back`/`push_front`/
`pop_front`/`pop_back`/`front`/`back`/`len`/`get`/`contains`/`clone`, indexing
and `for`) and `HashMap<K, V>` (`insert`/`get`/`remove`/`len`/`contains_key`/
`keys`/`values`/`clone`, `for` over the keys).  Both were measured first: they
print through Python's ``repr`` (not the language format a `Vec` uses), a deque
compares by identity and a map by contents ignoring order, and `get` is
bounds-checked from zero.  Phase 10 added `format!` with a literal template.

Phase 5 adds no constructs: it is the VM's TRACE_LABEL support
(:mod:`bytecode.trace`), which reads labels off the instructions that run, so
nothing in this file changes for it.  The phase number still moves, because the
refusal message names the current phase and a reader compares it with the docs.

Every other node raises :class:`BytecodeUnsupportedError` with the phase-5
message, so an unsupported program fails at lower time and never half-runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Callable, Iterable

from backends.errors import HOST_CALL_ARITIES, check_host_call_arity
from compiler.lowering import ir as irl

from .host import SUPPORTED_HOSTS
from .vm import (
    PHASE,
    BytecodeCompileError,
    BytecodeUnsupportedError,
    Function,
    Instr,
    Program,
    UpvalueSpec,
)

__all__ = [
    "PHASE",
    "lower_module",
    "lower_source",
    "lower_program_ir",
    "free_names",
    "is_generator_return",
]


def is_generator_return(text: str) -> bool:
    """True when a declared return type makes the function a generator.

    ``Iterator<T>`` declares the element type and nothing else, so the spelling
    is the whole signal; a body without ``yield`` is still a generator that
    immediately completes (``docs/generators.md``).
    """
    squeezed = text.replace(" ", "")
    return squeezed.startswith("Iterator<") or squeezed.startswith("Generator<")


#: Methods this phase implements on a `Vec<T>` receiver.  Anything else on a
#: vector is refused by name, not answered wrongly.
VEC_METHODS: dict[str, int] = {
    "push": 1,
    "pop": 0,
    "len": 0,
    "first": 0,
    "last": 0,
    "get": 1,
    "contains": 1,
    "clone": 0,
}

_VEC_OPS = {
    "push": "VEC_PUSH",
    "pop": "VEC_POP",
    "len": "VEC_LEN",
    "first": "VEC_FIRST",
    "last": "VEC_LAST",
    "get": "VEC_GET",
    "contains": "VEC_CONTAINS",
    "clone": "VEC_CLONE",
}


#: Methods this phase implements on a `VecDeque<T>`.  As with a vector, any
#: other name is refused by name instead of answered wrongly.
DEQUE_METHODS: dict[str, int] = {
    "push_back": 1,
    "push_front": 1,
    "pop_front": 0,
    "pop_back": 0,
    "front": 0,
    "back": 0,
    "len": 0,
    "get": 1,
    "contains": 1,
    "clone": 0,
}

_DEQUE_OPS = {
    "push_back": "DQ_PUSH_BACK",
    "push_front": "DQ_PUSH_FRONT",
    "pop_front": "DQ_POP_FRONT",
    "pop_back": "DQ_POP_BACK",
    "front": "DQ_FRONT",
    "back": "DQ_BACK",
    "len": "DQ_LEN",
    "get": "DQ_GET",
    "contains": "DQ_CONTAINS",
    "clone": "DQ_CLONE",
}

#: Methods this phase implements on a `HashMap<K, V>`.
MAP_METHODS: dict[str, int] = {
    "insert": 2,
    "get": 1,
    "remove": 1,
    "len": 0,
    "contains_key": 1,
    "keys": 0,
    "values": 0,
    "clone": 0,
}

_MAP_OPS = {
    "insert": "HASH_INSERT",
    "get": "HASH_GET",
    "remove": "HASH_REMOVE",
    "len": "HASH_LEN",
    "contains_key": "HASH_CONTAINS",
    "keys": "HASH_KEYS",
    "values": "HASH_VALUES",
    "clone": "HASH_CLONE",
}

#: Methods this phase implements on an `Option<T>` receiver.  `expect` is not
#: one of them: the reference refuses it by name ("`expect` is not a member of
#: `Option`"), so a lane that answered it would disagree about what runs.
OPTION_METHODS: dict[str, int] = {
    "is_some": 0,
    "is_none": 0,
    "unwrap": 0,
    "unwrap_or": 1,
    "map": 1,
    "ok_or": 1,
}

_OPT_OPS = {
    "is_some": "OPT_IS_SOME",
    "is_none": "OPT_IS_NONE",
    "unwrap": "OPT_UNWRAP",
    "unwrap_or": "OPT_UNWRAP_OR",
    "map": "OPT_MAP",
    "ok_or": "OPT_OK_OR",
}

#: Methods this phase implements on a `Result<T, E>` receiver.
RESULT_METHODS: dict[str, int] = {
    "is_ok": 0,
    "is_err": 0,
    "unwrap": 0,
    "unwrap_or": 1,
    "map": 1,
    "expect": 1,
    "ok": 0,
    "err": 0,
}

_RES_OPS = {
    "is_ok": "RES_IS_OK",
    "is_err": "RES_IS_ERR",
    "unwrap": "RES_UNWRAP",
    "unwrap_or": "RES_UNWRAP_OR",
    "map": "RES_MAP",
    "expect": "RES_EXPECT",
    "ok": "RES_OK",
    "err": "RES_ERR",
}


#: What a method answers, as far as a *chain* needs to know: a wrapper's name.
#: Anything absent answers a plain value, which has no methods of its own.
_METHOD_RESULT = {
    "OPT_MAP": "option",
    "OPT_OK_OR": "result",
    "RES_MAP": "result",
    "RES_OK": "option",
    "RES_ERR": "option",
}

#: Spellings used to hand a chain's kind back into the tables above.
_WRAPPER_SPELLING = {"option": "Option<i64>", "result": "Result<i64, String>"}

#: Integer spellings as (bits, signed).  A 64-bit spelling keeps arbitrary
#: precision on the reference lane, so only the narrower ones wrap.
_INT_WIDTHS: dict[str, tuple[int, bool]] = {
    "i8": (8, True),
    "i16": (16, True),
    "i32": (32, True),
    "i64": (64, True),
    "u8": (8, False),
    "u16": (16, False),
    "u32": (32, False),
    "u64": (64, False),
    "usize": (64, False),
    "isize": (64, True),
}

#: Spellings wider than 64 bits.  No lane here truncates them, so they stay
#: refused by name (`reject_wide`) instead of running at Python precision.
_WIDE_SPELLINGS = {"i128", "u128"}

#: Integer range of a narrow spelling, as inclusive bounds.
_INT_RANGES = {
    spelling: (
        -(1 << (bits - 1)) if signed else 0,
        (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1,
    )
    for spelling, (bits, signed) in _INT_WIDTHS.items()
    if bits != 64
}


def _number_of_spelling(text: str) -> tuple[str, int, bool] | None:
    """``("int"|"float"|"char"|"bool", bits, signed)`` for a declared spelling."""
    base = (text or "").split("<", 1)[0].strip()
    if base in {"f32", "f64"}:
        return ("float", 32 if base == "f32" else 64, True)
    if base == "char":
        return ("char", 0, False)
    if base == "bool":
        return ("bool", 0, False)
    width = _INT_WIDTHS.get(base)
    if width is not None:
        return ("int", width[0], width[1])
    return None


def _number_of_ty(ty: Any) -> tuple[str, int, bool] | None:
    """The same, read off a `Ty` from the type pass.

    An `i8` arrives as ``kind='i64', bits=8``, and an `f32` as ``kind='f64'``:
    the pass keeps the width but not the spelling, which is why a float's width
    is taken from the declaration (``_number_of_spelling``) first.
    """
    if ty is None:
        return None
    kind = getattr(ty, "kind", "") or ""
    if kind in {"f32", "f64"}:
        return ("float", 32 if kind == "f32" else 64, True)
    if kind == "char":
        return ("char", 0, False)
    if kind == "bool":
        return ("bool", 0, False)
    bits = getattr(ty, "bits", None)
    if kind in {"i64", "u64", "usize", "isize", "int"} or bits is not None:
        if bits is None:
            bits = 64
        return ("int", bits, bool(getattr(ty, "signed", True)))
    return None


def _option_kind(ty: Any) -> str:
    """``"option"``, ``"result"``, or ``""`` — which wrapper a declared type is.

    The type pass answers these two as ``kind`` ``opt``/``result`` with an empty
    ``name``, which is why both fields are read: a check on the name alone sees
    nothing at all for `Some(3)`.
    """
    if ty is None:
        return ""
    kind = getattr(ty, "kind", "") or ""
    if kind == "opt":
        return "option"
    if kind == "result":
        return "result"
    name = (getattr(ty, "name", "") or "").split("<", 1)[0]
    return {"Option": "option", "Result": "result"}.get(name, "")


def _declared_ty(text: str) -> Any:
    """A `Ty`-shaped stand-in built from a declaration's spelling.

    Only the tables in this module read it (``_is_vec_type``, ``_container_kind``,
    ``_option_kind``, the integer width checks), and each of them needs ``name``
    and, for an integer spelling, ``bits``/``signed``.  Keeping the stand-in
    narrow is deliberate: a value that pretended to be a fully resolved type
    would invite code to trust fields nobody filled in.
    """
    base = text.split("<", 1)[0].strip()
    narrow = {
        "i8": (8, True),
        "i16": (16, True),
        "i32": (32, True),
        "u8": (8, False),
        "u16": (16, False),
        "u32": (32, False),
    }.get(base)
    bits, signed = narrow if narrow is not None else (None, True)
    return SimpleNamespace(
        name=text,
        kind=base,
        args=(),
        bits=bits,
        signed=signed,
        wraps=narrow is not None,
        int_spelling=base,
        unit=None,
    )



def _generic_args(ty: Any) -> list[str]:
    """The type arguments as source spelled them: `HashMap<String, i64>` gives
    ``["String", "i64"]``.

    The shared IR keeps the whole spelling in ``Ty.name`` with ``args`` empty,
    so the arguments are read back out of the text.  Nested generics are split
    at depth 0 only, which is what makes `Vec<Option<i64>>` one argument.
    """
    name = getattr(ty, "name", "") or ""
    if "<" not in name or ">" not in name:
        return []
    inner = name[name.index("<") + 1 : name.rindex(">")]
    parts: list[str] = []
    depth = 0
    current = ""
    for char in inner:
        if char == "," and depth == 0:
            parts.append(current.strip())
            current = ""
            continue
        if char == "<":
            depth += 1
        elif char == ">":
            depth -= 1
        current += char
    parts.append(current.strip())
    return parts


def _container_kind(ty: Any) -> str:
    """``"deque"``, ``"map"``, or ``""`` — which container a declared type is."""
    name = getattr(ty, "name", "") or ""
    return {"VecDeque": "deque", "HashMap": "map"}.get(name.split("<", 1)[0], "")


def _is_vec_type(ty: Any) -> bool:
    """A value this backend gives the sequence operations.

    Both `vec` and `arr` qualify: `vec![1, 2]` is parsed into the same node as
    `[1, 2]`, and the reference lane represents *both* as a Python list, so the
    two spellings have one behaviour to match.  `[value; n]` (`ERepeat`) stays
    refused.
    """
    return ty is not None and getattr(ty, "kind", "") in {"vec", "arr"}


def _iter_kind(node: Any) -> str:
    """``"vec"``/``"deque"``/``"map"``/``""`` — what a `for` walks.

    The type pass does not model `VecDeque::clone` / `HashMap::clone` (their
    result type arrives as ``?``), so a `for` over `d.clone()` is recognised by
    looking through the clone at the receiver.  Reading the element off the
    receiver type is also what keeps this from guessing: no clone, no answer.
    """
    for _ in range(8):  # a clone chain deeper than this is not a program
        ty = node.ty
        if _is_vec_type(ty):
            return "vec"
        kind = _container_kind(ty)
        if kind:
            return kind
        if isinstance(node, irl.EMethod) and node.method == "clone":
            node = node.receiver
            continue
        return ""
    return ""


def _is_iterator_type(ty: Any) -> bool:
    if ty is None:
        return False
    return is_generator_return(ty.name or "")


#: Callable names the VM resolves itself; a closure does not capture them.
_BUILTINS = frozenset({"print", "println", "len"})

#: Placeholder kinds a `format!` template may use.  `{}` is Display, `{:?}` is
#: Debug; both consume the next argument, left to right, exactly like the
#: reference lane's ``_builtin_format``.
_FMT_HOLES = {"": "disp", "?": "debug"}


def split_format(template: str, where: str = "") -> list[tuple[str, str]]:
    """Split a `format!` template into literal and placeholder parts.

    Returns ``("lit", text)`` / ``("disp", "")`` / ``("debug", "")`` entries in
    source order.  `{{` and `}}` are the escaped braces, as in the reference
    lane; anything else a brace can hold — a name, an index, a width or a
    precision — is refused by name here rather than guessed at, because those
    go through Python's ``str.format`` and would need that whole vocabulary.
    """
    parts: list[tuple[str, str]] = []
    literal: list[str] = []
    i = 0
    while i < len(template):
        char = template[i]
        if char in "{}" and template[i + 1 : i + 2] == char:
            literal.append(char)
            i += 2
            continue
        if char == "}":
            raise BytecodeCompileError("invalid format string: unmatched `}`")
        if char != "{":
            literal.append(char)
            i += 1
            continue
        closing = template.find("}", i + 1)
        if closing < 0:
            raise BytecodeCompileError("invalid format string: unmatched `{`")
        field = template[i + 1 : closing]
        if ":" in field:
            head, spec = field.split(":", 1)
        else:
            head, spec = field, ""
        if head:
            what = "indexed" if head.isdigit() else "named"
            raise BytecodeUnsupportedError(
                f"format! with a {what} field `{{{field}}}`", where=where
            )
        kind = _FMT_HOLES.get(spec)
        if kind is None:
            raise BytecodeUnsupportedError(
                f"format! with a spec `{{{field}}}`", where=where
            )
        if literal:
            parts.append(("lit", "".join(literal)))
            literal = []
        parts.append((kind, ""))
        i = closing + 1
    if literal:
        parts.append(("lit", "".join(literal)))
    return parts

#: Binary operators the VM implements directly.
_BINOPS = {
    "+",
    "-",
    "*",
    "/",
    "%",
    "==",
    "!=",
    "<",
    ">",
    "<=",
    ">=",
}

#: The comparisons, which `char` supports (by code point, or against a number
#: for equality only — measured: `'a' == 97` is false on the reference lane).
_COMPARE_OPS = {"==", "!=", "<", ">", "<=", ">="}

#: Node kinds with no lowering yet, and the name the error reports.
_UNSUPPORTED_EXPR: dict[type, str] = {
    irl.EWhileLet: "while let",
    irl.ETuple: "tuple",
    irl.EArray: "array literal",
    irl.ERaise: "raise",
    irl.EAwait: "await",
    irl.EOptChain: "optional chain",
    irl.EStructUpdate: "struct update syntax",
    irl.EIfLet: "if let",
    irl.ERange: "range",
    irl.EBytes: "bytes literal",
    irl.ERepeat: "array repeat",
    irl.EMethodRef: "method reference",
    irl.ECompoundAssign: "compound assignment",
    irl.EUnsupported: "this expression",
}


# ---------------------------------------------------------------------------
# Free-variable analysis
# ---------------------------------------------------------------------------


def _closure_params(expr: irl.EClosure) -> list[tuple[str, bool]]:
    """``EClosure.params`` is a list of ``(PIdent, TypeText)`` pairs."""
    out = []
    for item in expr.params:
        pattern = item[0] if isinstance(item, tuple) else item
        out.append((pattern.name, bool(getattr(pattern, "mutable", False))))
    return out


def free_names(node: irl.Node, bound: Iterable[str] = ()) -> list[str]:
    """Names *read* by ``node`` that are not bound inside it, in first-use order.

    A closure body counts as part of the enclosing walk: its own parameters and
    locals are bound, and whatever leaks out is a name the closure must capture.
    This is the list the closure's upvalue specs are built from.
    """
    out: list[str] = []
    seen: set[str] = set()

    def read(name: str, bound_here: set[str]) -> None:
        if name not in bound_here and name not in seen:
            seen.add(name)
            out.append(name)

    def visit(current: Any, bound_here: set[str]) -> None:
        if isinstance(current, irl.EVar):
            read(current.name, bound_here)
            return
        if isinstance(current, irl.EPath):
            # A path is an enum variant or a function name, never a local.
            return
        if isinstance(current, irl.EClosure):
            inner = set(bound_here)
            inner.update(name for name, _mut in _closure_params(current))
            visit(current.body, inner)
            return
        if isinstance(current, irl.Block):
            scoped = set(bound_here)
            for stmt in current.stmts:
                visit(stmt, scoped)
                if isinstance(stmt, irl.SLet):
                    for name in _pattern_names(stmt.pattern):
                        scoped.add(name)
            if current.tail is not None:
                visit(current.tail, scoped)
            return
        if isinstance(current, irl.SLet):
            if current.value is not None:
                visit(current.value, bound_here)
            return
        if isinstance(current, irl.EMatch):
            # An arm's pattern bindings shadow anything outside the arm, so the
            # walk has to add them before reading that arm's guard and body —
            # otherwise a body that uses `v` from `Some(v)` looks like a read of
            # an outer `v` and the closure captures the wrong thing.
            visit(current.scrutinee, bound_here)
            for arm in current.arms:
                arm_bound = set(bound_here)
                arm_bound.update(_pattern_names(arm.pattern))
                if arm.guard is not None:
                    visit(arm.guard, arm_bound)
                visit(arm.body, arm_bound)
            return
        if isinstance(current, irl.EAssign):
            # The target is a use as well: writing an outer local must make the
            # closure capture it.
            visit(current.target, bound_here)
            visit(current.value, bound_here)
            return
        if isinstance(current, irl.EField):
            visit(current.receiver, bound_here)
            return
        for child in irl.children(current):
            visit(child, bound_here)

    visit(node, set(bound))
    return out


def _pattern_names(pattern: irl.Pat) -> list[str]:
    """Every name a pattern binds, patterns nested in payloads and fields too."""
    if isinstance(pattern, irl.PIdent):
        return [pattern.name]
    if isinstance(pattern, irl.PBind):
        return [pattern.name] + _pattern_names(pattern.inner)
    if isinstance(pattern, irl.PEnum):
        return [name for arg in pattern.args for name in _pattern_names(arg)]
    if isinstance(pattern, irl.PStruct):
        return [name for _field, sub in pattern.fields for name in _pattern_names(sub)]
    if isinstance(pattern, irl.POr):
        return [name for alt in pattern.alts for name in _pattern_names(alt)]
    return []


def _direct_closures(node: irl.Node) -> list[irl.EClosure]:
    """Closures in ``node`` that belong to *this* function (stop at each one)."""
    if isinstance(node, irl.EClosure):
        return [node]
    found: list[irl.EClosure] = []
    for child in irl.children(node):
        found.extend(_direct_closures(child))
    return found


def captured_by_reference(body: irl.Node | None) -> set[str]:
    """Local names this function must box, because a closure shares them.

    ``move`` closures copy, so they do not force boxing; a plain closure does.
    Over-boxing a shadowed name is harmless: the cell is simply never shared.
    """
    if body is None:
        return set()
    boxed: set[str] = set()
    for closure in _direct_closures(body):
        if closure.move:
            continue
        bound = {name for name, _mut in _closure_params(closure)}
        boxed.update(free_names(closure.body, bound))
    return boxed


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def lower_source(source: str) -> Program:
    """Convenience entry: parse + lower + type, then lower to bytecode.

    Mirrors ``compiler.lowering.driver.lower_text`` step for step, including
    ``expand_inline_args``: ``polyglot run`` expands ``{name}`` holes before any
    backend sees the tree, so a backend that skipped it would print braces.
    """
    from compiler.analysis.interpolation import expand_inline_args
    from compiler.core.lexer import Lexer
    from compiler.core.parser import Parser
    from compiler.lowering.lower import lower_program
    from compiler.lowering.types import annotate

    program = Parser(Lexer(source).lex()).parse_program()
    program = expand_inline_args(program)
    _check_ownership(program)
    module = lower_program(program)
    annotate(module)
    return lower_module(module)


def _check_ownership(program: Any) -> None:
    """Run the shared ownership passes the other lanes run before translating.

    Ownership is a language rule, not a backend rule: ``Translator`` calls
    ``check_moves`` at the top of ``translate_program`` so ``run``/``check``
    agree.  Without this the VM would quietly accept a program the reference
    refuses with ``E009``, which is a divergence in acceptance rather than in
    output.
    """
    from backends.move_check import check_moves

    check_moves(program)


def lower_program_ir(program: Any) -> Program:
    """Lower an already-parsed ``Program`` (the CLI's entry point)."""
    from compiler.analysis.interpolation import expand_inline_args
    from compiler.lowering.lower import lower_program
    from compiler.lowering.types import annotate

    program = expand_inline_args(program)
    _check_ownership(program)
    module = lower_program(program)
    annotate(module)
    return lower_module(module)


def lower_module(module: irl.Module) -> Program:
    """Lower every top-level function of ``module``."""
    functions = module.functions()
    if not functions:
        raise BytecodeUnsupportedError("a module with no functions")
    out = Program()
    out.structs = {
        struct.name: tuple(field_name for field_name, _ty, _pub in struct.fields)
        for struct in module.structs()
    }
    out.enums = {
        enum.name: {
            variant: (len(payload) if payload else 0)
            for variant, payload in enum.variants
        }
        for enum in module.enums()
    }
    # Nested items (a `fn` inside a `fn`) reach the IR as SItem; a closure is
    # `EClosure`, so an SItem still means something this backend has no model
    # for. Refuse the module up front instead of at the call site.
    for fn in functions:
        for stmt in (fn.body.stmts if fn.body is not None else []):
            if isinstance(stmt, irl.SItem):
                raise BytecodeUnsupportedError(
                    "a nested item", where=f"fn {fn.name}()"
                )
    # Register every name *before* lowering a body: a call may name a function
    # declared further down the file.
    for fn in functions:
        out.functions[fn.name] = Function(
            name=fn.name, params=[param.name for param in fn.params]
        )
        out.entries.add(fn.name)
    for fn in functions:
        out.functions[fn.name] = _FnLowerer(
            out,
            name=fn.name,
            params=[(param.name, bool(param.mutable)) for param in fn.params],
            param_types={
                param.name: param.ty.text
                for param in fn.params
                if getattr(param, "ty", None) is not None
            },
            body=fn.body,
            ret=fn.ret.text if fn.ret is not None else "",
        ).lower()
    return out


@dataclass
class _Scope:
    """One lexical scope: its bindings, its id, and the exit paths it owns."""

    id: int = 0
    bindings: dict[str, tuple[int, bool, bool]] = field(default_factory=dict)
    #: name -> the type the source *declared* for that binding.  The shared IR
    #: leaves ``EVar.ty`` empty for most reads, so a method call has to ask the
    #: binding what it was declared as; without this, `o.unwrap()` and
    #: `v.push(x)` look identical to the lowerer.
    types: dict[str, str] = field(default_factory=dict)
    #: Which kinds of deferred statement were registered here ("defer",
    #: "errdefer").  A scope with none emits no exit code at all.
    kinds: set[str] = field(default_factory=set)


@dataclass
class _Loop:
    """Where ``break`` and ``continue`` go, and which scopes they exit first."""

    #: Index in ``self.scopes`` of the loop body's scope.  ``break``/``continue``
    #: run the defers of every scope from the innermost down to this one.
    scope_depth: int = 0
    break_jumps: list[int] = field(default_factory=list)
    continue_jumps: list[int] = field(default_factory=list)


class _FnLowerer:
    """One function's (or closure body's) lowering state."""

    def __init__(
        self,
        program: Program,
        *,
        name: str,
        params: list[tuple[str, bool]],
        body: irl.Node | None,
        ret: str = "",
        param_types: dict[str, str] | None = None,
        captures: list[UpvalueSpec] | None = None,
        capture_mutable: dict[str, bool] | None = None,
    ) -> None:
        self.program = program
        self.name = name
        self.params_in = params
        #: name -> the spelling the parameter declared, for `p.method()` inside
        #: the body: the IR does not annotate the read.
        self.param_types_in = dict(param_types or {})
        self.body = body
        self.ret = ret
        captures = list(captures or [])
        self.captures = captures
        #: name -> (upvalue index, by_ref, mutable)
        mutable = dict(capture_mutable or {})
        self.upvalue_of: dict[str, tuple[int, bool, bool]] = {
            spec.name: (index, spec.by_ref, mutable.get(spec.name, False))
            for index, spec in enumerate(captures)
        }
        self.code: list[Instr] = []
        # Lexical scopes: bindings per scope, with an id the exit paths name.
        self.scopes: list[_Scope] = []
        self.slot_count = 0
        self.boxed = captured_by_reference(body)
        self._closure_count = 0
        self._scope_count = 0
        self._defer_count = 0
        self.defer_entries: dict[int, int] = {}
        #: ``(block id, body, scope stack, line)`` waiting to be emitted out of
        #: line, once the main body is done.
        self.deferred: list[tuple[int, irl.Node, list[_Scope], int]] = []
        self.loops: list[_Loop] = []
        self.in_defer = False
        #: A declared ``Iterator<T>`` / ``Generator<T>``: calling it builds a
        #: suspended frame instead of running the body.
        self.is_generator = is_generator_return(ret)

    # -- driver ------------------------------------------------------------

    def lower(self) -> Function:
        if self.body is None:
            raise BytecodeUnsupportedError(
                "a function without a body", where=f"fn {self.name}()"
            )
        boxed_params: list[int] = []
        # The function's own scope comes first: parameters live in it, and a
        # `return` names it as the last scope whose defers it must run.
        self.push_scope()
        for name, mutable in self.params_in:
            self.reject_wide(self.param_types_in.get(name, ""), f"fn {self.name}()")
            slot, boxed = self._declare(name, mutable=mutable)
            self.record_type(name, self.param_types_in.get(name, ""))
            if boxed:
                # The frame boxes the argument on entry (``Function.boxed_params``);
                # boxing in the prologue instead would work too, but then every
                # call pays for two extra instructions.
                boxed_params.append(slot)
        if isinstance(self.body, irl.Block):
            self.stmts(self.body, want_value=True)
        else:
            # A closure body may be a bare expression (`|x| x + 1`).
            self.expr(self.body)
        if isinstance(self.body, irl.Block):
            # A tail expression decides the exit kind the same way a `return`
            # does: `fn h() -> Result { Err("bad") }` runs the errdefers.
            # It also *is* the return value, so a narrow return type truncates
            # here too (`fn h(x: i8) -> i8 { x }` answers -56 for 200).
            self.coerce_to(self.ret, getattr(getattr(self.body, "loc", None), "line", 0))
            self.emit("MARK_EXIT")
        self.scope_exit(mode="auto")
        self.emit("RETURN")
        self.pop_scope()
        self.flush_defers()
        return Function(
            name=self.name,
            params=[name for name, _mutable in self.params_in],
            code=self.code,
            slot_count=self.slot_count,
            ret=self.ret,
            upvalues=self.captures,
            boxed_params=tuple(boxed_params),
            is_generator=self.is_generator,
            defer_entries=self.defer_entries,
        )

    def flush_defers(self) -> None:
        """Emit every deferred body after the main body, then record its entry.

        Out of line, because a deferred statement runs on *several* exit paths
        (fall-through, ``return``, ``break``, ``continue``, ``?``) and the code
        would otherwise be copied onto each of them.
        """
        outer = self.scopes
        while self.deferred:
            block_id, node, saved, line = self.deferred.pop(0)
            self.scopes = saved
            self.defer_entries[block_id] = len(self.code)
            self.in_defer = True
            if isinstance(node, irl.Block):
                self.block(node, want_value=False)
            else:
                self.expr(node)
                self.emit("POP")
            self.emit("SUB_RET", line=line)
            self.in_defer = False
        self.scopes = outer

    # -- scopes and slots --------------------------------------------------

    def push_scope(self) -> _Scope:
        self._scope_count += 1
        scope = _Scope(id=self._scope_count)
        self.scopes.append(scope)
        return scope

    def pop_scope(self) -> _Scope:
        return self.scopes.pop()

    def _declare(self, name: str, *, mutable: bool) -> tuple[int, bool]:
        slot = self.slot_count
        self.slot_count += 1
        boxed = name in self.boxed
        self.scopes[-1].bindings[name] = (slot, mutable, boxed)
        return slot, boxed

    def _lookup(self, name: str) -> tuple[int, bool, bool] | None:
        for scope in reversed(self.scopes):
            if name in scope.bindings:
                return scope.bindings[name]
        return None

    def record_type(self, name: str, text: str) -> None:
        """Remember what a binding was *declared* as, for its method calls."""
        if not text:
            return
        for scope in reversed(self.scopes):
            if name in scope.bindings:
                scope.types[name] = text
                return
        if self.scopes:
            self.scopes[-1].types[name] = text

    def declared_type(self, name: str) -> str:
        """The spelling a binding was declared with, or ``""`` when unknown."""
        for scope in reversed(self.scopes):
            text = scope.types.get(name)
            if text is not None:
                return text
            if name in scope.bindings:
                return ""
        return ""

    def spelling_of(self, expr: Any) -> str:
        """A readable type name for `expr`, as far as a *width* needs one.

        The type pass keeps an integer's bits but not a float's width (an `f32`
        comes back as ``kind='f64'``), so the declaration — or a cast's target —
        is the only place an `f32` can be recognised.  A binary expression
        answers with the first `f32`-spelling operand, which is what makes
        `f + 1.0` round like an `f32`.
        """
        if isinstance(expr, irl.EVar):
            return self.declared_type(expr.name)
        if isinstance(expr, irl.ECast):
            return getattr(expr.target, "text", "") or ""
        if isinstance(expr, irl.EBinary):
            for side in (expr.left, expr.right):
                text = self.spelling_of(side)
                if text.split("<", 1)[0].strip() == "f32":
                    return "f32"
        return ""

    def number_type(self, expr: Any) -> tuple[str, int, bool] | None:
        """``(kind, bits, signed)`` for a numeric expression, or ``None``."""
        text = self.spelling_of(expr)
        if text:
            got = _number_of_spelling(text)
            if got is not None:
                return got
        return _number_of_ty(getattr(expr, "ty", None))

    def reject_wide(self, text: str, where: str) -> None:
        """Refuse an `i128`/`u128` spelling, which no lane here truncates.

        The type pass answers a `u128` binding's *value* as an `i64`, so the
        declaration is the only place the width shows up.
        """
        base = (text or "").split("<", 1)[0].strip()
        if base in _WIDE_SPELLINGS:
            raise BytecodeUnsupportedError(f"wide integer `{base}`", where=where)

    def coerce_to(self, text: str, line: int) -> None:
        """Truncate the value on top of the stack to what `text` declares.

        The reference lane truncates at four places, and each one is measured: a
        narrow declaration (`let a: i8 = 200` is `-56`), a narrow arithmetic
        result (`i8 127 + 1` is `-128`), a narrow return (`fn k() -> u8 { 300 }`
        is `44`), and a cast.  It does *not* truncate a parameter or a struct
        field, so neither does this.
        """
        base = (text or "").split("<", 1)[0].strip()
        if base == "f32":
            self.emit("NARROW_F32", line=line)
            return
        if base == "f64":
            self.emit("TO_F64", line=line)
            return
        if base == "char":
            self.emit("TO_CHAR", line=line)
            return
        width = _INT_WIDTHS.get(base)
        if width is not None and width[0] != 64:
            self.emit("WRAP", width, line=line)

    def coerce_result(self, expr: irl.EBinary, line: int) -> None:
        """Truncate an arithmetic result the way the reference lane does."""
        ty = expr.ty
        if ty is None:
            return
        if ty.kind == "bool":
            # A comparison answers a bool: its operands' width is not its own.
            return
        if ty.kind in {"f32", "f64"}:
            # A float is *not* rounded per operation: measured,
            # `let d: f32 = 0.1; println(d + 0.2)` prints 0.30000000149011613,
            # the f64 sum of the rounded `d` and 0.2 — the narrowing happens at
            # the declaration (`let c: f32 = b / 3.0` is 0.3333333432674408),
            # never in the arithmetic itself.
            return
        number = _number_of_ty(ty)
        if number is not None and number[0] == "int" and number[1] != 64:
            self.emit("WRAP", (number[1], number[2]), line=line)

    def method_result_kind(self, expr: irl.EMethod) -> str:
        """``"option"``/``"result"``/``""`` — what a call answers.

        Read off the receiver's kind and the table entry, so a *chain* resolves:
        `a.map(|x| x).unwrap()` asks `unwrap` on a call whose answer is the
        wrapper again, which is the only way the type pass's ``?`` is answered
        here.  A call this backend would refuse anyway answers ``""``.
        """
        base = self.receiver_ty(expr)
        kind = _option_kind(base)
        if kind == "option":
            return _METHOD_RESULT.get(_OPT_OPS.get(expr.method, ""), "")
        if kind == "result":
            return _METHOD_RESULT.get(_RES_OPS.get(expr.method, ""), "")
        return ""

    def receiver_ty(self, expr: irl.EMethod) -> Any:
        """The receiver's type: the annotated one, else the declared spelling.

        The type pass leaves ``EVar.ty`` empty for most reads, describes an
        `Option`/`Result` by ``kind`` alone, and answers ``?`` for a method call,
        so the declaration and the chain are the only places that say which
        method table a call belongs to.
        """
        ty = expr.receiver.ty
        if (
            _is_vec_type(ty)
            or _container_kind(ty)
            or _option_kind(ty)
            or _is_iterator_type(ty)
        ):
            return ty
        receiver = expr.receiver
        if isinstance(receiver, irl.EVar):
            text = self.declared_type(receiver.name)
            if text:
                return _declared_ty(text)
        elif isinstance(receiver, irl.EMethod):
            kind = self.method_result_kind(receiver)
            if kind:
                return _declared_ty(_WRAPPER_SPELLING[kind])
        return ty

    def temp_slot(self) -> int:
        """A slot with no name: loop counters and the generator handle."""
        slot = self.slot_count
        self.slot_count += 1
        return slot

    # -- emission ----------------------------------------------------------

    def emit(self, op: str, arg: Any = None, line: int = 0) -> int:
        self.code.append(Instr(op=op, arg=arg, line=line))
        return len(self.code) - 1

    def patch(self, index: int, target: int) -> None:
        self.code[index].arg = target

    def scope_exit(self, *, mode: str = "normal") -> None:
        """Run this scope's defers on the fall-through path."""
        scope = self.scopes[-1]
        if scope.kinds:
            self.emit("RUN_DEFERS", (scope.id, mode))

    def run_defers_to(self, depth: int, mode: str, *, line: int = 0) -> None:
        """Run the defers of every scope from the innermost down to ``depth``."""
        for scope in reversed(self.scopes[depth:]):
            if scope.kinds:
                self.emit("RUN_DEFERS", (scope.id, mode), line=line)

    # -- statements --------------------------------------------------------

    def block(
        self,
        block: irl.Block,
        *,
        want_value: bool,
        loop: _Loop | None = None,
        prelude: Callable[[], None] | None = None,
    ) -> None:
        self.push_scope()
        if loop is not None:
            loop.scope_depth = len(self.scopes) - 1
            self.loops.append(loop)
        if prelude is not None:
            prelude()
        self.stmts(block, want_value=want_value)
        if loop is not None:
            self.loops.pop()
        self.scope_exit()
        self.pop_scope()

    def stmts(self, block: irl.Block, *, want_value: bool) -> None:
        for stmt in block.stmts:
            self.stmt(stmt)
        if block.tail is not None:
            self.expr(block.tail)
            if not want_value:
                self.emit("POP")
        elif want_value:
            self.emit("LOAD_CONST", None)

    def stmt(self, stmt: irl.Stmt) -> None:
        if isinstance(stmt, irl.SLet):
            self.let(stmt)
            return
        if isinstance(stmt, irl.SExpr):
            self.expr(stmt.expr)
            self.emit("POP")
            return
        if isinstance(stmt, (irl.SDefer, irl.SErrDefer)):
            self.defer_stmt(stmt)
            return
        if isinstance(stmt, irl.SCatch):
            raise BytecodeUnsupportedError("catch block", where=self._where(stmt))
        if isinstance(stmt, (irl.SGuardBind, irl.SGuardCheck)):
            raise BytecodeUnsupportedError("let-else guard", where=self._where(stmt))
        if isinstance(stmt, irl.SItem):
            raise BytecodeUnsupportedError("a nested item", where=self._where(stmt))
        if isinstance(stmt, irl.SUnsupported):
            raise BytecodeUnsupportedError(
                "this statement", where=self._where(stmt)
            )
        raise BytecodeUnsupportedError(
            f"statement {type(stmt).__name__}", where=self._where(stmt)
        )

    def defer_stmt(self, stmt: irl.SDefer | irl.SErrDefer) -> None:
        """Register a deferred block; its body is emitted after the function.

        Registration is an instruction, not a no-op: defers run last-in-first-out
        in *registration* order, so a defer written after a `return` never runs
        and one written before it does.
        """
        if stmt.body is None:
            raise BytecodeUnsupportedError("an empty defer", where=self._where(stmt))
        kind = "errdefer" if isinstance(stmt, irl.SErrDefer) else "defer"
        scope = self.scopes[-1]
        scope.kinds.add(kind)
        block_id = self._defer_count
        self._defer_count += 1
        self.emit("PUSH_DEFER", (block_id, scope.id, kind), line=stmt.loc.line)
        self.deferred.append((block_id, stmt.body, list(self.scopes), stmt.loc.line))

    def let(self, stmt: irl.SLet) -> None:
        if stmt.else_block is not None:
            raise BytecodeUnsupportedError("let-else", where=self._where(stmt))
        if stmt.value is None:
            raise BytecodeUnsupportedError(
                "a `let` without a value", where=self._where(stmt)
            )
        self.expr(stmt.value)
        if stmt.ty is not None:
            self.reject_wide(stmt.ty.text, self._where(stmt))
            self.coerce_to(stmt.ty.text, stmt.loc.line)
        pattern = stmt.pattern
        if isinstance(pattern, irl.PWild):
            self.emit("POP")
            return
        if not isinstance(pattern, irl.PIdent):
            raise BytecodeUnsupportedError(
                f"pattern {type(pattern).__name__} in `let`",
                where=self._where(stmt),
            )
        slot, boxed = self._declare(pattern.name, mutable=bool(stmt.mutable))
        if stmt.ty is not None:
            self.record_type(pattern.name, stmt.ty.text)
        if boxed:
            # A closure shares this variable, so the slot holds a cell from the
            # start: boxing later would leave already-built closures pointing at
            # the old, unshared value.
            self.emit("MAKE_CELL", line=stmt.loc.line)
        self.emit("STORE_SLOT", slot)
        self.emit("POP")

    # -- expressions -------------------------------------------------------

    def expr(self, expr: irl.Expr) -> None:
        self.reject_type(expr)
        kind = type(expr)
        if kind is irl.EInt:
            self.int_literal(expr)
            return
        if kind is irl.EBool:
            self.emit("LOAD_CONST", bool(expr.value), line=expr.loc.line)
            return
        if kind is irl.EStr:
            self.emit("LOAD_CONST", expr.value, line=expr.loc.line)
            return
        if kind is irl.EFloat:
            self.emit("LOAD_CONST", float(expr.value), line=expr.loc.line)
            return
        if kind is irl.EChar:
            self.emit("LOAD_CHAR", ord(str(expr.value)), line=expr.loc.line)
            return
        if kind is irl.ECast:
            self.cast_expr(expr)
            return
        if kind is irl.EVar:
            self.var(expr)
            return
        if kind is irl.EPath:
            self.path(expr)
            return
        if kind is irl.EUnary:
            self.unary(expr)
            return
        if kind is irl.EBinary:
            self.binary(expr)
            return
        if kind is irl.EAssign:
            self.assign(expr)
            return
        if kind is irl.ECall:
            self.call(expr)
            return
        if kind is irl.EMethod:
            self.method_call(expr)
            return
        if kind is irl.EClosure:
            self.closure(expr)
            return
        if kind is irl.EField:
            self.expr(expr.receiver)
            self.emit("GET_FIELD", expr.name, line=expr.loc.line)
            return
        if kind is irl.EIf:
            self.if_expr(expr)
            return
        if kind is irl.EBlock:
            self.block(expr.body, want_value=True)
            return
        if kind is irl.EReturn:
            self.return_expr(expr)
            return
        if kind is irl.EBreak:
            self.break_expr(expr)
            return
        if kind is irl.EContinue:
            self.continue_expr(expr)
            return
        if kind is irl.EWhile:
            self.while_expr(expr)
            return
        if kind is irl.ELoop:
            self.loop_expr(expr)
            return
        if kind is irl.EFor:
            self.for_expr(expr)
            return
        if kind is irl.ETryOp:
            self.try_op(expr)
            return
        if kind is irl.EYield:
            self.yield_expr(expr)
            return
        if kind is irl.EYieldFrom:
            self.yield_from(expr)
            return
        if kind is irl.ESome:
            self.expr(expr.value)
            self.emit("ALLOC_ENUM", ("Option", "Some", 1), line=expr.loc.line)
            return
        if kind is irl.ENone:
            self.emit("ALLOC_ENUM", ("Option", "None", 0), line=expr.loc.line)
            return
        if kind is irl.EOk:
            self.expr(expr.value)
            self.emit("ALLOC_ENUM", ("Result", "Ok", 1), line=expr.loc.line)
            return
        if kind is irl.EErr:
            self.expr(expr.value)
            self.emit("ALLOC_ENUM", ("Result", "Err", 1), line=expr.loc.line)
            return
        if kind is irl.EMatch:
            self.match_expr(expr)
            return
        if kind is irl.EIndex:
            self.index_expr(expr)
            return
        if kind is irl.EArray:
            # `vec![a, b, c]` and `[a, b, c]` are the same node; the reference
            # lane makes both a list, so both become a vector here.
            for elem in expr.elems:
                self.expr(elem)
            self.emit(
                "ALLOC_VEC", (len(expr.elems), self._elem_name(expr.ty)),
                line=expr.loc.line,
            )
            return
        if kind is irl.EStructInit:
            self.struct_init(expr)
            return
        if kind is irl.EMacro:
            self.macro_call(expr)
            return
        what = _UNSUPPORTED_EXPR.get(kind)
        if what is None:
            what = f"expression {kind.__name__}"
        raise BytecodeUnsupportedError(what, where=self._where(expr))

    def reject_type(self, expr: irl.Expr) -> None:
        """Refuse a value type the backend does not model.

        The check sits in ``expr`` rather than at each literal because a type
        usually enters through a *parameter* and reaches the code as a plain
        ``EVar``: ``fn f(a: i8) -> i8 { a }`` has no literal at all.

        Since phase 14 the numeric types are modelled: `i8`..`u32` wrap at the
        points the reference lane truncates (a narrow declaration, a narrow
        arithmetic result, a narrow return, a cast), `f32` rounds after every
        operation, `char` is a code point that only casts and compares.  What is
        still refused is a width above 64 bits, which no lane here truncates.
        """
        ty = expr.ty
        if ty is None:
            return
        bits = getattr(ty, "bits", None)
        if bits is not None and bits > 64:
            raise BytecodeUnsupportedError(
                f"wide integer `{ty.int_spelling}`", where=self._where(expr)
            )

    def int_literal(self, expr: irl.EInt) -> None:
        # `i64`/`usize`/`isize` stay arbitrary precision in the reference lane,
        # so a wide integer needs no truncation here; the narrow spellings were
        # already refused by :meth:`reject_type` before dispatch.
        self.emit("LOAD_CONST", int(expr.value), line=expr.loc.line)

    def host_call(self, expr: irl.ECall, name: str, args: list[Any]) -> None:
        """Lower a call to a reserved host name (``__time_now_ms`` ...).

        The reserved names are the host seam, not user functions: the call
        becomes ``CALL_HOST`` and the callable is looked up in the VM's table at
        run time, which is what lets a test swap the clock out.  The arity comes
        from ``backends/errors.HOST_CALL_ARITIES`` — the table both lanes read —
        so a malformed call is the same ``E003`` here as on the reference lane.
        """
        if name not in SUPPORTED_HOSTS:
            # The seam exists, this phase does not wire it: say which, by name.
            raise BytecodeUnsupportedError(
                f"host call {name!r}", where=self._where(expr)
            )
        check_host_call_arity(name, args, line=expr.loc.line, col=expr.loc.col)
        for arg in args:
            self.expr(arg)
        self.emit("CALL_HOST", (name, len(args)), line=expr.loc.line)

    def var(self, expr: irl.EVar) -> None:
        binding = self._lookup(expr.name)
        if binding is not None:
            slot, _mutable, boxed = binding
            self.emit("LOAD_SLOT", slot, line=expr.loc.line)
            if boxed:
                self.emit("DEREF", line=expr.loc.line)
            return
        upvalue = self.upvalue_of.get(expr.name)
        if upvalue is not None:
            index, by_ref, _mutable = upvalue
            self.emit("LOAD_UPVALUE", index, line=expr.loc.line)
            if by_ref:
                self.emit("DEREF", line=expr.loc.line)
            return
        if expr.name in SUPPORTED_HOSTS:
            # `let f = __time_now_ms; f()` — the reference lane allows a bare
            # host name as a value; here it travels as a HostFn.
            self.emit("LOAD_HOST", expr.name, line=expr.loc.line)
            return
        if expr.name in HOST_CALL_ARITIES:
            raise BytecodeUnsupportedError(
                f"host call {expr.name!r}", where=self._where(expr)
            )
        if expr.name in self.program.functions:
            # `apply(inc, 4)` / `let g = inc;` — a named function used as a value
            # is a closure with no captures, same as the reference lane.
            self.emit("MAKE_CLOSURE", (expr.name, ()), line=expr.loc.line)
            return
        raise BytecodeUnsupportedError(
            f"unbound name {expr.name!r}", where=self._where(expr)
        )

    def path(self, expr: irl.EPath) -> None:
        segments = list(expr.segments)
        if len(segments) == 2 and segments[0] in self.program.enums:
            variant = segments[1]
            arity = self.program.enums[segments[0]].get(variant)
            if arity is None:
                raise BytecodeUnsupportedError(
                    f"unknown variant {variant!r} of {segments[0]}",
                    where=self._where(expr),
                )
            if arity != 0:
                raise BytecodeUnsupportedError(
                    f"{segments[0]}::{variant} needs {arity} payload value(s)",
                    where=self._where(expr),
                )
            self.emit(
                "ALLOC_ENUM", (segments[0], variant, 0), line=expr.loc.line
            )
            return
        if len(segments) == 1 and segments[0] in self.program.functions:
            # `let g = inc;` — a named function as a value is a closure with no
            # captures, same as the reference lane.
            self.emit("MAKE_CLOSURE", (segments[0], ()), line=expr.loc.line)
            return
        raise BytecodeUnsupportedError(
            f"path {'::'.join(segments)}", where=self._where(expr)
        )

    def unary(self, expr: irl.EUnary) -> None:
        self.expr(expr.operand)
        if expr.op == "-":
            self.emit("NEG", line=expr.loc.line)
            return
        if expr.op == "!":
            self.emit("NOT", line=expr.loc.line)
            return
        raise BytecodeUnsupportedError(
            f"unary operator {expr.op!r}", where=self._where(expr)
        )

    def cast_expr(self, expr: irl.ECast) -> None:
        """`x as T`, measured against the reference lane.

        `as i8` truncates (`300 as i8` from a *variable* is `44`), but the same
        literal raises `OverflowError` there — so a literal that does not fit is
        the one case this reports instead of truncating.  `as f32` rounds,
        `as f64` widens, `as i64` on a float truncates toward zero
        (`3.9 as i64` is `3`, `-3.9` would be `-3`), and `as char` takes a code
        point (`66 as char` is `B`).
        """
        target = (getattr(expr.target, "text", "") or "").split("<", 1)[0].strip()
        self.expr(expr.expr)
        if target == "f32":
            self.emit("INT_TO_FLOAT", 32, line=expr.loc.line)
            return
        if target == "f64":
            self.emit("INT_TO_FLOAT", 64, line=expr.loc.line)
            return
        if target == "char":
            self.emit("TO_CHAR", line=expr.loc.line)
            return
        if target in _WIDE_SPELLINGS:
            raise BytecodeUnsupportedError(
                f"cast to `{target}`", where=self._where(expr)
            )
        if target == "bool":
            self.emit("TO_BOOL", line=expr.loc.line)
            return
        width = _INT_WIDTHS.get(target)
        if width is None:
            raise BytecodeUnsupportedError(
                f"cast to `{target}`", where=self._where(expr)
            )
        bits, signed = width
        if isinstance(expr.expr, irl.EInt) and bits != 64:
            low, high = _INT_RANGES[target]
            value = int(expr.expr.value)
            if not low <= value <= high:
                self.emit("CAST_OVERFLOW", (value, target, low, high), line=expr.loc.line)
                return
        self.emit("TO_INT", (bits, signed), line=expr.loc.line)

    def binary(self, expr: irl.EBinary) -> None:
        opname = expr.op
        if opname in {"&&", "||"}:
            self.logical(expr, opname)
            return
        if opname not in _BINOPS:
            raise BytecodeUnsupportedError(
                f"binary operator {opname!r}", where=self._where(expr)
            )
        left = self.number_type(expr.left)
        right = self.number_type(expr.right)
        left_char = left is not None and left[0] == "char"
        right_char = right is not None and right[0] == "char"
        if left_char or right_char:
            # The reference keeps a `char` as a Python one-character string, so
            # `'a' + 1` is a TypeError there and `'z' < 100` another one: this
            # lane refuses both by name rather than inventing an answer.  An
            # *equality* check against a number is false there and false here
            # (`'a' == 97`), and two chars compare by code point, so those stay.
            if opname not in _COMPARE_OPS:
                raise BytecodeUnsupportedError(
                    f"arithmetic on a char ({opname})", where=self._where(expr)
                )
            if opname in {"<", ">", "<=", ">="} and not (left_char and right_char):
                raise BytecodeUnsupportedError(
                    f"comparison of a char with a number ({opname})",
                    where=self._where(expr),
                )
        self.expr(expr.left)
        self.expr(expr.right)
        self.emit("BIN", opname, line=expr.loc.line)
        self.coerce_result(expr, expr.loc.line)

    def logical(self, expr: irl.EBinary, opname: str) -> None:
        """``&&`` / ``||`` short-circuit, as the reference lane does."""
        self.expr(expr.left)
        self.emit("DUP", line=expr.loc.line)
        jump = self.emit(
            "JUMP_IF_FALSE" if opname == "&&" else "JUMP_IF_TRUE", None,
            line=expr.loc.line,
        )
        self.emit("POP")
        self.expr(expr.right)
        self.patch(jump, len(self.code))

    def assign(self, expr: irl.EAssign) -> None:
        if not isinstance(expr.target, irl.EVar):
            raise BytecodeUnsupportedError(
                "assignment to anything but a local", where=self._where(expr)
            )
        name = expr.target.name
        binding = self._lookup(name)
        if binding is not None:
            slot, mutable, boxed = binding
            if not mutable:
                # The reference lane refuses this with E003; answering the same
                # way keeps "the VM ran it" from meaning the language accepts it.
                raise BytecodeCompileError(
                    f"cannot assign to immutable binding `{name}`; "
                    "declare it with `let mut`"
                )
            self.expr(expr.value)
            self.coerce_to(self.declared_type(name), expr.loc.line)
            self.emit(
                "STORE_SLOT_BOXED" if boxed else "STORE_SLOT",
                slot,
                line=expr.loc.line,
            )
            return
        upvalue = self.upvalue_of.get(name)
        if upvalue is not None:
            index, by_ref, mutable = upvalue
            if not by_ref:
                raise BytecodeCompileError(
                    f"cannot assign to `{name}` inside a `move` closure: "
                    "the capture is a copy"
                )
            if not mutable:
                raise BytecodeCompileError(
                    f"cannot assign to immutable binding `{name}`; "
                    "declare it with `let mut`"
                )
            self.expr(expr.value)
            self.emit("STORE_UPVALUE", index, line=expr.loc.line)
            return
        raise BytecodeUnsupportedError(
            f"assignment to unbound name {name!r}", where=self._where(expr)
        )

    def return_expr(self, expr: irl.EReturn) -> None:
        if self.in_defer:
            # The reference lane answers this with a SyntaxWarning and keeps
            # going; refusing is the honest half: the trampoline would have to
            # unwind a queue it is in the middle of.
            raise BytecodeUnsupportedError(
                "a `return` inside `defer`", where=self._where(expr)
            )
        if expr.value is None:
            self.emit("LOAD_CONST", None, line=expr.loc.line)
        else:
            self.expr(expr.value)
            self.coerce_to(self.ret, expr.loc.line)
        # The value is already on the stack: running the defers under it is what
        # makes `defer n = n + 1; return n` answer the *old* n, as the reference
        # lane does (measured: 0, not 255).
        self.emit("MARK_EXIT", None, line=expr.loc.line)
        self.run_defers_to(0, "auto", line=expr.loc.line)
        self.emit("RETURN", line=expr.loc.line)

    def break_expr(self, expr: irl.EBreak) -> None:
        if expr.label:
            raise BytecodeUnsupportedError(
                f"labelled break ({expr.label!r})", where=self._where(expr)
            )
        if expr.value is not None:
            raise BytecodeUnsupportedError(
                "`break` with a value", where=self._where(expr)
            )
        loop = self.loops[-1] if self.loops else None
        if loop is None:
            raise BytecodeCompileError(
                "`break` outside a loop"
            )
        self.run_defers_to(loop.scope_depth, "normal", line=expr.loc.line)
        loop.break_jumps.append(self.emit("JUMP", None, line=expr.loc.line))

    def continue_expr(self, expr: irl.EContinue) -> None:
        if expr.label:
            raise BytecodeUnsupportedError(
                f"labelled continue ({expr.label!r})", where=self._where(expr)
            )
        loop = self.loops[-1] if self.loops else None
        if loop is None:
            raise BytecodeCompileError("`continue` outside a loop")
        self.run_defers_to(loop.scope_depth, "normal", line=expr.loc.line)
        loop.continue_jumps.append(self.emit("JUMP", None, line=expr.loc.line))

    # -- loops -------------------------------------------------------------

    def while_expr(self, expr: irl.EWhile) -> None:
        if expr.label:
            raise BytecodeUnsupportedError(
                f"labelled loop ({expr.label!r})", where=self._where(expr)
            )
        head = len(self.code)
        self.expr(expr.cond)
        exit_jump = self.emit("JUMP_IF_FALSE", None, line=expr.loc.line)
        loop = _Loop()
        self.block(expr.body, want_value=False, loop=loop)
        for jump in loop.continue_jumps:
            self.patch(jump, head)  # `continue` re-tests the condition
        self.emit("JUMP", head, line=expr.loc.line)
        end = len(self.code)
        self.patch(exit_jump, end)
        for jump in loop.break_jumps:
            self.patch(jump, end)
        self.emit("LOAD_CONST", None, line=expr.loc.line)

    def loop_expr(self, expr: irl.ELoop) -> None:
        if expr.label:
            raise BytecodeUnsupportedError(
                f"labelled loop ({expr.label!r})", where=self._where(expr)
            )
        head = len(self.code)
        loop = _Loop()
        self.block(expr.body, want_value=False, loop=loop)
        for jump in loop.continue_jumps:
            self.patch(jump, head)
        self.emit("JUMP", head, line=expr.loc.line)
        end = len(self.code)
        for jump in loop.break_jumps:
            self.patch(jump, end)
        self.emit("LOAD_CONST", None, line=expr.loc.line)

    def for_expr(self, expr: irl.EFor) -> None:
        if expr.label:
            raise BytecodeUnsupportedError(
                f"labelled loop ({expr.label!r})", where=self._where(expr)
            )
        if not isinstance(expr.pattern, irl.PIdent):
            raise BytecodeUnsupportedError(
                f"pattern {type(expr.pattern).__name__} in `for`",
                where=self._where(expr),
            )
        if isinstance(expr.iter, irl.ERange):
            self.for_range(expr, expr.iter)
            return
        if _is_iterator_type(expr.iter.ty):
            self.for_generator(expr)
            return
        if _iter_kind(expr.iter):
            # `for x in d` and `for k in m` reuse the vector index loop; the
            # reference lane walks a map by keys, which `VEC_INDEX` answers.
            self.for_vec(expr)
            return
        raise BytecodeUnsupportedError(
            "a `for` over anything but an integer range, a generator, a vector, "
            "a deque or a map",
            where=self._where(expr),
        )

    def bind_loop_variable(self, name: str, *, source: int | None = None) -> Callable[[], None]:
        """A prelude that binds the loop variable inside the body scope.

        ``source`` names a slot to read (the range counter); without it the value
        is already on the stack (a generator element from ``OPT_SPLIT``).
        """

        def bind() -> None:
            if source is not None:
                self.emit("LOAD_SLOT", source)
            slot, boxed = self._declare(name, mutable=False)
            if boxed:
                self.emit("MAKE_CELL")
            self.emit("STORE_SLOT", slot)
            self.emit("POP")

        return bind

    def for_range(self, expr: irl.EFor, rng: irl.ERange) -> None:
        if rng.start is None or rng.end is None:
            raise BytecodeUnsupportedError(
                "an open-ended range", where=self._where(expr)
            )
        self.expr(rng.start)
        counter = self.temp_slot()
        self.emit("STORE_SLOT", counter, line=expr.loc.line)
        self.emit("POP")
        self.expr(rng.end)
        limit = self.temp_slot()
        self.emit("STORE_SLOT", limit, line=expr.loc.line)
        self.emit("POP")
        head = len(self.code)
        self.emit("LOAD_SLOT", counter)
        self.emit("LOAD_SLOT", limit)
        self.emit("BIN", "<=" if rng.inclusive else "<", line=expr.loc.line)
        exit_jump = self.emit("JUMP_IF_FALSE", None, line=expr.loc.line)
        loop = _Loop()
        self.block(
            expr.body,
            want_value=False,
            loop=loop,
            prelude=self.bind_loop_variable(expr.pattern.name, source=counter),
        )
        step = len(self.code)
        for jump in loop.continue_jumps:
            self.patch(jump, step)  # `continue` still advances the counter
        self.emit("LOAD_SLOT", counter)
        self.emit("LOAD_CONST", 1)
        self.emit("BIN", "+")
        self.emit("STORE_SLOT", counter)
        self.emit("POP")
        self.emit("JUMP", head, line=expr.loc.line)
        end = len(self.code)
        self.patch(exit_jump, end)
        for jump in loop.break_jumps:
            self.patch(jump, end)
        self.emit("LOAD_CONST", None, line=expr.loc.line)

    def for_generator(self, expr: irl.EFor) -> None:
        # The handle lives in a slot of its own: each iteration resumes *that*
        # generator, and a resume mutates it, so it cannot be an operand.
        self.expr(expr.iter)
        handle = self.temp_slot()
        self.emit("STORE_SLOT", handle, line=expr.loc.line)
        self.emit("POP")
        head = len(self.code)
        self.emit("LOAD_SLOT", handle)
        self.emit("GEN_RESUME", line=expr.loc.line)
        exit_jump = self.emit("OPT_SPLIT", None, line=expr.loc.line)
        loop = _Loop()
        self.block(
            expr.body,
            want_value=False,
            loop=loop,
            prelude=self.bind_loop_variable(expr.pattern.name),
        )
        for jump in loop.continue_jumps:
            self.patch(jump, head)
        self.emit("JUMP", head, line=expr.loc.line)
        end = len(self.code)
        self.patch(exit_jump, end)
        for jump in loop.break_jumps:
            self.patch(jump, end)
        self.emit("LOAD_CONST", None, line=expr.loc.line)

    # -- error propagation and suspension ----------------------------------

    def try_op(self, expr: irl.ETryOp) -> None:
        """``x?``: hand the error value to the caller after the error exits.

        The Result stays on the stack while the duplicate is tested, so the
        error path has exactly the value the function has to return.
        """
        # The IR types a call to `?` as `?`/unknown, so the declared return type
        # of the enclosing function is the reliable signal; `?` on an `Option`
        # is refused rather than half-given.
        if not self.ret.replace(" ", "").startswith("Result"):
            raise BytecodeUnsupportedError(
                "the `?` operator in a function that does not return a `Result`",
                where=self._where(expr),
            )
        self.expr(expr.expr)
        self.emit("DUP", line=expr.loc.line)
        to_err = self.emit("RESULT_SPLIT", None, line=expr.loc.line)
        to_ok = self.emit("JUMP", None, line=expr.loc.line)
        self.patch(to_err, len(self.code))
        self.emit("MARK_EXIT", None, line=expr.loc.line)
        self.run_defers_to(0, "auto", line=expr.loc.line)
        self.emit("RETURN", line=expr.loc.line)
        self.patch(to_ok, len(self.code))

    def require_generator(self, expr: irl.Expr, what: str) -> None:
        if not self.is_generator:
            raise BytecodeUnsupportedError(
                f"{what} in a function not declared `Iterator<T>`",
                where=self._where(expr),
            )

    def yield_expr(self, expr: irl.EYield) -> None:
        self.require_generator(expr, "`yield`")
        if expr.value is None:
            self.emit("LOAD_CONST", None, line=expr.loc.line)
        else:
            self.expr(expr.value)
        self.emit("YIELD", None, line=expr.loc.line)

    def yield_from(self, expr: irl.EYieldFrom) -> None:
        self.require_generator(expr, "`yield from`")
        self.expr(expr.value)
        self.emit("YIELD_FROM", None, line=expr.loc.line)

    # -- calls -------------------------------------------------------------

    def call(self, expr: irl.ECall) -> None:
        callee = expr.callee
        args = list(expr.args)
        if isinstance(callee, irl.EPath):
            segments = list(callee.segments)
            if segments in (["VecDeque", "new"], ["HashMap", "new"]):
                if args:
                    raise BytecodeUnsupportedError(
                        f"`{'::'.join(segments)}` with arguments",
                        where=self._where(expr),
                    )
                if segments[0] == "VecDeque":
                    elem = (_generic_args(expr.ty) or [""])[0]
                    self.emit("ALLOC_DEQUE", elem, line=expr.loc.line)
                    return
                key, value = (_generic_args(expr.ty) + ["", ""])[:2]
                self.emit("ALLOC_MAP", (key, value), line=expr.loc.line)
                return
            if segments == ["Vec", "new"]:
                if args:
                    raise BytecodeUnsupportedError(
                        "`Vec::new` with arguments", where=self._where(expr)
                    )
                self.emit("ALLOC_VEC", (0, self._elem_name(expr.ty)), line=expr.loc.line)
                return
            if segments and segments[0] in {"Vec", "VecDeque", "HashMap", "HashSet"}:
                raise BytecodeUnsupportedError(
                    f"`{'::'.join(segments)}`", where=self._where(expr)
                )
            if len(segments) == 2 and segments[0] in self.program.enums:
                ty, variant = segments
                arity = self.program.enums[ty].get(variant)
                if arity is None:
                    raise BytecodeUnsupportedError(
                        f"unknown variant {variant!r} of {ty}",
                        where=self._where(expr),
                    )
                if arity != len(args):
                    raise BytecodeUnsupportedError(
                        f"{ty}::{variant} takes {arity} payload value(s), "
                        f"the call passes {len(args)}",
                        where=self._where(expr),
                    )
                for arg in args:
                    self.expr(arg)
                self.emit("ALLOC_ENUM", (ty, variant, arity), line=expr.loc.line)
                return
            raise BytecodeUnsupportedError(
                f"call through path {'::'.join(segments)}",
                where=self._where(expr),
            )
        if isinstance(callee, irl.EVar) and self._is_value(callee.name):
            # A local (or captured) holding a closure: the callee is a value.
            self.expr(callee)
            for arg in args:
                self.expr(arg)
            self.emit("CALL_VALUE", len(args), line=expr.loc.line)
            return
        if isinstance(callee, irl.EVar):
            name = callee.name
            if name in {"print", "println"}:
                # The reference formats `print` arguments: placeholders, width
                # specs, named holes.  A single bare value is the part this
                # backend reproduces exactly; anything else is refused instead
                # of printed wrong.
                if len(args) != 1:
                    raise BytecodeUnsupportedError(
                        f"`{name}` with {len(args)} arguments (formatting)",
                        where=self._where(expr),
                    )
                self.expr(args[0])
                self.emit("CALL", (name, 1), line=expr.loc.line)
                return
            if name == "len":
                if len(args) != 1:
                    raise BytecodeUnsupportedError(
                        "`len` with more than one argument", where=self._where(expr)
                    )
                self.expr(args[0])
                self.emit("CALL", (name, 1), line=expr.loc.line)
                return
            if name in HOST_CALL_ARITIES or name in SUPPORTED_HOSTS:
                self.host_call(expr, name, args)
                return
            if name in self.program.functions:
                for arg in args:
                    self.expr(arg)
                self.emit("CALL", (name, len(args)), line=expr.loc.line)
                return
            raise BytecodeUnsupportedError(
                f"call to {name!r}", where=self._where(expr)
            )
        if isinstance(
            callee, (irl.EField, irl.ECall, irl.EClosure, irl.EIf, irl.EBlock)
        ):
            # `(mk(1))(2)`, `b.factory()(3)`, `(|x| x)(4)`: the callee is an
            # expression producing a closure.
            self.expr(callee)
            for arg in args:
                self.expr(arg)
            self.emit("CALL_VALUE", len(args), line=expr.loc.line)
            return
        raise BytecodeUnsupportedError(
            f"call through {type(callee).__name__}", where=self._where(expr)
        )

    # -- format! -----------------------------------------------------------

    def macro_call(self, expr: irl.EMacro) -> None:
        """`format!` — a literal template filled left to right.

        Measured on the reference lane: every placeholder consumes the next
        argument in *template* order (a repeated `{0}` does not read the same
        slot twice), `{}` renders Display and `{:?}` renders Debug, and Display
        of a string has no quotes while Debug has them.  That subset is lowered
        here; a named/indexed field or any other spec is refused by name, and so
        is an argument count that does not match, because the reference answers
        those with an internal error or a Python `IndexError` rather than a
        diagnostic.
        """
        if expr.path != "format":
            raise BytecodeUnsupportedError(
                f"macro `{expr.path}!`", where=self._where(expr)
            )
        args = list(expr.args)
        if not args or not isinstance(args[0], irl.EStr):
            raise BytecodeUnsupportedError(
                "format! without a string literal template", where=self._where(expr)
            )
        parts = split_format(args[0].value, where=self._where(expr))
        values = args[1:]
        holes = sum(1 for kind, _text in parts if kind != "lit")
        if holes != len(values):
            raise BytecodeUnsupportedError(
                f"format! with {holes} placeholder(s) and {len(values)} argument(s)",
                where=self._where(expr),
            )
        pending = iter(values)
        line = expr.loc.line
        for kind, text in parts:
            if kind == "lit":
                self.emit("LOAD_CONST", text, line=line)
                continue
            self.expr(next(pending))
            if kind == "debug":
                self.emit("FMT_DEBUG", line=line)
        self.emit("CONCAT", len(parts), line=line)

    # -- vectors -----------------------------------------------------------

    def _elem_name(self, ty: Any) -> str:
        if ty is None:
            return ""
        args = getattr(ty, "args", ()) or ()
        return args[0].name or args[0].kind if args else ""

    def index_expr(self, expr: irl.EIndex) -> None:
        if not _is_vec_type(expr.receiver.ty) and _container_kind(
            expr.receiver.ty
        ) != "deque":
            # A map is indexed by key through `get`, not by position; the
            # reference lane does not offer `m[0]` either.
            raise BytecodeUnsupportedError(
                "index expression", where=self._where(expr)
            )
        self.expr(expr.receiver)
        self.expr(expr.index)
        self.emit("VEC_INDEX", line=expr.loc.line)

    def vec_method(self, expr: irl.EMethod) -> None:
        """`v.push(x)`, `v.pop()`, `v.len()` ...

        The receiver goes first, then the arguments, matching the stack order the
        handlers pop: `_vec_push` pops the value and then the vector.
        """
        arity = VEC_METHODS.get(expr.method)
        if arity is None:
            raise BytecodeUnsupportedError(
                f"`{expr.method}` on a vector", where=self._where(expr)
            )
        if len(expr.args) != arity:
            raise BytecodeUnsupportedError(
                f"`{expr.method}` with {len(expr.args)} argument(s) on a vector",
                where=self._where(expr),
            )
        self.expr(expr.receiver)
        for arg in expr.args:
            self.expr(arg)
        self.emit(_VEC_OPS[expr.method], line=expr.loc.line)

    def container_method(
        self,
        expr: irl.EMethod,
        owner: str,
        table: dict[str, int],
        ops: dict[str, str],
    ) -> None:
        """`d.push_back(x)`, `m.insert(k, v)` — one shape for both containers.

        The receiver is pushed first and the arguments after it, the order the
        handlers pop in (`_hash_insert` pops the value, then the key, then the
        map).  A name outside the table is refused with the container's own
        spelling so the message says which type was asked for.
        """
        arity = table.get(expr.method)
        if arity is None:
            raise BytecodeUnsupportedError(
                f"`{expr.method}` on {owner}", where=self._where(expr)
            )
        if len(expr.args) != arity:
            raise BytecodeUnsupportedError(
                f"`{expr.method}` with {len(expr.args)} argument(s) on {owner}",
                where=self._where(expr),
            )
        self.expr(expr.receiver)
        for arg in expr.args:
            self.expr(arg)
        self.emit(ops[expr.method], line=expr.loc.line)

    def for_vec(self, expr: irl.EFor) -> None:
        """`for x in v`: an index loop over a vector held in a slot.

        The vector is read once into a slot so the body cannot re-evaluate it,
        and the counter is a slot of its own for the same reason as `for_range`.
        """
        self.expr(expr.iter)
        target = self.temp_slot()
        self.emit("STORE_SLOT", target, line=expr.loc.line)
        self.emit("POP")
        counter = self.temp_slot()
        self.emit("LOAD_CONST", 0, line=expr.loc.line)
        self.emit("STORE_SLOT", counter)
        self.emit("POP")
        head = len(self.code)
        self.emit("LOAD_SLOT", counter)
        self.emit("LOAD_SLOT", target)
        self.emit("VEC_LEN", line=expr.loc.line)
        self.emit("BIN", "<", line=expr.loc.line)
        exit_jump = self.emit("JUMP_IF_FALSE", None, line=expr.loc.line)
        loop = _Loop()

        def prelude() -> None:
            self.emit("LOAD_SLOT", target)
            self.emit("LOAD_SLOT", counter)
            self.emit("VEC_INDEX")
            slot, boxed = self._declare(expr.pattern.name, mutable=False)
            if boxed:
                self.emit("MAKE_CELL")
            self.emit("STORE_SLOT", slot)
            self.emit("POP")

        self.block(expr.body, want_value=False, loop=loop, prelude=prelude)
        step = len(self.code)
        for jump in loop.continue_jumps:
            self.patch(jump, step)
        self.emit("LOAD_SLOT", counter)
        self.emit("LOAD_CONST", 1)
        self.emit("BIN", "+")
        self.emit("STORE_SLOT", counter)
        self.emit("POP")
        self.emit("JUMP", head, line=expr.loc.line)
        end = len(self.code)
        self.patch(exit_jump, end)
        for jump in loop.break_jumps:
            self.patch(jump, end)
        self.emit("LOAD_CONST", None, line=expr.loc.line)

    def method_call(self, expr: irl.EMethod) -> None:
        """Generator protocol, then a struct field holding a closure.

        A real method (``v.push(x)``) needs a receiver type this backend does not
        model, so it keeps the clean refusal.  A field is recognised by the
        receiver's declared struct type.
        """
        receiver_ty = self.receiver_ty(expr)
        owner = receiver_ty.name if receiver_ty is not None else ""
        if _is_iterator_type(receiver_ty):
            if expr.method == "resume" and not expr.args:
                self.expr(expr.receiver)
                self.emit("GEN_RESUME", line=expr.loc.line)
                return
            if expr.method == "send" and len(expr.args) == 1:
                self.expr(expr.receiver)
                self.expr(expr.args[0])
                self.emit("GEN_SEND", line=expr.loc.line)
                return
            raise BytecodeUnsupportedError(
                f"`{expr.method}` on a generator", where=self._where(expr)
            )
        if _is_vec_type(receiver_ty):
            self.vec_method(expr)
            return
        container = _container_kind(receiver_ty)
        if container == "deque":
            self.container_method(expr, "a VecDeque", DEQUE_METHODS, _DEQUE_OPS)
            return
        if container == "map":
            self.container_method(expr, "a HashMap", MAP_METHODS, _MAP_OPS)
            return
        wrapper = _option_kind(receiver_ty)
        if wrapper == "option":
            self.container_method(expr, "an Option", OPTION_METHODS, _OPT_OPS)
            return
        if wrapper == "result":
            self.container_method(expr, "a Result", RESULT_METHODS, _RES_OPS)
            return
        fields = self.program.structs.get(owner) if owner else None
        if fields is not None and expr.method in fields:
            self.expr(expr.receiver)
            self.emit("GET_FIELD", expr.method, line=expr.loc.line)
            for arg in expr.args:
                self.expr(arg)
            self.emit("CALL_VALUE", len(expr.args), line=expr.loc.line)
            return
        raise BytecodeUnsupportedError("method call", where=self._where(expr))

    def _is_value(self, name: str) -> bool:
        """True when ``name`` is a local or a captured variable, not a function."""
        return self._lookup(name) is not None or name in self.upvalue_of

    def closure(self, expr: irl.EClosure) -> None:
        """Build a function value and push its captures in spec order."""
        params = _closure_params(expr)
        bound = {name for name, _mut in params}
        self._closure_count += 1
        child_name = f"{self.name}$cl{self._closure_count}"
        specs: list[UpvalueSpec] = []
        mutable: dict[str, bool] = {}
        pushes: list[tuple[str, Any]] = []
        for name in sorted(free_names(expr.body, bound)):
            source = self._lookup(name)
            if source is not None:
                slot, source_mutable, boxed = source
                by_ref = not expr.move
                if by_ref and not boxed:
                    # The analysis pass boxes every by-reference capture; a miss
                    # here is a bug in this module, not in the program.
                    raise BytecodeCompileError(
                        f"internal: `{name}` captured by reference but not boxed"
                    )
                specs.append(UpvalueSpec(False, slot, by_ref, name))
                mutable[name] = source_mutable
                if by_ref:
                    pushes.append(("LOAD_SLOT", slot))
                else:
                    pushes.append(("LOAD_SLOT", slot))
                    if boxed:
                        pushes.append(("DEREF", None))
                continue
            upvalue = self.upvalue_of.get(name)
            if upvalue is not None:
                index, outer_by_ref, outer_mutable = upvalue
                by_ref = outer_by_ref and not expr.move
                specs.append(UpvalueSpec(True, index, by_ref, name))
                mutable[name] = outer_mutable
                pushes.append(("LOAD_UPVALUE", index))
                if outer_by_ref and not by_ref:
                    pushes.append(("DEREF", None))
                continue
            if (
                name in _BUILTINS
                or name in self.program.functions
                or name in HOST_CALL_ARITIES
                or name in SUPPORTED_HOSTS
            ):
                # A builtin, a module-level function or a reserved host name is
                # reached by name, not captured: the VM resolves it at the call
                # site (and refuses a host name this phase does not wire).
                continue
            raise BytecodeUnsupportedError(
                f"unbound name {name!r} in a closure", where=self._where(expr)
            )

        child = _FnLowerer(
            self.program,
            name=child_name,
            params=params,
            body=expr.body,
            ret=expr.ret.text if expr.ret is not None else "",
            captures=specs,
            capture_mutable=mutable,
        )
        self.program.functions[child_name] = child.lower()

        for opname, arg in pushes:
            self.emit(opname, arg, line=expr.loc.line)
        self.emit(
            "MAKE_CLOSURE",
            (child_name, tuple(specs)),
            line=expr.loc.line,
        )

    # -- match -------------------------------------------------------------

    #: Variants whose payload slot lives in ``Option`` / ``Result``; a pattern
    #: names them without the enum, so the test supplies it.
    _BASE_VARIANT = {"Some": "Option", "None": "Option", "Ok": "Result", "Err": "Result"}

    _PAT_REFUSED: dict[type, str] = {
        irl.PTuple: "tuple pattern",
        irl.PSlice: "slice pattern",
        irl.PRange: "range pattern",
        irl.PBind: "binding pattern `x @ pat`",
        irl.PRef: "reference pattern `&pat`",
        irl.PBox: "box pattern",
        irl.PMacro: "macro pattern",
    }

    def match_expr(self, expr: irl.EMatch) -> None:
        """``match`` lowers to one test chain; the scrutinee is read once.

        The reference lane evaluates the scrutinee into a temporary and tests it
        arm by arm, a non-matching fall-through yielding unit — measured, and
        what ``test_match_fallthrough_is_unit`` pins.
        """
        if not expr.arms:
            raise BytecodeUnsupportedError(
                "an armless `match`", where=self._where(expr)
            )
        self.expr(expr.scrutinee)
        slot = self.temp_slot()
        self.emit("STORE_SLOT", slot, line=expr.loc.line)
        self.emit("POP")
        ends: list[int] = []
        for arm in expr.arms:
            self.push_scope()
            tests: list[int] = []
            binds: list[tuple[str, Callable[[], None]]] = []

            def load(slot: int = slot) -> None:
                self.emit("LOAD_SLOT", slot)

            self.pattern_tests(arm.pattern, load, tests, binds)
            for name, load_value in binds:
                load_value()
                self.store_new(name)
            if arm.guard is not None:
                self.expr(arm.guard)
                tests.append(self.emit("JUMP_IF_FALSE", None, line=arm.guard.loc.line))
            self.branch_value(arm.body)
            self.scope_exit()
            self.pop_scope()
            ends.append(self.emit("JUMP", None))
            next_arm = len(self.code)
            for index in tests:
                self.patch(index, next_arm)
        # No arm matched: the reference lane leaves the temporary at None, so a
        # non-exhaustive `match` is unit, not a runtime error.
        self.emit("LOAD_CONST", None, line=expr.loc.line)
        end = len(self.code)
        for index in ends:
            self.patch(index, end)

    def store_new(self, name: str) -> None:
        """Bind a value already on the stack to a fresh immutable slot."""
        slot, boxed = self._declare(name, mutable=False)
        if boxed:
            # A closure in the arm shares this name, so box it now.
            self.emit("MAKE_CELL")
        self.emit("STORE_SLOT", slot)
        self.emit("POP")

    def pattern_tests(
        self,
        pattern: irl.Pat,
        load: Callable[[], None],
        tests: list[int],
        binds: list[tuple[str, Callable[[], None]]],
    ) -> None:
        """Emit the tests one pattern needs; collect its bindings.

        Every test loads the value it inspects from the scrutinee slot instead of
        keeping a copy on the operand stack, so whichever test fails, the stack is
        already balanced when the arm falls through.  Bindings are emitted by the
        caller after all tests passed, which is also when the reference lane runs
        them.
        """
        kind = type(pattern)
        if kind in (irl.PWild, irl.PRest):
            return
        if kind is irl.PIdent:
            binds.append((pattern.name, load))
            return
        if kind is irl.PLit:
            load()
            self.expr(pattern.value)
            self.emit("BIN", "==")
            tests.append(self.emit("JUMP_IF_FALSE", None))
            return
        if kind is irl.PEnum:
            leaf = pattern.path.split("::")[-1]
            # A user variant carries its enum so two enums may reuse a name; the
            # baseline four are always Option / Result (the reference lane's rule
            # is the leaf alone).
            ty = self._BASE_VARIANT.get(leaf)
            if ty is None:
                head = pattern.path.split("::")[0]
                ty = head if head in self.program.enums else None
            load()
            self.emit("TEST_VARIANT", (ty, leaf))
            tests.append(self.emit("JUMP_IF_FALSE", None))
            for index, arg in enumerate(pattern.args):
                self.pattern_tests(
                    arg, self._payload_loader(load, index), tests, binds
                )
            return
        if kind is irl.PPath:
            load()
            # Tag only, as the reference lane does: `code.tag == 'Red'`.
            self.emit("TEST_VARIANT", (None, pattern.path.split("::")[-1]))
            tests.append(self.emit("JUMP_IF_FALSE", None))
            return
        if kind is irl.PStruct:
            ty = pattern.path.split("::")[-1]
            load()
            self.emit("TEST_STRUCT", ty)
            tests.append(self.emit("JUMP_IF_FALSE", None))
            for name, sub in pattern.fields:
                self.pattern_tests(sub, self._field_loader(load, name), tests, binds)
            return
        if kind is irl.POr:
            names = [
                name for alt in pattern.alts for name in _pattern_names(alt)
            ]
            if names:
                raise BytecodeUnsupportedError(
                    "an or-pattern that binds "
                    + ", ".join(sorted(set(names))),
                    where=self._where(pattern),
                )
            ok: list[int] = []
            for alt in pattern.alts[:-1]:
                alt_fails: list[int] = []
                self.pattern_tests(alt, load, alt_fails, binds)
                ok.append(self.emit("JUMP", None))
                here = len(self.code)
                for index in alt_fails:
                    self.patch(index, here)
            self.pattern_tests(pattern.alts[-1], load, tests, binds)
            end = len(self.code)
            for index in ok:
                self.patch(index, end)
            return
        refused = self._PAT_REFUSED.get(kind)
        if refused is None:
            refused = f"pattern {kind.__name__}"
        raise BytecodeUnsupportedError(refused, where=self._where(pattern))

    def _payload_loader(
        self, load: Callable[[], None], index: int
    ) -> Callable[[], None]:
        def inner() -> None:
            load()
            self.emit("GET_PAYLOAD", index)

        return inner

    def _field_loader(
        self, load: Callable[[], None], name: str
    ) -> Callable[[], None]:
        def inner() -> None:
            load()
            self.emit("GET_FIELD", name)

        return inner

    def struct_init(self, expr: irl.EStructInit) -> None:
        if expr.rest is not None:
            raise BytecodeUnsupportedError(
                "struct update syntax", where=self._where(expr)
            )
        names = [name for name, _value in expr.fields]
        declared = self.program.structs.get(expr.path)
        if declared is None:
            raise BytecodeUnsupportedError(
                f"struct {expr.path!r}", where=self._where(expr)
            )
        missing = [name for name in declared if name not in names]
        if missing:
            raise BytecodeUnsupportedError(
                f"a partial {expr.path} literal (missing {', '.join(missing)})",
                where=self._where(expr),
            )
        for name, value in expr.fields:
            del name
            self.expr(value)
        self.emit(
            "ALLOC_STRUCT", (expr.path, tuple(names)), line=expr.loc.line
        )

    def if_expr(self, expr: irl.EIf) -> None:
        self.expr(expr.cond)
        to_else = self.emit("JUMP_IF_FALSE", None, line=expr.loc.line)
        self.branch_value(expr.then)
        to_end = self.emit("JUMP", None, line=expr.loc.line)
        self.patch(to_else, len(self.code))
        if expr.els is None:
            self.emit("LOAD_CONST", None, line=expr.loc.line)
        else:
            self.branch_value(expr.els)
        self.patch(to_end, len(self.code))

    def branch_value(self, node: irl.Node) -> None:
        if isinstance(node, irl.EBlock):
            self.block(node.body, want_value=True)
            return
        if isinstance(node, irl.Block):
            self.block(node, want_value=True)
            return
        self.expr(node)

    # -- diagnostics -------------------------------------------------------

    def _where(self, node: irl.Node) -> str:
        loc = getattr(node, "loc", None)
        if loc is None or not loc.line:
            return f"fn {self.name}()"
        return f"{self.name}():{loc.line}:{loc.col}"
