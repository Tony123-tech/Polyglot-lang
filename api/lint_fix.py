"""`polyglot lint --fix`: apply only the fixes a warning can prove.

Most lint findings are whole-program shapes, and this module refuses them by
name instead of guessing.  Two classes are safe to rewrite:

* an unused `let` whose initialiser is built from literals only.  Deleting such
  a binding cannot change a value the program reads, a call it makes, or a move
  it performs.  An initialiser that names another binding is refused, because
  deleting a read can change drop order and ownership.
* an `inline-hint`, which is an attribute insertion above the function.  The
  function is not touched.

The edited file must parse and check before anything is written; a refused file
is left byte-identical.  Shadowing and unhygienic captures have no fix here.
"""

from __future__ import annotations

from pathlib import Path

from api.ast_walk import iter_nodes
from api.lint import inline_hints, unused_bindings
from compiler.core.ast_nodes import (
    ArrayExpr,
    Binary,
    Block,
    Cast,
    FnDecl,
    LetStmt,
    LitBool,
    LitFloat,
    LitInt,
    LitStr,
    PatIdent,
    TupleExpr,
    Unary,
)
from compiler.core.include_expander import load_program


class FixRefused(Exception):
    """The warning has no rewrite that this fixer can prove."""


def _literal_only(expr) -> bool:
    """True when evaluating ``expr`` can neither call nor read a binding."""

    if isinstance(expr, (LitInt, LitFloat, LitStr, LitBool)):
        return True
    if isinstance(expr, (TupleExpr, ArrayExpr)):
        return all(_literal_only(item) for item in expr.elems)
    if isinstance(expr, Unary):
        return _literal_only(expr.operand)
    if isinstance(expr, Binary):
        return _literal_only(expr.left) and _literal_only(expr.right)
    if isinstance(expr, Cast):
        return _literal_only(expr.expr)
    return False


def _unused_let(program, name: str, line: int) -> LetStmt:
    for item in program.items:
        if not isinstance(item, FnDecl) or item.body is None:
            continue
        for node in iter_nodes(item.body):
            if isinstance(node, Block):
                for stmt in node.stmts:
                    if (
                        isinstance(stmt, LetStmt)
                        and isinstance(stmt.pattern, PatIdent)
                        and stmt.pattern.name == name
                        and int(stmt.line) == line
                    ):
                        return stmt
    raise FixRefused(f"binding `{name}` was not found at line {line}")


def _diagnostics(text: str) -> list[str]:
    from api.lsp import _validate_document

    return [
        str(item.get("message", "invalid edit"))
        for item in _validate_document(text, "lint-fix.poly")
    ]


def plan(source: str, program) -> tuple[list[tuple[int, str | None]], list[str]]:
    """Return (line edits, refusal notes); a ``None`` text deletes the line."""

    edits: list[tuple[int, str | None]] = []
    notes: list[str] = []
    lines = source.split("\n")

    for warning in unused_bindings(program):
        message = warning.message
        name = message.split("`")[1] if "`" in message else ""
        try:
            stmt = _unused_let(program, name, warning.line)
        except FixRefused as error:
            notes.append(str(error))
            continue
        if not _literal_only(stmt.value):
            notes.append(
                f"line {warning.line}: `{name}` has an initialiser that names a "
                "value or calls a function, so deleting it could change the program"
            )
            continue
        text = lines[warning.line - 1] if 0 < warning.line <= len(lines) else ""
        if not text.strip().startswith("let") or not text.rstrip().endswith(";"):
            notes.append(
                f"line {warning.line}: the binding is not one whole `let` line"
            )
            continue
        edits.append((warning.line, None))

    for warning in inline_hints(program):
        if any(line == warning.line for line, _text in edits):
            notes.append(f"line {warning.line}: two edits target one line")
            continue
        edits.append((warning.line, "#[inline]"))
    return edits, notes


def apply_file(path: Path) -> list[str]:
    source = path.read_text(encoding="utf-8")
    program = load_program(str(path))
    edits, notes = plan(source, program)
    report: list[str] = list(notes)
    if not edits:
        report.append("nothing to fix")
        return report

    lines = source.split("\n")
    # Apply from the bottom so an inserted line does not move an edit above it.
    fixes = 0
    for line, text in sorted(edits, key=lambda item: item[0], reverse=True):
        if text is None:
            del lines[line - 1]
            report.append(f"line {line}: removed an unused literal binding")
        else:
            lines.insert(line - 1, text)
            report.append(f"line {line}: inserted `{text}`")
        fixes += 1
    candidate = "\n".join(lines)

    diagnostics = _diagnostics(candidate)
    if diagnostics:
        report.append(
            "nothing was written: the edited file does not check: "
            + "; ".join(diagnostics[:3])
        )
        return report
    path.write_text(candidate, encoding="utf-8")
    report.append(f"wrote {fixes} fix(es) to {path.name}")
    return report
