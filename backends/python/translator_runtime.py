"""
Polyglot translator: Rust AST -> Python AST -> callable.

Pipeline:
    source -> Lexer -> Parser -> Program
    Program -> Translator -> Python ast.Module
    ast.Module -> compile() -> exec() -> namespace

Covers roadmap layer 3:

- literals, idents, paths
- unary, binary, assignment, compound assignment
- call, method call, field, index
- tuple, array, repeat array
- struct literal -> dataclass constructor call
- if expr -> IfExp / If statement
- match -> if/elif chain
- closure -> lambda
- range -> range() call
- cast -> runtime no-op
- macro: println!/print!/eprintln!/format!/vec! -> print/format/list
- let / return / break / continue
- fn -> FunctionDef / AsyncFunctionDef
- struct -> @dataclass ClassDef
- enum -> Enum ClassDef
- impl -> methods injected into the target ClassDef
- trait -> class with NotImplementedError stubs
- use / type alias -> skipped
- const / static -> module-level assignment

Assign / CompoundAssign are translated in statement position only.
In expression position they raise TranslateError (Rust semantics).
"""

from __future__ import annotations

import ast
import asyncio
import atexit
import builtins
import contextlib
import dataclasses
import heapq
import inspect
import itertools
import json
import math
import operator
import re
import struct
import sys
from collections.abc import Iterable
from functools import cmp_to_key, reduce
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import quote as _urllib_quote
from urllib.parse import unquote as _urllib_unquote

from backends.base import BackendBase
from backends.errors import (
    InvalidIntegerParseLiteralError,
    LiteralTypeError,
    TraitBoundError,
    TranslateError,
    check_host_call_arity,
    is_valid_i64_literal,
    literal_type_name,
    reject_pattern_macro,
    scalar_family_mismatch,
)
from backends.python.runtime import (
    HOST_TARGET_WIDTH,
    _gen_resume,
    _gen_send,
    _iflet_match,
    _iter_next,
    _UnionBase,
    btreemap_contains,
    btreemap_entry,
    btreemap_first_key_value,
    btreemap_get,
    btreemap_get_mut,
    btreemap_insert_with_prev,
    btreemap_is_empty,
    btreemap_iter,
    btreemap_keys,
    btreemap_len,
    btreemap_new,
    btreemap_pop_first,
    btreemap_range,
    btreemap_remove,
    btreemap_values,
    cast_i8,
    cast_i16,
    cast_i32,
    cast_i64,
    cast_i128,
    cast_isize,
    cast_u8,
    cast_u16,
    cast_u32,
    cast_u64,
    cast_u128,
    cast_usize,
    get_target_width,
    hashset_contains,
    hashset_get_mut,
    hashset_insert,
    hashset_is_empty,
    hashset_is_subset,
    hashset_iter,
    hashset_len,
    hashset_new,
    hashset_remove,
)
from backends.python.runtime import (
    _Option as _RuntimeOption,
)
from compiler.analysis.match_diagnostics import (
    missing_match_variants,
    warn_match_issues,
)
from compiler.analysis.monomorph import monomorphize
from compiler.analysis.struct_order import order_struct_declarations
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
    Expr,
    ExprStmt,
    Field,
    FnDecl,
    FnParam,
    For,
    GuardCond,
    GuardLet,
    Ident,
    IfExpr,
    IfLet,
    ImplBlock,
    ImportDecl,
    Index,
    Item,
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
    MethodRef,
    ModDecl,
    OptChain,
    OptionNone,
    OptionSome,
    Paren,
    PatBinding,
    PatBox,
    PatConst,
    PatEnum,
    Path,
    PatIdent,
    PatLiteral,
    PatMacro,
    PatOr,
    PatPath,
    PatRange,
    PatRef,
    PatRest,
    PatSlice,
    PatStruct,
    Pattern,
    PatTuple,
    PatWildcard,
    Program,
    Raise,
    Range,
    RepeatArray,
    ResultErr,
    ResultOk,
    Return,
    Stmt,
    StructDecl,
    StructLiteral,
    StructUpdate,
    TraitDecl,
    Try,
    TryBlock,
    TupleExpr,
    Type,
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
    UnitDecl,
    UseDecl,
    While,
    WhileLet,
    Yield,
    YieldFrom,
    is_i64_type,
    is_isize_type,
    is_usize_type,
)
from compiler.core.lexer import lex
from compiler.core.parser import parse
from runtime.feature_gates import validate_program_features

if TYPE_CHECKING:
    from api.source_map import SourceMap

_SAFE_BUILTINS = frozenset(
    {
        "abs",
        "all",
        "any",
        "bool",
        "dict",
        "enumerate",
        "filter",
        "float",
        "format",
        "frozenset",
        "int",
        "isinstance",
        "issubclass",
        "iter",
        "len",
        "list",
        "map",
        "max",
        "min",
        "next",
        "object",
        "print",
        "range",
        "repr",
        "reversed",
        "round",
        "set",
        "slice",
        "sorted",
        "str",
        "sum",
        "tuple",
        "type",
        "zip",
        "True",
        "False",
        "None",
        "Exception",
        "ValueError",
        "TypeError",
        "RuntimeError",
        "AssertionError",
        "IndexError",
        "KeyError",
        "StopIteration",
        "NotImplementedError",
        "ZeroDivisionError",
        "__build_class__",  # required for class definitions
    }
)


_FIXED_POINT = re.compile(r":\.(\d+)\}")


#: AST node names whose presence in a statement means running it has a
#: visible effect. A closure body that only names a dead expression can be
#: dropped; anything here cannot, and the lambda that would carry it cannot
#: hold statements either.
_EFFECT_NODES = frozenset(
    {
        "Assign",
        "CompoundAssign",
        "Call",
        "MethodCall",
        "MacroCall",
        "LetStmt",
        "ItemStmt",
        "Raise",
        "DeferStmt",
        "ErrDeferStmt",
        "Return",
        "Break",
        "Continue",
        "For",
        "While",
        "WhileLet",
        "Loop",
        "MatchExpr",
        "IfExpr",
        "IfLet",
        "Yield",
        "YieldFrom",
        "Await",
        "Try",
        "TryBlock",
        "GuardLet",
        "GuardCond",
    }
)
_SKIP_FIELDS = frozenset({"line", "col", "span", "source_lines", "symbols", "modules"})


def _has_effect(node: object) -> bool:
    """True when dropping this statement would change what the program does."""
    if node is None or isinstance(node, (str, bytes, int, float, bool)):
        return False
    if type(node).__name__ in _EFFECT_NODES:
        return True
    if isinstance(node, (list, tuple)):
        return any(_has_effect(item) for item in node)
    fields = getattr(node, "__dataclass_fields__", None)
    if not fields:
        return False
    return any(
        _has_effect(getattr(node, name)) for name in fields if name not in _SKIP_FIELDS
    )


def _fixed_point_specs(text: str) -> str:
    """Read ``:.N`` as N fractional digits, as the Rust lowering does.

    Python's ``str.format`` reads a bare ``.N`` as N significant digits, so
    ``"{:.2}".format(3.14159)`` is "3.1" while Rust prints "3.14".  Adding the
    ``f`` type keeps the two backends on the same number for a float.
    """
    return _FIXED_POINT.sub(lambda match: f":.{match.group(1)}f}}", text)


def _sandbox_builtins() -> dict:
    import builtins

    return {
        name: getattr(builtins, name)
        for name in _SAFE_BUILTINS
        if hasattr(builtins, name)
    }


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class TypeAssertionError(Exception):
    """Raised when `assert_type::<T>(expr)` finds a different compile-time type."""

    code = "E001"

    def __init__(
        self,
        source_type: str,
        expected_type: str,
        line: int,
        col: int,
        span: tuple[int, int] | None = None,
    ) -> None:
        self.source_type = source_type
        self.expected_type = expected_type
        self.line = line
        self.col = col
        self.span = span
        super().__init__(self.format())

    def format(self) -> str:
        at = f"at: line {self.line}, column {self.col}"
        if self.span is not None:
            at += f" (span {self.span[0]}..{self.span[1]})"
        return (
            f"error[{self.code}]: type assertion failed at line {self.line}, column {self.col}\n"
            f"  found:    {self.source_type}\n"
            f"  expected: {self.expected_type}\n"
            "  help: change the assertion, or make the expression produce the asserted type\n"
            "  note: `assert_type` is checked at compile time and produces no runtime value\n"
            f"  {at}"
        )

    def __str__(self) -> str:
        return self.format()


class _ConstEvalUnsupported(Exception):
    """Raised when a const body uses a construct the folder cannot read.

    The fold is an optimisation, not a requirement: a body with anything the
    evaluator does not know (a call to a non-const function, a field, a loop,
    a method) raises this, and the caller emits an ordinary call instead.
    """


_BINARY_FOLDERS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_,
    ast.BitXor: operator.xor,
    ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
}

_COMPARE_FOLDERS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def _eval_const_node(node: ast.expr, env: dict[str, object], fold_call=None) -> object:
    """Evaluate one already-lowered expression over literal values.

    The node is a Python AST built by this translator, which is why a `const
    fn` body folds with the same lowering the runtime would use: comparisons,
    integer division, shifts and short-circuit `&&` all go through one path.
    """
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        raise _ConstEvalUnsupported(node.id)
    if isinstance(node, ast.UnaryOp):
        value = _eval_const_node(node.operand, env, fold_call)
        if isinstance(node.op, ast.USub):
            return -value
        if isinstance(node.op, ast.UAdd):
            return +value
        if isinstance(node.op, ast.Not):
            return not value
        if isinstance(node.op, ast.Invert):
            return ~value
        raise _ConstEvalUnsupported("unary operator")
    if isinstance(node, ast.BinOp):
        folder = _BINARY_FOLDERS.get(type(node.op))
        if folder is None:
            raise _ConstEvalUnsupported("binary operator")
        left = _eval_const_node(node.left, env, fold_call)
        right = _eval_const_node(node.right, env, fold_call)
        try:
            return folder(left, right)
        except (TypeError, ZeroDivisionError, ValueError):
            raise _ConstEvalUnsupported("arithmetic that does not fold") from None
    if isinstance(node, ast.BoolOp):
        values = [_eval_const_node(v, env, fold_call) for v in node.values]
        if isinstance(node.op, ast.And):
            return all(values)
        return any(values)
    if isinstance(node, ast.Compare):
        left = _eval_const_node(node.left, env, fold_call)
        for op, comparator in zip(node.ops, node.comparators):
            folder = _COMPARE_FOLDERS.get(type(op))
            if folder is None:
                raise _ConstEvalUnsupported("comparison operator")
            right = _eval_const_node(comparator, env, fold_call)
            if not folder(left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.Call):
        if fold_call is None or not isinstance(node.func, ast.Name) or node.keywords:
            raise _ConstEvalUnsupported("a call")
        values = [_eval_const_node(a, env, fold_call) for a in node.args]
        return fold_call(node.func.id, values)
    if isinstance(node, ast.IfExp):
        branch = (
            node.body if _eval_const_node(node.test, env, fold_call) else node.orelse
        )
        return _eval_const_node(branch, env, fold_call)
    raise _ConstEvalUnsupported(type(node).__name__)


_COLLECTION_ANNOTATIONS = frozenset(
    {
        "Vec",
        "VecDeque",
        "LinkedList",
        "FrozenSet",
        "BitSet",
        "HashMap",
        "BTreeMap",
        "HashSet",
        "BTreeSet",
        "Option",
        "Result",
    }
)


class TypeErrorForBoundary(Exception):
    """Raised when an integer crosses a pointer-width boundary implicitly."""

    code = "E001"

    def __init__(
        self,
        source_type: str,
        expected_type: str,
        line: int,
        col: int,
        span: tuple[int, int] | None = None,
    ) -> None:
        self.source_type = source_type
        self.expected_type = expected_type
        self.line = line
        self.col = col
        self.span = span
        super().__init__(self.format())

    def format(self) -> str:
        at = f"at: line {self.line}, column {self.col}"
        if self.span is not None:
            at += f" (span {self.span[0]}..{self.span[1]})"
        return (
            f"error[{self.code}]: type mismatch at line {self.line}, column {self.col}\n"
            f"  found:    {self.source_type}\n"
            f"  expected: {self.expected_type}\n"
            f"  help: write `as {self.expected_type}` here\n"
            "  note: `as` may wrap or truncate the value; check the range first\n"
            f"  {at}"
        )

    def __str__(self) -> str:
        return self.format()


# ---------------------------------------------------------------------------
# Type mapping
# ---------------------------------------------------------------------------

TYPE_MAP: dict[str, str] = {
    "i8": "int",
    "i16": "int",
    "i32": "int",
    "i64": "int",
    "i128": "int",
    "isize": "int",
    "u8": "int",
    "u16": "int",
    "u32": "int",
    "u64": "int",
    "u128": "int",
    "usize": "int",
    "f32": "float",
    "f64": "float",
    "bool": "bool",
    "char": "str",
    "str": "str",
    "String": "str",
    "Vec": "list",
    "HashMap": "dict",
    "HashSet": "set",
    "Option": "object",
    "Result": "object",
}

# Bit width and signedness for Rust integer primitives. Pointer-width casts
# use the selected target width via the runtime helpers below.
_INT_TYPE_BITS: dict[str, tuple[int, bool]] = {
    "i8": (8, True),
    "i16": (16, True),
    "i32": (32, True),
    "i64": (64, True),
    "i128": (128, True),
    "u8": (8, False),
    "u16": (16, False),
    "u32": (32, False),
    "u64": (64, False),
    "u128": (128, False),
}

_FLOAT_TYPE_NAMES = frozenset({"f32", "f64"})
_PRIMITIVE_NUMERIC_TYPES = (
    frozenset(_INT_TYPE_BITS) | _FLOAT_TYPE_NAMES | {"usize", "isize"}
)

# Each compiled program gets a unique module name so consecutive compilations
# do not clobber one another in ``sys.modules``.
_MODULE_COUNTER = itertools.count(1)


# ---------------------------------------------------------------------------
# Macro mapping
# ---------------------------------------------------------------------------

MACRO_MAP: dict[str, str] = {
    "println": "print",
    "print": "print",
    "eprintln": "print",
    "eprint": "print",
    "format": "format",
    "vec": "list",
    "panic": "_panic",
    "assert": "_assert",
    "assert_eq": "_assert_eq",
    "assert_ne": "_assert_ne",
}


# ---------------------------------------------------------------------------
# Runtime helpers
# ---------------------------------------------------------------------------


RUNTIME_FAILURE_CODE = "E002"
"""Diagnostic code used for failures detected while the program runs.

The public code set stops at E008 and no runtime-specific code is reserved,
so runtime failures reuse E002 ("semantic proof or termination obligation"):
a guard that fails at run time means the proof the compiler assumed could not
be discharged.  Sharing the code keeps one diagnostic pipeline for callers.
"""


class RuntimeFailure(Exception):
    """A failure detected while a translated program runs.

    The object carries everything the CLI five-line format needs — a public
    diagnostic code, the source position, and a fix hint — so runtime failures
    are reported exactly like compile-time diagnostics instead of leaking the
    host language's exception names.
    """

    runtime_failure = True

    def __init__(
        self,
        message: str,
        *,
        line: int | None = None,
        col: int | None = None,
        code: str = RUNTIME_FAILURE_CODE,
        help_text: str = "fix the reported error and try again",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.line = line
        self.col = col
        self.help_text = help_text


def _debug_argument_positions(template: str) -> set[int]:
    """Return the positional argument indices a format string prints with `?`.

    Only the `{:?}` specifier asks for Rust's Debug form; `{}` stays Display.
    `{{` and `}}` are literal braces. An explicit index (`{0:?}`) pins the slot,
    otherwise placeholders consume arguments in order.
    """

    positions: set[int] = set()
    index = 0
    i = 0
    while i < len(template):
        char = template[i]
        if char == "{" and i + 1 < len(template) and template[i + 1] == "{":
            i += 2
            continue
        if char == "}" and i + 1 < len(template) and template[i + 1] == "}":
            i += 2
            continue
        if char == "}":
            raise TranslateError("invalid format string: unmatched `}`")
        if char != "{":
            i += 1
            continue
        closing = template.find("}", i + 1)
        if closing < 0:
            # An unclosed `{` must not send `i` back to 0: `find` returned -1
            # and the old `< -1` check let the loop restart forever.
            raise TranslateError("invalid format string: unmatched `{`")
        field = template[i + 1 : closing]
        slot = index
        spec = ""
        if ":" in field:
            head, spec = field.split(":", 1)
        else:
            head = field
        if head.isdigit():
            slot = int(head)
        if "?" in spec:
            positions.add(slot)
        index = slot + 1 if head.isdigit() else index + 1
        i = closing + 1
    return positions


def _strip_debug_specs(template: str) -> str:
    """Rewrite `{:?}` to `{}` once the argument is already Debug-formatted."""

    out: list[str] = []
    i = 0
    while i < len(template):
        char = template[i]
        if char == "{" and i + 1 < len(template) and template[i + 1] == "{":
            out.append("{{")
            i += 2
            continue
        if char == "}" and i + 1 < len(template) and template[i + 1] == "}":
            out.append("}}")
            i += 2
            continue
        if char != "{":
            out.append(char)
            i += 1
            continue
        closing = template.find("}", i + 1)
        if closing == -1:
            out.append(template[i:])
            break
        field = template[i + 1 : closing]
        if ":" in field:
            head, spec = field.split(":", 1)
            spec = spec.replace("?", "")
            out.append("{" + (head + ":" + spec if spec else head) + "}")
        else:
            out.append("{" + field + "}")
        i = closing + 1
    return "".join(out)


def _runtime_display(value):
    """Display form for values whose host spelling differs from Rust's."""

    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def _runtime_debug(value) -> str:
    """Rust's `{:?}` shape for values the language can build."""

    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # Python's repr spells nan/inf; Rust's `{:?}` spells NaN/inf.
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return repr(value)
    if isinstance(value, list):
        return "[" + ", ".join(_runtime_debug(item) for item in value) + "]"
    # The carriers print their payload through this function, not through
    # `repr`: `Some("HELLO")` is the language's shape, and `repr` answered
    # `Some('HELLO')` with the host's quotes around it.
    if isinstance(value, _Option):
        if not value.is_some():
            return "None"
        return "Some(" + _runtime_debug(value.unwrap()) + ")"
    if isinstance(value, _Result):
        name = "Ok" if value.is_ok() else "Err"
        return name + "(" + _runtime_debug(value._value) + ")"
    if isinstance(value, tuple):
        if value and isinstance(value[0], _PythonEnumVariant):
            name = value[0].name
            if len(value) == 1:
                return name
            return f"{name}(" + ", ".join(_runtime_debug(v) for v in value[1:]) + ")"
        if len(value) == 1:
            return "(" + _runtime_debug(value[0]) + ",)"
        return "(" + ", ".join(_runtime_debug(item) for item in value) + ")"
    # A written `impl Debug` supply the `{:?}` text: the Rust side forwards it
    # through a real `Debug` implementation, so the interpreter must not print
    # its own struct shape on top of the user's string.
    written_fmt = getattr(type(value), "__dict__", {}).get("to_debug")
    if callable(written_fmt):
        return value.to_debug()
    fields = getattr(type(value), "__dataclass_fields__", None)
    if fields:
        parts = ", ".join(
            f"{name}: {_runtime_debug(getattr(value, name))}" for name in fields
        )
        return f"{type(value).__name__} {{ {parts} }}"
    return repr(value)


def _runtime_panic(
    msg: str = "",
    *,
    line: int | None = None,
    col: int | None = None,
) -> None:
    raise RuntimeFailure(
        str(msg) or "panic called",
        line=line,
        col=col,
        help_text="remove the panic, or make the failing branch unreachable",
    )


def _runtime_catch_unwind(body):
    """`catch_unwind(|| expr)` on the Python backend.

    A language-level `panic` raises `RuntimeFailure`; recovering turns it into
    the `Err` arm of a result. Anything else is a host failure the program did
    not ask to handle, and is left to propagate.
    """

    try:
        return _Result.from_ok(body())
    except RuntimeFailure as panic:
        return _Result.from_err(str(panic))


def _runtime_drop(*values) -> None:
    """`drop(x)` on the Python backend.

    The checker has already proved the value is not used again. A value with a
    user destructor runs it now; the flag keeps `__del__` from running it a
    second time at frame exit. Values without one are left to the refcount.
    """

    for value in values:
        hook = getattr(value, "drop", None)
        if hook is None or getattr(value, "_polyglot_dropped", False):
            continue
        value._polyglot_dropped = True
        hook()


def _scope_drop(value) -> None:
    """Run a binding's destructor at the end of its scope, as Rust does.

    CPython would wait for the frame to die, which is the wrong moment for a
    `break` out of a loop body or a nested block. `_runtime_drop` is idempotent,
    so a value already dropped or moved is left alone.
    """

    _runtime_drop(value)


def _runtime_mem_forget(value):
    """`mem::forget(value)`: the destructor never runs.

    The value is not leaked in the Rust sense (Python still owns the object),
    but the observable contract is the same one the checker enforces: the
    binding is gone, and no `impl Drop` runs for it.
    """

    try:
        value._polyglot_dropped = True
    except AttributeError:
        # A slot-only object cannot carry the flag; the value has no
        # destructor to skip, so forgetting it needs no marker.
        return
    return


def _runtime_non_exhaustive_match(scrutinee_type: str) -> None:
    raise RuntimeError(f"non-exhaustive {scrutinee_type} match reached at runtime")


def _runtime_assert(
    condition,
    *args,
    line: int | None = None,
    col: int | None = None,
) -> None:
    if condition:
        return
    message = "assertion failed"
    if args:
        fmt, rest = args[0], args[1:]
        render = getattr(fmt, "format", None)
        if rest and render is not None:
            try:
                message = render(*rest)
            except (IndexError, KeyError, ValueError):
                message = str(fmt)
        else:
            message = str(fmt)
    raise RuntimeFailure(
        message,
        line=line,
        col=col,
        help_text="check the condition, or fix the assumption it encodes",
    )


def _runtime_assert_eq(
    a, b, *, line: int | None = None, col: int | None = None
) -> None:
    if a != b:
        raise RuntimeFailure(
            f"{a!r} != {b!r}",
            line=line,
            col=col,
            help_text="check which side of the comparison is wrong",
        )


def _runtime_assert_ne(
    a, b, *, line: int | None = None, col: int | None = None
) -> None:
    if a == b:
        raise RuntimeFailure(
            f"{a!r} == {b!r}",
            line=line,
            col=col,
            help_text="check which side of the comparison is wrong",
        )


def _runtime_at(container, index, line: int | None = None, col: int | None = None):
    """Index with a checked bound so failures carry a source position."""
    try:
        return container[index]
    except IndexError:
        raise RuntimeFailure(
            f"index {index} out of bounds for length {len(container)}",
            line=line,
            col=col,
            help_text="check the index against len() of the container",
        ) from None


def _runtime_at_mut(
    container,
    index,
    value,
    line: int | None = None,
    col: int | None = None,
):
    """Assign through a checked index so failures carry a source position."""
    try:
        container[index] = value
    except IndexError:
        raise RuntimeFailure(
            f"index {index} out of bounds for length {len(container)}",
            line=line,
            col=col,
            help_text="check the index against len() of the container",
        ) from None


def _runtime_rust_len(value) -> int:
    if isinstance(value, str):
        return len(value.encode("utf-8"))
    return len(value)


def _runtime_rust_slice(value, start, end):
    if isinstance(value, str):
        data = value.encode("utf-8")
        start = 0 if start is None else start
        end = len(data) if end is None else end
        if start > end:
            raise ValueError(f"slice index starts at {start} but ends at {end}")
        return data[start:end].decode("utf-8")
    start = 0 if start is None else start
    end = len(value) if end is None else end
    if start > end:
        raise ValueError(f"slice index starts at {start} but ends at {end}")
    return value[start:end]


def _runtime_vec_retain(values: list, predicate) -> None:
    values[:] = [value for value in values if predicate(value)]


def _runtime_vec_dedup(values: list) -> None:
    if values:
        values[:] = [
            values[0],
            *(
                value
                for previous, value in itertools.pairwise(values)
                if value != previous
            ),
        ]


def _runtime_vec_dedup_by(values: list, same_bucket) -> None:
    if not values:
        return
    deduped = [values[0]]
    for value in values[1:]:
        if not same_bucket(deduped[-1], value):
            deduped.append(value)
    values[:] = deduped


class _DynValue:
    """A `Box<dyn Trait>` value: the concrete instance plus its method table.

    Dispatch is late: the table is built from the concrete class at boxing
    time, so both the call and the receiver keep working when two impls of
    the same trait are alive in one program. A name the concrete type does
    not provide falls back to an `AttributeError`, which is the honest
    analogue of an unimplemented trait method (SPEC 10.139).
    """

    __slots__ = ("value", "vtable")

    def __init__(self, value, vtable: dict) -> None:
        self.value = value
        self.vtable = vtable

    def __getattr__(self, name):
        method = self.vtable.get(name)
        if method is None:
            raise AttributeError(name)
        return lambda *args, **kwargs: method(self.value, *args, **kwargs)

    def __repr__(self) -> str:
        return f"dyn({self.value!r})"


def _runtime_dyn(value, traits):
    """Box `value` behind every trait in ``traits``, bound to its class."""
    if not isinstance(traits, tuple):
        traits = (traits,)
    table: dict = {}
    for trait in traits:
        for name in dir(trait):
            if name.startswith("_"):
                continue
            method = getattr(type(value), name, None)
            if method is not None:
                table[name] = method
                continue
            # The concrete type does not provide this trait item. Answer with a
            # named failure rather than a bare `AttributeError`, so the missing
            # impl is traceable back to the trait (SPEC 10.139).
            table.setdefault(name, _dyn_missing(trait, name))
    return _DynValue(value, table)


def _runtime_dyn_downcast(boxed, target):
    """`boxed.downcast::<T>()`: recover the concrete value, or `None`."""
    if not isinstance(boxed, _DynValue):
        raise TypeError("downcast expects a Box<dyn Trait> value")
    if isinstance(boxed.value, target):
        return _Option.some(boxed.value)
    return _Option.none()


def _dyn_missing(trait, name: str):
    def missing(value, *args, **kwargs):
        raise NotImplementedError(
            f"{trait.__name__}::{name} is not implemented for {type(value).__name__}"
        )

    return missing


def _runtime_vec_binary_search(values: list, target) -> _Result:
    low, high = 0, len(values)
    while low < high:
        middle = (low + high) // 2
        if values[middle] < target:
            low = middle + 1
        else:
            high = middle
    if low < len(values) and values[low] == target:
        return _Result.from_ok(low)
    return _Result.from_err(low)


def _runtime_vec_split_at(values: list, index: int) -> tuple[list, list]:
    if index < 0 or index > len(values):
        raise IndexError("split_at index out of bounds")
    return (values[:index], values[index:])


def _runtime_vec_is_sorted_by(values: list, compare) -> bool:
    return all(
        compare(values[index], values[index + 1]) for index in range(len(values) - 1)
    )


def _runtime_vec_starts_with(values: list, prefix: list) -> bool:
    return values[: len(prefix)] == prefix


def _runtime_vec_ends_with(values: list, suffix: list) -> bool:
    if len(suffix) > len(values):
        return False
    return values[len(values) - len(suffix) :] == suffix


def _runtime_vec_windows(values: list, size: int) -> list[list]:
    if size <= 0:
        raise ValueError("window size must be positive")
    return [
        values[start : start + size] for start in range(max(0, len(values) - size + 1))
    ]


def _runtime_vec_chunks(values: list, size: int) -> list[list]:
    if size <= 0:
        raise ValueError("chunk size must be positive")
    return [values[start : start + size] for start in range(0, len(values), size)]


def _runtime_vec_chunks_exact(values: list, size: int) -> list[list]:
    if size <= 0:
        raise ValueError("chunk size must be positive")
    return [
        values[start : start + size] for start in range(0, len(values) - size + 1, size)
    ]


def _runtime_vec_drop_while(values: list, predicate) -> list:
    """`drop_while`: drop the leading run where the predicate holds."""
    index = 0
    while index < len(values) and predicate(values[index]):
        index += 1
    return list(values[index:])


def _runtime_vec_each_cons(values: list, size: int) -> list[list]:
    """`each_cons(2)`: every overlapping window of `size` items."""
    if size <= 0:
        raise ValueError("each_cons size must be positive")
    return [
        list(values[start : start + size]) for start in range(len(values) - size + 1)
    ]


def _runtime_vec_each_slice(values: list, size: int) -> list[list]:
    """`each_slice(2)`: consecutive, non-overlapping slices."""
    if size <= 0:
        raise ValueError("each_slice size must be positive")
    return [list(values[start : start + size]) for start in range(0, len(values), size)]


def _runtime_vec_chunk_while(values: list, boundary) -> list[list]:
    """`chunk_while { |a, b| ... }`: split where the boundary returns false."""
    if not values:
        return []
    chunks: list[list] = [[values[0]]]
    for previous, current in itertools.pairwise(values):
        if boundary(previous, current):
            chunks[-1].append(current)
        else:
            chunks.append([current])
    return chunks


def _runtime_vec_group_by(values: list, key) -> dict:
    """`group_by`: a map from key to the items that produced it."""
    groups: dict = {}
    for value in values:
        groups.setdefault(key(value), []).append(value)
    return groups


def _runtime_vec_tally(values: list) -> dict:
    """`tally`: count each distinct item."""
    counts: dict = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


def _runtime_vec_interleave(values: list, other: list) -> list:
    """`interleave`: alternate items; the longer side keeps its tail."""
    result: list = []
    for left, right in zip(values, other):
        result.append(left)
        result.append(right)
    longer, shorter = (values, other) if len(values) >= len(other) else (other, values)
    result.extend(longer[len(shorter) :])
    return result


def _runtime_chain_method(current, name, args):
    """Call a language method on the value a chain step reached.

    A `?.` step reads the member off the value the chain has reached, and the
    host's attributes are not the language's methods: `s.len()` is `len(s)` in
    this backend, and `xs.first()` answers an `Option`. Reading the attribute
    directly made `xs?.len()` an `OptionalChainMemberError` on a program whose
    dotted `xs.len()` ran. The step goes through this table so a chain and a
    dotted call reach the same rune.
    """
    if isinstance(current, str):
        if name == "len":
            return len(current)
        if name == "count":
            return current.count(args[0]) if args else len(current)
        if name == "to_upper":
            return current.upper()
        if name == "to_lower":
            return current.lower()
        if name == "trim":
            return current.strip()
        if name == "contains":
            return args[0] in current
        if name == "starts_with":
            return current.startswith(args[0])
        if name == "ends_with":
            return current.endswith(args[0])
        if name == "chars":
            return list(current)
        if name == "split":
            return current.split(args[0])
        if name == "replace":
            return current.replace(args[0], args[1])
        if name in {"clone", "to_owned", "to_string"}:
            return current
    if isinstance(current, (list, tuple)):
        if name == "len":
            return len(current)
        if name == "is_empty":
            return not current
        if name == "first":
            return _Option.some(current[0]) if current else _Option.none()
        if name == "last":
            return _Option.some(current[-1]) if current else _Option.none()
        if name == "get":
            index = args[0] if args else 0
            if 0 <= index < len(current):
                return _Option.some(current[index])
            return _Option.none()
        if name in {"clone", "into_iter", "iter"}:
            return current
        if name == "sum":
            return sum(current)
        if name == "contains":
            return args[0] in current
    if not hasattr(current, name):
        from backends.errors import OptionalChainMemberError

        raise OptionalChainMemberError(
            f"`{name}` is not a method on {type(current).__name__}",
            0,
            0,
        )
    return getattr(current, name)(*args)


def _runtime_opt_chain(base, steps, line=0, col=0) -> _Option:
    """Evaluate `a?.field` / `a?.m(..)` / `a?[0]` (R1-1); a missing step is None."""
    current = base
    if isinstance(current, _Option):
        if current.is_none():
            return _Option.none()
        current = current.unwrap()
    for step in steps:
        kind = step[0]
        key = step[1] if len(step) > 1 else None
        if current is None:
            return _Option.none()
        if kind == "field":
            # A field the value does not carry is a defect, not an absent step:
            # answering `None` here is what let a misspelled field pass for an
            # empty `Option` and continue into the `None` path (see NOTES,
            # "A misspelled field on a known struct").
            if not hasattr(current, key):
                from backends.errors import OptionalChainMemberError

                raise OptionalChainMemberError(
                    f"`{key}` is not a field on {type(current).__name__}",
                    line,
                    col,
                )
            current = getattr(current, key)
        elif kind == "static":
            # An `#[extend]` method carried as a callable: the receiver is the
            # payload inside the `Option`, not an attribute of it.
            helper = step[1]
            method_args = step[2]
            current = helper(current, *method_args)
        elif kind == "call":
            # `a?.m(args)`: a `None` base skips the call, and a method that
            # answers `None` short-circuits the rest of the chain the way a
            # field read does. A member that does not exist is *not* an absent
            # step — a misspelled method is a defect, so it keeps E003 here
            # instead of passing for a `None`.
            from backends.errors import OptionalChainMemberError

            name, method_args = key
            attribute = getattr(current, name, None)
            if attribute is not None and not callable(attribute):
                raise OptionalChainMemberError(
                    f"`{name}` on {type(current).__name__} is a field, not a method",
                    line,
                    col,
                )
            current = _runtime_chain_method(current, name, method_args)
        else:
            # Optional chaining indexing never wraps: a negative or
            # out-of-range index is an absent step, not a Python-style
            # wraparound read.
            if (
                isinstance(current, (list, tuple))
                and isinstance(key, int)
                and (key < 0 or key >= len(current))
            ):
                return _Option.none()
            try:
                current = current[key]
            except (IndexError, KeyError, TypeError):
                return _Option.none()
        if isinstance(current, _Option):
            if current.is_none():
                return _Option.none()
            current = current.unwrap()
    return _Option.some(current)


def _runtime_struct_with(base, updates: dict):
    """`base with { field: value }` (R1-3): a copy with the named fields set."""
    import dataclasses as _dc

    for key in updates:
        if not hasattr(base, key):
            raise AttributeError(f"{type(base).__name__} has no field {key!r}")
    return _dc.replace(base, **updates)


def _runtime_vec_rchunks(values: list, size: int) -> list[list]:
    if size <= 0:
        raise ValueError("chunk size must be positive")
    chunks = []
    end = len(values)
    while end > 0:
        start = max(0, end - size)
        chunks.append(values[start:end])
        end = start
    return chunks


def _runtime_vec_rchunks_exact(values: list, size: int) -> list[list]:
    if size <= 0:
        raise ValueError("chunk size must be positive")
    chunks = []
    end = len(values)
    while end - size >= 0:
        chunks.append(values[end - size : end])
        end -= size
    return chunks


def _runtime_vec_concat(values: list):
    if values and isinstance(values[0], str):
        return "".join(values)
    if values and isinstance(values[0], list):
        return [item for group in values for item in group]
    return values


def _runtime_vec_swap_remove(values: list, index: int):
    if index < 0 or index >= len(values):
        raise IndexError("swap_remove index out of bounds")
    value = values[index]
    last = values.pop()
    if index < len(values):
        values[index] = last
    return value


def _runtime_vec_dedup_by_key(values: list, key) -> None:
    if not values:
        return
    deduped = [values[0]]
    for value in values[1:]:
        if key(deduped[-1]) != key(value):
            deduped.append(value)
    values[:] = deduped


def _runtime_vec_is_sorted_by_key(values: list, key) -> bool:
    return all(
        key(values[index]) <= key(values[index + 1]) for index in range(len(values) - 1)
    )


def _runtime_vec_position(values: list, predicate):
    for index, value in enumerate(values):
        if predicate(value):
            return _Option.some(index)
    return _Option.none()


def _runtime_vec_any(values: list, predicate) -> bool:
    return any(predicate(value) for value in values)


def _runtime_vec_all(values: list, predicate) -> bool:
    return all(predicate(value) for value in values)


def _runtime_vec_min(values: list):
    if not values:
        return _Option.none()
    return _Option.some(min(values))


def _runtime_vec_max(values: list):
    if not values:
        return _Option.none()
    return _Option.some(max(values))


def _runtime_vec_sum(values: list):
    return sum(values)


def _runtime_vec_product(values: list):
    product = 1
    for value in values:
        product *= value
    return product


def _runtime_vec_rev(values: list) -> list:
    return list(reversed(list(values)))


def _runtime_vec_skip(values: list, count: int) -> list:
    materialised = list(values)
    if count <= 0:
        return materialised
    return materialised[count:]


def _runtime_vec_enumerate(values: list) -> list:
    return [(index, value) for index, value in enumerate(values)]


def _runtime_vec_zip(left: list, right: list) -> list:
    return [(a, b) for a, b in zip(left, right)]


def _runtime_vec_flatten(values: list) -> list:
    flattened = []
    for inner in values:
        flattened.extend(inner)
    return flattened


def _runtime_vec_chain(left: list, right: list) -> list:
    return list(left) + list(right)


def _runtime_block_on(value):
    """Drive a coroutine to completion on a private event loop.

    The awaited frame really suspends and the loop resumes it, which is what
    `block_on` promises. Two frames cannot run *at once* yet: nothing here
    yields to another task, so `join!` will need a scheduler rather than a
    second call to this function.
    """

    if not inspect.iscoroutine(value):
        return value
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError(
            "`block_on` cannot run inside an event loop; await the value instead"
        )
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(value)
    finally:
        loop.close()


async def _runtime_sleep_ms(ms: int):
    """A language-level timer: `sleep_ms(ms)` is a future, not a stall.

    Awaiting it suspends the frame and hands the loop to someone else, which
    is the difference between this and `time.sleep`. Negative values are
    clamped to zero, the same rule the native lane applies.
    """

    await asyncio.sleep(max(0, ms) / 1000)


def _runtime_spawn(future):
    """Put a future on the current loop and hand back its handle.

    The handle is an asyncio task, so `handle.await` is already meaningful:
    the awaiting frame suspends until the task settles and receives its value.
    `spawn` needs a running loop, which only exists inside `block_on` or
    `join!`, and outside one it says so instead of returning a dead object.
    """

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        if inspect.iscoroutine(future):
            future.close()
        raise RuntimeError(
            "`spawn` needs an event loop: call it inside `block_on` or `join!`"
        ) from None
    if inspect.iscoroutine(future):
        return asyncio.ensure_future(future)
    if inspect.isawaitable(future):
        return asyncio.ensure_future(future)
    raise RuntimeError("`spawn` needs a future, not a settled value")


async def _runtime_select(arms):
    """Wait for the first of several futures and run its handler.

    `arms` is a list of `(future, handler)` pairs; the handler receives the
    winning value. The losing futures are cancelled, because a `select!` that
    left them running would keep doing work whose result nobody reads.
    """

    tasks = [asyncio.ensure_future(pair[0]) for pair in arms]
    done, _pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    winner = next(index for index, task in enumerate(tasks) if task in done)
    for index, task in enumerate(tasks):
        if index != winner:
            task.cancel()
    return arms[winner][1](tasks[winner].result())


async def _runtime_timeout(ms, future):
    """`timeout(ms, future)` bounds how long a frame waits for a future.

    The value is a `Result<T, String>`: `Ok(value)` when the future settles
    inside the budget, and `Err("timed out after N ms")` otherwise.  A losing
    future is cancelled (that is what `asyncio.wait_for` does), so a timeout
    does not leave work running whose result nobody reads.  A settled value is
    refused by name instead of being wrapped, because a timeout around a value
    would suggest a wait that never happened.
    """

    if not inspect.isawaitable(future):
        raise RuntimeError("`timeout` needs a future, not a settled value")
    budget = max(0, ms) / 1000
    try:
        value = await asyncio.wait_for(future, budget)
    except TimeoutError:
        return _Result.from_err(f"timed out after {max(0, ms)} ms")
    return _Result.from_ok(value)


async def _runtime_yield_now():
    """Give the event loop a chance to resume another frame."""

    await asyncio.sleep(0)


def _runtime_join(*values):
    """Run every future to completion on one loop and return their results.

    This is `join!`: the frames interleave, so a `yield_now` inside one frame
    lets the other make progress. Anything that is not a coroutine is passed
    through as an already-settled value.
    """

    coros = [value for value in values if inspect.iscoroutine(value)]
    if not coros:
        return list(values)
    if len(coros) != len(values):
        for extra in coros:
            extra.close()
        raise RuntimeError("`join!` needs a future in every position")
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError("`join!` cannot run inside an event loop")

    async def gather_all():
        return list(await asyncio.gather(*values))

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(gather_all())
    finally:
        loop.close()


def _runtime_vec_count(values: list) -> int:
    return len(list(values))


def _runtime_vec_flat_map(values: list, fn) -> list:
    flat: list = []
    for value in values:
        flat.extend(fn(value))
    return flat


def _runtime_vec_intersperse(sep, values: list) -> list:
    """`intersperse`: the separator goes between neighbours, not around them."""
    out: list = []
    for value in values:
        if out:
            out.append(sep)
        out.append(value)
    return out


def _runtime_vec_step_by(values: list, step: int) -> list:
    if step <= 0:
        raise ValueError("step_by requires a positive step")
    return list(values[::step])


def _runtime_vec_split_first(values: list):
    if not values:
        return _Option.none()
    return _Option.some((values[0], list(values[1:])))


def _runtime_vec_split_last(values: list):
    if not values:
        return _Option.none()
    return _Option.some((values[-1], list(values[:-1])))


def _runtime_option_and(option, other):
    return other if option.is_some() else _Option.none()


def _runtime_option_or(option, other):
    return option if option.is_some() else other


def _runtime_option_xor(option, other):
    if option.is_some() == other.is_some():
        return _Option.none()
    return option if option.is_some() else other


def _runtime_filter(values, predicate):
    if isinstance(values, _Option):
        return values.filter(predicate)
    return [value for value in values if predicate(value)]


def _runtime_take_while(values, predicate):
    kept = []
    for value in values:
        if not predicate(value):
            break
        kept.append(value)
    return kept


def _runtime_skip_while(values, predicate):
    index = 0
    while index < len(values) and predicate(values[index]):
        index += 1
    return values[index:]


def _runtime_collect(values):
    return list(values)


def _runtime_member_ref(obj, name):
    """What `&.field` means at runtime.

    Python cannot tell a field from a method until it looks: `Point.x` is an
    attribute, `String::len` is a bound method. Both arrive as one attribute,
    so the callable ones are called and the rest are returned as they are.
    """
    member = getattr(obj, name)
    return member() if callable(member) else member


def _runtime_vec_push(values, value):
    values.append(value)


def _runtime_vec_pop(values):
    if not values:
        return _Option.none()
    return _Option.some(values.pop())


def _runtime_lookup(values, key):
    """`get` for whoever the receiver turns out to be.

    A JSON node keeps its own keyed get; a dict answers by key; anything else
    falls back to the indexed get a sequence uses.
    """
    if isinstance(values, _Json):
        return values.get(key)
    if isinstance(values, dict):
        return _Option.some(values[key]) if key in values else _Option.none()
    return _runtime_vec_get(values, key)


def _runtime_vec_get(values, index):
    if 0 <= index < len(values):
        return _Option.some(values[index])
    return _Option.none()


def _runtime_vec_truncate(values, length):
    if length >= 0:
        del values[length:]


def _runtime_vec_rotate(values, amount, right=False):
    if not 0 <= amount <= len(values):
        raise ValueError("rotation amount exceeds vector length")
    if amount:
        split = len(values) - amount if right else amount
        values[:] = values[split:] + values[:split]


def _runtime_vec_fill(values, value):
    for index in range(len(values)):
        values[index] = value


def _runtime_vec_swap(values, left, right):
    if not 0 <= left < len(values) or not 0 <= right < len(values):
        raise IndexError("vector swap index out of range")
    values[left], values[right] = values[right], values[left]


def _runtime_vec_extend_from_slice(values, other):
    values.extend(other)


def _runtime_vec_resize(values, length, value):
    if length < 0:
        raise ValueError("resize length must be non-negative")
    if length < len(values):
        del values[length:]
    else:
        values.extend([value] * (length - len(values)))


def _runtime_vec_split_off(values, index):
    if not 0 <= index <= len(values):
        raise IndexError("split index out of range")
    tail = values[index:]
    del values[index:]
    return tail


def _runtime_vec_partition(values, predicate):
    matching = []
    remaining = []
    for value in values:
        (matching if predicate(value) else remaining).append(value)
    return matching, remaining


def _runtime_vec_drain(values, start, end, inclusive):
    start = 0 if start is None else start
    end = len(values) if end is None else end + 1 if inclusive else end
    if not 0 <= start <= end <= len(values):
        raise IndexError("drain range out of bounds")
    drained = values[start:end]
    del values[start:end]
    return drained


def _runtime_vec_extract_if(values, start, end, inclusive, predicate):
    start = 0 if start is None else start
    end = len(values) if end is None else end + 1 if inclusive else end
    if not 0 <= start <= end <= len(values):
        raise IndexError("extract_if range out of bounds")
    matched = []
    index = start
    while index < end:
        if predicate(values[index]):
            matched.append(values.pop(index))
            end -= 1
        else:
            index += 1
    return matched


def _runtime_vec_resize_with(values, length, factory):
    if length < 0:
        raise ValueError("resize length must be non-negative")
    if length < len(values):
        del values[length:]
    else:
        values.extend(factory() for _ in range(length - len(values)))


def _runtime_vec_fill_with(values, factory):
    for index in range(len(values)):
        values[index] = factory()


def _runtime_vec_partition_point(values, predicate):
    low, high = 0, len(values)
    while low < high:
        middle = (low + high) // 2
        if predicate(values[middle]):
            low = middle + 1
        else:
            high = middle
    return low


def _runtime_vec_binary_search_by(values, compare):
    low, high = 0, len(values)
    while low < high:
        middle = (low + high) // 2
        order = compare(values[middle])
        if order < 0:
            low = middle + 1
        elif order > 0:
            high = middle
        else:
            return _Result.from_ok(middle)
    return _Result.from_err(low)


def _runtime_vec_binary_search_by_key(values, key, target):
    return _runtime_vec_binary_search_by(
        values,
        lambda value: -1 if key(value) < target else 1 if key(value) > target else 0,
    )


def _runtime_vec_swap_with_slice(values, other):
    if len(values) != len(other):
        raise ValueError("destination and source slices have different lengths")
    for index in range(len(values)):
        values[index], other[index] = other[index], values[index]


def _runtime_struct_rest(value, explicit_fields):
    """Return fields from ``..base`` excluding explicitly supplied fields."""
    if isinstance(value, dict):
        items = value.items()
    else:
        items = vars(value).items()
    return {
        key: field_value for key, field_value in items if key not in explicit_fields
    }


class _MapSlot:
    """A mutable view of one HashMap entry.

    Rust's ``get_mut`` and entry API hand out ``&mut V``. Python values are
    not reference-like, so the slot records the map and key and writes back on
    mutation.
    """

    __slots__ = ("_key", "_mapping")

    def __init__(self, mapping, key):
        self._mapping = mapping
        self._key = key

    def get(self):
        return self._mapping[self._key]

    def set(self, value):
        self._mapping[self._key] = value
        return value

    def __iter__(self):
        return iter((self._key, self))

    def _apply(self, other, op):
        if isinstance(other, _MapSlot):
            other = other.get()
        self.set(op(self.get(), other))
        return self

    def __iadd__(self, other):
        return self._apply(other, lambda left, right: left + right)

    def __isub__(self, other):
        return self._apply(other, lambda left, right: left - right)

    def __imul__(self, other):
        return self._apply(other, lambda left, right: left * right)

    def __itruediv__(self, other):
        return self._apply(other, lambda left, right: left / right)

    def __imod__(self, other):
        return self._apply(other, lambda left, right: left % right)

    def __eq__(self, other):
        if isinstance(other, _MapSlot):
            other = other.get()
        return self.get() == other

    def __ne__(self, other):
        return not self == other

    def __lt__(self, other):
        if isinstance(other, _MapSlot):
            other = other.get()
        return self.get() < other

    def __le__(self, other):
        if isinstance(other, _MapSlot):
            other = other.get()
        return self.get() <= other

    def __gt__(self, other):
        if isinstance(other, _MapSlot):
            other = other.get()
        return self.get() > other

    def __ge__(self, other):
        if isinstance(other, _MapSlot):
            other = other.get()
        return self.get() >= other

    def __add__(self, other):
        if isinstance(other, _MapSlot):
            other = other.get()
        return self.get() + other

    def __radd__(self, other):
        if isinstance(other, _MapSlot):
            other = other.get()
        return other + self.get()

    def __sub__(self, other):
        if isinstance(other, _MapSlot):
            other = other.get()
        return self.get() - other

    def __rsub__(self, other):
        if isinstance(other, _MapSlot):
            other = other.get()
        return other - self.get()

    def __mul__(self, other):
        if isinstance(other, _MapSlot):
            other = other.get()
        return self.get() * other

    def __rmul__(self, other):
        if isinstance(other, _MapSlot):
            other = other.get()
        return other * self.get()

    def __truediv__(self, other):
        if isinstance(other, _MapSlot):
            other = other.get()
        return self.get() / other

    def __mod__(self, other):
        if isinstance(other, _MapSlot):
            other = other.get()
        return self.get() % other

    def __int__(self):
        return int(self.get())

    def __index__(self):
        return int(self.get())

    def __bool__(self):
        return bool(self.get())

    def __hash__(self):
        return hash(self.get())

    def __str__(self):
        return str(self.get())

    def __repr__(self):
        return repr(self.get())


def _map_default_value(value_type: str | None, mapping) -> object:
    """Default value used by Entry::or_default for common value types."""
    if value_type == "String":
        return ""
    if value_type in {"Vec", "HashSet"}:
        return [] if value_type == "Vec" else set()
    if value_type in {"HashMap", "BTreeMap"}:
        return {}
    if value_type == "bool":
        return False
    if value_type in {"f32", "f64"}:
        return 0.0
    if value_type is not None:
        return 0
    for existing in mapping.values():
        if isinstance(existing, str):
            return ""
        if isinstance(existing, bool):
            return False
        if isinstance(existing, float):
            return 0.0
        if isinstance(existing, dict):
            return {}
        if isinstance(existing, (list, set)):
            return [] if isinstance(existing, list) else set()
        return 0
    return 0


class _MapEntry:
    """The subset of Rust's Entry API used by or_insert/and_modify chains."""

    __slots__ = ("_key", "_mapping")

    def __init__(self, mapping, key):
        self._mapping = mapping
        self._key = key

    def _slot(self):
        return _MapSlot(self._mapping, self._key)

    def insert(self, value):
        self._mapping[self._key] = value
        return self._slot()

    def or_insert(self, value):
        if self._key not in self._mapping:
            self._mapping[self._key] = value
        return self._slot()

    def or_insert_with(self, factory):
        if self._key not in self._mapping:
            self._mapping[self._key] = factory()
        return self._slot()

    def or_insert_with_key(self, factory):
        if self._key not in self._mapping:
            self._mapping[self._key] = factory(self._key)
        return self._slot()

    def or_default(self, value_type=None):
        if self._key not in self._mapping:
            self._mapping[self._key] = _map_default_value(value_type, self._mapping)
        return self._slot()

    def key(self):
        return self._key

    def and_modify(self, update):
        if self._key in self._mapping:
            update(self._slot())
        return self


def _runtime_map_insert(mapping, key, value):
    if key in mapping:
        previous = mapping[key]
        mapping[key] = value
        return _Option.some(previous)
    mapping[key] = value
    return _Option.none()


def _runtime_map_get(mapping, key):
    if key in mapping:
        return _Option.some(mapping[key])
    return _Option.none()


def _runtime_map_get_mut(mapping, key):
    if key in mapping:
        return _Option.some(_MapSlot(mapping, key))
    return _Option.none()


def _runtime_map_remove(mapping, key):
    if key in mapping:
        return _Option.some(mapping.pop(key))
    return _Option.none()


def _runtime_map_retain(mapping, predicate):
    for key in list(mapping.keys()):
        if not predicate(key, mapping[key]):
            del mapping[key]


def _runtime_map_keys(mapping):
    return list(mapping.keys())


def _runtime_map_values(mapping):
    return list(mapping.values())


def _runtime_map_iter_mut(mapping):
    return [_MapSlot(mapping, key) for key in list(mapping.keys())]


def _runtime_map_values_mut(mapping):
    return [_MapSlot(mapping, key) for key in list(mapping.keys())]


def _runtime_map_iter(mapping):
    return list(mapping.items())


def _runtime_map_drain(mapping):
    entries = list(mapping.items())
    mapping.clear()
    return entries


def _runtime_map_extend(mapping, other):
    mapping.update(other)


def _runtime_map_get_key_value(mapping, key):
    for stored in mapping:
        if stored == key:
            return _Option.some((stored, mapping[stored]))
    return _Option.none()


def _runtime_map_remove_entry(mapping, key):
    if key in mapping:
        return _Option.some((key, mapping.pop(key)))
    return _Option.none()


def _runtime_map_entry(mapping, key):
    return _MapEntry(mapping, key)


def _runtime_map_slot_set(slot, value):
    slot.set(value)
    return value


def _runtime_map_slot_aug(slot, value, op):
    current = slot.get()
    if op == "+":
        slot.set(current + value)
    elif op == "-":
        slot.set(current - value)
    elif op == "*":
        slot.set(current * value)
    elif op == "/":
        slot.set(_runtime_int_div(current, value))
    elif op == "%":
        slot.set(_runtime_int_rem(current, value))
    else:
        raise ValueError(f"unsupported map slot operation {op!r}")
    return slot


def _runtime_cast(value, ty, *, target_width: int | None = None):
    """Emulate Rust's `as` cast semantics.

    Integer casts truncate to the target width and reinterpret the sign bit;
    float-to-integer casts truncate toward zero and saturate like Rust's
    saturating casts; `f32` casts round through single precision. Casts to
    unknown types are identity operations.
    """
    if ty == "bool":
        return bool(value)
    if ty == "char":
        if isinstance(value, str):
            return value
        code = int(value)
        if not 0 <= code <= 0x10FFFF or 0xD800 <= code <= 0xDFFF:
            raise ValueError("char cast out of range")
        return chr(code)
    if ty in _FLOAT_TYPE_NAMES:
        number = float(value)
        if ty == "f32":
            try:
                return struct.unpack("<f", struct.pack("<f", number))[0]
            except OverflowError:
                return math.copysign(math.inf, number)
        return number
    if ty == "usize":
        width = get_target_width() if target_width is None else target_width
        number = int(value)
        if number < 0:
            raise OverflowError(
                f"value {number} does not fit in usize (target width {width}-bit)"
            )
        return number & ((1 << width) - 1)
    if ty == "isize":
        width = get_target_width() if target_width is None else target_width
        number = int(value) & ((1 << width) - 1)
        return number - (1 << width) if number >= (1 << (width - 1)) else number
    if ty == "i64" and isinstance(value, int) and not isinstance(value, bool):
        return cast_i64(value)
    spec = _INT_TYPE_BITS.get(ty)
    if spec is None:
        return value
    width, signed = spec
    if isinstance(value, str):
        number = ord(value)
    elif isinstance(value, float):
        if math.isnan(value):
            number = 0
        elif math.isinf(value):
            if signed:
                number = (1 << (width - 1)) - 1 if value > 0 else -(1 << (width - 1))
            else:
                number = (1 << width) - 1 if value > 0 else 0
        else:
            number = int(value)
    else:
        number = int(value)
    modulus = 1 << width
    number %= modulus
    if signed and number >= (modulus >> 1):
        number -= modulus
    return number


def _runtime_int_div(left, right, line: int | None = None, col: int | None = None):
    """Rust integer division truncates toward zero; floats divide normally."""
    if (
        isinstance(left, int)
        and isinstance(right, int)
        and not isinstance(left, bool)
        and not isinstance(right, bool)
    ):
        if right == 0:
            raise RuntimeFailure(
                "division by zero",
                line=line,
                col=col,
                help_text="check the divisor is non-zero before dividing",
            )
        quotient = abs(left) // abs(right)
        return quotient if (left < 0) == (right < 0) else -quotient
    try:
        return left / right
    except ZeroDivisionError:
        # Rust floats follow IEEE 754 here: x/0 is a signed infinity and 0/0
        # is NaN. Python raises instead, so mirror the hardware result.
        if left == 0:
            return math.nan
        return math.copysign(math.inf, left) * math.copysign(1.0, right)


def _runtime_int_rem(left, right, line: int | None = None, col: int | None = None):
    """Rust `%` keeps the dividend's sign; floats use C `fmod`."""
    if (
        isinstance(left, int)
        and isinstance(right, int)
        and not isinstance(left, bool)
        and not isinstance(right, bool)
    ):
        if right == 0:
            raise RuntimeFailure(
                "remainder by zero",
                line=line,
                col=col,
                help_text="check the divisor is non-zero before taking a remainder",
            )
        quotient = abs(left) // abs(right)
        quotient = quotient if (left < 0) == (right < 0) else -quotient
        return left - quotient * right
    try:
        return math.fmod(left, right)
    except ValueError:
        return math.nan


def _runtime_string_repeat(value, count):
    if count < 0:
        raise ValueError("negative repeat count")
    return value * count


def _runtime_string_find(value, needle):
    """`x.find(y)` for a `str` receiver, and for any other one.

    The rewrite above is by name: an untyped receiver (`let r = re::compile(..
    ).unwrap()`) carries no type here, so a struct that declares its own `find`
    arrives at this helper too. Only `str` owns the `Option<i64>` answer; every
    other receiver hands the call to the method the program actually wrote.
    """
    if not isinstance(value, str):
        return value.find(needle)
    position = value.find(needle)
    if position < 0:
        return _Option.none()
    return _Option.some(len(value[:position].encode("utf-8")))


def _runtime_string_rfind(value, needle):
    position = value.rfind(needle)
    if position < 0:
        return _Option.none()
    return _Option.some(len(value[:position].encode("utf-8")))


def _runtime_string_strip(value, part, *, prefix):
    if prefix:
        if not value.startswith(part):
            return _Option.none()
        return _Option.some(value[len(part) :])
    if not value.endswith(part):
        return _Option.none()
    return _Option.some(value[: len(value) - len(part)])


def _runtime_string_split_once(value, separator, *, reverse):
    position = value.rfind(separator) if reverse else value.find(separator)
    if position < 0:
        return _Option.none()
    return _Option.some(
        (
            value[:position],
            value[position + len(separator) :],
        )
    )


def _runtime_string_splitn(value, count, separator, *, reverse):
    maxsplit = count - 1
    if reverse:
        return list(reversed(value.rsplit(separator, maxsplit)))
    return value.split(separator, maxsplit)


def _runtime_string_rsplit(value, separator):
    return list(reversed(value.split(separator)))


def _runtime_string_matches(value, pattern, *, reverse):
    if not pattern:
        return []
    matches = []
    index = value.find(pattern)
    while index >= 0:
        matches.append(pattern)
        index = value.find(pattern, index + len(pattern))
    if reverse:
        matches.reverse()
    return matches


def _runtime_string_replacen(value, old, new, count):
    return value.replace(old, new, count)


def _runtime_string_split_terminator(value, separator):
    parts = value.split(separator)
    if value and value.endswith(separator) and parts and parts[-1] == "":
        parts.pop()
    return parts


def _runtime_string_rsplit_terminator(value, separator):
    return list(reversed(_runtime_string_split_terminator(value, separator)))


def _runtime_string_lines(value):
    if not value:
        return []
    lines = value.split("\n")
    if lines[-1] == "":
        lines.pop()
    for index in range(len(lines) - 1):
        lines[index] = lines[index].removesuffix("\r")
    return lines


def _runtime_string_is_char_boundary(value, index):
    encoded = value.encode("utf-8")
    return 0 <= index <= len(encoded) and (
        index == len(encoded) or encoded[index] & 0xC0 != 0x80
    )


def _runtime_string_char_indices(value):
    indices = []
    offset = 0
    for character in value:
        indices.append((offset, character))
        offset += len(character.encode("utf-8"))
    return indices


def _runtime_string_trim_matches(value, predicate):
    start = 0
    end = len(value)
    while start < end and predicate(value[start]):
        start += 1
    while end > start and predicate(value[end - 1]):
        end -= 1
    return value[start:end]


def _runtime_string_trim_matches_side(value, predicate, *, start):
    if start:
        index = 0
        while index < len(value) and predicate(value[index]):
            index += 1
        return value[index:]
    index = len(value)
    while index > 0 and predicate(value[index - 1]):
        index -= 1
    return value[:index]


def _runtime_string_to_ascii_lowercase(value):
    return value.translate(
        str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
    )


def _runtime_string_to_ascii_uppercase(value):
    return value.translate(
        str.maketrans("abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    )


def _index_window(index: int, length: int) -> int:
    """Fold a signed index into ``0..length``, the way a sequence reader does."""
    if index < 0:
        index += length
    if index < 0:
        return 0
    if index > length:
        return length
    return index


def _runtime_string_slice(value, start, end=None):
    """``slice`` keeps a negative index counting from the end and clamps."""
    stop = len(value) if end is None else _index_window(end, len(value))
    begin = _index_window(start, len(value))
    return "" if stop < begin else value[begin:stop]


def _runtime_string_index_of(value, needle):
    """A missing needle is -1, not an exception: callers test the number."""
    return value.find(needle)


def _runtime_string_last_index_of(value, needle):
    return value.rfind(needle)


def _runtime_string_includes(value, needle) -> bool:
    return needle in value


def _runtime_string_char_at(value, index):
    if index < 0:
        index += len(value)
    if index < 0 or index >= len(value):
        return ""
    return value[index]


def _runtime_string_pad(value, width, fill=" ", *, start: bool) -> str:
    if not fill:
        return value
    missing = width - len(value)
    if missing <= 0:
        return value
    padding = (fill * (missing // len(fill) + 1))[:missing]
    return padding + value if start else value + padding


def _runtime_number_to_base(value, radix):
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    if radix < 2 or radix > 36:
        raise ValueError("radix must lie between 2 and 36")
    value = int(value)
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    value = abs(value)
    out = []
    while value:
        out.append(digits[value % radix])
        value //= radix
    return sign + "".join(reversed(out))


def _runtime_number_to_fixed(value, digits):
    return f"{float(value):.{int(digits)}f}"


def _runtime_number_to_exponential(value, digits):
    return f"{float(value):.{int(digits)}e}"


def _runtime_number_to_precision(value, precision):
    if precision <= 0:
        raise ValueError("precision must be positive")
    return f"{float(value):.{int(precision)}g}"


def _runtime_number_sign(value):
    if isinstance(value, float) and math.isnan(value):
        return float("nan")
    if value > 0:
        return 1
    if value < 0:
        return -1
    return 0


def _runtime_number_clamp(value, low, high):
    if low > high:
        raise ValueError("clamp needs low <= high")
    return low if value < low else min(value, high)


def _runtime_number_min(left, right):
    return min(left, right)


def _runtime_number_max(left, right):
    return max(left, right)


_I64_MIN: Final[int] = -(1 << 63)
_I64_MAX: Final[int] = (1 << 63) - 1
_U64_MOD: Final[int] = 1 << 64


def _wrap_i64(val: int) -> int:
    wrapped = val % _U64_MOD
    return wrapped - _U64_MOD if wrapped > _I64_MAX else wrapped


def _runtime_number_checked_add(left, right):
    res = int(left) + int(right)
    if res < _I64_MIN or res > _I64_MAX:
        return _Option.none()
    return _Option.some(res)


def _runtime_number_checked_sub(left, right):
    res = int(left) - int(right)
    if res < _I64_MIN or res > _I64_MAX:
        return _Option.none()
    return _Option.some(res)


def _runtime_number_checked_mul(left, right):
    res = int(left) * int(right)
    if res < _I64_MIN or res > _I64_MAX:
        return _Option.none()
    return _Option.some(res)


def _runtime_number_wrapping_add(left, right):
    return _wrap_i64(int(left) + int(right))


def _runtime_number_wrapping_sub(left, right):
    return _wrap_i64(int(left) - int(right))


def _runtime_number_wrapping_mul(left, right):
    return _wrap_i64(int(left) * int(right))


def _poly_slice(value, start, end=None):
    """One spelling for both the text and the sequence reading of ``slice``."""
    if isinstance(value, str):
        return _runtime_string_slice(value, start, end)
    return _runtime_vec_slice(value, start, end)


def _poly_index_of(value, needle, start=0):
    if isinstance(value, str):
        return value.find(needle, start)
    return _runtime_vec_index_of(value, needle, start)


def _poly_last_index_of(value, needle):
    if isinstance(value, str):
        return value.rfind(needle)
    return _runtime_vec_last_index_of(value, needle)


def _poly_includes(value, needle) -> bool:
    return needle in value


def _poly_at(value, index):
    if isinstance(value, _Json):
        return value.at(index)
    if isinstance(value, str):
        return _runtime_string_char_at(value, index)
    return _runtime_vec_at(value, index)


def _poly_concat(left, right):
    return left + right


def _poly_replace_all(value, old, new):
    if not isinstance(value, str):
        raise TypeError("replace_all needs a String receiver")
    return value.replace(old, new)


def _poly_char_at(value, index):
    return _runtime_string_char_at(value, index)


def _poly_pad(value, width, fill=" ", *, start: bool):
    if not isinstance(value, str):
        raise TypeError("padding needs a String receiver")
    return _runtime_string_pad(value, width, fill, start=start)


def _poly_lower(value):
    if not isinstance(value, str):
        raise TypeError("to_lower needs a String receiver")
    return value.lower()


def _poly_upper(value):
    if not isinstance(value, str):
        raise TypeError("to_upper needs a String receiver")
    return value.upper()


def _runtime_iter_take(values, count):
    """``take`` reads lazily: the source stops being pulled once it is full."""
    if count <= 0:
        return []
    taken = []
    for value in values:
        taken.append(value)
        if len(taken) >= count:
            break
    return taken


def _runtime_iter_drop(values, count):
    """``drop`` still drains the skipped prefix, then materialises the rest."""
    remaining = count
    dropped = []
    for value in values:
        if remaining > 0:
            remaining -= 1
            continue
        dropped.append(value)
    return dropped


def _runtime_iter_to_array(values):
    return list(values)


def _runtime_uri_encode_component(value):
    # `safe=""` quotes every reserved character, which is what a single path
    # segment or query value needs.
    return _urllib_quote(str(value), safe="")


def _runtime_uri_decode_component(value):
    return _urllib_unquote(str(value))


def _runtime_uri_encode(value):
    # A whole URI keeps its structure, so the reserved delimiters stay literal.
    return _urllib_quote(str(value), safe="/:?#[]@!$&'()*+,;=")


def _runtime_uri_decode(value):
    return _urllib_unquote(str(value))


def _runtime_vec_at(values, index):
    if index < 0:
        index += len(values)
    if index < 0 or index >= len(values):
        return None
    return values[index]


def _runtime_vec_slice(values, start, end=None):
    stop = len(values) if end is None else _index_window(end, len(values))
    begin = _index_window(start, len(values))
    return [] if stop < begin else list(values[begin:stop])


def _runtime_vec_to_reversed(values):
    return list(reversed(values))


def _runtime_vec_to_sorted(values):
    return sorted(values)


def _runtime_vec_with_index(values, index, replacement):
    if index < 0:
        index += len(values)
    if index < 0 or index >= len(values):
        raise IndexError("index out of range")
    copy = list(values)
    copy[index] = replacement
    return copy


def _runtime_vec_join(values, separator=""):
    parts = []
    for value in values:
        shown = _runtime_display(value)
        parts.append(shown if isinstance(shown, str) else str(shown))
    return separator.join(parts)


def _runtime_vec_includes(values, needle) -> bool:
    return needle in values


def _runtime_vec_index_of(values, needle, start=0):
    for position in range(max(0, start), len(values)):
        if values[position] == needle:
            return position
    return -1


def _runtime_vec_last_index_of(values, needle):
    for position in range(len(values) - 1, -1, -1):
        if values[position] == needle:
            return position
    return -1


def _runtime_vec_every(values, predicate) -> bool:
    return all(predicate(value) for value in values)


def _runtime_vec_find_last(values, predicate):
    for value in reversed(values):
        if predicate(value):
            return value
    return None


def _runtime_vec_find_last_index(values, predicate) -> int:
    for position in range(len(values) - 1, -1, -1):
        if predicate(values[position]):
            return position
    return -1


def _runtime_vec_reduce_right(values, function, initial=None):
    source = list(reversed(values))
    if initial is None:
        if not source:
            raise TypeError("reduce of empty array with no initial value")
        accumulator = source[0]
        rest = source[1:]
    else:
        accumulator = initial
        rest = source
    for value in rest:
        accumulator = function(accumulator, value)
    return accumulator


def _string_char_index(value, byte_index):
    encoded = value.encode("utf-8")
    if byte_index < 0 or byte_index > len(encoded):
        raise ValueError("String index out of bounds")
    if byte_index < len(encoded) and encoded[byte_index] & 0xC0 == 0x80:
        raise ValueError("String index is not a char boundary")
    return len(encoded[:byte_index].decode("utf-8"))


def _string_range_bounds(value, start, end, inclusive):
    start_byte = 0 if start is None else start
    end_byte = (
        len(value.encode("utf-8")) if end is None else end + 1 if inclusive else end
    )
    first = _string_char_index(value, start_byte)
    last = _string_char_index(value, end_byte)
    if first > last:
        raise ValueError("String range starts after it ends")
    return first, last


def _runtime_string_replace_range(value, start, end, inclusive, replacement):
    first, last = _string_range_bounds(value, start, end, inclusive)
    return value[:first] + replacement + value[last:]


def _runtime_string_insert_str(value, index, part):
    position = _string_char_index(value, index)
    return value[:position] + part + value[position:]


def _runtime_string_push(value, character):
    return value + character


def _runtime_string_insert(value, index, character):
    position = _string_char_index(value, index)
    return value[:position] + character + value[position:]


def _runtime_string_remove(value, index):
    position = _string_char_index(value, index)
    return value[:position] + value[position + 1 :], value[position]


def _runtime_string_truncate(value, length):
    return value[: _string_char_index(value, length)]


def _runtime_string_split_at(value, index):
    position = _string_char_index(value, index)
    return value[:position], value[position:]


def _runtime_string_split_off(value, index):
    position = _string_char_index(value, index)
    return value[:position], value[position:]


def _runtime_string_retain(value, predicate):
    return "".join(character for character in value if predicate(character))


def _runtime_string_match_indices(value, pattern, *, reverse):
    if not pattern:
        return []
    matches = []
    offset = 0
    while True:
        found = value.find(pattern, offset)
        if found < 0:
            break
        matches.append((len(value[:found].encode("utf-8")), pattern))
        offset = found + len(pattern)
    return list(reversed(matches)) if reverse else matches


def _runtime_string_split_inclusive(value, separator, *, reverse):
    if not separator:
        return [value]
    parts = value.split(separator)
    result = [part + separator for part in parts[:-1]]
    if parts[-1]:
        result.append(parts[-1])
    return list(reversed(result)) if reverse else result


_STRING_MUTATORS = frozenset(
    {
        "insert",
        "insert_str",
        "remove",
        "replace_range",
        "retain",
        "split_off",
        "truncate",
        "push",
    }
)
_STRING_VALUE_MUTATORS = frozenset({"remove", "split_off"})


def _runtime_parse(value):
    try:
        return _Result.from_ok(int(value))
    except ValueError as exc:
        return _Result.from_err(str(exc))


def _runtime_char_is_ascii_control(value):
    code = ord(value)
    return code < 0x20 or code == 0x7F


def _runtime_char_eq_ignore_ascii_case(value, other):
    if len(value) != 1 or len(other) != 1:
        return False
    if value.isascii() and other.isascii():
        return value.lower() == other.lower()
    return value == other


def _runtime_char_is_ascii_hexdigit(value):
    return len(value) == 1 and (
        "0" <= value <= "9" or "a" <= value <= "f" or "A" <= value <= "F"
    )


def _runtime_char_is_control(value):
    code = ord(value)
    return code < 0x20 or 0x7F <= code <= 0x9F


def _runtime_char_len_utf16(value):
    return 2 if ord(value) > 0xFFFF else 1


def _runtime_char_len_utf8(value):
    return len(value.encode("utf-8"))


def _runtime_char_is_ascii_punctuation(value):
    return (
        len(value) == 1
        and value.isascii()
        and value.isprintable()
        and not value.isalnum()
        and value != " "
    )


def _runtime_char_is_ascii_lowercase(value):
    return len(value) == 1 and "a" <= value <= "z"


def _runtime_char_is_ascii_uppercase(value):
    return len(value) == 1 and "A" <= value <= "Z"


def _runtime_char_is_ascii_whitespace(value):
    return len(value) == 1 and value in " \t\n\r\x0c"


def _runtime_char_is_ascii_alphanumeric(value):
    return len(value) == 1 and value.isascii() and value.isalnum()


def _runtime_char_is_ascii_digit(value):
    return len(value) == 1 and "0" <= value <= "9"


def _runtime_char_is_ascii_alphabetic(value):
    return len(value) == 1 and ("A" <= value <= "Z" or "a" <= value <= "z")


def _runtime_char_to_digit(value, radix):
    if len(value) != 1:
        return _Option.none()
    character = value
    if "0" <= character <= "9":
        digit = ord(character) - ord("0")
    elif "a" <= character <= "z":
        digit = ord(character) - ord("a") + 10
    elif "A" <= character <= "Z":
        digit = ord(character) - ord("A") + 10
    else:
        return _Option.none()
    if 2 <= radix <= 36 and digit < radix:
        return _Option.some(digit)
    return _Option.none()


class _ResultErrSentinel(Exception):
    def __init__(self, result):
        self.result = result


class _OptionNoneSentinel(Exception):
    """`Option ?` met `None`: leave the function with `None`.

    The carrier check (`question_marks`) only refuses a `?` whose two sides are
    different carriers, so `?` on an `Option` inside an `Option`-returning
    function is legal and has to propagate. A sentinel is what a plain Python
    function cannot otherwise do -- `return` from an expression.
    """


def _hashset_new():
    """A fresh set through a helper, so a binding named `set` cannot capture it."""
    return set()


def _raise(value, *, line=None, col=None):
    """`raise err;` needs a statement, so the expression calls this.

    The position rides on the value: an exception that escapes to the CLI is
    reported with the line that raised it, not with `<unknown>`.
    """
    try:
        value.rust_line = line
        value.rust_col = col
        if not getattr(value, "runtime_failure", False):
            value.runtime_failure = True
            # The diagnostic code is kept in `runtime_code`, not in `code`: a
            # declared error type may have a field called `code`, and `raise
            # Bad { code: 2 }` must still answer 2 inside `handle e: Bad`.
            value.runtime_code = "E002"
            if not _declares_field(value, "code"):
                value.code = "E002"
            value.help_text = "handle the exception, or stop raising it"
    except AttributeError:
        pass
    raise value


def _declares_field(value, name):
    """True when the program itself gave this exception object a `name` field."""
    fields = getattr(type(value), "__dataclass_fields__", None)
    if fields and name in fields:
        return True
    return name in getattr(value, "__dict__", {})


def _runtime_print_text(value, debug=False):
    """Render one `print` value the way the native lane renders it."""
    if inspect.iscoroutine(value) or inspect.isawaitable(value):
        # Printing the awaitable itself is the same misuse as arithmetic on it:
        # `<coroutine object work at 0x...>` is the object's address, not the
        # function's result. Close it so the interpreter does not also warn
        # that it was never awaited, then let the CLI name the mistake.
        closer = getattr(value, "close", None)
        if callable(closer):
            closer()
        raise TypeError(
            "cannot print a coroutine: the value is an awaitable, "
            "not the async function's result"
        )
    if debug:
        return _runtime_debug(value)
    written = getattr(type(value), "__dict__", {}).get("to_display")
    if callable(written):
        return str(value.to_display())
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        return _runtime_debug(value)
    fields = getattr(type(value), "__dataclass_fields__", None)
    if fields:
        return _runtime_debug(value)
    if value is None:
        return "None"
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        if value.is_integer() and abs(value) < 1e16:
            return str(int(value))
    return _fmt(value)


def _builtin_format(fmt, values):
    """Fill `{}` holes in a print format string."""
    from string import Formatter

    parts = []
    index = 0
    for literal, _field, spec, _conv in Formatter().parse(fmt):
        parts.append(literal)
        if _field is None:
            continue
        value = values[index]
        index += 1
        if spec:
            parts.append(format(value, spec))
        else:
            parts.append(_runtime_print_text(value))
    return "".join(parts)


def _builtin_print(
    values, sep=" ", end="\n", debug=False, stderr=False, fallible=False
):
    """Backend for `print`, `eprint` and friends.

    The infallible forms keep the historical unit result: a closed stdout is a
    host failure, not a value the program is expected to match on.  The
    ``try_`` forms return ``Result<(), IOError>`` so a caller can handle the
    write error with ``?`` or ``match``.
    """
    text = sep.join(_runtime_print_text(value, debug) for value in values)
    stream = sys.stderr if stderr else sys.stdout
    if not fallible:
        stream.write(text + end)
        stream.flush()
        return None
    try:
        stream.write(text + end)
        stream.flush()
    except OSError as error:
        return _Result.from_err(str(error))
    return _Result.from_ok(None)


def _fmt(value):
    """The text a format-string hole contributes, matching how print shows it."""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        if value.is_integer() and abs(value) < 1e16:
            return str(int(value))
    return str(value)


def _seq_remove(container, value):
    """Index removal for a list, value removal for everything set-like."""
    if isinstance(container, list):
        return container.pop(int(value))
    method = getattr(container, "remove", None)
    if method is not None:
        return method(value)
    return container.pop(int(value))


def _f64_is_nan(value):
    """`math.isnan` is the builtin form of the one test only NaN passes."""
    return math.isnan(float(value))


def _f64_is_infinite(value):
    return value == float("inf") or value == float("-inf")


def _f64_is_finite(value):
    return not _f64_is_nan(value) and not _f64_is_infinite(value)


def _result_block(body):
    """Run a `try { ... }` body and keep its `?` errors inside the block.

    The body is a lambda, so `?` raises the same sentinel the enclosing
    function would have caught; catching it here is what makes the block
    produce `Err(e)` instead of returning from the function.
    """
    try:
        value = body()
    except _ResultErrSentinel as sentinel:
        return sentinel.result
    # The block tail is already a `Result` whenever the source writes `Ok(..)`
    # or `Err(..)` there; wrapping that again produced `Ok(Ok(5))` and every
    # `match` on the block bound the inner `Result`. A non-`Result` tail is
    # still lifted, because a plain value in a `try` block is `Ok(value)`.
    if isinstance(value, _Result):
        return value
    return _Result.from_ok(value)


class _StaticBox:
    """A `static mut` binding: one box per declaration, read and written in place."""

    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value


class _MutCell:
    """A scalar binding whose address was taken: one cell, read and written in place."""

    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class _BinaryHeap:
    """Max-heap: `heapq` is a min-heap, so values are stored negated."""

    __slots__ = ("_items",)

    def __init__(self):
        self._items = []

    def push(self, value):
        heapq.heappush(self._items, -value)

    def pop(self):
        if not self._items:
            return _Option.none()
        return _Option.some(-heapq.heappop(self._items))

    def peek(self):
        if not self._items:
            return _Option.none()
        return _Option.some(-self._items[0])

    def len(self):
        return len(self._items)

    def __len__(self):
        # `.len()` lowers to the host `len()` builtin, so the container also
        # has to answer the protocol.
        return len(self._items)

    def is_empty(self):
        return not self._items

    def clear(self):
        self._items.clear()

    def into_sorted_vec(self):
        return sorted(-value for value in self._items)


class _OnceLock:
    """A static cell initialised exactly once, first caller wins."""

    __slots__ = ("_init", "_value")

    _UNSET = object()

    def __init__(self):
        self._value = _OnceLock._UNSET
        self._init = None

    def get_or_init(self, init):
        if self._value is _OnceLock._UNSET:
            self._value = init()
            self._init = init
        return self._value

    def get(self):
        if self._value is _OnceLock._UNSET:
            return _Option.none()
        return _Option.some(self._value)


# What `_Option` answers directly, so a `.` after a `?.` chain can be judged.
# Filled from the class itself at module import (see the assignment after
# `class _Option`), so a member the wrapper gains is a member the check knows.
_OPTION_MEMBERS: frozenset[str] = frozenset()


def _option_member_names(cls: type) -> frozenset[str]:
    """The instance methods `_Option` answers, read off the class itself.

    A `.` after a `?.` hop is checked against this set, and the set used to be
    copied by hand from the class below — a list that can silently lose a
    member the class gained. `inspect.getmembers(cls, isfunction)` keeps plain
    functions only, so `some`/`none` (classmethods) and `__eq__`/`__repr__`
    (dunders) stay out: `opt.is_some()` is a call on the wrapper, while
    `Option::some(x)` is a constructor and `opt.some()` was never legal.
    """
    import inspect

    return frozenset(
        name
        for name, _member in inspect.getmembers(cls, inspect.isfunction)
        if not name.startswith("_")
    )


# Methods the language rewrites for any value, so they survive on an `Option`.
_OPTION_PASSTHROUGH_METHODS = frozenset({"clone", "into_iter", "to_owned"})
# `Option` methods the translator lowers to a free helper rather than to a
# method on `_Option` (`a.and(b)` becomes `_option_and(a, b)`), so they belong
# to the wrapper's API even though the class below never defines them.
_OPTION_HELPER_METHODS = frozenset({"and", "or", "xor"})

# R1-5: the container and string types whose surface this backend owns. A
# method typo on one of these is refused at translate time instead of becoming
# a run-time `'list' object has no attribute 'lengh'`.
_CONTAINER_TYPES = frozenset(
    {"Vec", "VecDeque", "String", "str", "BTreeMap", "HashMap"}
)
# Names that are real methods even though no dispatch entry lists them: they
# rewrite to a free function or pass through to the host object unchanged.
_METHOD_REWRITES = frozenset(
    {
        "as_mut_slice",
        "as_slice",
        "as_str",
        "clone",
        "into_iter",
        "iter",
        "len",
        "next",
        "to_owned",
    }
)
# The host object each container type lowers to. A `Vec` is a `list` at run
# time and the tail of the dispatcher emits `recv.method(...)` verbatim, so the
# host's own surface (`reverse`, `sort`, `clear`, ...) is part of the language
# surface even when no branch names it. Reading it off the type keeps the
# method check honest about what really runs.
_HOST_TYPES: dict[str, type] = {
    "Vec": list,
    "String": str,
    "str": str,
    "BTreeMap": dict,
    "HashMap": dict,
}


def _body_tries(block: Block | None) -> bool:
    """Whether a function body contains a `?` anywhere."""
    if block is None:
        return False
    stack: list[object] = [block]
    while stack:
        node = stack.pop()
        if isinstance(node, Try):
            return True
        if dataclasses.is_dataclass(node) and not isinstance(node, type):
            for field in dataclasses.fields(node):
                if field.name in {"line", "col", "span"}:
                    continue
                stack.append(getattr(node, field.name, None))
        elif isinstance(node, (list, tuple)):
            stack.extend(node)
    return False


def _body_yields(block: Block | None) -> bool:
    """Whether a function body contains a `yield` or `yield from` anywhere."""
    if block is None:
        return False
    stack: list[object] = [block]
    while stack:
        node = stack.pop()
        if isinstance(node, (Yield, YieldFrom)):
            return True
        if dataclasses.is_dataclass(node) and not isinstance(node, type):
            for field in dataclasses.fields(node):
                if field.name in {"line", "col", "span"}:
                    continue
                stack.append(getattr(node, field.name, None))
        elif isinstance(node, (list, tuple)):
            stack.extend(node)
    return False


class _Option:
    __slots__ = ("_is_some", "_value")

    def __init__(self, is_some, value=None):
        self._is_some = is_some
        self._value = value

    @classmethod
    def some(cls, value):
        return cls(True, value)

    @classmethod
    def none(cls):
        return cls(False, None)

    def is_some(self):
        return self._is_some

    def is_none(self):
        return not self._is_some

    def unwrap(self):
        if not self._is_some:
            raise ValueError("called `Option::unwrap()` on a `None` value")
        return self._value

    def unwrap_or(self, default):
        return self._value if self._is_some else default

    def map(self, f):
        if self._is_some:
            return _Option.some(f(self._value))
        return _Option.none()

    def unwrap_or_else(self, f):
        return self._value if self._is_some else f()

    def and_then(self, f):
        return f(self._value) if self._is_some else _Option.none()

    def or_else(self, f):
        return self if self._is_some else f()

    def __try__(self):
        # `Option ?` carries the same carrier as the function's return, which
        # `question_marks` allows; the absence leaves the function as `None`.
        if self._is_some:
            return self._value
        raise _OptionNoneSentinel()

    def filter(self, predicate):
        return self if self._is_some and predicate(self._value) else _Option.none()

    def transpose(self):
        """`Option<Result<T, E>>` becomes `Result<Option<T>, E>`."""
        if not self._is_some:
            return _Result.from_ok(_Option.none())
        inner = self._value
        if not isinstance(inner, _Result):
            raise TypeError("Option::transpose expects an Option<Result<T, E>>")
        if inner._is_ok:
            return _Result.from_ok(_Option.some(inner._value))
        return _Result.from_err(inner._value)

    def zip(self, other):
        if not isinstance(other, _Option):
            raise TypeError("Option::zip expects an Option argument")
        if self._is_some and other._is_some:
            return _Option.some((self._value, other._value))
        return _Option.none()

    def iter(self):
        return [self._value] if self._is_some else []

    def __iter__(self):
        # An `Option` is a zero-or-one sequence, which is why `for v in opt`
        # and `opt.into_iter()` both work in the languages this mirrors. The
        # transpiled `into_iter()` hands the wrapper itself back, so without
        # this hook `for v in opt.into_iter()` raised a bare TypeError.
        if self._is_some:
            yield self._value

    def insert(self, value):
        self._is_some = True
        self._value = value
        return self._value

    def get_or_insert(self, value):
        if not self._is_some:
            self._is_some = True
            self._value = value
        return self._value

    def get_or_insert_with(self, factory):
        if not self._is_some:
            self._is_some = True
            self._value = factory()
        return self._value

    def map_or(self, default, f):
        return f(self._value) if self._is_some else default

    def map_or_else(self, default_factory, f):
        return f(self._value) if self._is_some else default_factory()

    def is_some_and(self, predicate):
        return self._is_some and predicate(self._value)

    def is_none_or(self, predicate):
        return (not self._is_some) or predicate(self._value)

    def replace(self, value):
        previous = _Option(self._is_some, self._value)
        self._is_some = True
        self._value = value
        return previous

    def take(self):
        previous = _Option(self._is_some, self._value)
        self._is_some = False
        self._value = None
        return previous

    def ok_or(self, error):
        return (
            _Result.from_ok(self._value) if self._is_some else _Result.from_err(error)
        )

    def ok_or_else(self, error_factory):
        return (
            _Result.from_ok(self._value)
            if self._is_some
            else _Result.from_err(error_factory())
        )

    def __eq__(self, other):
        if not isinstance(other, _Option):
            return NotImplemented
        if self._is_some != other._is_some:
            return False
        return self._value == other._value

    def __repr__(self):
        if self._is_some:
            return f"Some({self._value!r})"
        return "None"

    def __format__(self, spec):
        """`{}` and `{:?}` both show the structure; other specs pad the text.

        Without this, `f"{opt:?}"` raises `TypeError: unsupported format string
        passed to _Option.__format__`, so `println!("{:?}", some_option)` failed
        even though `println!("{}", ...)` worked.
        """
        if spec in ("", "?"):
            return repr(self)
        return format(repr(self), spec)


_OPTION_MEMBERS = _option_member_names(_Option)


# `derive(Hash)` and `derive(Ord)` promise a total order and a hash, and a
# `f64` has neither: NaN breaks both, and Rust has no `Ord` for it at all.
_ORDERED_FIELD_TYPES = frozenset({"i64", "bool", "String"})

_SUPPORTED_DERIVES = frozenset(
    {"Copy", "Debug", "Clone", "PartialEq", "Eq", "Hash", "Ord"}
)

# `derive(Copy)` is only honest for a struct the language can duplicate bit for
# bit; a String field owns a heap value on every backend.
_COPY_FIELD_TYPES = frozenset(
    {
        "i8",
        "i16",
        "i32",
        "i64",
        "i128",
        "u8",
        "u16",
        "u32",
        "u64",
        "u128",
        "isize",
        "usize",
        "f32",
        "f64",
        "bool",
        "char",
    }
)

#: Byte width of each scalar a union field may have. `usize`/`isize` are
#: replaced by the target width when a union is registered.
_UNION_FIELD_WIDTHS: dict[str, int] = {
    "i8": 1,
    "i16": 2,
    "i32": 4,
    "i64": 8,
    "u8": 1,
    "u16": 2,
    "u32": 4,
    "u64": 8,
    "usize": 8,
    "isize": 8,
    "f32": 4,
    "f64": 8,
    "bool": 1,
}


class _VecDeque:
    """A double-ended queue; `VecDeque<T>` lowers to it on the python lane.

    `push_front` is `list.insert(0, ...)` and is linear, which is the honest
    cost of modelling a ring buffer with a Python list. The methods that
    return `Option` return the same `_Option` the rest of the lane uses, so
    `while let Some(x) = q.pop_front()` reads identically to a `Vec`.
    """

    __slots__ = ("_items",)

    def __init__(self, items=None):
        self._items = list(items or [])

    def push_back(self, value):
        self._items.append(value)

    def push_front(self, value):
        self._items.insert(0, value)

    def pop_back(self):
        if not self._items:
            return _Option.none()
        return _Option.some(self._items.pop())

    def pop_front(self):
        if not self._items:
            return _Option.none()
        return _Option.some(self._items.pop(0))

    def front(self):
        if not self._items:
            return _Option.none()
        return _Option.some(self._items[0])

    def back(self):
        if not self._items:
            return _Option.none()
        return _Option.some(self._items[-1])

    def get(self, index):
        position = int(index)
        if 0 <= position < len(self._items):
            return _Option.some(self._items[position])
        return _Option.none()

    def get_mut(self, index):
        return self.get(index)

    def __len__(self):
        return len(self._items)

    def __getitem__(self, index):
        return self._items[index]

    def __setitem__(self, index, value):
        self._items[index] = value

    def __iter__(self):
        return iter(list(self._items))

    def iter(self):
        return iter(list(self._items))

    def into_iter(self):
        return iter(list(self._items))

    def clear(self):
        self._items.clear()

    def contains(self, value):
        return value in self._items

    def remove(self, value):
        for index, item in enumerate(self._items):
            if item == value:
                return _Option.some(self._items.pop(index))
        return _Option.none()

    def extend(self, values):
        self._items.extend(list(values))

    def append(self, value):
        self._items.append(value)

    def rotate_left(self, n):
        count = int(n) % len(self._items) if self._items else 0
        self._items = self._items[count:] + self._items[:count]

    def rotate_right(self, n):
        count = int(n) % len(self._items) if self._items else 0
        self._items = (
            self._items[len(self._items) - count :]
            + self._items[: len(self._items) - count]
        )

    def __repr__(self):
        return f"VecDeque({self._items!r})"


class _LinkedList:
    """A sequence with cheap ends; `LinkedList<T>` lowers to it.

    Python lists make `push_front` linear, so this model is a list whose
    contract only promises what a real linked list promises: both ends stay
    cheap, and there is no indexed access, because the real container has none.
    """

    __slots__ = ("_items",)

    def __init__(self, items=None):
        self._items = list(items or [])

    def push_back(self, value):
        self._items.append(value)

    def push_front(self, value):
        self._items.insert(0, value)

    def pop_back(self):
        if not self._items:
            return _Option.none()
        return _Option.some(self._items.pop())

    def pop_front(self):
        if not self._items:
            return _Option.none()
        return _Option.some(self._items.pop(0))

    def front(self):
        if not self._items:
            return _Option.none()
        return _Option.some(self._items[0])

    def back(self):
        if not self._items:
            return _Option.none()
        return _Option.some(self._items[-1])

    def is_empty(self):
        return not self._items

    def contains(self, value):
        return value in self._items

    def remove(self, value):
        for index, item in enumerate(self._items):
            if item == value:
                return _Option.some(self._items.pop(index))
        return _Option.none()

    def extend(self, values):
        self._items.extend(list(values))

    def append(self, value):
        self._items.append(value)

    def clear(self):
        self._items.clear()

    def iter(self):
        return iter(list(self._items))

    def into_iter(self):
        return iter(list(self._items))

    def __len__(self):
        return len(self._items)

    def __iter__(self):
        return iter(list(self._items))

    def __repr__(self):
        return f"LinkedList({self._items!r})"


def _frozenset_items(value):
    """The element set of anything set-like, so `union` accepts both flavours."""
    if isinstance(value, _FrozenSet):
        return value._items
    if isinstance(value, (set, frozenset)):
        return frozenset(value)
    return frozenset(value)


class _FrozenSet:
    """An immutable set; `FrozenSet<T>` lowers to python's `frozenset`.

    Being immutable makes it hashable, which is the point: a `FrozenSet` may
    be a map key, while a `HashSet` may not.
    """

    __slots__ = ("_items",)

    def __init__(self, items=()):
        self._items = frozenset(items)

    @classmethod
    def from_vec(cls, values):
        return cls(values)

    def contains(self, value):
        return value in self._items

    def is_empty(self):
        return not self._items

    def len(self):
        return len(self._items)

    def iter(self):
        return iter(sorted(self._items, key=repr))

    def union(self, other):
        return _FrozenSet(self._items | _frozenset_items(other))

    def intersection(self, other):
        return _FrozenSet(self._items & _frozenset_items(other))

    def difference(self, other):
        return _FrozenSet(self._items - _frozenset_items(other))

    def __len__(self):
        return len(self._items)

    def __iter__(self):
        return iter(sorted(self._items, key=repr))

    def __hash__(self):
        return hash(self._items)

    def __eq__(self, other):
        if isinstance(other, _FrozenSet):
            return self._items == other._items
        return NotImplemented

    def __repr__(self):
        return f"FrozenSet({sorted(self._items, key=repr)!r})"


def _bitset_items(value):
    """The index set of anything bitset-like, for `union` and `intersection`."""
    if isinstance(value, _BitSet):
        return value._bits
    return {int(bit) for bit in value}


class _BitSet:
    """A set of non-negative integers; `BitSet` lowers to a set of indices.

    The bit lives in the index, so membership is `index in bits` and the number
    of set bits is the size. Python keeps this as a real set of integers, which
    also gives ascending iteration for free.
    """

    __slots__ = ("_bits",)

    def __init__(self, bits=None):
        self._bits = {int(bit) for bit in (bits or ())}

    def set(self, index):
        self._bits.add(int(index))

    def insert(self, index):
        self._bits.add(int(index))

    def remove(self, index):
        self._bits.discard(int(index))

    def clear_bit(self, index):
        self._bits.discard(int(index))

    def test(self, index):
        return int(index) in self._bits

    def contains(self, index):
        return int(index) in self._bits

    def count(self):
        return len(self._bits)

    def is_empty(self):
        return not self._bits

    def clear(self):
        self._bits.clear()

    def iter(self):
        return iter(sorted(self._bits))

    def union(self, other):
        return _BitSet(self._bits | _bitset_items(other))

    def intersection(self, other):
        return _BitSet(self._bits & _bitset_items(other))

    def __len__(self):
        return len(self._bits)

    def __iter__(self):
        return iter(sorted(self._bits))

    def __repr__(self):
        return f"BitSet({sorted(self._bits)!r})"


class _Result:
    __slots__ = ("_is_ok", "_value")

    def __init__(self, is_ok, value=None):
        self._is_ok = is_ok
        self._value = value

    @classmethod
    def from_ok(cls, value):
        return cls(True, value)

    @classmethod
    def from_err(cls, value):
        return cls(False, value)

    def is_ok(self):
        return self._is_ok

    def is_err(self):
        return not self._is_ok

    def ok(self):
        return _Option.some(self._value) if self._is_ok else _Option.none()

    def err(self):
        return _Option.none() if self._is_ok else _Option.some(self._value)

    def transpose(self):
        """`Result<Option<T>, E>` becomes `Option<Result<T, E>>`."""
        if not self._is_ok:
            return _Option.some(self)
        inner = self._value
        if not isinstance(inner, _Option):
            raise TypeError("Result::transpose expects a Result<Option<T>, E>")
        if inner._is_some:
            return _Option.some(_Result.from_ok(inner._value))
        return _Option.none()

    def and_then(self, f):
        return f(self._value) if self._is_ok else self

    def or_else(self, f):
        return self if self._is_ok else f(self._value)

    def __try__(self):
        if not self._is_ok:
            raise _ResultErrSentinel(self)
        return self._value

    def context(self, message):
        if self._is_ok:
            return self
        return _Result.from_err(f"{message}: {self._value}")

    def map_err(self, f):
        if self._is_ok:
            return self
        return _Result.from_err(f(self._value))

    def map(self, f):
        if self._is_ok:
            return _Result.from_ok(f(self._value))
        return self

    def unwrap(self):
        if not self._is_ok:
            raise RuntimeError(
                f"called `Result::unwrap()` on an `Err` value: {self._value!r}"
            )
        return self._value

    def unwrap_err(self):
        if self._is_ok:
            raise RuntimeError(
                f"called `Result::unwrap_err()` on an `Ok` value: {self._value!r}"
            )
        return self._value

    def expect(self, message):
        if not self._is_ok:
            raise RuntimeError(f"{message}: {self._value!r}")
        return self._value

    def expect_err(self, message):
        if self._is_ok:
            raise RuntimeError(f"{message}: {self._value!r}")
        return self._value

    def is_ok_and(self, predicate):
        return self._is_ok and predicate(self._value)

    def is_err_and(self, predicate):
        return (not self._is_ok) and predicate(self._value)

    def map_or(self, default, f):
        return f(self._value) if self._is_ok else default

    def and_(self, other):
        return other if self._is_ok else self

    def or_(self, other):
        return self if self._is_ok else other

    def unwrap_or(self, default):
        return self._value if self._is_ok else default

    def unwrap_or_else(self, f):
        return self._value if self._is_ok else f(self._value)

    def __eq__(self, other):
        if not isinstance(other, _Result):
            return NotImplemented
        if self._is_ok != other._is_ok:
            return False
        return self._value == other._value

    def __repr__(self):
        if self._is_ok:
            return f"Ok({self._value!r})"
        return f"Err({self._value!r})"

    def __format__(self, spec):
        """`{}` and `{:?}` both show the structure; other specs pad the text."""
        if spec in ("", "?"):
            return repr(self)
        return format(repr(self), spec)


# ---------------------------------------------------------------------------
# Host seam for std:fs. Compiled programs only reach these helpers when the
# backend was created in trusted mode; the native backend exposes the same
# five operations through its runtime prefix.
# ---------------------------------------------------------------------------


def _host_lookup(name: str) -> ast.expr:
    """`globals()["__tcp_send"]`, for a host seam called by name.

    Python mangles an identifier that starts with two underscores and is written
    inside a class body: a call to `__tcp_send` emitted into a generated method
    becomes `self._Connection__tcp_send`, which does not exist. Looking the name
    up in `globals()` sidesteps the mangling rule, because the name is a string
    constant rather than an identifier.
    """
    return ast.Subscript(
        value=ast.Call(
            func=ast.Name(id="globals", ctx=ast.Load()), args=[], keywords=[]
        ),
        slice=ast.Constant(value=name),
        ctx=ast.Load(),
    )


_FS_HELPERS = frozenset(
    {
        "__fs_read_text",
        "__fs_write_text",
        "__fs_read_bytes",
        "__fs_write_bytes",
        "__fs_append_text",
        "__fs_exists",
        "__fs_remove",
        "__fs_create_dir",
        "__fs_metadata_size",
        "__fs_is_file",
        "__fs_is_dir",
        "__http_send",
        "__tcp_exchange",
        "__tls_exchange",
        "__tcp_connect",
        "__tcp_send",
        "__tcp_recv",
        "__tcp_close",
        "__chr",
        "__selenium_open",
        "__selenium_goto",
        "__selenium_wait_css",
        "__selenium_query_all_css",
        "__selenium_query_all_css_in",
        "__selenium_get_attr",
        "__selenium_execute_js",
        "__selenium_get_title",
        "__selenium_scroll_to",
        "__selenium_scroll_into_view",
        "__selenium_clear",
        "__selenium_wait_ready",
        "__selenium_click",
        "__selenium_send_keys",
        "__selenium_text",
        "__selenium_html",
        "__selenium_screenshot",
        "__selenium_back",
        "__selenium_forward",
        "__selenium_refresh",
        "__selenium_current_url",
        "__selenium_find",
        "__selenium_find_all",
        "__selenium_find_in",
        "__selenium_find_all_in",
        "__selenium_capabilities",
        "__selenium_get_cookies",
        "__selenium_add_cookie",
        "__selenium_delete_cookie",
        "__selenium_delete_all_cookies",
        "__selenium_get_storage",
        "__selenium_set_storage",
        "__selenium_remove_storage",
        "__selenium_window_rect",
        "__selenium_set_window_rect",
        "__selenium_maximize_window",
        "__selenium_element_is_displayed",
        "__selenium_element_is_enabled",
        "__selenium_element_is_selected",
        "__selenium_element_tag_name",
        "__selenium_element_rect",
        "__selenium_hover",
        "__selenium_double_click",
        "__selenium_submit",
        "__selenium_alert_text",
        "__selenium_alert_accept",
        "__selenium_alert_dismiss",
        "__selenium_alert_send_keys",
        "__selenium_frame_count",
        "__selenium_switch_frame",
        "__selenium_switch_frame_by_element",
        "__selenium_default_content",
        "__selenium_parent_frame",
        "__selenium_window_handles",
        "__selenium_current_window",
        "__selenium_switch_window",
        "__selenium_new_tab",
        "__selenium_close_window",
        "__selenium_select",
        "__selenium_select_options",
        "__selenium_select_is_multiple",
        "__selenium_upload",
        "__selenium_drag_and_drop",
        "__selenium_right_click",
        "__selenium_click_and_hold",
        "__selenium_context_click",
        "__selenium_move_to_element",
        "__selenium_move_by_offset",
        "__selenium_pause",
        "__selenium_key_down",
        "__selenium_key_up",
        "__selenium_wait_url",
        "__selenium_wait_title",
        "__selenium_wait_clickable",
        "__selenium_wait_stale",
        "__selenium_css_value",
        "__selenium_get_property",
        "__selenium_element_screenshot",
        "__selenium_add_cookie_full",
        "__selenium_wait_css_condition",
        "__selenium_wait_any_css",
        "__selenium_wait_count",
        "__selenium_wait_text",
        "__selenium_wait_url_equals",
        "__selenium_wait_title_equals",
        "__selenium_set_timeout",
        "__selenium_execute_async_js",
        "__selenium_get_attributes",
        "__selenium_find_by_text",
        "__selenium_find_all_by_text",
        "__selenium_drag_and_drop_offset",
        "__selenium_screenshot_to_file",
        "__selenium_print_pdf",
        "__selenium_set_download_dir",
        "__selenium_element_is_stale",
        "__selenium_alert_present",
        "__selenium_capabilities_detailed",
        "__selenium_quit",
        "__selenium_screenshot_base64",
        "__selenium_get_pdf",
        "__selenium_log_types",
        "__selenium_get_log",
        "__selenium_clear_console_log",
        "__selenium_network_conditions",
        "__selenium_set_network_conditions",
        "__selenium_storage_keys",
        "__selenium_clear_storage",
        "__selenium_storage_contains",
        "__selenium_storage_size",
        "__selenium_storage_all",
        "__selenium_active_element",
        "__selenium_shadow_root",
        "__selenium_shadow_root_all",
        "__selenium_is_closed",
        "__selenium_quit_all",
        "__selenium_element_screenshot_to_file",
        "__selenium_execute_cdp",
        "__selenium_execute_js_element",
        "__selenium_execute_js_typed",
        "__selenium_execute_js_element_typed",
        "__selenium_find_by_text_exact",
        "__selenium_find_all_by_text_exact",
        "__selenium_find_by_text_matches",
        "__selenium_find_all_by_text_matches",
        "__selenium_accessible_name",
        "__selenium_aria_role",
        "__selenium_aria_snapshot",
        "__selenium_release",
        "__selenium_release_all",
        "__selenium_click_and_wait_navigation",
        "__selenium_add_cookie_same_site",
        "__selenium_write_private",
        "__selenium_upload_files",
        "__selenium_frame_depth",
        "__selenium_frame_path",
        "__selenium_restore_frame_path",
        "__selenium_switch_frame_name",
        "__selenium_recent_actions",
        "__selenium_block_urls",
        "__selenium_actionability",
        "__selenium_find_by_text_matches_in",
        "__selenium_find_all_by_text_matches_in",
        "__selenium_list_dir",
    }
)


# ---------------------------------------------------------------------------
# Host seam for std:http_urllib. The reference lane is the only one with a
# transport today; the other lanes either stub it (native returns an error) or
# do not build the module at all, so the contract here is deliberately narrow:
#
#     __http_send(method, url, headers, body, timeout_ms) -> Result<String, String>
#
# `headers` arrives as `name: value` lines, and the Ok payload is the same
# shape: a status line, the response header lines, a blank line, then the body
# verbatim. Neither side needs JSON, and HTTP forbids a newline inside a header
# name or value, so the line format cannot be ambiguous. A timeout is reported
# as exactly "timeout" so the module can map it to `HttpError::Timeout`.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Host seam for std:http_socket. This one is deliberately HTTP-blind: it opens
# a TCP connection, writes the bytes it was handed, and reads until the peer
# closes. Url splitting, the request line, the headers, the status line and the
# body framing all happen in `stdlib/http_socket.poly`.
#
#     __tcp_exchange(host, port, request, timeout_ms) -> Result<String, String>
#
# "Read until EOF" is the whole framing rule, which is why the module sends
# `Connection: close` on every request and refuses chunked replies instead of
# guessing. A timeout is reported as exactly "timeout", the same string
# `__http_send` uses, so both modules map it to `HttpError::Timeout`. The reply
# is decoded as UTF-8 with replacement: HTTP header syntax is ASCII and the
# bodies this transport is used for are text.
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Host seam for one string operation the language has no way to express: turn a
# code point into the character it names.
#
#     __chr(code) -> String
#
# A JSON string may carry `\u00e9`, and no combination of Polyglot's string
# methods can build that character from the integer 233 — `as char` is not a
# cast the language has, and a table of every code point is not a program
# anybody wants to compile. So the reference lane asks the host for the
# character and every other lane refuses the module that needs it, exactly as
# they refuse `__tcp_exchange`. An invalid scalar (negative, above U+10FFFF, or
# a surrogate) answers the empty string rather than a replacement character: the
# caller is a parser that will reject the escape it could not decode, and a
# silent U+FFFD would turn a malformed document into a plausible one.
# ---------------------------------------------------------------------------


def _host_chr(code: int) -> str:
    if code < 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
        return ""
    return chr(code)


_TCP_RESPONSE_LIMIT = 8 * 1024 * 1024


def _host_tcp_exchange(host: str, port: int, request: str, timeout_ms: int) -> _Result:
    import socket

    seconds = max(timeout_ms, 1) / 1000.0
    payload = request.encode("utf-8")
    received = bytearray()
    try:
        with socket.create_connection((host, int(port)), timeout=seconds) as sock:
            sock.settimeout(seconds)
            sock.sendall(payload)
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                received.extend(chunk)
                if len(received) > _TCP_RESPONSE_LIMIT:
                    return _Result.from_err(
                        f"the reply exceeded {_TCP_RESPONSE_LIMIT} bytes"
                    )
    except TimeoutError:
        return _Result.from_err("timeout")
    except (OSError, UnicodeError, ValueError) as error:
        return _Result.from_err(str(error))
    return _Result.from_ok(bytes(received).decode("utf-8", "replace"))


def _host_tls_exchange(host: str, port: int, request: str, timeout_ms: int) -> _Result:
    import socket
    import ssl

    seconds = max(timeout_ms, 1) / 1000.0
    payload = request.encode("utf-8")
    received = bytearray()
    try:
        with socket.create_connection((host, int(port)), timeout=seconds) as raw:
            raw.settimeout(seconds)
            context = ssl.create_default_context()
            with context.wrap_socket(raw, server_hostname=host) as sock:
                sock.sendall(payload)
                while True:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    received.extend(chunk)
                    if len(received) > _TCP_RESPONSE_LIMIT:
                        return _Result.from_err(
                            f"the reply exceeded {_TCP_RESPONSE_LIMIT} bytes"
                        )
    except TimeoutError:
        return _Result.from_err("timeout")
    except (OSError, UnicodeError, ValueError, ssl.SSLError) as error:
        return _Result.from_err(str(error))
    return _Result.from_ok(bytes(received).decode("utf-8", "replace"))


# ---------------------------------------------------------------------------
# Host seam for a byte-level HTTP client. `__tcp_exchange` below is one call that
# opens, writes, reads to EOF and closes, which cannot frame a message: the
# parser never sees bytes until the reply is over, so a chunked body and a
# keep-alive second message are both invisible to it. These four seams split
# that one call so `stdlib/http_connection.poly` can hand `std:http_core` the
# bytes as they arrive:
#
#     __tcp_connect(host, port, timeout_ms) -> Result<i64, String>
#     __tcp_send(handle, data)              -> Result<i64, String>   bytes written
#     __tcp_recv(handle, max_bytes, timeout_ms) -> Result<String, String>
#     __tcp_close(handle)                   -> Result<i64, String>
#
# A handle is an index into this module's own table, not a file descriptor, so
# a stale handle fails with "unknown handle" instead of closing some other
# socket. `recv` returns the empty string at EOF, which is how the connection
# layer tells "the peer closed" from "no bytes yet"; the latter is "timeout"
# exactly, matching every other seam here. Bytes are decoded as UTF-8 with
# replacement: headers are ASCII, and a body this transport is used for is text.
# ---------------------------------------------------------------------------

_TCP_HANDLES: dict[int, object] = {}
_TCP_NEXT_HANDLE = [0]


def _host_tcp_connect(host: str, port: int, timeout_ms: int) -> _Result:
    import socket

    seconds = max(timeout_ms, 1) / 1000.0
    try:
        sock = socket.create_connection((host, int(port)), timeout=seconds)
        sock.settimeout(seconds)
    except TimeoutError:
        return _Result.from_err("timeout")
    except (OSError, ValueError, UnicodeError) as error:
        return _Result.from_err(str(error))
    _TCP_NEXT_HANDLE[0] += 1
    handle = _TCP_NEXT_HANDLE[0]
    _TCP_HANDLES[handle] = sock
    return _Result.from_ok(handle)


def _host_tcp_send(handle: int, data: str) -> _Result:
    sock = _TCP_HANDLES.get(int(handle))
    if sock is None:
        return _Result.from_err("unknown handle")
    payload = data.encode("utf-8")
    try:
        sock.sendall(payload)
    except TimeoutError:
        return _Result.from_err("timeout")
    except OSError as error:
        return _Result.from_err(str(error))
    return _Result.from_ok(len(payload))


def _host_tcp_recv(handle: int, max_bytes: int, timeout_ms: int) -> _Result:
    sock = _TCP_HANDLES.get(int(handle))
    if sock is None:
        return _Result.from_err("unknown handle")
    limit = int(max_bytes)
    if limit <= 0:
        return _Result.from_err("max_bytes must be positive")
    try:
        sock.settimeout(max(timeout_ms, 1) / 1000.0)
        data = sock.recv(limit)
    except TimeoutError:
        return _Result.from_err("timeout")
    except OSError as error:
        return _Result.from_err(str(error))
    return _Result.from_ok(data.decode("utf-8", "replace"))


def _host_tcp_close(handle: int) -> _Result:
    sock = _TCP_HANDLES.pop(int(handle), None)
    if sock is None:
        return _Result.from_err("unknown handle")
    try:
        sock.close()
    except OSError as error:
        return _Result.from_err(str(error))
    return _Result.from_ok(1)


def _http_status_text(status: int, reason: str) -> str:
    return f"{status} {reason}"


def _host_http_send(
    method: str, url: str, headers: str, body: str, timeout_ms: int
) -> _Result:
    import socket
    import urllib.error
    import urllib.request

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        """Return the 3xx instead of following it: a redirect is a response."""

        def redirect_request(self, req, fp, code, msg, hdrs, newurl):
            return None

    lines = [line for line in headers.splitlines() if line.strip()]
    pairs: list[tuple[str, str]] = []
    for line in lines:
        name, _, value = line.partition(":")
        pairs.append((name.strip(), value.strip()))
    data = body.encode("utf-8") if body else None
    request = urllib.request.Request(url, data=data, method=method)
    for name, value in pairs:
        request.add_header(name, value)
    opener = urllib.request.build_opener(_NoRedirect)
    seconds = max(timeout_ms, 1) / 1000.0
    try:
        with opener.open(request, timeout=seconds) as response:
            payload = response.read().decode("utf-8", "replace")
            head = _http_status_text(response.status, response.reason or "")
            for name, value in response.headers.items():
                head = f"{head}\n{name}: {value}"
            return _Result.from_ok(f"{head}\n\n{payload}")
    except urllib.error.HTTPError as error:
        payload = error.read().decode("utf-8", "replace")
        head = _http_status_text(error.code, error.reason or "")
        for name, value in (error.headers or {}).items():
            head = f"{head}\n{name}: {value}"
        return _Result.from_ok(f"{head}\n\n{payload}")
    except urllib.error.URLError as error:
        reason = getattr(error, "reason", error)
        if isinstance(reason, socket.timeout) or "timed out" in str(reason):
            return _Result.from_err("timeout")
        return _Result.from_err(str(reason))
    except TimeoutError:
        return _Result.from_err("timeout")
    except (OSError, UnicodeError, ValueError) as error:
        return _Result.from_err(str(error))


def _fs_result(operation: str, path: str, action) -> _Result:
    try:
        return _Result.from_ok(action())
    except (OSError, UnicodeError, ValueError) as error:
        return _Result.from_err(f"{operation} {path!r}: {error}")


def _host_fs_read_text(path: str) -> _Result:
    from pathlib import Path

    return _fs_result("read", path, lambda: Path(path).read_text(encoding="utf-8"))


def _host_fs_write_text(path: str, contents: str) -> _Result:
    def write() -> None:
        from pathlib import Path

        Path(path).write_text(contents, encoding="utf-8")

    return _fs_result("write", path, write)


def _host_fs_read_bytes(path: str, offset: int, size: int) -> _Result:
    def read() -> list[int]:
        from pathlib import Path

        data = Path(path).read_bytes()
        start = max(0, int(offset))
        if int(size) < 0:
            return list(data[start:])
        return list(data[start : start + int(size)])

    return _fs_result("read", path, read)


def _host_fs_write_bytes(path: str, offset: int, data: list[int]) -> _Result:
    def write() -> None:
        from pathlib import Path

        payload = bytes(int(byte) & 0xFF for byte in data)
        target = Path(path)
        start = max(0, int(offset))
        if start == 0:
            target.write_bytes(payload)
            return
        try:
            current = bytearray(target.read_bytes())
        except FileNotFoundError:
            current = bytearray()
        if len(current) < start:
            current.extend(b"\x00" * (start - len(current)))
        current[start : start + len(payload)] = payload
        target.write_bytes(bytes(current))

    return _fs_result("write", path, write)


def _host_fs_append_text(path: str, contents: str) -> _Result:
    def append() -> None:
        from pathlib import Path

        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write(contents)

    return _fs_result("append", path, append)


def _host_fs_exists(path: str) -> bool:
    from pathlib import Path

    return Path(path).exists()


def _host_fs_remove(path: str) -> _Result:
    from pathlib import Path

    return _fs_result("remove", path, lambda: Path(path).unlink())


def _host_fs_create_dir(path: str) -> _Result:
    from pathlib import Path

    return _fs_result(
        "create_dir", path, lambda: Path(path).mkdir(parents=True, exist_ok=True)
    )


def _host_fs_metadata_size(path: str) -> _Result:
    from pathlib import Path

    return _fs_result("metadata", path, lambda: Path(path).stat().st_size)


def _host_fs_is_file(path: str) -> bool:
    from pathlib import Path

    return Path(path).is_file()


def _host_fs_is_dir(path: str) -> bool:
    from pathlib import Path

    return Path(path).is_dir()


def _host_time_now_ms() -> int:
    import time

    return time.time_ns() // 1_000_000


def _host_time_now_ns() -> int:
    import time

    return time.time_ns()


def _host_time_monotonic_ms() -> int:
    import time

    return time.monotonic_ns() // 1_000_000


def _host_time_monotonic_ns() -> int:
    import time

    return time.monotonic_ns()


def _host_time_sleep_ms(millis: int) -> None:
    import time

    if millis > 0:
        time.sleep(millis / 1000.0)


# ---------------------------------------------------------------------------
# Host seam for std:selenium. The seam is deliberately dumb: it starts a
# browser, moves it, asks it for one element, and reads text out of that
# element. Everything a caller can decide on its own (defaults, url validation,
# which timeout to use) lives in `stdlib/selenium.poly`, so the seam can be
# replaced by a fake without rewriting any of that.
#
#     __selenium_open(kind, headless, width, height, timeout_ms, proxy)
#         -> Result<i64, String>
#     __selenium_goto(handle, url) -> Result<(), String>
#     __selenium_wait_css(handle, selector, timeout_ms) -> Result<i64, String>
#     __selenium_click(element) -> Result<(), String>
#     __selenium_send_keys(element, text) -> Result<(), String>
#     __selenium_text(element) -> Result<String, String>
#     __selenium_html(handle) -> Result<String, String>
#     __selenium_screenshot(handle) -> Result<Vec<u8>, String>
#     __selenium_quit(handle) -> Result<(), String>
#
# Errors are `kind: detail` strings so the module can classify them without
# parsing prose: unsupported, invalid, not-installed, launch, navigation,
# timeout, element, detached, script.
#
# A missing `selenium` package is a failed *call*, not an import error: the
# reference lane must keep compiling programs that include `std:selenium` on a
# machine where no browser exists, and a caller has to be able to print the
# reason. The handle is an integer index into a registry rather than the driver
# object itself, because the language has no pointer type and a handle makes
# double-close and use-after-close diagnosable instead of undefined.
# ---------------------------------------------------------------------------

_SELENIUM_BROWSERS: dict[int, dict] = {}
_SELENIUM_NEXT_HANDLE = [0]
_SELENIUM_EXIT_CLEANUP_REGISTERED = [False]
_SELENIUM_NETWORK_SCRIPT = (
    "(function(){ if(window.__polyglot_inflight!==undefined) return;"
    " window.__polyglot_inflight=0;"
    " var f=window.fetch; if(f){ window.fetch=function(){"
    " window.__polyglot_inflight++; var p=f.apply(this,arguments);"
    " var done=function(){ window.__polyglot_inflight=Math.max(0,window.__polyglot_inflight-1); };"
    " if(p&&p.then){ p.then(done,done); } else { done(); } return p; }; }"
    " var x=window.XMLHttpRequest&&XMLHttpRequest.prototype;"
    " if(x&&x.send){ var s=x.send; x.send=function(){"
    " window.__polyglot_inflight++; this.addEventListener('loadend',done,{once:true});"
    " function done(){ window.__polyglot_inflight=Math.max(0,window.__polyglot_inflight-1); }"
    " return s.apply(this,arguments); }; } })();"
)


def _selenium_trace(record, label: str) -> None:
    if record is None:
        return
    trace = record.setdefault("trace", [])
    trace.append(str(label)[:300])
    if len(trace) > 200:
        del trace[: len(trace) - 200]


def _selenium_after_navigation(record) -> None:
    if record is None:
        return
    record["elements"] = {}
    record["frame_path"] = []


def _selenium_escape_field(text) -> str:
    return (
        str(text)
        .replace("\\", "\\\\")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def _selenium_close_remaining_browsers() -> None:
    """Close every browser still open when the program exits."""
    for handle in list(_SELENIUM_BROWSERS.keys()):
        record = _SELENIUM_BROWSERS.pop(handle, None)
        if not record:
            continue
        driver = record.get("driver")
        if driver is None:
            continue
        with contextlib.suppress(Exception):
            driver.quit()


def _selenium_register_exit_cleanup() -> None:
    if not _SELENIUM_EXIT_CLEANUP_REGISTERED[0]:
        atexit.register(_selenium_close_remaining_browsers)
        _SELENIUM_EXIT_CLEANUP_REGISTERED[0] = True


def _selenium_error(kind: str, detail: str) -> _Result:
    return _Result.from_err(f"{kind}: {detail}")


def _selenium_import():
    """Return the `webdriver` module, or None when selenium is not installed."""
    try:
        from selenium import webdriver
    except Exception:
        return None
    return webdriver


def _selenium_options(
    webdriver,
    kind: str,
    headless: bool,
    width: int,
    height: int,
    proxy: str,
    user_agent: str = "",
    download_dir: str = "",
    args=None,
    page_load_strategy: str = "normal",
    strict_file_interactability: bool = False,
    insecure_certs: bool = False,
    incognito: bool = False,
    language: str = "",
    binary_path: str = "",
    debugger_address: str = "",
    disable_images: bool = False,
    profile: str = "",
    mobile_device: str = "",
):
    extra_args = [str(item) for item in (args or [])]
    if kind == "chrome":
        options = webdriver.ChromeOptions()
        if headless:
            options.add_argument("--headless=new")
        options.add_argument(f"--window-size={int(width)},{int(height)}")
        if proxy:
            options.add_argument(f"--proxy-server={proxy}")
        if user_agent:
            options.add_argument(f"--user-agent={user_agent}")
        if download_dir:
            options.add_experimental_option(
                "prefs", {"download.default_directory": str(download_dir)}
            )
        for item in extra_args:
            options.add_argument(item)
        with contextlib.suppress(Exception):
            options.page_load_strategy = str(page_load_strategy)
        if strict_file_interactability:
            with contextlib.suppress(Exception):
                options.set_capability("strictFileInteractability", True)
        # Let get_log("browser") and get_log("performance") work, so
        # console_errors and failed_requests see real entries.
        with contextlib.suppress(Exception):
            options.set_capability(
                "goog:loggingPrefs", {"browser": "ALL", "performance": "ALL"}
            )
        return options
    if kind == "firefox":
        options = webdriver.FirefoxOptions()
        if headless:
            options.add_argument("-headless")
        with contextlib.suppress(Exception):
            options.set_preference("devtools.console.stdout.content", True)
        options.add_argument(f"--width={int(width)}")
        options.add_argument(f"--height={int(height)}")
        if proxy:
            host, _, port = proxy.partition(":")
            options.set_preference("network.proxy.type", 1)
            options.set_preference("network.proxy.http", host)
            if port:
                options.set_preference("network.proxy.http_port", int(port))
        if user_agent:
            options.set_preference("general.useragent.override", user_agent)
        if download_dir:
            options.set_preference("browser.download.dir", str(download_dir))
            options.set_preference("browser.download.folderList", 2)
        for item in extra_args:
            options.add_argument(item)
        with contextlib.suppress(Exception):
            options.page_load_strategy = str(page_load_strategy)
        if strict_file_interactability:
            with contextlib.suppress(Exception):
                options.set_capability("strictFileInteractability", True)
        return options
    options = webdriver.EdgeOptions()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument(f"--window-size={int(width)},{int(height)}")
    if proxy:
        options.add_argument(f"--proxy-server={proxy}")
    if user_agent:
        options.add_argument(f"--user-agent={user_agent}")
    if download_dir:
        options.add_experimental_option(
            "prefs", {"download.default_directory": str(download_dir)}
        )
    for item in extra_args:
        options.add_argument(item)
    with contextlib.suppress(Exception):
        options.page_load_strategy = str(page_load_strategy)
    if strict_file_interactability:
        with contextlib.suppress(Exception):
            options.set_capability("strictFileInteractability", True)
    with contextlib.suppress(Exception):
        options.set_capability(
            "goog:loggingPrefs", {"browser": "ALL", "performance": "ALL"}
        )
    return options


def _selenium_driver(handle: int):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return None
    return record["driver"]


def _host_selenium_open(
    kind: str,
    headless: bool,
    width: int,
    height: int,
    timeout_ms: int,
    proxy: str,
    user_agent: str = "",
    download_dir: str = "",
    args=None,
    page_load_strategy: str = "normal",
    implicit_wait_ms: int = 0,
    strict_file_interactability: bool = False,
    insecure_certs: bool = False,
    incognito: bool = False,
    language: str = "",
    binary_path: str = "",
    debugger_address: str = "",
    disable_images: bool = False,
    profile: str = "",
    mobile_device: str = "",
    unhandled_prompt: str = "",
) -> _Result:
    name = " ".join(kind.split()).lower()
    if name not in {"chrome", "firefox", "edge"}:
        return _selenium_error(
            "unsupported",
            f"unknown browser {kind!r}; use chrome, firefox or edge",
        )
    if int(width) <= 0 or int(height) <= 0:
        return _selenium_error("invalid", "window width and height must be positive")
    if int(timeout_ms) <= 0:
        return _selenium_error(
            "invalid", "timeout must be a positive number of milliseconds"
        )
    if int(implicit_wait_ms) < 0:
        return _selenium_error("invalid", "the implicit wait cannot be negative")
    strategy = str(page_load_strategy).strip().lower()
    if strategy not in {"normal", "eager", "none"}:
        return _selenium_error(
            "invalid", f"unknown page load strategy {page_load_strategy!r}"
        )

    webdriver = _selenium_import()
    if webdriver is None:
        return _selenium_error(
            "not-installed",
            "the selenium package is missing; install it with `pip install selenium`",
        )
    options = _selenium_options(
        webdriver,
        name,
        bool(headless),
        width,
        height,
        proxy or "",
        str(user_agent or ""),
        str(download_dir or ""),
        args or [],
        strategy,
        bool(strict_file_interactability),
    )
    # Best-effort application of the extended BrowserConfig options. Each is
    # wrapped so an unsupported combination degrades instead of failing open.
    with contextlib.suppress(Exception):
        if bool(insecure_certs):
            options.set_capability("acceptInsecureCerts", True)
    with contextlib.suppress(Exception):
        if bool(incognito):
            options.add_argument("--incognito")
    with contextlib.suppress(Exception):
        if language:
            options.add_argument(f"--lang={language}")
    with contextlib.suppress(Exception):
        if binary_path:
            options.binary_location = str(binary_path)
    with contextlib.suppress(Exception):
        if debugger_address:
            options.debugger_address = str(debugger_address)
    with contextlib.suppress(Exception):
        if bool(disable_images):
            options.add_experimental_option(
                "prefs", {"profile.managed_default_content_settings.images": 2}
            )
    with contextlib.suppress(Exception):
        if profile:
            options.add_argument(f"--user-data-dir={profile}")
    with contextlib.suppress(Exception):
        if mobile_device:
            options.add_experimental_option(
                "mobileEmulation", {"deviceName": str(mobile_device)}
            )
    prompt_behavior = str(unhandled_prompt or "").strip().lower()
    if prompt_behavior not in {"", "dismiss", "accept", "ignore"}:
        return _selenium_error(
            "invalid", f"unknown unhandled prompt behavior {unhandled_prompt!r}"
        )
    if prompt_behavior:
        with contextlib.suppress(Exception):
            options.set_capability("unhandledPromptBehavior", prompt_behavior)
    factory = {
        "chrome": webdriver.Chrome,
        "firefox": webdriver.Firefox,
        "edge": webdriver.Edge,
    }[name]
    try:
        driver = factory(options=options)
    except Exception as error:
        return _selenium_error("launch", f"{name} did not start: {error}")
    # A driver that refuses a page-load timeout is still usable; the timeout
    # the caller asked for is applied per lookup anyway.
    with contextlib.suppress(Exception):
        driver.set_page_load_timeout(max(1, int(timeout_ms)) / 1000.0)
    if int(implicit_wait_ms) > 0:
        with contextlib.suppress(Exception):
            driver.implicitly_wait(int(implicit_wait_ms) / 1000.0)

    if name in {"chrome", "edge"}:
        # Track in-flight fetch/XHR calls so network idle does not return while
        # a request has no performance entry yet.
        with contextlib.suppress(Exception):
            driver.execute_cdp_cmd("Page.enable", {})
            driver.execute_cdp_cmd(
                "Page.addScriptToEvaluateOnNewDocument",
                {"source": _SELENIUM_NETWORK_SCRIPT},
            )
            driver.execute_script(_SELENIUM_NETWORK_SCRIPT)
    _selenium_register_exit_cleanup()
    _SELENIUM_NEXT_HANDLE[0] += 1
    handle = _SELENIUM_NEXT_HANDLE[0]
    _SELENIUM_BROWSERS[handle] = {
        "driver": driver,
        "kind": name,
        "elements": {},
        "frame_path": [],
        "trace": [],
        "blocked_urls": [],
    }
    _selenium_trace(_SELENIUM_BROWSERS[handle], f"open {name}")
    return _Result.from_ok(handle)


def _host_selenium_goto(handle: int, url: str) -> _Result:
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    driver = record["driver"]
    _selenium_trace(record, f"goto {url}")
    record["elements"] = {}
    try:
        driver.get(url)
    except Exception as error:
        return _selenium_error("navigation", f"{url}: {error}")
    _selenium_after_navigation(record)
    return _Result.from_ok(None)


def _selenium_wait_imports():
    """The driver-facing half of selenium, or None when it cannot be imported."""
    try:
        from selenium.common.exceptions import (
            InvalidSelectorException,
            StaleElementReferenceException,
            TimeoutException,
        )
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait
    except Exception:
        return None
    return (
        InvalidSelectorException,
        TimeoutException,
        StaleElementReferenceException,
        By,
        EC,
        WebDriverWait,
    )


def _selenium_store_elements(record: dict, elements) -> list[int]:
    """Register each element under its own handle and return the handles."""
    handles: list[int] = []
    for element in elements:
        _SELENIUM_NEXT_HANDLE[0] += 1
        element_handle = _SELENIUM_NEXT_HANDLE[0]
        record["elements"][element_handle] = element
        handles.append(element_handle)
    return handles


def _host_selenium_wait_css(handle: int, selector: str, timeout_ms: int) -> _Result:
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not selector:
        return _selenium_error("invalid", "the selector is empty")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    (
        InvalidSelectorException,
        TimeoutException,
        _StaleElementReferenceException,
        By,
        EC,
        WebDriverWait,
    ) = imports
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        element = WebDriverWait(record["driver"], seconds).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, selector))
        )
    except TimeoutException:
        return _selenium_error(
            "timeout", f"no element matched {selector!r} within {int(timeout_ms)} ms"
        )
    except InvalidSelectorException:
        return _selenium_error("invalid", f"{selector!r} is not a valid css selector")
    except Exception as error:
        return _selenium_error("element", f"{selector}: {error}")

    _SELENIUM_NEXT_HANDLE[0] += 1
    element_handle = _SELENIUM_NEXT_HANDLE[0]
    record["elements"][element_handle] = element
    return _Result.from_ok(element_handle)


def _host_selenium_query_all_css(
    handle: int, selector: str, timeout_ms: int
) -> _Result:
    """Every element matching `selector`, as a list of handles.

    `presence_of_all_elements_located` waits for the *first* match, not for the
    list to stop growing; a page that appends rows while this runs therefore
    yields what existed when the first one appeared. That is the same rule the
    single-element wait follows, and it is why the module returns a snapshot
    rather than a live view.
    """
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not selector:
        return _selenium_error("invalid", "the selector is empty")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    InvalidSelectorException, TimeoutException, By, EC, WebDriverWait = imports
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        elements = WebDriverWait(record["driver"], seconds).until(
            EC.presence_of_all_elements_located((By.CSS_SELECTOR, selector))
        )
    except TimeoutException:
        return _selenium_error(
            "timeout", f"no element matched {selector!r} within {int(timeout_ms)} ms"
        )
    except InvalidSelectorException:
        return _selenium_error("invalid", f"{selector!r} is not a valid css selector")
    except Exception as error:
        return _selenium_error("element", f"{selector}: {error}")
    return _Result.from_ok(_selenium_store_elements(record, elements))


def _selenium_browser_owning(element_handle: int):
    """The browser record whose registry holds this element handle."""
    wanted = int(element_handle)
    for record in _SELENIUM_BROWSERS.values():
        if wanted in record["elements"]:
            return record
    return None


def _host_selenium_query_all_css_in(
    element_handle: int, selector: str, timeout_ms: int
) -> _Result:
    """Every descendant of one element that matches `selector`.

    Scoping to an element is not the same as filtering a page-wide result: the
    page may hold a match outside this subtree that appears first, and only the
    element-scoped search can say which container a row belongs to. A stale
    element — its container re-rendered — is `detached`, not `element`, because
    the caller has to look the container up again rather than retry.
    """
    owner = _selenium_browser_owning(element_handle)
    if owner is None:
        return _selenium_error(
            "detached", f"no open element for handle {int(element_handle)}"
        )
    if not selector:
        return _selenium_error("invalid", "the selector is empty")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _, TimeoutException, StaleElementReferenceException, By, _, WebDriverWait = imports
    element = owner["elements"][int(element_handle)]
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        # The wait polls the element itself; `or False` keeps `until` polling
        # while the container has no match yet.
        found = WebDriverWait(element, seconds).until(
            lambda _driver: element.find_elements(By.CSS_SELECTOR, selector) or False
        )
    except TimeoutException:
        return _selenium_error(
            "timeout", f"no descendant matched {selector!r} within {int(timeout_ms)} ms"
        )
    except StaleElementReferenceException:
        return _selenium_error(
            "detached", "the container was replaced by the page; look it up again"
        )
    except Exception as error:
        return _selenium_error("element", f"{selector}: {error}")
    return _Result.from_ok(_selenium_store_elements(owner, found))


def _selenium_element_or_error(element_handle: int):
    """(record, element, None) for a live element, or (None, None, error)."""
    owner = _selenium_browser_owning(element_handle)
    if owner is None:
        return (
            None,
            None,
            _selenium_error(
                "detached", f"no open element for handle {int(element_handle)}"
            ),
        )
    return owner, owner["elements"][int(element_handle)], None


def _selenium_is_stale(error: Exception) -> bool:
    """Whether a driver error means the element left the document."""
    return type(error).__name__ == "StaleElementReferenceException"


def _selenium_action_error(error: Exception, action: str, intercepted=False) -> _Result:
    if _selenium_is_stale(error):
        return _selenium_error("detached", "the element left the document")
    text = str(error).lower()
    if intercepted and (
        type(error).__name__
        in {"ElementClickInterceptedException", "ElementNotInteractableException"}
        or "click intercepted" in text
        or "not interactable" in text
    ):
        return _selenium_error("intercepted", f"{action}: {error}")
    return _selenium_error("element", f"{action}: {error}")


def _selenium_text_of(value) -> str:
    """A JS result as text: strings as-is, null as "", anything else as JSON."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    import json

    try:
        return json.dumps(value)
    except Exception:
        return str(value)


def _host_selenium_get_attr(element_handle: int, name: str) -> _Result:
    """One DOM attribute of an element. A missing attribute is `element`."""
    _, element, error = _selenium_element_or_error(element_handle)
    if error is not None:
        return error
    if not name:
        return _selenium_error("invalid", "the attribute name is empty")
    try:
        value = element.get_dom_attribute(str(name))
    except Exception as failure:
        if _selenium_is_stale(failure):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"{name}: {failure}")
    if value is None:
        return _selenium_error("element", f"{name} is not an attribute of this element")
    return _Result.from_ok(value)


def _host_selenium_execute_js(handle: int, script: str, args: list) -> _Result:
    """Run a script in the page and return its result as text."""
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not script.strip():
        return _selenium_error("invalid", "the script is empty")
    _selenium_trace(record, f"js {script[:60]}")
    try:
        result = record["driver"].execute_script(script, *[str(arg) for arg in args])
    except Exception as error:
        return _selenium_error("element", f"the script failed: {error}")
    return _Result.from_ok(_selenium_text_of(result))


def _host_selenium_get_title(handle: int) -> _Result:
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        return _Result.from_ok(record["driver"].title)
    except Exception as error:
        return _selenium_error("navigation", f"the title is unavailable: {error}")


def _host_selenium_scroll_to(handle: int, x: int, y: int) -> _Result:
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        record["driver"].execute_script(
            "window.scrollTo(arguments[0], arguments[1]);", int(x), int(y)
        )
    except Exception as error:
        return _selenium_error("element", f"scrolling failed: {error}")
    return _Result.from_ok(None)


def _host_selenium_scroll_into_view(element_handle: int) -> _Result:
    _, element, error = _selenium_element_or_error(element_handle)
    if error is not None:
        return error
    try:
        # Center the element: scrolling it to the top edge leaves a sticky
        # header over it, and the click that follows lands on the header.
        element.parent.execute_script(
            "arguments[0].scrollIntoView({block: 'center'});", element
        )
    except Exception as failure:
        if _selenium_is_stale(failure):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"scrolling failed: {failure}")
    return _Result.from_ok(None)


def _host_selenium_clear(element_handle: int) -> _Result:
    _, element, error = _selenium_element_or_error(element_handle)
    if error is not None:
        return error
    try:
        element.clear()
    except Exception as failure:
        if _selenium_is_stale(failure):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"clearing failed: {failure}")
    return _Result.from_ok(None)


def _host_selenium_wait_ready(handle: int, timeout_ms: int) -> _Result:
    """Wait until the document reports `complete`."""
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _, TimeoutException, _, _, _, WebDriverWait = imports
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        WebDriverWait(record["driver"], seconds).until(
            lambda driver: (
                driver.execute_script("return document.readyState") == "complete"
            )
        )
    except TimeoutException:
        return _selenium_error(
            "timeout", f"the document was still loading after {int(timeout_ms)} ms"
        )
    except Exception as error:
        return _selenium_error(
            "navigation", f"the document state is unavailable: {error}"
        )
    return _Result.from_ok(None)


def _selenium_element(element_handle: int):
    for record in _SELENIUM_BROWSERS.values():
        element = record["elements"].get(int(element_handle))
        if element is not None:
            return record["driver"], element
    return None, None


def _selenium_element_error(element_handle: int) -> _Result:
    return _selenium_error(
        "detached", f"no live element for handle {int(element_handle)}"
    )


def _host_selenium_click(element_handle: int) -> _Result:
    owner, element, error = _selenium_element_or_error(element_handle)
    if error is not None:
        return error
    _selenium_trace(owner, "click")
    try:
        element.click()
    except Exception as failure:
        return _selenium_action_error(failure, "click", intercepted=True)
    return _Result.from_ok(None)


def _host_selenium_send_keys(element_handle: int, text: str) -> _Result:
    owner, element, error = _selenium_element_or_error(element_handle)
    if error is not None:
        return error
    _selenium_trace(owner, f"send_keys {len(str(text))} chars")
    # Not every node is clearable (a file input, a read-only field). A failed
    # clear is not the failure the caller asked about; the send_keys below is.
    with contextlib.suppress(Exception):
        element.clear()
    try:
        element.send_keys(text)
    except Exception as failure:
        return _selenium_action_error(failure, "send_keys")
    return _Result.from_ok(None)


def _host_selenium_text(element_handle: int) -> _Result:
    _driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    try:
        return _Result.from_ok(element.text)
    except Exception as error:
        return _selenium_error("element", f"text: {error}")


def _host_selenium_html(handle: int) -> _Result:
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        return _Result.from_ok(driver.page_source)
    except Exception as error:
        return _selenium_error("navigation", f"page source: {error}")


def _host_selenium_screenshot(handle: int) -> _Result:
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        return _Result.from_ok(list(driver.get_screenshot_as_png()))
    except Exception as error:
        return _selenium_error("element", f"screenshot: {error}")


def _host_selenium_quit(handle: int) -> _Result:
    record = _SELENIUM_BROWSERS.pop(int(handle), None)
    if record is None:
        # Closing twice is not an error: a caller who closes on an error path
        # and again at the end should not have to track which ran first.
        return _Result.from_ok(None)
    try:
        record["driver"].quit()
    except Exception as error:
        return _selenium_error("launch", f"quit: {error}")
    return _Result.from_ok(None)


def _host_selenium_is_closed(handle: int) -> _Result:
    if int(handle) in _SELENIUM_BROWSERS:
        return _Result.from_ok(False)
    return _Result.from_ok(True)


def _host_selenium_quit_all() -> _Result:
    handles = list(_SELENIUM_BROWSERS.keys())
    for handle in handles:
        record = _SELENIUM_BROWSERS.pop(handle, None)
        if record is None:
            continue
        # A browser that already died is exactly the case `quit_all` is
        # for, so a failing `quit()` must not stop the others from closing.
        with contextlib.suppress(Exception):
            record["driver"].quit()
    return _Result.from_ok(None)


def _host_selenium_element_screenshot_to_file(element_handle, path) -> _Result:
    _driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    cleaned = str(path).strip()
    if not cleaned:
        return _selenium_error("invalid", "the screenshot path is empty")
    try:
        saved = element.screenshot(cleaned)
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"screenshot: {error}")
    if not saved:
        return _selenium_error(
            "element", f"the screenshot was not written to {cleaned!r}"
        )
    return _Result.from_ok(None)


def _host_selenium_execute_cdp(
    handle: int, command: str, params_json: str = ""
) -> _Result:
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        result = driver.execute_cdp_cmd(
            str(command),
            {} if not params_json else __import__("json").loads(params_json),
        )
    except Exception as error:
        return _selenium_error("unsupported", f"cdp: {error}")
    try:
        import json as _json

        return _Result.from_ok(_json.dumps(result) if result is not None else "")
    except Exception:
        return _Result.from_ok(str(result))


_FS_HOST_FUNCTIONS = {
    "__fs_read_text": _host_fs_read_text,
    "__fs_write_text": _host_fs_write_text,
    "__fs_read_bytes": _host_fs_read_bytes,
    "__fs_write_bytes": _host_fs_write_bytes,
    "__fs_append_text": _host_fs_append_text,
    "__fs_exists": _host_fs_exists,
    "__fs_remove": _host_fs_remove,
    "__fs_create_dir": _host_fs_create_dir,
    "__fs_metadata_size": _host_fs_metadata_size,
    "__fs_is_file": _host_fs_is_file,
    "__fs_is_dir": _host_fs_is_dir,
    "__time_now_ms": _host_time_now_ms,
    "__time_now_ns": _host_time_now_ns,
    "__time_monotonic_ms": _host_time_monotonic_ms,
    "__time_monotonic_ns": _host_time_monotonic_ns,
    "__time_sleep_ms": _host_time_sleep_ms,
    "__http_send": _host_http_send,
    "__tcp_exchange": _host_tcp_exchange,
    "__tls_exchange": _host_tls_exchange,
    "__tcp_connect": _host_tcp_connect,
    "__tcp_send": _host_tcp_send,
    "__tcp_recv": _host_tcp_recv,
    "__tcp_close": _host_tcp_close,
    "__chr": _host_chr,
    "__selenium_open": _host_selenium_open,
    "__selenium_goto": _host_selenium_goto,
    "__selenium_wait_css": _host_selenium_wait_css,
    "__selenium_query_all_css": _host_selenium_query_all_css,
    "__selenium_query_all_css_in": _host_selenium_query_all_css_in,
    "__selenium_get_attr": _host_selenium_get_attr,
    "__selenium_execute_js": _host_selenium_execute_js,
    "__selenium_get_title": _host_selenium_get_title,
    "__selenium_scroll_to": _host_selenium_scroll_to,
    "__selenium_scroll_into_view": _host_selenium_scroll_into_view,
    "__selenium_clear": _host_selenium_clear,
    "__selenium_wait_ready": _host_selenium_wait_ready,
    "__selenium_click": _host_selenium_click,
    "__selenium_send_keys": _host_selenium_send_keys,
    "__selenium_text": _host_selenium_text,
    "__selenium_html": _host_selenium_html,
    "__selenium_screenshot": _host_selenium_screenshot,
    "__selenium_quit": _host_selenium_quit,
}


class _PythonEnumVariant:
    def __init__(self, name: str) -> None:
        self.name = name

    def __call__(self, *values):
        return (self, *values)

    def __repr__(self) -> str:
        return self.name

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _PythonEnumVariant) and other.name == self.name

    def __hash__(self) -> int:
        return hash(self.name)


# ---------------------------------------------------------------------------
# Import helpers
# ---------------------------------------------------------------------------


class _PhantomData:
    """`PhantomData<T>` on the Python backend.

    The marker carries no value; it only tells the native layout about a type
    parameter. `repr` matches Rust's `{:?}` so a struct that prints its
    fields reads the same on both backends.
    """

    __slots__ = ()

    def __init__(self, inner: str = "_") -> None:
        del inner

    def __repr__(self) -> str:
        # The native wrapper prints one word for the same reason: a marker's
        # type argument must not leak a host-specific type path into `{:?}`.
        return "PhantomData"


def _runtime_phantom_data(inner: str = "_") -> _PhantomData:
    return _PhantomData(inner)


class _Strong:
    """`Rc<T>` / `Arc<T>` on the Python backend.

    Identity sharing is native to Python; the counter exists so
    `strong_count` reports the same number as the native handle.
    """

    __slots__ = ("count", "value")

    def __init__(self, value) -> None:
        self.value = value
        self.count = 1

    def clone(self) -> _Strong:
        self.count += 1
        return self

    def strong_count(self) -> int:
        # `a.strong_count()` on the handle. Without this method the attribute
        # lookup fell through to the owned value, which has no such name.
        return self.count

    def __getattr__(self, name):
        # An owner handle forwards method calls to the value it owns, so
        # `Arc::new(Mutex::new(x)).lock()` reaches the lock.
        return getattr(self.value, name)

    def __repr__(self) -> str:
        return repr(self.value)


class _Cell:
    """`Cell<T>` on the Python backend: interior mutability with no guard.

    Rust only lets `get` out a `Copy` value and `replace`/`take` hand the old
    one back by value; there is no borrow to check, which is the whole point of
    the type. The Python object just holds the value, so a `set` is visible to
    every holder of the handle.
    """

    __slots__ = ("value",)

    def __init__(self, value) -> None:
        self.value = value

    def get(self):
        return self.value

    def set(self, value) -> None:
        self.value = value

    def replace(self, value):
        old = self.value
        self.value = value
        return old

    def take(self):
        return self.replace(None)

    def __repr__(self) -> str:
        return repr(self.value)


def _runtime_cell_new(value) -> _Cell:
    return _Cell(value)


def _runtime_strong_new(value) -> _Strong:
    return _Strong(value)


def _runtime_strong_count(handle: _Strong) -> int:
    return handle.count if isinstance(handle, _Strong) else 1


def _runtime_clone(value):
    if isinstance(value, _Strong):
        return value.clone()
    written = getattr(type(value), "clone", None)
    if callable(written):
        # A hand-written `impl Clone` wins over the derive, exactly as an
        # inherent `clone` shadows the derived trait method on the Rust side.
        return value.clone()
    import copy as _copy

    return _copy.deepcopy(value)


class _CellGuard:
    """A borrow of a `RefCell` or the value inside an `UnsafeCell`.

    Reads go through `get`, writes through `set`, and a `RefCell` guard
    releases its slot when the binding dies.
    """

    __slots__ = ("_get", "_release", "_set")

    def __init__(self, get, set_, release=None) -> None:
        self._get = get
        self._set = set_
        self._release = release

    def get(self):
        return self._get()

    def set(self, value) -> None:
        self._set(value)

    def __del__(self) -> None:
        release = self._release
        if release is not None:
            self._release = None
            release()


class _RefCell:
    """`RefCell<T>`: runtime borrow state over one value."""

    __slots__ = ("_borrowed", "_mut", "_value")

    def __init__(self, value) -> None:
        self._value = value
        self._mut = False
        self._borrowed = 0

    def borrow(self) -> _CellGuard:
        if self._mut:
            from runtime.diagnostics import CellBorrowError

            raise CellBorrowError(
                "cannot borrow the cell: already mutably borrowed", mutable=False
            )
        self._borrowed += 1
        return _CellGuard(lambda: self._value, self._set_value, self._release_shared)

    def borrow_mut(self) -> _CellGuard:
        from runtime.diagnostics import CellBorrowError

        if self._mut:
            raise CellBorrowError(
                "cannot borrow the cell: already mutably borrowed", mutable=True
            )
        if self._borrowed:
            raise CellBorrowError(
                "cannot borrow the cell: already borrowed", mutable=True
            )
        self._mut = True
        return _CellGuard(lambda: self._value, self._set_value, self._release_mut)

    def _set_value(self, value) -> None:
        self._value = value

    def _release_shared(self) -> None:
        self._borrowed -= 1

    def _release_mut(self) -> None:
        self._mut = False


class _UnsafeCell:
    """`UnsafeCell<T>`: one value, no borrow state, no checks."""

    __slots__ = ("_value",)

    def __init__(self, value) -> None:
        self._value = value

    def get(self) -> _CellGuard:
        return _CellGuard(lambda: self._value, self._set_value)

    def _set_value(self, value) -> None:
        self._value = value


_UNINIT = object()


class _MaybeUninit:
    """`MaybeUninit<T>`: storage that starts without a value."""

    __slots__ = ("value",)

    def __init__(self, value=_UNINIT) -> None:
        self.value = value

    def write(self, value) -> None:
        self.value = value

    def assume_init(self):
        if self.value is _UNINIT:
            raise RuntimeError("read of uninitialised MaybeUninit")
        return self.value


def _runtime_maybe_uninit_new(value=_UNINIT) -> _MaybeUninit:
    return _MaybeUninit(value)


class _ManuallyDrop:
    """`ManuallyDrop<T>`: a value whose destructor does not run."""

    __slots__ = ("_taken", "value")

    def __init__(self, value) -> None:
        self.value = value
        self._taken = False

    def take(self):
        if self._taken:
            raise RuntimeError("ManuallyDrop value already taken")
        self._taken = True
        value = self.value
        self.value = None
        return value

    def __del__(self) -> None:
        value = self.value
        if value is not None:
            try:
                value._polyglot_dropped = True
            except AttributeError:
                pass
            self.value = None


def _runtime_refcell_new(value) -> _RefCell:
    return _RefCell(value)


def _runtime_unsafecell_new(value) -> _UnsafeCell:
    return _UnsafeCell(value)


def _runtime_manual_new(value) -> _ManuallyDrop:
    return _ManuallyDrop(value)


class _MutRef:
    """A settable view of one place (`&mut p.x`, `&mut xs[i]`).

    Scalar values are immutable in Python, so a plain `p.x` would copy on
    assignment and break the borrow. The proxy keeps a getter/setter pair and
    lets `*r` read and `*r = v` write the original place.
    """

    __slots__ = ("_get", "_set")

    def __init__(self, get, set_) -> None:
        self._get = get
        self._set = set_

    def get(self):
        return self._get()

    def set(self, value) -> None:
        self._set(value)


def _runtime_field_ref(obj, field: str) -> _MutRef:
    return _MutRef(
        lambda: getattr(obj, field),
        lambda value: setattr(obj, field, value),
    )


def _runtime_index_ref(seq, index) -> _MutRef:
    return _MutRef(lambda: seq[index], lambda value: seq.__setitem__(index, value))


def _runtime_deref_store(target, value) -> None:
    if isinstance(target, (_MutCell, _CellGuard, _MutexGuard, _MutRef)):
        target.set(value)
        return
    raise TypeError("dereference assignment target is not a mutable slot")


_ATOMIC_TYPES = (
    "AtomicBool",
    "AtomicI32",
    "AtomicI64",
    "AtomicU32",
    "AtomicU64",
    "AtomicUsize",
)


class _Pin:
    """`Pin<T>` on a runtime without addresses to pin.

    The promise is enforced statically, by `backends.move_check`: `*p` may copy
    a Copy value and may not move anything else out. At run time the wrapper
    only carries its value, because there is no place for a move to break.
    """

    __slots__ = ("value",)

    def __init__(self, value) -> None:
        self.value = value

    # Rust reaches these through `Deref`, so Python proxies them to the value.
    # Reads only: no `__setattr__` delegation, because a write to a pinned
    # value is the mutation the pin exists to refuse.
    def __len__(self) -> int:
        return len(self.value)

    def __getitem__(self, key):
        return self.value[key]

    def __iter__(self):
        return iter(self.value)

    def __contains__(self, item) -> bool:
        return item in self.value

    def __str__(self) -> str:
        return str(self.value)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, _Pin):
            return self.value == other.value
        return self.value == other

    def __hash__(self) -> int:
        return hash(self.value)

    def __getattr__(self, name: str):
        """Read through to the pinned value, as Rust's `Deref` autoderef does.

        A method such as `len()` reads the value; nothing here can write to it,
        because a write would be the mutation the pin exists to refuse.
        """
        if name == "value":
            raise AttributeError(name)
        return getattr(self.value, name)

    def __repr__(self) -> str:
        return f"Pin({self.value!r})"


def _runtime_pin_new(value) -> _Pin:
    return _Pin(value)


class _Ordering:
    """`Ordering` is a token on the Python backend; nothing is reordered."""

    Relaxed = "Relaxed"
    Acquire = "Acquire"
    Release = "Release"
    AcqRel = "AcqRel"
    SeqCst = "SeqCst"


class _Atomic:
    """A single-threaded stand-in for a real atomic scalar."""

    __slots__ = ("_value",)

    def __init__(self, value) -> None:
        self._value = value

    def load(self, ordering) -> object:
        return self._value

    def store(self, value, ordering) -> None:
        self._value = value

    def fetch_add(self, delta, ordering):
        previous = self._value
        self._value = previous + delta
        return previous

    def fetch_sub(self, delta, ordering):
        previous = self._value
        self._value = previous - delta
        return previous

    def swap(self, value, ordering):
        previous = self._value
        self._value = value
        return previous


def _runtime_atomic_new(value) -> _Atomic:
    return _Atomic(value)


class _MutexGuard:
    """The exclusive guard `Mutex::lock` hands out.

    It carries the owning lock so `Condvar::wait` can give the mutex back while
    the thread parks and take it again before returning (SPEC 10.257).
    """

    __slots__ = ("_live", "_mutex")

    def __init__(self, mutex) -> None:
        self._mutex = mutex
        self._live = True

    def get(self):
        return self._mutex._value

    def set(self, value) -> None:
        self._mutex._value = value

    def _release(self) -> None:
        self._mutex._locked = False
        self._live = False

    def _acquire(self) -> None:
        if self._mutex._locked:
            raise RuntimeError("already locked")
        self._mutex._locked = True
        self._live = True

    def __del__(self) -> None:
        if self._live:
            self._live = False
            self._mutex._locked = False


class _Mutex:
    """`Mutex<T>` in a single-threaded language: one exclusive guard."""

    __slots__ = ("_locked", "_value")

    def __init__(self, value) -> None:
        self._value = value
        self._locked = False

    def lock(self) -> _MutexGuard:
        if self._locked:
            raise RuntimeError("already locked")
        self._locked = True
        return _MutexGuard(self)


class _Condvar:
    """`Condvar`: a sticky notification a parked thread can consume.

    `notify_one`/`notify_all` never go missing: a notification that arrives
    before any thread waits is kept, and the next `wait` returns without
    parking. That is the difference from a platform condition variable, and it
    is what makes the four backends agree without a real scheduler (SPEC
    10.257).
    """

    __slots__ = ("_condition", "_pending", "_waiting")

    def __init__(self) -> None:
        import threading

        self._condition = threading.Condition()
        self._pending = 0
        self._waiting = 0

    def wait(self, guard):
        if not isinstance(guard, _MutexGuard):
            raise TypeError("Condvar::wait needs a Mutex guard")
        guard._release()
        with self._condition:
            if self._pending > 0:
                self._pending -= 1
            else:
                self._waiting += 1
                try:
                    self._condition.wait()
                finally:
                    self._waiting -= 1
        guard._acquire()
        return guard

    def notify_one(self) -> None:
        with self._condition:
            self._pending += 1
            if self._waiting:
                self._condition.notify(1)

    def notify_all(self) -> None:
        with self._condition:
            self._pending += max(self._waiting, 1) if self._waiting else 1
            self._condition.notify_all()


class _RwLock:
    """`RwLock<T>`: any number of readers or one writer."""

    __slots__ = ("_cell",)

    def __init__(self, value) -> None:
        self._cell = _RefCell(value)

    def read(self) -> _CellGuard:
        return self._cell.borrow()

    def write(self) -> _CellGuard:
        return self._cell.borrow_mut()


def _runtime_mutex_new(value) -> _Mutex:
    return _Mutex(value)


def _runtime_rwlock_new(value) -> _RwLock:
    return _RwLock(value)


def _runtime_condvar_new() -> _Condvar:
    return _Condvar()


_FREED = object()


class _RawPtr:
    """A heap slot addressed by a handle; copies of the handle alias it."""

    __slots__ = ("value",)

    def __init__(self, value) -> None:
        self.value = value

    def read(self):
        if self.value is _FREED:
            raise RuntimeError("use of freed pointer")
        return self.value

    def write(self, value) -> None:
        if self.value is _FREED:
            raise RuntimeError("use of freed pointer")
        self.value = value

    def free(self) -> None:
        if self.value is _FREED:
            raise RuntimeError("double free of pointer")
        self.value = _FREED


def _runtime_ptr_alloc(value) -> _RawPtr:
    return _RawPtr(value)


def _runtime_ptr_read(pointer: _RawPtr):
    return pointer.read()


def _runtime_ptr_write(pointer: _RawPtr, value) -> None:
    pointer.write(value)


_LANE_ELEMS = frozenset({"i32", "i64", "u32", "u64", "f32", "f64", "bool"})


def _lane_round(value, elem: str):
    """Round a lane to its element type, so python agrees with a 32-bit lane."""
    import struct

    if elem == "f32":
        return struct.unpack("<f", struct.pack("<f", float(value)))[0]
    if elem == "bool":
        return bool(value)
    if elem.startswith(("i", "u")):
        return int(value)
    return float(value)


class _Lanes:
    """`Vector<T, N>` on the python backend: N rounded scalars, in order."""

    __slots__ = ("count", "elem", "lanes")

    def __init__(self, lanes, elem: str) -> None:
        self.lanes = list(lanes)
        self.elem = elem
        self.count = len(self.lanes)

    def __len__(self) -> int:
        return self.count

    def __getitem__(self, index):
        return self.lanes[index]

    def __setitem__(self, index, value) -> None:
        self.lanes[index] = _lane_round(value, self.elem)

    def __repr__(self) -> str:
        return "Vector(" + ", ".join(str(v) for v in self.lanes) + ")"


class _LaneMask:
    """`Mask<N>` on the python backend: N booleans, one per lane."""

    __slots__ = ("bits", "count")

    def __init__(self, bits) -> None:
        self.bits = [bool(bit) for bit in bits]
        self.count = len(self.bits)

    def __len__(self) -> int:
        return self.count

    def __getitem__(self, index):
        return self.bits[index]

    def __repr__(self) -> str:
        return "Mask(" + ", ".join("1" if bit else "0" for bit in self.bits) + ")"


def _runtime_lanes_splat(value, count, elem):
    return _Lanes([_lane_round(value, elem) for _ in range(count)], elem)


def _runtime_lanes_binop(a, b, op):
    if not isinstance(a, _Lanes) or not isinstance(b, _Lanes):
        raise TypeError(f"`Vector::{op}` needs two vectors")
    if a.count != b.count:
        raise RuntimeError(
            f"`Vector::{op}` needs the same lane count on both sides "
            f"({a.count} and {b.count})"
        )
    fn = {
        "add": lambda x, y: x + y,
        "sub": lambda x, y: x - y,
        "mul": lambda x, y: x * y,
    }[op]
    return _Lanes(
        [_lane_round(fn(x, y), a.elem) for x, y in zip(a.lanes, b.lanes)], a.elem
    )


def _runtime_lanes_cmp(a, b, op):
    if not isinstance(a, _Lanes) or not isinstance(b, _Lanes):
        raise TypeError(f"`Vector::{op}` needs two vectors")
    if a.count != b.count:
        raise RuntimeError(
            f"`Vector::{op}` needs the same lane count on both sides "
            f"({a.count} and {b.count})"
        )
    fn = {
        "lt": lambda x, y: x < y,
        "gt": lambda x, y: x > y,
        "eq": lambda x, y: x == y,
    }[op]
    return _LaneMask([fn(x, y) for x, y in zip(a.lanes, b.lanes)])


def _runtime_mask_select(mask, a, b):
    if (
        not isinstance(mask, _LaneMask)
        or not isinstance(a, _Lanes)
        or not isinstance(b, _Lanes)
    ):
        raise TypeError("`Mask::select` needs a mask and two vectors")
    if mask.count != a.count or a.count != b.count:
        raise RuntimeError("`Mask::select` needs the same lane count everywhere")
    return _Lanes(
        [a.lanes[i] if mask.bits[i] else b.lanes[i] for i in range(mask.count)], a.elem
    )


def _runtime_mask_any(mask):
    if not isinstance(mask, _LaneMask):
        raise TypeError("`Mask::any` needs a mask")
    return any(mask.bits)


def _runtime_mask_all(mask):
    if not isinstance(mask, _LaneMask):
        raise TypeError("`Mask::all` needs a mask")
    return all(mask.bits)


def _runtime_mask_count(mask):
    if not isinstance(mask, _LaneMask):
        raise TypeError("`Mask::count` needs a mask")
    return sum(1 for bit in mask.bits if bit)


def _runtime_ptr_free(pointer: _RawPtr) -> None:

    pointer.free()


class _Barrier:
    """`Barrier::new(n)`: threads meet here; the last one gets `True`."""

    __slots__ = ("_barrier", "_count")

    def __init__(self, count: int) -> None:
        import threading

        if count < 1:
            raise RuntimeError("Barrier::new needs a positive count")
        self._count = count
        self._barrier = threading.Barrier(count)

    def wait(self) -> bool:
        index = self._barrier.wait()
        return index == self._count - 1


def _runtime_barrier_new(count) -> _Barrier:
    return _Barrier(count)


class _JoinHandle:
    """`thread::spawn` on a real Python thread; `join` returns its value."""

    __slots__ = ("_error", "_fn", "_result", "_thread")

    def __init__(self, fn) -> None:
        import threading

        self._fn = fn
        self._result = None
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            self._result = self._fn()
        except BaseException as error:  # stored and re-raised by `join`
            self._error = error

    def join(self):
        self._thread.join()
        if self._error is not None:
            raise self._error
        return self._result


def _runtime_thread_spawn(fn) -> _JoinHandle:
    return _JoinHandle(fn)


class _Sender:
    """`mpsc::Sender` over a list shared with its receiver."""

    __slots__ = ("_queue",)

    def __init__(self, queue) -> None:
        self._queue = queue

    def send(self, value) -> bool:
        self._queue.append(value)
        return True


class _Receiver:
    """`mpsc::Receiver`; an empty channel yields `None` instead of blocking."""

    __slots__ = ("_queue",)

    def __init__(self, queue) -> None:
        self._queue = queue

    def recv(self):
        if not self._queue:
            return _Option.none()
        return _Option.some(self._queue.pop(0))

    def try_recv(self):
        return self.recv()


def _runtime_channel_new() -> tuple[_Sender, _Receiver]:
    queue: list = []
    return (_Sender(queue), _Receiver(queue))


def _runtime_convert(value, name: str, line=None, col=None):
    """`int(v)` / `float(v)` on a value the checker could not type.

    A number, a string of digits, and a `bool` convert; everything else has no
    numeric reading and used to reach CPython's builtin, which answers a bare
    `TypeError: int() argument must be a string...` with nothing to point at.
    The message names the value's type and carries the call site instead.
    """
    convert = int if name == "int" else float
    try:
        return convert(value)
    except TypeError:
        raise RuntimeFailure(
            f"`{name}()` cannot convert {_runtime_type_name(value)}: it "
            "converts a number, a `String` of digits, or a `bool`",
            line=line,
            col=col,
        ) from None


def _runtime_type_name(value) -> str:
    """The language name of a runtime value's type, for a diagnostic."""
    name = type(value).__name__.lstrip("_")
    return name or type(value).__name__


def _runtime_deref(value):
    if isinstance(value, (_MutCell, _MutRef)):
        return value.get()
    if isinstance(value, _Strong):
        return value.value
    if isinstance(value, (_CellGuard, _MutexGuard)):
        return value.get()
    if isinstance(value, _ManuallyDrop):
        return value.value
    if isinstance(value, _Pin):
        return value.value
    # A user type with `impl Deref` carries its own projection; a reference is
    # the identity on this lane, so anything else falls through unchanged.
    deref = getattr(type(value), "deref", None)
    if deref is not None:
        return deref(value)
    return value


def _runtime_move(value):
    """Pass a value with a destructor to a by-value parameter.

    The language move rule says the caller gives up ownership, so the caller's
    binding must not run the destructor later and the callee's copy must run it
    when the callee returns.
    """

    import copy as _copy

    if not hasattr(type(value), "drop"):
        return value
    if getattr(value, "_polyglot_dropped", False):
        return value
    clone = _copy.copy(value)
    clone._polyglot_dropped = False
    value._polyglot_dropped = True
    return clone


def _runtime_struct_copy(value):
    """Shallow copy of a struct that derives `Copy`.

    `Copy` fields are scalars, so a shallow copy is a full value copy. Python
    objects are shared by reference, so a binding has to take its own instance
    or mutating one copy would be visible in the other.
    """

    import copy as _copy

    if not hasattr(type(value), "__dataclass_fields__"):
        return value
    return _copy.copy(value)


def _import_dataclass():
    from dataclasses import dataclass

    return dataclass


def _import_enum():
    from enum import Enum

    return Enum


def _import_auto():
    from enum import auto

    return auto


# ---------------------------------------------------------------------------
# Translator
# ---------------------------------------------------------------------------


class _RenameLoads(ast.NodeTransformer):
    """Rewrite `Name` loads for a `move` closure's snapshotted captures."""

    def __init__(self, mapping: dict[str, str]) -> None:
        self.mapping = mapping

    def visit_Name(self, node: ast.Name) -> ast.Name:
        if isinstance(node.ctx, ast.Load) and node.id in self.mapping:
            return ast.copy_location(
                ast.Name(id=self.mapping[node.id], ctx=ast.Load()), node
            )
        return node


def _runtime_namespace(target_width: int | None = None) -> dict:
    """Every host name the generated module may use, built before translation.

    The Python lane does not only emit calls to declared functions: part of
    the language surface is spelled as a bare host name (`drop`,
    `encode_uri_component`, `_panic`). `translate_program` reads the keys of
    this table before it decides whether a bare callee is answerable, so a
    name that nothing declares and the namespace does not define is an E003
    at check time instead of a `NameError` afterwards.

    `target_width` keeps the cast helpers it has always had: `None` installs
    the general functions, 32 or 64 installs width-bound lambdas.
    """
    ns: dict = {
        "__name__": "",
        "dataclass": _import_dataclass(),
        "_UnionBase": _UnionBase,
        "Enum": _import_enum(),
        "auto": _import_auto(),
        "_math": math,
    }
    # Host seam for std:fs. These names are reserved by the compiler and
    # only reachable from trusted programs; untrusted compilation is
    # rejected by PythonBackend._check_trust before reaching this point.
    ns.update(_FS_HOST_FUNCTIONS)
    ns["_panic"] = _runtime_panic
    ns["_rust_debug"] = _runtime_debug
    ns["_builtin_print"] = _builtin_print
    ns["_builtin_format"] = _builtin_format
    ns["_rust_display"] = _runtime_display
    ns["_polyglot_copy"] = _runtime_struct_copy
    ns["_polyglot_move"] = _runtime_move
    ns["_strong_new"] = _runtime_strong_new
    ns["_refcell_new"] = _runtime_refcell_new
    ns["_unsafecell_new"] = _runtime_unsafecell_new
    ns["_manual_new"] = _runtime_manual_new
    ns["_atomic_new"] = _runtime_atomic_new
    ns["_Ordering"] = _Ordering
    ns["_mutex_new"] = _runtime_mutex_new
    ns["_rwlock_new"] = _runtime_rwlock_new
    ns["_condvar_new"] = _runtime_condvar_new
    ns["_channel_new"] = _runtime_channel_new
    ns["_maybe_uninit_new"] = _runtime_maybe_uninit_new
    ns["_thread_spawn"] = _runtime_thread_spawn
    ns["_barrier_new"] = _runtime_barrier_new
    ns["_ptr_alloc"] = _runtime_ptr_alloc
    ns["_ptr_read"] = _runtime_ptr_read
    ns["_ptr_write"] = _runtime_ptr_write
    ns["_ptr_free"] = _runtime_ptr_free
    ns["_lanes_splat"] = _runtime_lanes_splat
    ns["_lanes_binop"] = _runtime_lanes_binop
    ns["_lanes_cmp"] = _runtime_lanes_cmp
    ns["_mask_select"] = _runtime_mask_select
    ns["_mask_any"] = _runtime_mask_any
    ns["_mask_all"] = _runtime_mask_all
    ns["_mask_count"] = _runtime_mask_count
    ns["_Lanes"] = _Lanes
    ns["_LaneMask"] = _LaneMask
    ns["_deref_store"] = _runtime_deref_store
    ns["_strong_count"] = _runtime_strong_count
    ns["_cell_new"] = _runtime_cell_new
    ns["_mem_forget"] = _runtime_mem_forget
    ns["_scope_drop"] = _scope_drop
    ns["_polyglot_deref"] = _runtime_deref
    ns["_runtime_convert"] = _runtime_convert
    ns["_field_ref"] = _runtime_field_ref
    ns["_index_ref"] = _runtime_index_ref
    ns["_pin_new"] = _runtime_pin_new
    ns["_phantom_data"] = _runtime_phantom_data
    ns["_catch_unwind"] = _runtime_catch_unwind
    ns["_runtime_non_exhaustive_match"] = _runtime_non_exhaustive_match
    ns["_assert"] = _runtime_assert
    ns["_assert_eq"] = _runtime_assert_eq
    ns["_assert_ne"] = _runtime_assert_ne
    ns["_rust_len"] = _runtime_rust_len
    ns["_rust_slice"] = _runtime_rust_slice
    ns["_Option"] = _Option
    ns["_iter_next"] = _iter_next
    ns["_gen_resume"] = _gen_resume
    ns["_gen_send"] = _gen_send
    ns["_OptionTypes"] = (_Option, _RuntimeOption)
    ns["_iflet_match"] = _iflet_match
    ns["_VecDeque"] = _VecDeque
    ns["_LinkedList"] = _LinkedList
    ns["_FrozenSet"] = _FrozenSet
    ns["_BitSet"] = _BitSet
    ns["_result_block"] = _result_block
    ns["_fmt"] = _fmt
    ns["_hashset_new"] = _hashset_new
    ns["_StaticBox"] = _StaticBox
    ns["_mut_cell"] = _MutCell
    ns["_cell_read"] = _MutCell.get
    ns["_cell_write"] = _MutCell.set
    ns["_BinaryHeap"] = _BinaryHeap
    ns["_OnceLock"] = _OnceLock
    ns["_raise"] = _raise
    ns["_seq_remove"] = _seq_remove
    ns["_f64_is_nan"] = _f64_is_nan
    ns["_f64_is_infinite"] = _f64_is_infinite
    ns["_f64_is_finite"] = _f64_is_finite
    ns["_Result"] = _Result
    ns["_ResultErrSentinel"] = _ResultErrSentinel
    ns["_OptionNoneSentinel"] = _OptionNoneSentinel
    ns["Json"] = _Json
    ns["_Json"] = _Json
    ns["ArrayBuffer"] = _ArrayBuffer
    ns["DataView"] = _DataView
    ns["Error"] = _Error
    pass
    ns["_json_parse"] = _json_parse
    ns["_json_encode"] = _json_encode
    ns["_PythonEnumVariant"] = _PythonEnumVariant
    ns["_clone"] = _runtime_clone
    ns["_struct_rest"] = _runtime_struct_rest
    ns["_cmp_to_key"] = cmp_to_key
    ns["_reduce"] = reduce
    ns["_vec_retain"] = _runtime_vec_retain
    ns["_vec_dedup"] = _runtime_vec_dedup
    ns["_vec_dedup_by"] = _runtime_vec_dedup_by
    ns["_vec_binary_search"] = _runtime_vec_binary_search
    ns["_vec_split_at"] = _runtime_vec_split_at
    ns["_vec_is_sorted_by"] = _runtime_vec_is_sorted_by
    ns["_vec_starts_with"] = _runtime_vec_starts_with
    ns["_vec_ends_with"] = _runtime_vec_ends_with
    ns["_vec_windows"] = _runtime_vec_windows
    ns["_vec_chunks"] = _runtime_vec_chunks
    ns["_vec_drop_while"] = _runtime_vec_drop_while
    ns["_vec_each_cons"] = _runtime_vec_each_cons
    ns["_vec_each_slice"] = _runtime_vec_each_slice
    ns["_vec_chunk_while"] = _runtime_vec_chunk_while
    ns["_vec_group_by"] = _runtime_vec_group_by
    ns["_vec_tally"] = _runtime_vec_tally
    ns["_vec_interleave"] = _runtime_vec_interleave
    ns["_opt_chain"] = _runtime_opt_chain
    ns["_struct_with"] = _runtime_struct_with
    ns["_vec_chunks_exact"] = _runtime_vec_chunks_exact
    ns["_vec_rchunks"] = _runtime_vec_rchunks
    ns["_vec_rchunks_exact"] = _runtime_vec_rchunks_exact
    ns["_vec_concat"] = _runtime_vec_concat
    ns["_vec_swap_remove"] = _runtime_vec_swap_remove
    ns["_vec_dedup_by_key"] = _runtime_vec_dedup_by_key
    ns["_vec_is_sorted_by_key"] = _runtime_vec_is_sorted_by_key
    ns["_vec_position"] = _runtime_vec_position
    ns["_vec_any"] = _runtime_vec_any
    ns["_vec_all"] = _runtime_vec_all
    ns["_vec_min"] = _runtime_vec_min
    ns["_vec_max"] = _runtime_vec_max
    ns["_vec_sum"] = _runtime_vec_sum
    ns["_vec_product"] = _runtime_vec_product
    ns["_vec_rev"] = _runtime_vec_rev
    ns["_vec_skip"] = _runtime_vec_skip
    ns["_vec_enumerate"] = _runtime_vec_enumerate
    ns["_vec_zip"] = _runtime_vec_zip
    ns["_option_and"] = _runtime_option_and
    ns["_option_or"] = _runtime_option_or
    ns["_option_xor"] = _runtime_option_xor
    ns["_vec_flatten"] = _runtime_vec_flatten
    ns["_vec_chain"] = _runtime_vec_chain
    ns["_vec_count"] = _runtime_vec_count
    ns["_block_on"] = _runtime_block_on
    ns["_join"] = _runtime_join
    ns["_yield_now"] = _runtime_yield_now
    ns["_sleep_ms"] = _runtime_sleep_ms
    ns["_timeout"] = _runtime_timeout
    ns["_spawn"] = _runtime_spawn
    ns["_select"] = _runtime_select
    ns["_vec_flat_map"] = _runtime_vec_flat_map
    ns["_vec_intersperse"] = _runtime_vec_intersperse
    ns["_vec_step_by"] = _runtime_vec_step_by
    ns["_vec_split_first"] = _runtime_vec_split_first
    ns["_vec_split_last"] = _runtime_vec_split_last
    ns["_filter"] = _runtime_filter
    ns["_take_while"] = _runtime_take_while
    ns["_skip_while"] = _runtime_skip_while
    ns["_collect"] = _runtime_collect
    ns["_vec_get"] = _runtime_vec_get
    ns["_lookup"] = _runtime_lookup
    ns["_poly_at"] = _poly_at
    ns["_member_ref"] = _runtime_member_ref
    ns["_vec_push"] = _runtime_vec_push
    ns["_vec_pop"] = _runtime_vec_pop
    ns["_vec_truncate"] = _runtime_vec_truncate
    ns["_vec_rotate"] = _runtime_vec_rotate
    ns["_vec_fill"] = _runtime_vec_fill
    ns["_vec_swap"] = _runtime_vec_swap
    ns["_vec_extend_from_slice"] = _runtime_vec_extend_from_slice
    ns["_vec_resize"] = _runtime_vec_resize
    ns["_vec_split_off"] = _runtime_vec_split_off
    ns["_vec_partition"] = _runtime_vec_partition
    ns["_vec_drain"] = _runtime_vec_drain
    ns["_vec_extract_if"] = _runtime_vec_extract_if
    ns["_vec_resize_with"] = _runtime_vec_resize_with
    ns["_vec_fill_with"] = _runtime_vec_fill_with
    ns["_vec_partition_point"] = _runtime_vec_partition_point
    ns["_vec_binary_search_by"] = _runtime_vec_binary_search_by
    ns["_vec_binary_search_by_key"] = _runtime_vec_binary_search_by_key
    ns["_vec_swap_with_slice"] = _runtime_vec_swap_with_slice
    ns["_string_repeat"] = _runtime_string_repeat
    ns["_string_find"] = _runtime_string_find
    ns["_string_rfind"] = _runtime_string_rfind
    ns["_string_strip"] = _runtime_string_strip
    ns["_string_split_once"] = _runtime_string_split_once
    ns["_string_splitn"] = _runtime_string_splitn
    ns["_string_rsplit"] = _runtime_string_rsplit
    ns["_string_matches"] = _runtime_string_matches
    ns["_string_replacen"] = _runtime_string_replacen
    ns["_string_split_terminator"] = _runtime_string_split_terminator
    ns["_string_rsplit_terminator"] = _runtime_string_rsplit_terminator
    ns["_string_lines"] = _runtime_string_lines
    ns["_string_is_char_boundary"] = _runtime_string_is_char_boundary
    ns["_string_char_indices"] = _runtime_string_char_indices
    ns["_string_trim_matches"] = _runtime_string_trim_matches
    ns["_string_trim_matches_side"] = _runtime_string_trim_matches_side
    ns["_string_to_ascii_lowercase"] = _runtime_string_to_ascii_lowercase
    ns["_string_to_ascii_uppercase"] = _runtime_string_to_ascii_uppercase
    ns["_string_slice"] = _runtime_string_slice
    ns["_string_index_of"] = _runtime_string_index_of
    ns["_string_last_index_of"] = _runtime_string_last_index_of
    ns["_string_includes"] = _runtime_string_includes
    ns["_string_char_at"] = _runtime_string_char_at
    ns["_string_pad"] = _runtime_string_pad
    ns["_poly_slice"] = _poly_slice
    ns["_poly_index_of"] = _poly_index_of
    ns["_poly_last_index_of"] = _poly_last_index_of
    ns["_poly_includes"] = _poly_includes
    ns["_poly_at"] = _poly_at
    ns["_poly_concat"] = _poly_concat
    ns["_poly_replace_all"] = _poly_replace_all
    ns["_poly_char_at"] = _poly_char_at
    ns["_poly_pad"] = _poly_pad
    ns["_poly_lower"] = _poly_lower
    ns["_poly_upper"] = _poly_upper
    ns["_iter_take"] = _runtime_iter_take
    ns["_iter_drop"] = _runtime_iter_drop
    ns["_iter_to_array"] = _runtime_iter_to_array
    ns["encode_uri_component"] = _runtime_uri_encode_component
    ns["decode_uri_component"] = _runtime_uri_decode_component
    ns["encode_uri"] = _runtime_uri_encode
    ns["decode_uri"] = _runtime_uri_decode
    ns["_number_to_base"] = _runtime_number_to_base
    ns["_number_to_fixed"] = _runtime_number_to_fixed
    ns["_number_to_exponential"] = _runtime_number_to_exponential
    ns["_number_to_precision"] = _runtime_number_to_precision
    ns["_number_sign"] = _runtime_number_sign
    ns["_number_clamp"] = _runtime_number_clamp
    ns["_number_min"] = _runtime_number_min
    ns["_number_max"] = _runtime_number_max
    ns["_number_checked_add"] = _runtime_number_checked_add
    ns["_number_checked_sub"] = _runtime_number_checked_sub
    ns["_number_checked_mul"] = _runtime_number_checked_mul
    ns["_number_wrapping_add"] = _runtime_number_wrapping_add
    ns["_number_wrapping_sub"] = _runtime_number_wrapping_sub
    ns["_number_wrapping_mul"] = _runtime_number_wrapping_mul
    ns["_vec_at"] = _runtime_vec_at
    ns["_vec_slice"] = _runtime_vec_slice
    ns["_vec_to_reversed"] = _runtime_vec_to_reversed
    ns["_vec_to_sorted"] = _runtime_vec_to_sorted
    ns["_vec_with_index"] = _runtime_vec_with_index
    ns["_vec_join"] = _runtime_vec_join
    ns["_vec_includes"] = _runtime_vec_includes
    ns["_vec_index_of"] = _runtime_vec_index_of
    ns["_vec_last_index_of"] = _runtime_vec_last_index_of
    ns["_vec_every"] = _runtime_vec_every
    ns["_vec_find_last"] = _runtime_vec_find_last
    ns["_vec_find_last_index"] = _runtime_vec_find_last_index
    ns["_vec_reduce_right"] = _runtime_vec_reduce_right
    ns["_string_replace_range"] = _runtime_string_replace_range
    ns["_string_insert_str"] = _runtime_string_insert_str
    ns["_string_insert"] = _runtime_string_insert
    ns["_string_push"] = _runtime_string_push
    ns["_string_remove"] = _runtime_string_remove
    ns["_string_truncate"] = _runtime_string_truncate
    ns["_string_split_at"] = _runtime_string_split_at
    ns["_string_split_off"] = _runtime_string_split_off
    ns["_string_retain"] = _runtime_string_retain
    ns["_string_match_indices"] = _runtime_string_match_indices
    ns["_string_split_inclusive"] = _runtime_string_split_inclusive
    ns["_result_parse"] = _runtime_parse
    ns["_char_to_digit"] = _runtime_char_to_digit
    ns["_char_is_ascii_alphabetic"] = _runtime_char_is_ascii_alphabetic
    ns["_char_is_ascii_digit"] = _runtime_char_is_ascii_digit
    ns["_char_is_ascii_alphanumeric"] = _runtime_char_is_ascii_alphanumeric
    ns["_char_is_ascii_whitespace"] = _runtime_char_is_ascii_whitespace
    ns["_char_is_ascii_uppercase"] = _runtime_char_is_ascii_uppercase
    ns["_char_is_ascii_lowercase"] = _runtime_char_is_ascii_lowercase
    ns["_char_is_ascii_punctuation"] = _runtime_char_is_ascii_punctuation
    ns["_char_len_utf8"] = _runtime_char_len_utf8
    ns["_char_len_utf16"] = _runtime_char_len_utf16
    ns["_char_is_control"] = _runtime_char_is_control
    ns["_char_is_ascii_hexdigit"] = _runtime_char_is_ascii_hexdigit
    ns["_char_eq_ignore_ascii_case"] = _runtime_char_eq_ignore_ascii_case
    ns["_char_is_ascii_control"] = _runtime_char_is_ascii_control
    ns["_map_insert"] = _runtime_map_insert
    ns["_map_get"] = _runtime_map_get
    ns["_map_get_mut"] = _runtime_map_get_mut
    ns["_map_remove"] = _runtime_map_remove
    ns["_map_retain"] = _runtime_map_retain
    ns["_map_keys"] = _runtime_map_keys
    ns["_map_values"] = _runtime_map_values
    ns["_map_iter_mut"] = _runtime_map_iter_mut
    ns["_map_values_mut"] = _runtime_map_values_mut
    ns["_map_iter"] = _runtime_map_iter
    ns["_map_drain"] = _runtime_map_drain
    ns["_map_extend"] = _runtime_map_extend
    ns["_map_get_key_value"] = _runtime_map_get_key_value
    ns["_map_remove_entry"] = _runtime_map_remove_entry
    ns["_map_entry"] = _runtime_map_entry
    ns["_map_slot_set"] = _runtime_map_slot_set
    ns["_map_slot_aug"] = _runtime_map_slot_aug
    # M3 helpers
    ns["_btreemap_new"] = btreemap_new
    ns["_btreemap_insert"] = btreemap_insert_with_prev
    ns["_btreemap_get"] = btreemap_get
    ns["_btreemap_remove"] = btreemap_remove
    ns["_btreemap_contains"] = btreemap_contains
    ns["_btreemap_len"] = btreemap_len
    ns["_btreemap_is_empty"] = btreemap_is_empty
    ns["_btreemap_keys"] = btreemap_keys
    ns["_btreemap_values"] = btreemap_values
    ns["_btreemap_iter"] = btreemap_iter
    ns["_btreemap_entry"] = btreemap_entry
    ns["_btreemap_get_mut"] = btreemap_get_mut
    ns["_btreemap_first_key_value"] = btreemap_first_key_value
    ns["_btreemap_pop_first"] = btreemap_pop_first
    ns["_btreemap_range"] = btreemap_range
    ns["_hashset_new"] = hashset_new
    ns["_hashset_insert"] = hashset_insert
    ns["_hashset_contains"] = hashset_contains
    ns["_hashset_get_mut"] = hashset_get_mut
    ns["_hashset_remove"] = hashset_remove
    ns["_hashset_len"] = hashset_len
    ns["_hashset_is_empty"] = hashset_is_empty
    ns["_hashset_iter"] = hashset_iter
    ns["_hashset_is_subset"] = hashset_is_subset
    if target_width is None:
        ns["_cast"] = _runtime_cast
        ns["_cast_isize"] = cast_isize
        ns["_cast_usize"] = cast_usize
    else:
        ns["_cast"] = lambda value, ty: _runtime_cast(
            value,
            ty,
            target_width=target_width,
        )
        ns["_cast_isize"] = lambda value: cast_isize(
            value,
            target_width=target_width,
        )
        ns["_cast_usize"] = lambda value: cast_usize(
            value,
            target_width=target_width,
        )
    for _name, _fn in {
        "i8": cast_i8,
        "i16": cast_i16,
        "i32": cast_i32,
        "i64": cast_i64,
        "i128": cast_i128,
        "u8": cast_u8,
        "u16": cast_u16,
        "u32": cast_u32,
        "u64": cast_u64,
        "u128": cast_u128,
    }.items():
        ns[f"_cast_{_name}"] = _fn
    ns["drop"] = _runtime_drop
    ns["_dyn"] = _runtime_dyn
    ns["_dyn_downcast"] = _runtime_dyn_downcast
    ns["_div"] = _runtime_int_div
    ns["_mod"] = _runtime_int_rem
    ns["_at"] = _runtime_at
    ns["_at_mut"] = _runtime_at_mut
    return ns


def _collect_mut_address_names(node, out: set[str]) -> None:
    """Names whose address is taken with `&mut name` anywhere in the program."""
    from dataclasses import fields, is_dataclass

    if (
        isinstance(node, Unary)
        and node.op == "&mut"
        and isinstance(node.operand, Ident)
    ):
        out.add(node.operand.name)
    if not is_dataclass(node):
        return
    for info in fields(node):
        value = getattr(node, info.name, None)
        if isinstance(value, list):
            for entry in value:
                if isinstance(entry, tuple):
                    for part in entry:
                        if is_dataclass(part):
                            _collect_mut_address_names(part, out)
                elif is_dataclass(entry):
                    _collect_mut_address_names(entry, out)
        elif is_dataclass(value):
            _collect_mut_address_names(value, out)


# ---- Batch D: JSON, byte buffers, builtin errors --------------------------


class _Json:
    """A decoded JSON value.

    One class carries the seven JSON kinds, so `json::parse` has a concrete
    type to return and every accessor is checked: asking a string node for
    its keys raises instead of handing back the wrong shape.
    """

    __slots__ = ("_value", "kind")

    def __init__(self, kind: str, value) -> None:
        self.kind = kind
        self._value = value

    @staticmethod
    def wrap(value) -> _Json:
        if isinstance(value, _Json):
            return value
        if value is None:
            return _Json("null", None)
        if isinstance(value, bool):
            return _Json("bool", value)
        if isinstance(value, (int, float)):
            return _Json("number", value)
        if isinstance(value, str):
            return _Json("string", value)
        if isinstance(value, (list, tuple)):
            return _Json("array", [_Json.wrap(item) for item in value])
        if isinstance(value, dict):
            return _Json(
                "object",
                {str(key): _Json.wrap(item) for key, item in value.items()},
            )
        raise TypeError(f"cannot hold {type(value).__name__} as JSON")

    def unwrap(self):
        if self.kind == "array":
            return [item.unwrap() for item in self._value]
        if self.kind == "object":
            return {key: item.unwrap() for key, item in self._value.items()}
        return self._value

    def is_null(self) -> bool:
        return self.kind == "null"

    def is_bool(self) -> bool:
        return self.kind == "bool"

    def is_number(self) -> bool:
        return self.kind == "number"

    def is_string(self) -> bool:
        return self.kind == "string"

    def is_array(self) -> bool:
        return self.kind == "array"

    def is_object(self) -> bool:
        return self.kind == "object"

    def as_str(self) -> str:
        if self.kind != "string":
            return str(self._value)
        return self._value

    def as_bool(self) -> bool:
        return bool(self._value)

    def as_i64(self) -> int:
        return int(self._value)

    def as_f64(self) -> float:
        return float(self._value)

    def get(self, key):
        if self.kind != "object" or str(key) not in self._value:
            return _Option.none()
        return _Option.some(self._value[str(key)])

    def at(self, index):
        if self.kind != "array":
            return _Option.none()
        slot = int(index)
        if slot < 0:
            slot += len(self._value)
        if slot < 0 or slot >= len(self._value):
            return _Option.none()
        return _Option.some(self._value[slot])

    def keys(self) -> list:
        if self.kind != "object":
            return []
        return list(self._value.keys())

    def __len__(self) -> int:
        if self.kind in ("array", "object", "string"):
            return len(self._value)
        return 0

    def __str__(self) -> str:
        return _json_dumps(self.unwrap())

    def __repr__(self) -> str:
        return f"Json({self.__str__()})"


def _json_native(value):
    """Turn a host value into something `json.dumps` accepts."""
    if isinstance(value, _Json):
        return value.unwrap()
    if isinstance(value, dict):
        return {str(key): _json_native(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_native(item) for item in value]
    if hasattr(value, "__dict__") and not isinstance(value, type):
        return {
            key: _json_native(item)
            for key, item in vars(value).items()
            if not key.startswith("_")
        }
    return value


def _json_dumps(value) -> str:
    return json.dumps(_json_native(value), ensure_ascii=False)


def _json_parse(text) -> _Result:
    """`json::parse`: the decoded tree on success, the message on failure."""
    try:
        return _Result.from_ok(_Json.wrap(json.loads(str(text))))
    except Exception as error:  # a bad document and a bad argument agree on Err
        return _Result.from_err(str(error))


def _json_encode(value) -> str:
    """`json::stringify`: text for a Json node or any plain value."""
    return _json_dumps(value)


class _ArrayBuffer:
    """A fixed-length byte buffer; indexes read and write single bytes."""

    __slots__ = ("data",)

    def __init__(self, length) -> None:
        self.data = bytearray(int(length))

    def byte_len(self) -> int:
        return len(self.data)

    def fill(self, value) -> None:
        self.data[:] = bytes([int(value) & 0xFF]) * len(self.data)

    def to_vec(self) -> list:
        return list(self.data)

    def __len__(self) -> int:
        return len(self.data)

    def __getitem__(self, index):
        return self.data[int(index)]

    def __setitem__(self, index, value) -> None:
        self.data[int(index)] = int(value) & 0xFF

    def __eq__(self, other) -> bool:
        if isinstance(other, _ArrayBuffer):
            return self.data == other.data
        return NotImplemented


def _dataview_reader(fmt: str):
    def read(self, offset=0):
        return struct.unpack_from("<" + fmt, self.buffer.data, int(offset))[0]

    return read


def _dataview_writer(fmt: str):
    def write(self, offset, value) -> None:
        struct.pack_into("<" + fmt, self.buffer.data, int(offset), value)

    return write


class _DataView:
    """Little-endian reads and writes over an `ArrayBuffer`."""

    __slots__ = ("buffer",)

    def __init__(self, buffer) -> None:
        if isinstance(buffer, _ArrayBuffer):
            self.buffer = buffer
        else:
            self.buffer = _ArrayBuffer(int(buffer))

    def byte_len(self) -> int:
        return len(self.buffer.data)

    get_u8 = _dataview_reader("B")
    get_i8 = _dataview_reader("b")
    get_u16 = _dataview_reader("H")
    get_i16 = _dataview_reader("h")
    get_u32 = _dataview_reader("I")
    get_i32 = _dataview_reader("i")
    get_u64 = _dataview_reader("Q")
    get_i64 = _dataview_reader("q")
    get_f32 = _dataview_reader("f")
    get_f64 = _dataview_reader("d")

    set_u8 = _dataview_writer("B")
    set_i8 = _dataview_writer("b")
    set_u16 = _dataview_writer("H")
    set_i16 = _dataview_writer("h")
    set_u32 = _dataview_writer("I")
    set_i32 = _dataview_writer("i")
    set_u64 = _dataview_writer("Q")
    set_i64 = _dataview_writer("q")
    set_f32 = _dataview_writer("f")
    set_f64 = _dataview_writer("d")

    def __len__(self) -> int:
        return len(self.buffer.data)


class _Error:
    """A builtin error value: a name and a message, nothing thrown yet."""

    __slots__ = ("_message", "kind")

    def __init__(self, message="", kind="Error") -> None:
        self.kind = kind
        self._message = str(message)

    def message(self) -> str:
        return self._message

    def name(self) -> str:
        return self.kind

    def to_string(self) -> str:
        return f"{self.kind}: {self._message}"

    def __str__(self) -> str:
        return self.to_string()


__all__ = [
    "_SAFE_BUILTINS",
    "_FIXED_POINT",
    "_EFFECT_NODES",
    "_SKIP_FIELDS",
    "_has_effect",
    "_fixed_point_specs",
    "_sandbox_builtins",
    "TypeAssertionError",
    "_ConstEvalUnsupported",
    "_BINARY_FOLDERS",
    "_COMPARE_FOLDERS",
    "_eval_const_node",
    "_COLLECTION_ANNOTATIONS",
    "TypeErrorForBoundary",
    "TYPE_MAP",
    "_INT_TYPE_BITS",
    "_FLOAT_TYPE_NAMES",
    "_PRIMITIVE_NUMERIC_TYPES",
    "_MODULE_COUNTER",
    "MACRO_MAP",
    "RUNTIME_FAILURE_CODE",
    "RuntimeFailure",
    "_debug_argument_positions",
    "_strip_debug_specs",
    "_runtime_display",
    "_runtime_debug",
    "_runtime_panic",
    "_runtime_catch_unwind",
    "_runtime_drop",
    "_scope_drop",
    "_runtime_mem_forget",
    "_runtime_non_exhaustive_match",
    "_runtime_assert",
    "_runtime_assert_eq",
    "_runtime_assert_ne",
    "_runtime_at",
    "_runtime_at_mut",
    "_runtime_rust_len",
    "_runtime_rust_slice",
    "_runtime_vec_retain",
    "_runtime_vec_dedup",
    "_runtime_vec_dedup_by",
    "_DynValue",
    "_runtime_dyn",
    "_runtime_dyn_downcast",
    "_dyn_missing",
    "_runtime_vec_binary_search",
    "_runtime_vec_split_at",
    "_runtime_vec_is_sorted_by",
    "_runtime_vec_starts_with",
    "_runtime_vec_ends_with",
    "_runtime_vec_windows",
    "_runtime_vec_chunks",
    "_runtime_vec_chunks_exact",
    "_runtime_vec_drop_while",
    "_runtime_vec_each_cons",
    "_runtime_vec_each_slice",
    "_runtime_vec_chunk_while",
    "_runtime_vec_group_by",
    "_runtime_vec_tally",
    "_runtime_vec_interleave",
    "_runtime_chain_method",
    "_runtime_opt_chain",
    "_runtime_struct_with",
    "_runtime_vec_rchunks",
    "_runtime_vec_rchunks_exact",
    "_runtime_vec_concat",
    "_runtime_vec_swap_remove",
    "_runtime_vec_dedup_by_key",
    "_runtime_vec_is_sorted_by_key",
    "_runtime_vec_position",
    "_runtime_vec_any",
    "_runtime_vec_all",
    "_runtime_vec_min",
    "_runtime_vec_max",
    "_runtime_vec_sum",
    "_runtime_vec_product",
    "_runtime_vec_rev",
    "_runtime_vec_skip",
    "_runtime_vec_enumerate",
    "_runtime_vec_zip",
    "_runtime_vec_flatten",
    "_runtime_vec_chain",
    "_runtime_block_on",
    "_runtime_sleep_ms",
    "_runtime_spawn",
    "_runtime_select",
    "_runtime_timeout",
    "_runtime_yield_now",
    "_runtime_join",
    "_runtime_vec_count",
    "_runtime_vec_flat_map",
    "_runtime_vec_intersperse",
    "_runtime_vec_step_by",
    "_runtime_vec_split_first",
    "_runtime_vec_split_last",
    "_runtime_option_and",
    "_runtime_option_or",
    "_runtime_option_xor",
    "_runtime_filter",
    "_runtime_take_while",
    "_runtime_skip_while",
    "_runtime_collect",
    "_runtime_member_ref",
    "_runtime_vec_push",
    "_runtime_vec_pop",
    "_runtime_lookup",
    "_runtime_vec_get",
    "_runtime_vec_truncate",
    "_runtime_vec_rotate",
    "_runtime_vec_fill",
    "_runtime_vec_swap",
    "_runtime_vec_extend_from_slice",
    "_runtime_vec_resize",
    "_runtime_vec_split_off",
    "_runtime_vec_partition",
    "_runtime_vec_drain",
    "_runtime_vec_extract_if",
    "_runtime_vec_resize_with",
    "_runtime_vec_fill_with",
    "_runtime_vec_partition_point",
    "_runtime_vec_binary_search_by",
    "_runtime_vec_binary_search_by_key",
    "_runtime_vec_swap_with_slice",
    "_runtime_struct_rest",
    "_MapSlot",
    "_map_default_value",
    "_MapEntry",
    "_runtime_map_insert",
    "_runtime_map_get",
    "_runtime_map_get_mut",
    "_runtime_map_remove",
    "_runtime_map_retain",
    "_runtime_map_keys",
    "_runtime_map_values",
    "_runtime_map_iter_mut",
    "_runtime_map_values_mut",
    "_runtime_map_iter",
    "_runtime_map_drain",
    "_runtime_map_extend",
    "_runtime_map_get_key_value",
    "_runtime_map_remove_entry",
    "_runtime_map_entry",
    "_runtime_map_slot_set",
    "_runtime_map_slot_aug",
    "_runtime_cast",
    "_runtime_int_div",
    "_runtime_int_rem",
    "_runtime_string_repeat",
    "_runtime_string_find",
    "_runtime_string_rfind",
    "_runtime_string_strip",
    "_runtime_string_split_once",
    "_runtime_string_splitn",
    "_runtime_string_rsplit",
    "_runtime_string_matches",
    "_runtime_string_replacen",
    "_runtime_string_split_terminator",
    "_runtime_string_rsplit_terminator",
    "_runtime_string_lines",
    "_runtime_string_is_char_boundary",
    "_runtime_string_char_indices",
    "_runtime_string_trim_matches",
    "_runtime_string_trim_matches_side",
    "_runtime_string_to_ascii_lowercase",
    "_runtime_string_to_ascii_uppercase",
    "_index_window",
    "_runtime_string_slice",
    "_runtime_string_index_of",
    "_runtime_string_last_index_of",
    "_runtime_string_includes",
    "_runtime_string_char_at",
    "_runtime_string_pad",
    "_runtime_number_to_base",
    "_runtime_number_to_fixed",
    "_runtime_number_to_exponential",
    "_runtime_number_to_precision",
    "_runtime_number_sign",
    "_runtime_number_clamp",
    "_runtime_number_min",
    "_runtime_number_max",
    "_runtime_number_checked_add",
    "_runtime_number_checked_sub",
    "_runtime_number_checked_mul",
    "_runtime_number_wrapping_add",
    "_runtime_number_wrapping_sub",
    "_runtime_number_wrapping_mul",
    "_poly_slice",
    "_poly_index_of",
    "_poly_last_index_of",
    "_poly_includes",
    "_poly_at",
    "_poly_concat",
    "_poly_replace_all",
    "_poly_char_at",
    "_poly_pad",
    "_poly_lower",
    "_poly_upper",
    "_runtime_iter_take",
    "_runtime_iter_drop",
    "_runtime_iter_to_array",
    "_runtime_uri_encode_component",
    "_runtime_uri_decode_component",
    "_runtime_uri_encode",
    "_runtime_uri_decode",
    "_runtime_vec_at",
    "_runtime_vec_slice",
    "_runtime_vec_to_reversed",
    "_runtime_vec_to_sorted",
    "_runtime_vec_with_index",
    "_runtime_vec_join",
    "_runtime_vec_includes",
    "_runtime_vec_index_of",
    "_runtime_vec_last_index_of",
    "_runtime_vec_every",
    "_runtime_vec_find_last",
    "_runtime_vec_find_last_index",
    "_runtime_vec_reduce_right",
    "_string_char_index",
    "_string_range_bounds",
    "_runtime_string_replace_range",
    "_runtime_string_insert_str",
    "_runtime_string_insert",
    "_runtime_string_push",
    "_runtime_string_remove",
    "_runtime_string_truncate",
    "_runtime_string_split_at",
    "_runtime_string_split_off",
    "_runtime_string_retain",
    "_runtime_string_match_indices",
    "_runtime_string_split_inclusive",
    "_STRING_MUTATORS",
    "_STRING_VALUE_MUTATORS",
    "_runtime_parse",
    "_runtime_char_is_ascii_control",
    "_runtime_char_eq_ignore_ascii_case",
    "_runtime_char_is_ascii_hexdigit",
    "_runtime_char_is_control",
    "_runtime_char_len_utf16",
    "_runtime_char_len_utf8",
    "_runtime_char_is_ascii_punctuation",
    "_runtime_char_is_ascii_lowercase",
    "_runtime_char_is_ascii_uppercase",
    "_runtime_char_is_ascii_whitespace",
    "_runtime_char_is_ascii_alphanumeric",
    "_runtime_char_is_ascii_digit",
    "_runtime_char_is_ascii_alphabetic",
    "_runtime_char_to_digit",
    "_ResultErrSentinel",
    "_OptionNoneSentinel",
    "_hashset_new",
    "_raise",
    "_declares_field",
    "_runtime_print_text",
    "_builtin_format",
    "_builtin_print",
    "_fmt",
    "_seq_remove",
    "_f64_is_nan",
    "_f64_is_infinite",
    "_f64_is_finite",
    "_result_block",
    "_StaticBox",
    "_MutCell",
    "_BinaryHeap",
    "_OnceLock",
    "_OPTION_MEMBERS",
    "_option_member_names",
    "_OPTION_PASSTHROUGH_METHODS",
    "_OPTION_HELPER_METHODS",
    "_CONTAINER_TYPES",
    "_METHOD_REWRITES",
    "_HOST_TYPES",
    "_body_tries",
    "_body_yields",
    "_Option",
    "_ORDERED_FIELD_TYPES",
    "_SUPPORTED_DERIVES",
    "_COPY_FIELD_TYPES",
    "_UNION_FIELD_WIDTHS",
    "_VecDeque",
    "_LinkedList",
    "_frozenset_items",
    "_FrozenSet",
    "_bitset_items",
    "_BitSet",
    "_Result",
    "_host_lookup",
    "_FS_HELPERS",
    "_host_chr",
    "_TCP_RESPONSE_LIMIT",
    "_host_tcp_exchange",
    "_host_tls_exchange",
    "_TCP_HANDLES",
    "_TCP_NEXT_HANDLE",
    "_host_tcp_connect",
    "_host_tcp_send",
    "_host_tcp_recv",
    "_host_tcp_close",
    "_http_status_text",
    "_host_http_send",
    "_fs_result",
    "_host_fs_read_text",
    "_host_fs_write_text",
    "_host_fs_read_bytes",
    "_host_fs_write_bytes",
    "_host_fs_append_text",
    "_host_fs_exists",
    "_host_fs_remove",
    "_host_fs_create_dir",
    "_host_fs_metadata_size",
    "_host_fs_is_file",
    "_host_fs_is_dir",
    "_host_time_now_ms",
    "_host_time_now_ns",
    "_host_time_monotonic_ms",
    "_host_time_monotonic_ns",
    "_host_time_sleep_ms",
    "_SELENIUM_BROWSERS",
    "_SELENIUM_NEXT_HANDLE",
    "_SELENIUM_EXIT_CLEANUP_REGISTERED",
    "_SELENIUM_NETWORK_SCRIPT",
    "_selenium_trace",
    "_selenium_after_navigation",
    "_selenium_escape_field",
    "_selenium_close_remaining_browsers",
    "_selenium_register_exit_cleanup",
    "_selenium_error",
    "_selenium_import",
    "_selenium_options",
    "_selenium_driver",
    "_host_selenium_open",
    "_host_selenium_goto",
    "_selenium_wait_imports",
    "_selenium_store_elements",
    "_host_selenium_wait_css",
    "_host_selenium_query_all_css",
    "_selenium_browser_owning",
    "_host_selenium_query_all_css_in",
    "_selenium_element_or_error",
    "_selenium_is_stale",
    "_selenium_action_error",
    "_selenium_text_of",
    "_host_selenium_get_attr",
    "_host_selenium_execute_js",
    "_host_selenium_get_title",
    "_host_selenium_scroll_to",
    "_host_selenium_scroll_into_view",
    "_host_selenium_clear",
    "_host_selenium_wait_ready",
    "_selenium_element",
    "_selenium_element_error",
    "_host_selenium_click",
    "_host_selenium_send_keys",
    "_host_selenium_text",
    "_host_selenium_html",
    "_host_selenium_screenshot",
    "_host_selenium_quit",
    "_host_selenium_is_closed",
    "_host_selenium_quit_all",
    "_host_selenium_element_screenshot_to_file",
    "_host_selenium_execute_cdp",
    "_FS_HOST_FUNCTIONS",
    "_PythonEnumVariant",
    "_PhantomData",
    "_runtime_phantom_data",
    "_Strong",
    "_Cell",
    "_runtime_cell_new",
    "_runtime_strong_new",
    "_runtime_strong_count",
    "_runtime_clone",
    "_CellGuard",
    "_RefCell",
    "_UnsafeCell",
    "_UNINIT",
    "_MaybeUninit",
    "_runtime_maybe_uninit_new",
    "_ManuallyDrop",
    "_runtime_refcell_new",
    "_runtime_unsafecell_new",
    "_runtime_manual_new",
    "_MutRef",
    "_runtime_field_ref",
    "_runtime_index_ref",
    "_runtime_deref_store",
    "_ATOMIC_TYPES",
    "_Pin",
    "_runtime_pin_new",
    "_Ordering",
    "_Atomic",
    "_runtime_atomic_new",
    "_MutexGuard",
    "_Mutex",
    "_Condvar",
    "_RwLock",
    "_runtime_mutex_new",
    "_runtime_rwlock_new",
    "_runtime_condvar_new",
    "_FREED",
    "_RawPtr",
    "_runtime_ptr_alloc",
    "_runtime_ptr_read",
    "_runtime_ptr_write",
    "_LANE_ELEMS",
    "_lane_round",
    "_Lanes",
    "_LaneMask",
    "_runtime_lanes_splat",
    "_runtime_lanes_binop",
    "_runtime_lanes_cmp",
    "_runtime_mask_select",
    "_runtime_mask_any",
    "_runtime_mask_all",
    "_runtime_mask_count",
    "_runtime_ptr_free",
    "_Barrier",
    "_runtime_barrier_new",
    "_JoinHandle",
    "_runtime_thread_spawn",
    "_Sender",
    "_Receiver",
    "_runtime_channel_new",
    "_runtime_convert",
    "_runtime_type_name",
    "_runtime_deref",
    "_runtime_move",
    "_runtime_struct_copy",
    "_import_dataclass",
    "_import_enum",
    "_import_auto",
    "_RenameLoads",
    "_runtime_namespace",
    "_collect_mut_address_names",
    "_Json",
    "_json_native",
    "_json_dumps",
    "_json_parse",
    "_json_encode",
    "_ArrayBuffer",
    "_dataview_reader",
    "_dataview_writer",
    "_DataView",
    "_Error",
    "__all__",
]
