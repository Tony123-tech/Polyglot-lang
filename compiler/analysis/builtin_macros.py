"""Expansion of builtin expression macros.

The parser keeps ``name!(...)`` as a :class:`MacroCall` node.  This pass folds
the macros whose value is known before code generation (``stringify!``,
``concat!``, ``line!``, ``column!``, ``file!``, ``env!``, ``option_env!``,
``include_str!``, ``include_bytes!``,
``module_path!``) and rejects ``compile_error!``.  ``static_assert!`` is a
statement macro: a constant condition that folds to ``false`` is a compile
error, and one that folds to ``true`` leaves no statement behind, so no backend
has to know the macro exists.  Because the value becomes an
ordinary literal, every backend sees the same node and the parity guarantee is
unchanged.

Expansion is per file: ``line!`` reports the line in the file that contains the
call, and ``file!`` reports that file's path.  ``include_str!`` resolves the
path relative to the file it appears in.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

from compiler.core import ast_nodes as ast


class BuiltinMacroError(Exception):
    """A builtin macro that cannot produce a value."""

    def __init__(self, message: str, line: int, col: int, help_text: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.col = col
        self.help_text = help_text


def _token_text(call: ast.MacroCall) -> str:
    """Return the source text of the macro arguments."""
    raw = getattr(call, "raw", None)
    if isinstance(raw, str):
        return raw.strip()
    return ""


def _string_value(expr: ast.Expr) -> str:
    if isinstance(expr, ast.LitStr):
        return expr.value
    if isinstance(expr, ast.LitInt):
        return str(expr.value)
    if isinstance(expr, ast.LitFloat):
        return expr.raw
    if isinstance(expr, ast.LitBool):
        return "true" if expr.value else "false"
    raise BuiltinMacroError(
        "concat! only accepts literals",
        expr.line,
        expr.col,
        "pass string, integer, float or boolean literals",
    )


def _path_argument(call: ast.MacroCall) -> str:
    if isinstance(call.args, str):
        text = call.args.strip()
        if len(text) >= 2 and text[0] == text[-1] == '"':
            return text[1:-1]
        return text
    if len(call.args) != 1 or not isinstance(call.args[0], ast.LitStr):
        raise BuiltinMacroError(
            f"{call.path}! expects one string path",
            call.line,
            call.col,
            f'write {call.path}!("path/to/file")',
        )
    return call.args[0].value


def _resolve_include(call: ast.MacroCall, file: Path | None) -> Path:
    if file is None:
        raise BuiltinMacroError(
            f"{call.path}! needs a file path to resolve the argument against",
            call.line,
            call.col,
            "compile a file instead of passing a bare string",
        )
    target = (file.parent / _path_argument(call)).resolve()
    if not target.is_file():
        raise BuiltinMacroError(
            f"{call.path}! target is not a file: {target}",
            call.line,
            call.col,
            "check that the path exists and is a regular file",
        )
    return target


def _constant(expr: ast.Expr) -> object:
    """Fold a constant expression over literals, or raise."""
    if isinstance(expr, ast.Paren):
        return _constant(expr.inner)
    if isinstance(expr, ast.LitInt):
        return expr.value
    if isinstance(expr, ast.LitFloat):
        return expr.value
    if isinstance(expr, ast.LitStr):
        return expr.value
    if isinstance(expr, ast.LitBool):
        return expr.value
    if isinstance(expr, ast.Unary):
        value = _constant(expr.operand)
        if expr.op == "!":
            if not isinstance(value, bool):
                raise _not_constant(expr)
            return not value
        if (
            expr.op == "-"
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
        ):
            return -value
        raise _not_constant(expr)
    if isinstance(expr, ast.Binary):
        left = _constant(expr.left)
        right = _constant(expr.right)
        return _binary(expr, left, right)
    raise _not_constant(expr)


def _not_constant(expr: ast.Expr) -> BuiltinMacroError:
    return BuiltinMacroError(
        "static_assert! needs a constant condition",
        expr.line,
        expr.col,
        "reduce it to literals with !, &&, ||, +, -, *, / and comparisons",
    )


def _binary(expr: ast.Binary, left: object, right: object) -> object:
    op = expr.op
    if op == "&&":
        return bool(left) and bool(right)
    if op == "||":
        return bool(left) or bool(right)
    if op in {"+", "-", "*", "/"}:
        if isinstance(left, bool) or isinstance(right, bool):
            raise _not_constant(expr)
        if not isinstance(left, (int, float)) or not isinstance(right, (int, float)):
            raise _not_constant(expr)
        if op == "+":
            return left + right
        if op == "-":
            return left - right
        if op == "*":
            return left * right
        if right == 0:
            raise BuiltinMacroError(
                "static_assert! divides by zero",
                expr.line,
                expr.col,
                "the condition is evaluated while compiling",
            )
        return left / right
    if op in {"==", "!=", "<", ">", "<=", ">="}:
        try:
            if op == "==":
                return left == right
            if op == "!=":
                return left != right
            if op == "<":
                return left < right
            if op == ">":
                return left > right
            if op == "<=":
                return left <= right
            return left >= right
        except TypeError as error:
            raise _not_constant(expr) from error
    raise _not_constant(expr)


def _assert_message(call: ast.MacroCall) -> str:
    if isinstance(call.args, str) or not call.args:
        raise BuiltinMacroError(
            "static_assert! takes a condition",
            call.line,
            call.col,
            "write static_assert!(1 + 1 == 2)",
        )
    if len(call.args) > 2:
        raise BuiltinMacroError(
            f"static_assert! takes a condition and an optional message, got {len(call.args)}",
            call.line,
            call.col,
            'write static_assert!(condition, "message")',
        )
    if len(call.args) == 2:
        message = call.args[1]
        if not isinstance(message, ast.LitStr):
            raise BuiltinMacroError(
                "static_assert! message must be a string literal",
                message.line,
                message.col,
                'write static_assert!(condition, "message")',
            )
        return message.value
    return ""


def _static_assert(call: ast.MacroCall) -> None:
    """Reject a false constant condition; a true one emits nothing."""
    message = _assert_message(call)
    condition = _constant(call.args[0])
    if not isinstance(condition, bool):
        raise BuiltinMacroError(
            "static_assert! condition must be a boolean",
            call.line,
            call.col,
            "compare values, or use !",
        )
    if condition:
        return
    text = message or "static assertion failed"
    raise BuiltinMacroError(text, call.line, call.col, "the condition folds to false")


def _expand(call: ast.MacroCall, file: Path | None) -> ast.Expr:
    name = call.path
    if name == "stringify":
        text = _token_text(call)
        return ast.LitStr(call.line, call.col, text)
    if name == "concat":
        if isinstance(call.args, str):
            parts = [call.args]
        else:
            parts = [_string_value(arg) for arg in call.args]
        return ast.LitStr(call.line, call.col, "".join(parts))
    if name == "line":
        _arity(call, 0)
        return ast.LitInt(call.line, call.col, call.line, str(call.line))
    if name == "column":
        _arity(call, 0)
        return ast.LitInt(call.line, call.col, call.col, str(call.col))
    if name == "file":
        _arity(call, 0)
        if file is None:
            raise BuiltinMacroError(
                "file! needs the compiling file's path",
                call.line,
                call.col,
                "compile a file instead of passing a bare string",
            )
        return ast.LitStr(call.line, call.col, str(file))
    if name == "env":
        key = _string_argument(name, call)
        if key not in os.environ:
            raise BuiltinMacroError(
                f"environment variable {key} is not set",
                call.line,
                call.col,
                f"export {key} before compiling, or use option_env!",
            )
        return ast.LitStr(call.line, call.col, os.environ[key])
    if name == "option_env":
        key = _string_argument(name, call)
        if key in os.environ:
            return ast.OptionSome(
                call.line, call.col, ast.LitStr(call.line, call.col, os.environ[key])
            )
        return ast.OptionNone(call.line, call.col)
    if name == "compile_error":
        message = _string_argument(name, call)
        raise BuiltinMacroError(
            message, call.line, call.col, "remove the failing branch"
        )
    if name == "cfg":
        text = _token_text(call)
        from compiler.analysis.cfg import predicate

        try:
            value = predicate(text)
        except Exception as error:  # CfgError carries no useful position here
            raise BuiltinMacroError(
                f"cfg! predicate is malformed: {error}",
                call.line,
                call.col,
                'write cfg!(feature = "name")',
            ) from error
        return ast.LitBool(call.line, call.col, value)
    if name == "include_str":
        target = _resolve_include(call, file)
        return ast.LitStr(call.line, call.col, target.read_text(encoding="utf-8"))
    if name == "module_path":
        _arity(call, 0)
        if file is None:
            raise BuiltinMacroError(
                "module_path! needs the compiling file's path",
                call.line,
                call.col,
                "compile a file instead of passing a bare string",
            )
        return ast.LitStr(call.line, call.col, Path(file).stem)
    if name == "include_bytes":
        target = _resolve_include(call, file)
        payload = target.read_bytes()
        return ast.ArrayExpr(
            call.line,
            call.col,
            [ast.LitInt(call.line, call.col, byte, str(byte)) for byte in payload],
        )
    raise BuiltinMacroError(
        f"unknown builtin macro {name}!",
        call.line,
        call.col,
        "this macro is not expanded by the compiler",
    )


def _arity(call: ast.MacroCall, expected: int) -> None:
    count = 0 if isinstance(call.args, str) else len(call.args)
    if count != expected:
        raise BuiltinMacroError(
            f"{call.path}! takes {expected} argument(s), got {count}",
            call.line,
            call.col,
            f"write {call.path}!()",
        )


def _string_argument(name: str, call: ast.MacroCall) -> str:
    if len(call.args) != 1 or not isinstance(call.args[0], ast.LitStr):
        raise BuiltinMacroError(
            f"{name}! expects one string literal",
            call.line,
            call.col,
            f'write {name}!("text")',
        )
    return call.args[0].value


BUILTIN_NAMES = frozenset(
    {
        "stringify",
        "concat",
        "line",
        "column",
        "file",
        "env",
        "option_env",
        "compile_error",
        "cfg",
        "include_str",
        "include_bytes",
        "module_path",
    }
)


def expand_builtin_macros(
    program: ast.Program, *, file: str | Path | None = None
) -> ast.Program:
    """Fold builtin expression macros into literals, in place."""
    path = Path(file) if file is not None else None
    return _rewrite_value(program, path)  # type: ignore[return-value]


def _statement_macro(value: object) -> ast.MacroCall | None:
    """Return the macro a statement exists only to invoke, if any."""
    if (
        isinstance(value, ast.ExprStmt)
        and isinstance(value.expr, ast.MacroCall)
        and value.expr.path == "static_assert"
    ):
        return value.expr
    if isinstance(value, ast.MacroCall) and value.path == "static_assert":
        return value
    return None


def _rewrite_value(value: object, file: Path | None) -> object:
    if isinstance(value, ast.MacroCall):
        if value.path == "static_assert":
            raise BuiltinMacroError(
                "static_assert! is a statement",
                value.line,
                value.col,
                "put it on its own line, ending with a semicolon",
            )
        if value.path not in BUILTIN_NAMES:
            value.args = _rewrite_value(value.args, file)  # type: ignore[assignment]
            return value
        return _expand(value, file)
    if isinstance(value, ast.Node):
        for field in dataclasses.fields(value):
            if field.name == "span":
                continue
            setattr(value, field.name, _rewrite_value(getattr(value, field.name), file))
        return value
    if isinstance(value, list):
        output = []
        for item in value:
            call = _statement_macro(item)
            if call is not None:
                _static_assert(call)
                continue
            output.append(_rewrite_value(item, file))
        return output
    if isinstance(value, tuple):
        return tuple(_rewrite_value(item, file) for item in value)
    return value
