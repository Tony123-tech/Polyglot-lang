"""Minimal Language Server for Polyglot.

The server speaks JSON-RPC over stdio and implements the small surface needed
for editor navigation: document sync, go-to-definition, and completion.  It
also publishes structured E001-E009 diagnostics on open/change/save, using the
same front-end validation as ``polyglot check``.  It deliberately avoids a
third-party LSP dependency so the parser and AST are the only source of truth.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, TextIO
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from api.symbols import Symbol, hover_markdown, index_program, resolve
from api.visualizer import diagnostic, lsp_position_to_offset, span_to_lsp_range
from compiler.core import ast_nodes as ast
from compiler.core.ast_nodes import (
    ConstDecl,
    EnumDecl,
    FnDecl,
    ImplBlock,
    PatIdent,
    PatRef,
    Program,
    StructDecl,
    TypeAlias,
    type_display_name,
)
from compiler.core.include_expander import (
    IncludeCycleError,
    IncludeNotFoundError,
    expand_includes,
    load_program,
)
from compiler.core.lexer import LexError, Token, TokenType, lex
from compiler.core.parser import ParseError, parse_recovering

COMPLETION_FUNCTION = 3
COMPLETION_CLASS = 7
COMPLETION_ENUM = 13
COMPLETION_CONSTANT = 14
COMPLETION_STRUCT = 22
COMPLETION_TYPE_PARAMETER = 25


class LspError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ServerState:
    documents: dict[str, str] = field(default_factory=dict)
    published_hashes: dict[str, dict[str, str]] = field(default_factory=dict)
    notifications: list[dict[str, Any]] = field(default_factory=list)
    shutting_down: bool = False
    exited: bool = False


def drain_notifications(state: ServerState) -> list[dict[str, Any]]:
    """Return and clear queued server-initiated notifications."""
    pending = list(state.notifications)
    state.notifications.clear()
    return pending


def _uri_to_path(uri: str) -> str:
    """Best-effort conversion of a ``file:`` document URI to a local path."""
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        return url2pathname(unquote(parsed.path))
    return uri


def _validate_document(text: str, uri: str | None = None) -> list[dict[str, Any]]:
    """Run the front-end checks used by ``polyglot check`` on document text.

    Parsing is recovering so independent syntax errors are all published in
    one notification. Includes are resolved relative to the document URI when
    possible, and the Python translator performs the monomorphization/
    termination checks. Only the public E001-E009 codes (plus lexer/parser
    ``SYNTAX``) are surfaced; unrelated internal exceptions are ignored rather
    than mislabelled as language diagnostics.
    """
    try:
        program, errors = parse_recovering(lex(text))
    except (LexError, ParseError) as error:
        return [diagnostic(error, text, phase="parse")]
    if errors:
        return [diagnostic(error, text, phase="parse") for error in errors]

    if uri:
        try:
            program = expand_includes(program, _uri_to_path(uri))
        except (IncludeCycleError, IncludeNotFoundError) as error:
            return [diagnostic(error, text, phase="check")]

    try:
        from backends.python.translator import Translator

        Translator().translate_program(program)
    except Exception as error:
        code = getattr(error, "code", None)
        if code in {
            "E001",
            "E002",
            "E003",
            "E004",
            "E005",
            "E006",
            "E007",
            "E008",
            "E009",
        }:
            return [diagnostic(error, text, phase="check")]
    return []


# All public codes are hard errors in `polyglot check`; the explicit mapping
# keeps LSP severity deterministic and identical to the CLI's interpretation.
_SEVERITY_BY_CODE: dict[str, int] = {
    "SYNTAX": 1,
    **{f"E{index:03d}": 1 for index in range(1, 10)},
}


def _severity(code: str | None) -> int:
    """Map a public diagnostic code to an LSP DiagnosticSeverity (1 = Error)."""
    return _SEVERITY_BY_CODE.get(code or "", 1)


def _lsp_diagnostic(text: str, item: dict[str, Any]) -> dict[str, Any]:
    """Convert one structured diagnostic into an LSP ``Diagnostic``."""
    code = item.get("code")
    return {
        "range": span_to_lsp_range(
            text,
            item.get("span"),
            line=item.get("line"),
            col=item.get("col"),
        ),
        "severity": _severity(code),
        "source": "polyglot",
        "message": str(item.get("message") or ""),
        "code": code,
        "data": {"code": code, "fix": item.get("fix")},
    }


def _lint_diagnostics(text: str, uri: str | None) -> list[dict[str, Any]]:
    """Surface `polyglot lint`'s dead bindings with the Unnecessary tag.

    Deprecated items have no tag because the language has no `#[deprecated]`
    attribute for the tag to mark. Ranges are widened to the identifier the
    warning points at so an editor can grey out the whole name.
    """
    from api.lint import unused_bindings

    out: list[dict[str, Any]] = []
    for warning in unused_bindings(_parse_document(text)):
        lines = text.split("\n")
        if not (1 <= warning.line <= len(lines)):
            continue
        line_text = lines[warning.line - 1]
        start = max(0, warning.col - 1)
        end = start + 1
        while end < len(line_text) and (
            line_text[end].isalnum() or line_text[end] == "_"
        ):
            end += 1
        out.append(
            {
                "range": {
                    "start": {"line": warning.line - 1, "character": start},
                    "end": {"line": warning.line - 1, "character": end},
                },
                "severity": 4,
                "source": "polyglot",
                "message": warning.message,
                "code": "lint/dead-code",
                "tags": [1],
            }
        )
    return out


def _publish_diagnostics(uri: str, text: str) -> dict[str, Any]:
    """Build a ``textDocument/publishDiagnostics`` notification."""
    diagnostics = [
        _lsp_diagnostic(text, item) for item in _validate_document(text, uri)
    ]
    diagnostics.extend(_lint_diagnostics(text, uri))
    return {
        "jsonrpc": "2.0",
        "method": "textDocument/publishDiagnostics",
        "params": {"uri": uri, "diagnostics": diagnostics},
    }


def _parse_document(text: str) -> Program:
    program, _errors = parse_recovering(lex(text))
    return program


def _word_at(text: str, position: dict[str, Any]) -> str | None:
    line = int(position.get("line", 0))
    if line < 0 or line >= len(text.split("\n")):
        return None
    offset = _position_to_offset(text, position)

    def is_word_char(index: int) -> bool:
        return 0 <= index < len(text) and (text[index].isalnum() or text[index] == "_")

    if not is_word_char(offset) and is_word_char(offset - 1):
        offset -= 1
    if not is_word_char(offset):
        return None
    start = offset
    end = offset + 1
    while is_word_char(start - 1):
        start -= 1
    while is_word_char(end):
        end += 1
    return text[start:end]


def _item_symbols(program: Program) -> list[tuple[str, int, Any]]:
    symbols: list[tuple[str, int, Any]] = []
    for item in program.items:
        if isinstance(item, FnDecl):
            symbols.append((item.name, COMPLETION_FUNCTION, item))
        elif isinstance(item, StructDecl):
            symbols.append((item.name, COMPLETION_STRUCT, item))
        elif isinstance(item, EnumDecl):
            symbols.append((item.name, COMPLETION_ENUM, item))
        elif isinstance(item, ConstDecl):
            symbols.append((item.name, COMPLETION_CONSTANT, item))
        elif isinstance(item, TypeAlias):
            symbols.append((item.name, COMPLETION_TYPE_PARAMETER, item))
        elif isinstance(item, ImplBlock):
            for member in item.items:
                if isinstance(member, FnDecl):
                    symbols.append((member.name, COMPLETION_FUNCTION, member))
    return symbols


_KEYWORD_TOKEN_TYPES = frozenset(
    {
        "IF",
        "ELSE",
        "WHILE",
        "FOR",
        "IN",
        "RETURN",
        "LET",
        "MUT",
        "FN",
        "MATCH",
        "LOOP",
        "BREAK",
        "CONTINUE",
        "TRUE",
        "FALSE",
        "STRUCT",
        "ENUM",
        "IMPL",
        "TRAIT",
        "MOD",
        "USE",
        "PUB",
        "CONST",
        "STATIC",
        "TYPE",
        "AS",
        "WHERE",
        "SELF",
        "UNSAFE",
        "ASYNC",
        "AWAIT",
        "DEFER",
        "ERRDEFER",
    }
)

_SYMBOL_KINDS = {
    "function": 12,  # Function
    "method": 12,
    "struct": 23,  # Struct
    "enum": 10,  # Enum
    "constant": 14,  # Constant
    "type": 26,  # TypeParameter
    "field": 8,  # Field
    "variant": 22,  # EnumMember
}

_OPERATOR_TOKEN_TYPES = frozenset(
    {
        "PLUS",
        "MINUS",
        "STAR",
        "SLASH",
        "PERCENT",
        "PLUS_PIPE",
        "MINUS_PIPE",
        "STAR_PIPE",
        "EQEQ",
        "NEQ",
        "LT",
        "GT",
        "LE",
        "GE",
        "ANDAND",
        "OROR",
        "BANG",
        "EQ",
        "PLUSEQ",
        "MINUSEQ",
        "STAREQ",
        "SLASHEQ",
        "AMP",
        "PIPE",
    }
)

_TOKEN_TYPES = [
    "keyword",
    "function",
    "type",
    "variable",
    "property",
    "string",
    "number",
    "comment",
    "operator",
]

_TOKEN_TYPE_INDEX = {name: index for index, name in enumerate(_TOKEN_TYPES)}


def _line_offset(text: str, line: int) -> int:
    """Character offset of the start of a 0-based line."""
    if line <= 0:
        return 0
    newlines = 0
    for index, char in enumerate(text):
        if char == "\n":
            newlines += 1
            if newlines == line:
                return index + 1
    return len(text)


def _declaration_range(symbol: Symbol) -> dict[str, Any]:
    return {
        "start": {"line": symbol.line - 1, "character": symbol.col - 1},
        "end": {
            "line": symbol.line - 1,
            "character": symbol.col - 1 + len(symbol.name),
        },
    }


def _declaration_location(uri: str, symbol: Symbol) -> dict[str, Any]:
    return {"uri": uri, "range": _declaration_range(symbol)}


def _binding_of(text: str, position: dict[str, Any]) -> Any:
    """The scope-aware binding under the cursor, or `None`.

    `Symbol` knows module-level declarations only, so a local `let` had no
    definition to jump to and a rename had to be lexical across the whole file.
    `compiler.analysis.scope` answers which binding a use means; this is the one
    place the LSP asks it, so definition, references and rename agree.

    The question is asked by character offset, not by column: an editor position
    is UTF-16 and a column here is a character count, so a line holding a
    non-BMP character would put the two out of step. `spans.binding_at_offset()`
    converts once, in one place.
    """
    found = _token_at(text, position)
    if found is None:
        return None
    try:
        program = _parse_document(text)
        from compiler.analysis.spans import binding_at_offset

        return binding_at_offset(program, text, _position_to_offset(text, position))
    except (LexError, ParseError, ValueError, TypeError, IndexError, AttributeError, KeyError):
        return None


def _name_range(name: str, line: int, col: int) -> dict[str, Any]:
    return {
        "start": {"line": line - 1, "character": col - 1},
        "end": {"line": line - 1, "character": col - 1 + len(name)},
    }


def _binding_ranges(
    binding: Any, include_declaration: bool = True
) -> list[dict[str, Any]]:
    """Every position that spells this binding, declaration first by source order."""
    ranges: list[dict[str, Any]] = []
    position = binding.position()
    if include_declaration and position is not None:
        ranges.append(_name_range(binding.name, position[0], position[1]))
    for use in binding.uses:
        ranges.append(_name_range(binding.name, use.line, use.col))
    ranges.sort(key=lambda item: (item["start"]["line"], item["start"]["character"]))
    return ranges


def _token_at(text: str, position: dict[str, Any]) -> tuple[str, int, int] | None:
    """The word under the cursor plus its 1-based line and 0-based column."""
    offset = _position_to_offset(text, position)
    line = int(position.get("line", 0))
    line_start = _line_offset(text, line)

    def is_word_char(index: int) -> bool:
        return 0 <= index < len(text) and (text[index].isalnum() or text[index] == "_")

    if not is_word_char(offset) and is_word_char(offset - 1):
        offset -= 1
    if not is_word_char(offset):
        return None
    start = offset
    while is_word_char(start - 1):
        start -= 1
    stop = offset + 1
    while is_word_char(stop):
        stop += 1
    return text[start:stop], line + 1, start - line_start


def _word_range_at(text: str, position: dict[str, Any]) -> dict[str, Any] | None:
    found = _token_at(text, position)
    if found is None:
        return None
    word, line, col = found
    return {
        "start": {"line": line - 1, "character": col},
        "end": {"line": line - 1, "character": col + len(word)},
    }


def _resolve_at(
    text: str, position: dict[str, Any]
) -> tuple[Symbol, dict[str, Any]] | None:
    found = _token_at(text, position)
    if found is None:
        return None
    word, line, col = found
    symbol = resolve(index_program(_parse_document(text)), word, line, col + 1)
    if symbol is None:
        return None
    return symbol, _word_range_at(text, position) or _declaration_range(symbol)


_QUALIFIER = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*::\s*", re.DOTALL)


def _qualifier_before(text: str, offset: int) -> str | None:
    match = _QUALIFIER.search(text[:offset])
    if match is None:
        return None
    return match.group(1)


def _imported_definition(
    uri: str, text: str, position: dict[str, Any]
) -> dict[str, Any] | None:
    """Jump into an imported file using the program's symbol table."""
    if not uri.startswith("file://"):
        return None
    path = _uri_to_path(uri)
    found = _token_at(text, position)
    if found is None:
        return None
    word, _line, _col = found
    offset = _position_to_offset(text, position)
    qualifier = _qualifier_before(text, offset)
    try:
        program = load_program(path)
    except (OSError, ValueError, TypeError, LexError, ParseError, IncludeCycleError, IncludeNotFoundError, KeyError):
        return None
    candidates = [
        mangled
        for mangled, display in program.symbols.items()
        if display.split("::")[-1] == word
        and (qualifier is None or display.startswith(f"{qualifier}::"))
    ]
    if len(candidates) != 1:
        return None
    target = candidates[0]
    for item in program.items:
        if getattr(item, "name", None) != target:
            continue
        origin = program.modules.get(id(item))
        if origin is None:
            return None
        display = program.symbols[target].split("::")[-1]
        line_text = program.source_lines.get(item.line, "")
        start_char = line_text.find(display)
        if start_char < 0:
            start_char = item.col - 1
        return {
            "uri": Path(origin).as_uri(),
            "range": {
                "start": {"line": item.line - 1, "character": start_char},
                "end": {"line": item.line - 1, "character": start_char + len(display)},
            },
        }
    return None


def _type_text(text: str, ty: Any) -> str:
    """The source spelling of a type node, falling back to a reconstruction.

    The parser attaches a span to most type nodes, so slicing the document is
    exact and costs nothing; the reconstruction is for the ones it does not, and
    it only ever describes shapes the AST names outright.
    """
    span = getattr(ty, "span", None)
    if isinstance(span, tuple) and len(span) == 2:
        start, end = span
        if isinstance(start, int) and isinstance(end, int) and 0 <= start < end:
            slice_ = text[start:end].strip()
            if slice_:
                return slice_
    if isinstance(ty, ast.TypeName):
        if ty.args:
            inner = ", ".join(_type_text(text, arg) for arg in ty.args)
            return f"{ty.name}<{inner}>"
        return ty.name
    if isinstance(ty, ast.TypeRef):
        return (
            f"&mut {_type_text(text, ty.inner)}"
            if ty.mutable
            else (f"&{_type_text(text, ty.inner)}")
        )
    if isinstance(ty, ast.TypeSlice):
        return f"[{_type_text(text, ty.inner)}]"
    if isinstance(ty, ast.TypeTuple):
        return "(" + ", ".join(_type_text(text, item) for item in ty.elems) + ")"
    if isinstance(ty, ast.TypeUnit):
        return "()"
    return "?"


def _binding_hover(text: str, position: dict[str, Any]) -> dict[str, Any] | None:
    """Hover for a name a scope binds: its kind, its type, where it came from.

    A module-level name already has a `Symbol` card, which states the whole
    declaration. A local has no symbol at all — it is not a program-level
    declaration — so without this the hover on `x` in `x + 1` said nothing, and
    the one question worth asking there (what type is `x`?) had no answer in the
    editor even though the declaration one line up spells it.
    """
    binding = _binding_of(text, position)
    if binding is None or binding.kind == "item":
        return None
    line = getattr(binding.node, "line", None)
    col = getattr(binding.node, "col", None)
    if line is None or col is None:
        return None
    annotation = getattr(binding, "annotation", None)
    if annotation is not None:
        declared = f"let {binding.name}: {_type_text(text, annotation)}"
        shown = _type_text(text, annotation)
    else:
        declared = f"let {binding.name}"
        shown = None
    where = binding.scope
    while where is not None and where.owner is None:
        where = where.parent
    owner = getattr(where, "owner", None)
    body = f"```polyglot\n{declared}\n```\n`{binding.name}` ({binding.kind})"
    if owner:
        body += f" in `{owner}`"
    body += f", declared at line {line}, column {col}"
    if shown is None:
        body += "\n\nno type annotation; the type is whatever codegen infers"
    word_range = None
    found = _token_at(text, position)
    if found is not None and found[0] == binding.name:
        word_range = _name_range(found[0], found[1], found[2])
    return {
        "contents": {"kind": "markdown", "value": body},
        "range": word_range or _name_range(binding.name, line, col),
    }


def _symbol_hover(text: str, position: dict[str, Any]) -> dict[str, Any] | None:
    local = _binding_hover(text, position)
    if local is not None:
        return local
    resolved = _resolve_at(text, position)
    if resolved is None:
        return None
    symbol, word_range = resolved
    return {
        "contents": {"kind": "markdown", "value": hover_markdown(symbol)},
        "range": word_range,
    }


def _folding_ranges(text: str) -> list[dict[str, Any]]:
    """Line-based fold regions: brace-delimited blocks and comment runs.

    The scan counts braces and `//` prefixes without a second parser pass; it
    is conservative, so a brace inside a string literal can mis-group, but the
    result never claims a fold the editor cannot open.
    """
    lines = text.splitlines()
    ranges: list[dict[str, Any]] = []
    stack: list[int] = []
    for index, line in enumerate(lines):
        for char in line:
            if char == "{":
                stack.append(index)
            elif char == "}" and stack:
                start = stack.pop()
                if index > start:
                    ranges.append(
                        {"startLine": start, "endLine": index, "kind": "region"}
                    )
    run_start: int | None = None
    for index, line in enumerate(lines):
        if line.lstrip().startswith("//"):
            if run_start is None:
                run_start = index
        elif run_start is not None:
            if index - 1 > run_start:
                ranges.append(
                    {"startLine": run_start, "endLine": index - 1, "kind": "comment"}
                )
            run_start = None
    if run_start is not None and len(lines) - 1 > run_start:
        ranges.append(
            {"startLine": run_start, "endLine": len(lines) - 1, "kind": "comment"}
        )
    import_start: int | None = None
    for index, line in enumerate(lines):
        is_import = line.lstrip().startswith(("import ", "use ", "mod "))
        if is_import:
            if import_start is None:
                import_start = index
        elif import_start is not None:
            if index - 1 > import_start:
                ranges.append(
                    {"startLine": import_start, "endLine": index - 1, "kind": "imports"}
                )
            import_start = None
    if import_start is not None and len(lines) - 1 > import_start:
        ranges.append(
            {"startLine": import_start, "endLine": len(lines) - 1, "kind": "imports"}
        )
    return ranges


def _document_symbols(uri: str, text: str) -> list[dict[str, Any]]:
    symbols = index_program(_parse_document(text))
    parents = [
        symbol
        for symbol in symbols
        if symbol.owner is None and symbol.kind in _SYMBOL_KINDS
    ]
    children_by_owner: dict[str, list[Symbol]] = {}
    for symbol in symbols:
        if symbol.owner is None and symbol.kind not in {"field", "variant", "method"}:
            continue
        if symbol.kind in {"field", "variant", "method"}:
            children_by_owner.setdefault(symbol.owner or "", []).append(symbol)
    lines = text.split("\n")

    def line_length(line: int) -> int:
        return len(lines[line]) if 0 <= line < len(lines) else 0

    out: list[dict[str, Any]] = []
    for parent in parents:
        entry: dict[str, Any] = {
            "name": parent.name,
            "kind": _SYMBOL_KINDS[parent.kind],
            "detail": parent.detail,
            "range": {
                "start": {"line": parent.line - 1, "character": parent.col - 1},
                "end": {
                    "line": max(parent.line, parent.end_line) - 1,
                    "character": line_length(max(parent.line, parent.end_line) - 1),
                },
            },
            "selectionRange": _declaration_range(parent),
        }
        children = children_by_owner.get(parent.name, [])
        if children:
            entry["children"] = [
                {
                    "name": child.name,
                    "kind": _SYMBOL_KINDS[child.kind],
                    "detail": child.detail,
                    "range": _declaration_range(child),
                    "selectionRange": _declaration_range(child),
                }
                for child in children
            ]
        out.append(entry)
    return out


def _line_comments(text: str) -> list[tuple[int, int, int]]:
    """(line, col, length) for every `//` comment, skipping string literals."""
    found: list[tuple[int, int, int]] = []
    for number, line_text in enumerate(text.split("\n")):
        in_string = False
        escaped = False
        for index, char in enumerate(line_text):
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
                continue
            if line_text.startswith("//", index):
                found.append((number, index, len(line_text) - index))
                break
    return found


def _token_class(token: Token, symbols: list[Symbol]) -> str | None:
    positions = {(symbol.line - 1, symbol.col - 1): symbol for symbol in symbols}
    declared = positions.get((token.line - 1, token.col - 1))
    candidates = [symbol for symbol in symbols if symbol.name == token.value]
    target = declared if declared is not None and declared.name == token.value else None
    if target is None and len(candidates) == 1:
        target = candidates[0]
    if token.type is TokenType.IDENT:
        if target is None:
            return None
        if target.kind in {"function", "method"}:
            return "function"
        if target.kind in {"struct", "enum", "type"}:
            return "type"
        if target.kind == "field":
            return "property"
        return "variable"
    if token.value in _KEYWORDS or token.type.name in _KEYWORD_TOKEN_TYPES:
        return "keyword"
    if token.type in {TokenType.STRING, TokenType.CHAR}:
        return "string"
    if token.type is TokenType.NUMBER:
        return "number"
    if token.type.name in _OPERATOR_TOKEN_TYPES:
        return "operator"
    return None


def _semantic_tokens(text: str) -> dict[str, Any]:
    symbols = index_program(_parse_document(text))
    raw: list[tuple[int, int, int, int, int]] = []
    for token in lex(text):
        kind = _token_class(token, symbols)
        if kind is None:
            continue
        is_declaration = any(
            symbol.name == token.value
            and (symbol.line, symbol.col) == (token.line, token.col)
            for symbol in symbols
        )
        raw.append(
            (
                token.line - 1,
                token.col - 1,
                len(token.value),
                _TOKEN_TYPE_INDEX[kind],
                1 if is_declaration else 0,
            )
        )
    for line, col, length in _line_comments(text):
        raw.append((line, col, length, _TOKEN_TYPE_INDEX["comment"], 0))
    raw.sort(key=lambda item: (item[0], item[1]))
    data: list[int] = []
    previous_line = 0
    previous_col = 0
    for line, col, length, type_index, modifiers in raw:
        delta_line = line - previous_line
        delta_col = col - previous_col if delta_line == 0 else col
        data.extend([delta_line, delta_col, length, type_index, modifiers])
        previous_line, previous_col = line, col
    return {"data": data}


COMPLETION_VARIABLE = 6


def _enclosing_function(
    program: Program, text: str, position: dict[str, Any]
) -> str | None:
    """The name of the function whose body holds the cursor, if any."""
    from compiler.analysis import spans as span_map

    offset = _position_to_offset(text, position)
    for node in span_map.chain_at(program, offset):
        if isinstance(node, FnDecl):
            return node.name
    return None


def _scope_owner(scope: Any) -> str | None:
    """The function a scope belongs to, walking out until one names it."""
    while scope is not None and scope.owner is None:
        scope = scope.parent
    return getattr(scope, "owner", None)


def _scoped_completion_items(
    text: str, position: dict[str, Any]
) -> list[dict[str, Any]]:
    """Names the cursor can actually mean: locals, parameters, generics, catches.

    `_item_symbols()` lists what the file declares at module level; a local is
    not a declaration the program has, so `total` never appeared in completion
    even though hover and definition already knew it. The filter is the
    enclosing function plus "declared before the cursor" — a binding from a
    sibling function or from a later line cannot be what the user is typing.

    It can over-offer one thing: a `let` inside a block that has already closed
    is still listed, because the walk records scopes but not their line extents.
    An extra suggestion is a nuisance; a missing one is a bug in the list, so
    the error is made in the harmless direction.
    """
    from compiler.analysis.scope import bindings

    try:
        program = _parse_document(text)
    except (LexError, ParseError, ValueError, TypeError, IndexError, AttributeError, KeyError):
        return []
    owner = _enclosing_function(program, text, position)
    line = int(position.get("line", 0)) + 1
    column = int(position.get("character", 0)) + 1
    items: list[dict[str, Any]] = []
    for binding in bindings(program):
        if binding.kind == "item":
            continue
        if _scope_owner(binding.scope) != owner:
            continue
        declared = binding.position()
        if declared is not None and declared >= (line, column):
            continue
        annotation = getattr(binding, "annotation", None)
        detail = "local"
        if binding.kind == "param":
            detail = "parameter"
        elif binding.kind == "generic":
            detail = "type parameter"
        elif binding.kind == "catch":
            detail = "catch name"
        if annotation is not None:
            detail += f": {_type_text(text, annotation)}"
        kind = (
            COMPLETION_TYPE_PARAMETER
            if binding.kind == "generic"
            else COMPLETION_VARIABLE
        )
        items.append(
            {
                "label": binding.name,
                "kind": kind,
                "detail": detail,
                "sortText": f"0{binding.name}",
            }
        )
    return items


def _word_prefix(text: str, position: dict[str, Any]) -> str:
    line_index = int(position.get("line", 0))
    character = int(position.get("character", 0))
    lines = text.splitlines()
    if line_index >= len(lines):
        return ""
    line = lines[line_index][:character]
    start = len(line)
    while start > 0 and (line[start - 1].isalnum() or line[start - 1] == "_"):
        start -= 1
    return line[start:]


def _text_document_uri(params: dict[str, Any]) -> str:
    return str(params["textDocument"]["uri"])


_ENUM_PATH_RE = re.compile(r"([A-Za-z_][\w]*)\s*::\s*([\w]*)$")


def _node_range(node: Any) -> dict[str, Any]:
    line = getattr(node, "line", 1) - 1
    col = getattr(node, "col", 1) - 1
    name = getattr(node, "name", "")
    return {
        "start": {"line": line, "character": col},
        "end": {"line": line, "character": col + len(name)},
    }


def _workspace_symbols(documents: dict[str, str], query: str) -> list[dict[str, Any]]:
    """Search the open buffers; unopened files are not indexed."""
    wanted = query.lower()
    out: list[dict[str, Any]] = []
    for uri, text in sorted(documents.items()):
        program = _parse_document(text)
        for name, kind, node in _item_symbols(program):
            if wanted and wanted not in name.lower():
                continue
            symbol_kind = {COMPLETION_STRUCT: 23, COMPLETION_ENUM: 10}.get(kind, kind)
            out.append(
                {
                    "name": name,
                    "kind": symbol_kind,
                    "location": {"uri": uri, "range": _node_range(node)},
                }
            )
            if len(out) >= 200:
                return out
    return out


def _hierarchy_item(uri: str, name: str, node: Any, kind: int = 12) -> dict[str, Any]:
    return {
        "name": name,
        "kind": kind,
        "uri": uri,
        "range": _node_range(node),
        "selectionRange": _node_range(node),
        "data": {"name": name},
    }


def _call_edges(text: str) -> list[tuple[str, str, Any]]:
    """(caller, callee, call node) triples for one document."""
    from api.ast_walk import iter_nodes
    from api.callgraph import functions
    from compiler.core.ast_nodes import Call, Ident, MethodCall
    from compiler.core.ast_nodes import Path as PathExpr

    program = _parse_document(text)
    names = {fn.name for fn in functions(program)}
    out: list[tuple[str, str, Any]] = []
    for fn in functions(program):
        if fn.body is None:
            continue
        for node in iter_nodes(fn.body):
            callee = None
            if isinstance(node, Call):
                func = node.func
                if isinstance(func, Ident):
                    callee = func.name
                elif isinstance(func, PathExpr) and func.segments:
                    callee = func.segments[-1]
            elif isinstance(node, MethodCall):
                callee = node.method
            if callee in names:
                out.append((fn.name, callee, node))
    return out


def _prepare_call_hierarchy(
    uri: str, text: str, position: dict[str, Any]
) -> list[dict[str, Any]]:
    name = _identifier_at(text, position)
    if name is None:
        return []
    program = _parse_document(text)
    for symbol_name, kind, node in _item_symbols(program):
        if symbol_name == name and kind == COMPLETION_FUNCTION:
            return [_hierarchy_item(uri, name, node)]
    return []


def _call_hierarchy(
    documents: dict[str, str], item: dict[str, Any], *, incoming: bool
) -> list[dict[str, Any]]:
    name = str((item.get("data") or {}).get("name") or item.get("name") or "")
    if not name:
        return []
    out: list[dict[str, Any]] = []
    key = "fromRanges" if incoming else "toRanges"
    for uri, text in sorted(documents.items()):
        program = _parse_document(text)
        nodes = {
            symbol: node
            for symbol, kind, node in _item_symbols(program)
            if kind == COMPLETION_FUNCTION
        }
        for caller, callee, call in _call_edges(text):
            other = caller if incoming else callee
            if (callee if incoming else caller) != name:
                continue
            node = nodes.get(other)
            if node is None:
                continue
            entry = _hierarchy_item(uri, other, node)
            entry[key] = [
                span_to_lsp_range(
                    text,
                    getattr(call, "span", None),
                    line=getattr(call, "line", 1),
                    col=getattr(call, "col", 1),
                )
            ]
            out.append(entry)
    return out


def _prepare_type_hierarchy(
    uri: str, text: str, position: dict[str, Any]
) -> list[dict[str, Any]]:
    name = _identifier_at(text, position)
    if name is None:
        return []
    program = _parse_document(text)
    for node in program.items:
        if isinstance(node, StructDecl) and node.name == name:
            item = _hierarchy_item(uri, name, node, 23)
            item["data"] = {"name": name, "kind": "struct"}
            return [item]
        if isinstance(node, EnumDecl) and node.name == name:
            item = _hierarchy_item(uri, name, node, 10)
            item["data"] = {"name": name, "kind": "enum"}
            return [item]
    return []


def _type_hierarchy(
    documents: dict[str, str], item: dict[str, Any], *, supertypes: bool
) -> list[dict[str, Any]]:
    data = item.get("data") or {}
    name = str(data.get("name") or item.get("name") or "")
    if not name:
        return []
    out: list[dict[str, Any]] = []
    for uri, text in sorted(documents.items()):
        program = _parse_document(text)
        declarations = {
            node.name: node
            for node in program.items
            if isinstance(node, (StructDecl, EnumDecl))
        }
        for node in program.items:
            if not isinstance(node, ImplBlock):
                continue
            ty = type_display_name(node.ty)
            trait = type_display_name(node.trait) if node.trait is not None else None
            if supertypes and ty == name and trait is not None:
                target = next(
                    (
                        candidate
                        for candidate in program.items
                        if getattr(candidate, "name", "") == trait
                    ),
                    node,
                )
                out.append(_hierarchy_item(uri, trait, target, 11))
            if not supertypes and trait == name and ty in declarations:
                out.append(_hierarchy_item(uri, ty, declarations[ty], 23))
    return out


def _identifier_at(text: str, position: dict[str, Any]) -> str | None:
    offset = _position_to_offset(text, position)
    start = offset
    while start > 0 and (text[start - 1].isalnum() or text[start - 1] == "_"):
        start -= 1
    end = offset
    while end < len(text) and (text[end].isalnum() or text[end] == "_"):
        end += 1
    return text[start:end] or None


def _document_highlights(text: str, position: dict[str, Any]) -> list[dict[str, Any]]:
    """Every occurrence of the identifier under the cursor, as token ranges."""
    name = _identifier_at(text, position)
    if name is None:
        return []
    try:
        tokens = lex(text)
    except LexError:
        return []
    out: list[dict[str, Any]] = []
    for token in tokens:
        if token.type != TokenType.IDENT or token.value != name:
            continue
        out.append(
            {
                "range": span_to_lsp_range(
                    text, (token.pos, token.pos + len(token.value))
                ),
                "kind": 1,
            }
        )
    return out


def _selection_range(text: str, position: dict[str, Any]) -> dict[str, Any]:
    """Word, then line, then whole document, so shrinking always terminates."""
    offset = _position_to_offset(text, position)
    start = offset
    while start > 0 and (text[start - 1].isalnum() or text[start - 1] == "_"):
        start -= 1
    end = offset
    while end < len(text) and (text[end].isalnum() or text[end] == "_"):
        end += 1
    line = int(position.get("line", 0))
    lines = text.splitlines()
    line_start = sum(len(item) + 1 for item in lines[:line])
    line_end = line_start + len(lines[line]) if line < len(lines) else line_start
    return {
        "range": span_to_lsp_range(text, (start, end)),
        "parent": {
            "range": span_to_lsp_range(text, (line_start, line_end)),
            "parent": {"range": span_to_lsp_range(text, (0, len(text)))},
        },
    }


def _enum_variant_items(text: str, position: dict[str, Any]) -> list[dict[str, Any]]:
    """Complete `Color::` into the declared variants of that enum.

    Only a path that names an enum declared in the open document is expanded;
    an unknown path gets nothing, because inventing variants would offer an
    edit the parser rejects.
    """
    line_index = int(position.get("line", 0))
    character = int(position.get("character", 0))
    lines = text.splitlines()
    if line_index >= len(lines):
        return []
    before = lines[line_index][:character]
    match = _ENUM_PATH_RE.search(before)
    if match is None:
        return []
    wanted, prefix = match.group(1), match.group(2)
    program = _parse_document(text)
    for node in program.items:
        if not isinstance(node, EnumDecl) or node.name != wanted:
            continue
        items = []
        for variant in node.variants:
            if prefix and not variant.name.startswith(prefix):
                continue
            label = f"{node.name}::{variant.name}"
            if variant.fields:
                payload = ", ".join(type_display_name(ty) for ty in variant.fields)
                label = f"{label}({payload})"
            items.append(
                {
                    "label": variant.name,
                    "kind": 20,
                    "detail": label,
                    "insertText": variant.name,
                }
            )
        return items
    return []


_CALLEE_ASSOC_RE = re.compile(r"([A-Za-z_][\w]*)\s*::\s*([A-Za-z_][\w]*)$")


def _call_open_paren(text: str, offset: int) -> int | None:
    """Index of the `(` that opens the call containing `offset`, if any."""
    depth = 0
    index = offset - 1
    while index >= 0:
        char = text[index]
        if char in ")]}":
            depth += 1
        elif char in "([{":
            if depth == 0:
                return index if char == "(" else None
            depth -= 1
        index -= 1
    return None


def _active_parameter(text: str, open_index: int, offset: int) -> int:
    """Zero-based index of the argument the cursor sits in."""
    active = 0
    depth = 0
    quote: str | None = None
    index = open_index + 1
    while index < offset:
        char = text[index]
        if quote is not None:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
        elif char in {'"', "'"}:
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            active += 1
        index += 1
    return active


def _param_label(param: Any) -> str:
    pattern = param.pattern
    name = _pattern_label(pattern)
    if param.ty is None:
        return name
    return f"{name}: {type_display_name(param.ty)}"


def _pattern_label(pattern: Any) -> str:
    if isinstance(pattern, PatIdent):
        return pattern.name
    if isinstance(pattern, PatRef):
        return ("&mut " if pattern.mutable else "&") + _pattern_label(pattern.inner)
    return "_"


def _signature_of(fn: FnDecl) -> dict[str, Any]:
    labels = [_param_label(param) for param in fn.params]
    label = f"{fn.name}({', '.join(labels)})"
    if fn.ret is not None:
        label = f"{label} -> {type_display_name(fn.ret)}"
    return {"label": label, "parameters": [{"label": item} for item in labels]}


def _signature_help(
    text: str,
    position: dict[str, Any],
) -> dict[str, Any] | None:
    """Signature help for free and associated function calls.

    Method calls on a user-defined `impl` are resolved by name, not by
    receiver type: the server has no type checker, and a wrong-but-plausible
    signature is worse than listing the declarations that share the name.
    """
    offset = _position_to_offset(text, position)
    open_index = _call_open_paren(text, offset)
    if open_index is None:
        return None
    before = text[:open_index].rstrip()
    assoc = _CALLEE_ASSOC_RE.search(before)
    if assoc is not None:
        type_name, name = assoc.group(1), assoc.group(2)
        wanted_type, wanted_name = type_name, name
    else:
        method = re.search(r"\.\s*([A-Za-z_][\w]*)$", before)
        free = re.search(r"([A-Za-z_][\w]*)$", before)
        if method is not None:
            wanted_type, wanted_name = None, method.group(1)
        elif free is not None:
            wanted_type, wanted_name = None, free.group(1)
        else:
            return None
    program = _parse_document(text)
    signatures: list[dict[str, Any]] = []
    for node in program.items:
        if (
            isinstance(node, FnDecl)
            and node.name == wanted_name
            and wanted_type is None
        ):
            signatures.append(_signature_of(node))
        elif isinstance(node, ImplBlock) and (
            wanted_type is None or type_display_name(node.ty) == wanted_type
        ):
            for item in node.items:
                if isinstance(item, FnDecl) and item.name == wanted_name:
                    signatures.append(_signature_of(item))
    if not signatures:
        return None
    active = _active_parameter(text, open_index, offset)
    for signature in signatures:
        count = len(signature["parameters"])
        signature["activeParameter"] = min(active, max(0, count - 1))
    return {"signatures": signatures, "activeSignature": 0}


def _identifier_positions(text: str, name: str) -> list[dict[str, Any]]:
    """Ranges of every identifier token in ``text`` spelled ``name``."""
    out: list[dict[str, Any]] = []
    for token in lex(text):
        if token.type is TokenType.IDENT and token.value == name:
            out.append(
                {
                    "start": {"line": token.line - 1, "character": token.col - 1},
                    "end": {
                        "line": token.line - 1,
                        "character": token.col - 1 + len(name),
                    },
                }
            )
    return out


_COLOR_CALL = re.compile(r"Color::(hex|rgb|rgba)\s*\(([^()]*)\)")


def _source_position(text: str, offset: int) -> dict[str, int]:
    line = text.count("\n", 0, offset)
    line_start = text.rfind("\n", 0, offset)
    return {"line": line, "character": offset - line_start - 1}


def _integer_literal(raw: str) -> int | None:
    try:
        return int(raw.strip(), 0)
    except ValueError:
        return None


def _colour_component(raw: str) -> int | None:
    value = _integer_literal(raw)
    if value is None:
        return None
    return max(0, min(255, value))


def _document_colours(text: str) -> list[dict[str, Any]]:
    """Colour swatches for the `Color::hex/rgb/rgba` calls a document names.

    The language has no colour literal, so the provider reports the standard
    library constructor calls rather than inventing a token type.  Only
    integer arguments are read; a computed channel is skipped rather than
    guessed.
    """

    out: list[dict[str, Any]] = []
    for match in _COLOR_CALL.finditer(text):
        kind = match.group(1)
        parts = [part.strip() for part in match.group(2).split(",")]
        if kind == "hex" and len(parts) == 1:
            value = _integer_literal(parts[0])
            if value is None or value < 0 or value > 0xFFFFFF:
                continue
            red = (value >> 16) & 0xFF
            green = (value >> 8) & 0xFF
            blue = value & 0xFF
            alpha = 255
        elif kind in {"rgb", "rgba"} and len(parts) == (3 if kind == "rgb" else 4):
            channels = [_colour_component(part) for part in parts]
            if any(channel is None for channel in channels):
                continue
            red, green, blue = channels[:3]
            alpha = channels[3] if kind == "rgba" else 255
        else:
            continue
        start = _source_position(text, match.start())
        end = _source_position(text, match.end())
        out.append(
            {
                "range": {"start": start, "end": end},
                "color": {
                    "red": red / 255,
                    "green": green / 255,
                    "blue": blue / 255,
                    "alpha": alpha / 255,
                },
            }
        )
    return out


def _symbol_name_at(text: str, position: dict[str, Any]) -> str | None:
    resolved = _resolve_at(text, position)
    if resolved:
        return resolved[0].name
    return _word_at(text, position)


def handle_request(
    state: ServerState,
    method: str,
    params: dict[str, Any] | None,
) -> Any:
    params = params or {}

    if method == "initialize":
        # LSP 3.17 has no `publishDiagnosticsProvider` capability: publishing
        # diagnostics is an unsolicited server -> client notification.  Keep
        # the numeric (full-document) sync form and simply send notifications
        # on didOpen/didChange/didSave.
        return {
            "capabilities": {
                "textDocumentSync": 1,
                "definitionProvider": True,
                "referencesProvider": True,
                "hoverProvider": True,
                "documentSymbolProvider": True,
                "codeLensProvider": {"resolveProvider": True},
                "semanticTokensProvider": {
                    "legend": {
                        "tokenTypes": list(_TOKEN_TYPES),
                        "tokenModifiers": ["declaration"],
                    },
                    "full": True,
                },
                "completionProvider": {"triggerCharacters": [".", ":"]},
                "signatureHelpProvider": {"triggerCharacters": ["(", ","]},
                "inlayHintProvider": True,
                "workspaceSymbolProvider": True,
                "callHierarchyProvider": True,
                "typeHierarchyProvider": True,
                "documentHighlightProvider": True,
                "selectionRangeProvider": True,
                "codeActionProvider": {
                    "codeActionKinds": ["quickfix", "refactor.extract"],
                },
                "foldingRangeProvider": True,
                "linkedEditingRangeProvider": True,
                "colorProvider": True,
                "monikerProvider": {"scheme": "polyglot"},
                "documentFormattingProvider": True,
                "renameProvider": {"prepareProvider": True},
                "documentRangeFormattingProvider": True,
                "documentOnTypeFormattingProvider": {
                    "firstTriggerCharacter": "}",
                    "moreTriggerCharacter": ["\n"],
                },
            },
            "serverInfo": {"name": "polyglot-lsp", "version": "0.1.0"},
        }
    if method in {"initialized", "workspace/didChangeConfiguration"}:
        return None
    if method == "shutdown":
        state.shutting_down = True
        return None
    if method == "exit":
        state.exited = True
        return None

    if method == "textDocument/didOpen":
        document = params["textDocument"]
        uri = str(document["uri"])
        text = str(document.get("text", ""))
        state.documents[uri] = text
        from api.incremental import hashes

        state.published_hashes[uri] = hashes(_parse_document(text))
        state.notifications.append(_publish_diagnostics(uri, text))
        return None
    if method == "textDocument/didChange":
        uri = _text_document_uri(params)
        text = state.documents.get(uri, "")
        for change in params.get("contentChanges", []):
            if "range" not in change:
                text = str(change.get("text", ""))
            else:
                text = _apply_incremental_change(text, change)
        state.documents[uri] = text
        from api.incremental import hashes

        current = hashes(_parse_document(text))
        if state.published_hashes.get(uri) != current:
            state.published_hashes[uri] = current
            state.notifications.append(_publish_diagnostics(uri, text))
        return None
    if method == "textDocument/didSave":
        uri = _text_document_uri(params)
        text = params.get("text")
        if text is None:
            text = state.documents.get(uri, "")
        else:
            text = str(text)
            state.documents[uri] = text
        state.notifications.append(_publish_diagnostics(uri, text))
        return None
    if method == "textDocument/didClose":
        state.documents.pop(_text_document_uri(params), None)
        return None

    if method == "textDocument/definition":
        uri = _text_document_uri(params)
        text = state.documents.get(uri, "")
        position = params.get("position", {})
        # A local binding is invisible to the module symbol table, and it also
        # shadows it, so the scope answer has to be asked first.
        binding = _binding_of(text, position)
        if binding is not None and binding.kind != "item" and binding.position():
            line, col = binding.position()
            return {"uri": uri, "range": _name_range(binding.name, line, col)}
        resolved = _resolve_at(text, position)
        if resolved:
            return _declaration_location(uri, resolved[0])
        return _imported_definition(uri, text, position)

    if method == "textDocument/references":
        uri = _text_document_uri(params)
        text = state.documents.get(uri, "")
        binding = _binding_of(text, params.get("position", {}))
        if binding is None:
            return []
        include = bool((params.get("context") or {}).get("includeDeclaration", True))
        return [
            {"uri": uri, "range": span} for span in _binding_ranges(binding, include)
        ]

    if method == "textDocument/hover":
        uri = _text_document_uri(params)
        return _symbol_hover(state.documents.get(uri, ""), params.get("position", {}))

    if method == "textDocument/documentSymbol":
        uri = _text_document_uri(params)
        return _document_symbols(uri, state.documents.get(uri, ""))

    if method == "textDocument/foldingRange":
        uri = _text_document_uri(params)
        return _folding_ranges(state.documents.get(uri, ""))

    if method == "textDocument/rangeFormatting":
        from api.formatting import format_range

        uri = _text_document_uri(params)
        span = params.get("range") or {}
        start = int((span.get("start") or {}).get("line", 0))
        end = int((span.get("end") or {}).get("line", start))
        return format_range(state.documents.get(uri, ""), start, end)

    if method == "textDocument/onTypeFormatting":
        from api.formatting import format_on_type

        uri = _text_document_uri(params)
        position = params.get("position") or {}
        return format_on_type(
            state.documents.get(uri, ""),
            int(position.get("line", 0)),
            str(params.get("ch", "")),
        )

    if method == "textDocument/codeLens":
        uri = _text_document_uri(params)
        from api.codelens import lenses

        return lenses(state.documents.get(uri, ""))

    if method == "codeLens/resolve":
        from api.codelens import resolve_lens

        lens = params.get("codeLens") if "codeLens" in params else params
        return resolve_lens(lens if isinstance(lens, dict) else {})

    if method == "textDocument/rename":
        uri = _text_document_uri(params)
        text = state.documents.get(uri, "")
        position = params.get("position", {})
        name = _symbol_name_at(text, position)
        new_name = str(params.get("newName", ""))
        if not name or not new_name or not re.fullmatch(r"[A-Za-z_][\w]*", new_name):
            return None
        binding = _binding_of(text, position)
        if binding is not None and binding.kind != "item":
            # The use list is the rename: a shadowed name in a sibling scope is
            # a different binding, so it must not be rewritten.
            return {
                "changes": {
                    uri: [
                        {"range": span, "newText": new_name}
                        for span in _binding_ranges(binding, True)
                    ]
                }
            }
        ranges = _identifier_positions(text, name)
        if not ranges:
            return None
        return {"changes": {uri: [{"range": r, "newText": new_name} for r in ranges]}}

    if method == "textDocument/formatting":
        from api.formatting import format_document

        return format_document(state.documents.get(_text_document_uri(params), ""))

    if method == "textDocument/prepareRename":
        uri = _text_document_uri(params)
        text = state.documents.get(uri, "")
        name = _symbol_name_at(text, params.get("position", {}))
        if not name:
            return None
        ranges = _identifier_positions(text, name)
        if not ranges:
            return None
        return {"range": ranges[0], "placeholder": name}  # whole word, not one char

    if method == "textDocument/linkedEditingRange":
        uri = _text_document_uri(params)
        text = state.documents.get(uri, "")
        name = _symbol_name_at(text, params.get("position", {}))
        if not name:
            return None
        ranges = _identifier_positions(text, name)
        return (
            {"ranges": ranges, "wordPattern": r"\b" + name + r"\b"} if ranges else None
        )

    if method == "textDocument/moniker":
        uri = _text_document_uri(params)
        text = state.documents.get(uri, "")
        name = _symbol_name_at(text, params.get("position", {}))
        if not name:
            return []
        return [
            {
                "scheme": "polyglot",
                "identifier": f"{uri}#{name}",
                "unique": "document",
                "kind": "local",
            }
        ]

    if method == "workspace/didChangeWatchedFiles":
        # A watched file changed on disk. Re-publish diagnostics for every
        # open document, because an include, module or macro used by one of
        # them may now differ; files not open in the editor are not re-read,
        # since the server only sees documents the client has sent it.
        for uri, text in state.documents.items():
            state.notifications.append(_publish_diagnostics(uri, text))
        return None

    if method == "textDocument/inlayHint":
        from api.inlay import hints

        return hints(state.documents.get(_text_document_uri(params), ""))

    if method == "textDocument/semanticTokens/full":
        return _semantic_tokens(state.documents.get(_text_document_uri(params), ""))

    if method == "textDocument/documentColor":
        return _document_colours(state.documents.get(_text_document_uri(params), ""))

    if method == "textDocument/codeAction":
        uri = _text_document_uri(params)
        text = state.documents.get(uri, "")
        return _code_actions(uri, text, params)

    if method == "textDocument/completion":
        from api.snippets import snippets

        uri = _text_document_uri(params)
        text = state.documents.get(uri, "")
        seen: set[str] = set()
        items = []
        for name, kind, _node in _item_symbols(_parse_document(text)):
            if name in seen:
                continue
            seen.add(name)
            items.append({"label": name, "kind": kind})
        position = params.get("position")
        if isinstance(position, dict):
            items.extend(_scoped_completion_items(text, position))
            prefix = _word_prefix(text, position)
            for snippet in snippets(_parse_document(text), prefix):
                items.append(snippet.as_lsp())
            items.extend(_enum_variant_items(text, position))
        return items

    if method == "workspace/symbol":
        return _workspace_symbols(state.documents, str(params.get("query", "")))

    if method == "textDocument/prepareCallHierarchy":
        return _prepare_call_hierarchy(
            _text_document_uri(params),
            state.documents.get(_text_document_uri(params), ""),
            params.get("position", {}),
        )

    if method in {"callHierarchy/incomingCalls", "callHierarchy/outgoingCalls"}:
        return _call_hierarchy(
            state.documents,
            params.get("item", {}),
            incoming=method.endswith("incomingCalls"),
        )

    if method == "textDocument/prepareTypeHierarchy":
        return _prepare_type_hierarchy(
            _text_document_uri(params),
            state.documents.get(_text_document_uri(params), ""),
            params.get("position", {}),
        )

    if method in {"typeHierarchy/supertypes", "typeHierarchy/subtypes"}:
        return _type_hierarchy(
            state.documents,
            params.get("item", {}),
            supertypes=method.endswith("supertypes"),
        )

    if method == "textDocument/documentHighlight":
        uri = _text_document_uri(params)
        text = state.documents.get(uri, "")
        position = params.get("position")
        if not isinstance(position, dict):
            return []
        return _document_highlights(text, position)

    if method == "textDocument/selectionRange":
        uri = _text_document_uri(params)
        text = state.documents.get(uri, "")
        out = []
        for position in params.get("positions", []):
            if isinstance(position, dict):
                out.append(_selection_range(text, position))
        return out

    if method == "textDocument/signatureHelp":
        uri = _text_document_uri(params)
        text = state.documents.get(uri, "")
        position = params.get("position")
        if not isinstance(position, dict):
            return None
        return _signature_help(text, position)

    raise LspError(-32601, f"method not found: {method}")


_KEYWORDS = frozenset(
    {
        "fn",
        "let",
        "mut",
        "if",
        "else",
        "match",
        "while",
        "for",
        "in",
        "loop",
        "return",
        "break",
        "continue",
        "struct",
        "enum",
        "impl",
        "trait",
        "const",
        "true",
        "false",
        "as",
        "use",
        "mod",
        "pub",
        "ref",
        "where",
        "self",
        "Self",
        "String",
        "Vec",
        "Option",
        "Result",
        "i32",
        "i64",
        "u8",
        "u32",
        "u64",
        "usize",
        "isize",
        "f32",
        "f64",
        "bool",
        "char",
        "str",
        "drop",
    }
)

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# Call forms the language itself provides.  An extract-function block that
# prints or builds a vector uses these names without declaring them, so the
# self-containment check must know them, or a legal extraction is refused.
_BUILTIN_CALLS = frozenset(
    {
        "print",
        "println",
        "eprint",
        "eprintln",
        "print_debug",
        "try_print",
        "try_eprint",
        "format",
        "vec",
        "panic",
        "assert",
        "assert_eq",
        "assert_ne",
        "dbg",
        "sleep_ms",
        "spawn",
        "timeout",
        "block_on",
        "yield_now",
    }
)


def _range_offsets(text: str, text_range: dict[str, Any]) -> tuple[int, int]:
    return (
        lsp_position_to_offset(text, text_range.get("start", {})),
        lsp_position_to_offset(text, text_range.get("end", {})),
    )


def _ranges_overlap(left: dict[str, Any], right: dict[str, Any]) -> bool:
    def key(position: dict[str, Any]) -> tuple[int, int]:
        return (int(position.get("line", 0)), int(position.get("character", 0)))

    left_start, left_end = key(left["start"]), key(left["end"])
    right_start, right_end = key(right["start"]), key(right["end"])
    return left_start <= right_end and right_start <= left_end


def _quickfix_actions(
    uri: str, text: str, requested: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """Quick fixes come from the same `fix_hint` payload the CLI publishes."""
    actions: list[dict[str, Any]] = []
    for item in _validate_document(text, uri):
        fix = item.get("fix")
        if not isinstance(fix, dict):
            continue
        edits = fix.get("edits")
        if not edits:
            continue
        diagnostic_payload = _lsp_diagnostic(text, item)
        if requested is not None and not _ranges_overlap(
            diagnostic_payload["range"], requested
        ):
            continue
        actions.append(
            {
                "title": f"Fix: {fix.get('message', '')}".strip(),
                "kind": "quickfix",
                "diagnostics": [diagnostic_payload],
                "isPreferred": True,
                "edit": {"changes": {uri: [dict(edit) for edit in edits]}},
            }
        )
    return actions


def _block_declares_everything_it_uses(text: str, block: str) -> bool:
    """Conservative self-containment check for an extract-function refactor.

    Names declared inside the block are fine. So are keywords, types the
    grammar spells, macros (``name!``), path segments (``a::b``) and top-level
    item names. Anything else is a free variable, and the extracted function
    would not compile; refusing the action is better than shipping a broken
    edit.
    """
    # Text inside a string literal is not a name.  Scanning it as one made
    # `print("same")` look like a free variable `same`, which refused a legal
    # extraction; comments are stripped for the same reason.
    scanned = re.sub(r'"(?:\\.|[^"\\])*"', '""', block)
    scanned = re.sub(r"'(?:\\.|[^'\\])*'", "''", scanned)
    scanned = re.sub(r"//[^\n]*", "", scanned)
    known = set(_KEYWORDS)
    known.update(_BUILTIN_CALLS)
    known.update(re.findall(r"(?m)^\s*(?:fn|struct|enum|const)\s+([A-Za-z_]\w*)", text))
    for match in re.finditer(r"(?m)^\s*let\s+(?:mut\s+)?([A-Za-z_]\w*)", scanned):
        known.add(match.group(1))
    for match in _IDENTIFIER.finditer(scanned):
        word = match.group(0)
        if word in known:
            continue
        end = match.end()
        if end < len(scanned) and scanned[end] == "!":
            continue  # a macro invocation
        before = scanned[max(0, match.start() - 2) : match.start()]
        if before.endswith("::"):
            continue  # a path segment
        return False
    return True


def _extract_action(
    uri: str, text: str, requested: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Offer extract-function only when the edit is provably safe.

    Conditions: the selection covers whole lines inside a block, the block is
    self-contained (declares every name it uses), it does not jump out of
    itself (``return``/``break``/``continue``) and its last line is a
    statement, so the extracted function can return nothing.
    """
    if requested is None:
        return None
    lines = text.split("\n")
    start_line = max(0, int(requested.get("start", {}).get("line", 0)))
    end_line = min(len(lines) - 1, int(requested.get("end", {}).get("line", 0)))
    first, last = start_line, end_line
    while first <= last and not lines[first].strip():
        first += 1
    while last >= first and not lines[last].strip():
        last -= 1
    if last < first:
        return None

    block = "\n".join(lines[first : last + 1])
    if text.count("{", 0, sum(len(line) + 1 for line in lines[:first])) < 1:
        return None  # not inside a block
    if re.search(r"\b(return|break|continue)\b", block):
        return None
    body = block.rstrip()
    if not body.endswith((";", "}")):
        return None
    if not _block_declares_everything_it_uses(text, block):
        return None
    existing = set(re.findall(r"(?m)^\s*fn\s+([A-Za-z_]\w*)", text))
    name = "extracted"
    counter = 1
    while name in existing:
        name = f"extracted_{counter}"
        counter += 1

    start_offset = sum(len(line) + 1 for line in lines[:first])
    end_offset = start_offset + len(block)
    indent = lines[first][: len(lines[first]) - len(lines[first].lstrip())]
    call = f"{indent}{name}();"
    lead = "\n" if text.endswith("\n") else "\n\n"
    appended = f"{lead}fn {name}() {{\n{block}\n}}\n"
    edits = [
        {
            "range": span_to_lsp_range(text, (start_offset, end_offset)),
            "newText": call,
        },
        {
            "range": span_to_lsp_range(
                text,
                (len(text), len(text)),
            ),
            "newText": appended,
        },
    ]
    candidate = text[:start_offset] + call + text[end_offset:] + appended
    # The edit has to leave a file that still checks. Extracting a `let` that
    # a later line uses, for instance, would silently break the caller, and
    # the block being self-contained does not prove the rest of the file is.
    if _validate_document(candidate, uri):
        return None
    return {
        "title": f"Extract selection into `fn {name}()`",
        "kind": "refactor.extract",
        "edit": {"changes": {uri: edits}},
    }


def _code_actions(uri: str, text: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    requested = params.get("range")
    actions = _quickfix_actions(uri, text, requested)
    extract = _extract_action(uri, text, requested)
    if extract is not None:
        actions.append(extract)
    only = (params.get("context") or {}).get("only")
    if isinstance(only, list) and only:
        actions = [
            action
            for action in actions
            if any(str(action["kind"]).startswith(str(kind)) for kind in only)
        ]
    return actions


def _position_to_offset(text: str, position: dict[str, Any]) -> int:
    return lsp_position_to_offset(text, position)


def _apply_incremental_change(text: str, change: dict[str, Any]) -> str:
    range_info = change["range"]
    start = _position_to_offset(text, range_info["start"])
    end = _position_to_offset(text, range_info["end"])
    return text[:start] + str(change.get("text", "")) + text[end:]


def read_message(stream: BinaryIO) -> dict[str, Any] | None:
    headers: dict[str, str] = {}
    while True:
        line = stream.readline()
        if not line:
            return None
        if isinstance(line, bytes):
            line = line.decode("utf-8")
        if line in {"\r\n", "\n"}:
            break
        key, _, value = line.partition(":")
        headers[key.strip().lower()] = value.strip()
    length = int(headers.get("content-length", "0"))
    if length <= 0:
        return None
    body = stream.read(length)
    if isinstance(body, bytes):
        body = body.decode("utf-8")
    return json.loads(body)


def write_message(stream: BinaryIO, payload: dict[str, Any]) -> None:
    data = json.dumps(payload).encode("utf-8")
    stream.write(f"Content-Length: {len(data)}\r\n\r\n".encode("ascii"))
    stream.write(data)
    stream.flush()


def serve(stdin: BinaryIO, stdout: BinaryIO, log: TextIO | None = None) -> None:
    state = ServerState()

    def record(line: str) -> None:
        if log is None:
            return
        log.write(line + "\n")
        log.flush()

    while not state.exited:
        message = read_message(stdin)
        if message is None:
            break
        method = message.get("method")
        if not isinstance(method, str):
            continue
        request_id = message.get("id")
        record(f"request {method} id={request_id}")
        try:
            result = handle_request(state, method, message.get("params"))
        except LspError as error:
            if request_id is not None:
                write_message(
                    stdout,
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "error": {"code": error.code, "message": error.message},
                    },
                )
            continue
        for notification in drain_notifications(state):
            record(f"notify {notification.get('method')}")
            write_message(stdout, notification)
        if request_id is not None:
            write_message(
                stdout,
                {"jsonrpc": "2.0", "id": request_id, "result": result},
            )


def _serve_tcp(port: int, log: TextIO | None) -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen(1)
        chosen = listener.getsockname()[1]
        print(
            f"polyglot lsp listening on 127.0.0.1:{chosen}", file=sys.stderr, flush=True
        )
        connection, _address = listener.accept()
        with connection:
            serve(
                connection.makefile("rb"),
                connection.makefile("wb"),
                log,
            )
    return 0


def main(port: int | None = None, log_path: str | None = None) -> int:
    if log_path == "-":
        if port is not None:
            return _serve_tcp(port, sys.stderr)
        serve(sys.stdin.buffer, sys.stdout.buffer, sys.stderr)
        return 0
    if log_path:
        with open(log_path, "a", encoding="utf-8") as log:
            if port is not None:
                return _serve_tcp(port, log)
            serve(sys.stdin.buffer, sys.stdout.buffer, log)
            return 0
    if port is not None:
        return _serve_tcp(port, None)
    serve(sys.stdin.buffer, sys.stdout.buffer, None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
