"""Scope model, free-variable analysis, and declaration-level splices.

The other analyzers in this repository answer whole-program questions from a
freshly parsed AST.  A refactoring or a lint fix asks a different question:
"what would this declaration/use mean after this range of text changes?"  This
module provides the representation that question needs:

* every function, block, loop, match arm and closure owns a :class:`Scope`;
* every binder (parameter, ``let``, pattern, catch name) is a :class:`Binding`
  with its exact identifier span and full declaration span;
* every identifier expression is a :class:`Reference` resolved to the binding
  visible at that point, or ``None`` for builtins/host names;
* writes and ``&mut`` borrows are recorded on the binding, so mutation is not
  guessed from spelling;
* free variables and escaping bindings can be queried for an arbitrary
  declaration range, and splices are non-overlapping source edits that can be
  applied and re-analysed in one step.

When source text is supplied, spans are character offsets into that exact
text.  Without source text the model still records scopes, bindings and
references by line/column, but offset queries return ``None`` rather than
inventing positions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from compiler.core import ast_nodes as ast
from compiler.core.lexer import Token, TokenType, lex
from compiler.core.parser import parse

GLOBAL_SCOPE = 0

GLOBAL_BINDING_KINDS = frozenset(
    {"function", "const", "item", "type", "variant", "import"}
)

_OPEN_TO_CLOSE = {
    TokenType.LPAREN: TokenType.RPAREN,
    TokenType.LBRACKET: TokenType.RBRACKET,
    TokenType.LBRACE: TokenType.RBRACE,
}
_CLOSE_TO_OPEN = {value: key for key, value in _OPEN_TO_CLOSE.items()}


# ---------------------------------------------------------------------------
# Spans and source navigation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DeclarationSplice:
    """One exact source replacement that survives later re-analysis."""

    start: int
    end: int
    text: str
    kind: str = "replace"
    description: str = ""

    @property
    def span(self) -> tuple[int, int]:
        return (self.start, self.end)


# A shorter spelling used by callers that just say "splice".
Splice = DeclarationSplice


def apply_declaration_splices(
    source: str, splices: list[DeclarationSplice] | tuple[DeclarationSplice, ...]
) -> str:
    """Apply non-overlapping splices in one pass, refusing invalid ranges."""
    ordered = sorted(splices, key=lambda item: (item.start, item.end))
    previous = -1
    for splice in ordered:
        if not 0 <= splice.start <= splice.end <= len(source):
            raise ValueError(
                f"splice {splice.start}..{splice.end} is outside the source"
            )
        if splice.start < previous:
            raise ValueError("splices overlap; refusing to guess an order")
        previous = splice.end
    parts: list[str] = []
    cursor = 0
    for splice in ordered:
        parts.append(source[cursor : splice.start])
        parts.append(splice.text)
        cursor = splice.end
    parts.append(source[cursor:])
    return "".join(parts)


class SourceIndex:
    """Token and line map for one source string.

    All returned offsets are Python character offsets.  Line/column pairs are
    1-based, matching the lexer and the parser's AST nodes.
    """

    def __init__(self, source: str) -> None:
        self.source = source
        self.lines = source.splitlines(keepends=True)
        if not self.lines:
            self.lines = [""]
        self.line_starts: list[int] = []
        cursor = 0
        for line in self.lines:
            self.line_starts.append(cursor)
            cursor += len(line)
        self.tokens: list[Token] = [
            token for token in lex(source) if token.type is not TokenType.EOF
        ]
        self._by_start: dict[tuple[int, int], int] = {
            (token.line, token.col): index
            for index, token in enumerate(self.tokens)
        }

    def line_start_offset(self, line: int) -> int:
        if line < 1:
            return 0
        if line > len(self.line_starts):
            return len(self.source)
        return self.line_starts[line - 1]

    def line_end_offset(self, line: int) -> int:
        start = self.line_start_offset(line)
        if line < 1 or line > len(self.lines):
            return len(self.source)
        text = self.lines[line - 1]
        return start + len(text.rstrip("\r\n"))

    def offset(self, line: int, col: int) -> int:
        return self.line_start_offset(line) + max(0, col - 1)

    def line_col(self, offset: int) -> tuple[int, int]:
        offset = max(0, min(offset, len(self.source)))
        line = self.source.count("\n", 0, offset) + 1
        last = self.source.rfind("\n", 0, offset)
        return line, offset - last

    def token_index_at(self, line: int, col: int) -> int | None:
        index = self._by_start.get((line, col))
        if index is not None:
            return index
        offset = self.offset(line, col)
        for candidate, token in enumerate(self.tokens):
            if token.pos >= offset:
                return candidate
        return None

    def token_index_with_pos(self, pos: int) -> int | None:
        for candidate, token in enumerate(self.tokens):
            if token.pos == pos:
                return candidate
        return None

    def ident_span(self, name: str, line: int, col: int) -> tuple[int, int] | None:
        start = self.offset(line, col)
        for token in self.tokens:
            if token.pos < start:
                continue
            if token.type is TokenType.IDENT and token.value == name:
                return (token.pos, token.pos + len(token.value))
            # A mutable pattern's line/col points at `mut`; the next token is
            # the name.  Stop once we have clearly left the declaration token
            # sequence so a later use of the same name is not mistaken for it.
            if token.line > line + 1:
                break
        return None

    def find_ident_token(self, name: str, start_pos: int) -> Token | None:
        for token in self.tokens:
            if token.pos < start_pos:
                continue
            if token.type is TokenType.IDENT and token.value == name:
                return token
        return None

    def token_at_offset(self, offset: int) -> Token | None:
        for token in self.tokens:
            if token.pos <= offset < token.pos + len(token.value):
                return token
            if token.pos > offset:
                break
        return None

    def matching_close_index(self, open_index: int) -> int | None:
        token = self.tokens[open_index]
        closing = _OPEN_TO_CLOSE.get(token.type)
        if closing is None:
            return None
        stack = [closing]
        for index in range(open_index + 1, len(self.tokens)):
            current = self.tokens[index]
            if current.type in _OPEN_TO_CLOSE:
                stack.append(_OPEN_TO_CLOSE[current.type])
            elif current.type in _CLOSE_TO_OPEN:
                if not stack or stack[-1] is not current.type:
                    return None
                stack.pop()
                if not stack:
                    return index
        return None

    def block_braces(
        self, block: ast.Block
    ) -> tuple[int, int, int, int] | None:
        """Return ``(open_start, open_end, close_start, close_end)``."""
        index = self.token_index_at(block.line, block.col)
        if index is None:
            return None
        token = self.tokens[index]
        if token.type is not TokenType.LBRACE:
            return None
        close_index = self.matching_close_index(index)
        if close_index is None:
            return None
        close = self.tokens[close_index]
        return (
            token.pos,
            token.pos + len(token.value),
            close.pos,
            close.pos + len(close.value),
        )

    def node_block_span(self, node: ast.Node) -> tuple[int, int] | None:
        """Span from a node's first token through the end of its body brace."""
        start = self.offset(node.line, node.col)
        body = getattr(node, "body", None)
        if isinstance(body, ast.Block):
            braces = self.block_braces(body)
            if braces is not None:
                return (start, braces[3])
        span = getattr(node, "span", None)
        if span is not None:
            return span
        return None

    def statement_span(self, stmt: ast.Node) -> tuple[int, int] | None:
        """Exact source span of one statement, including its semicolon."""
        if isinstance(stmt, ast.LetStmt):
            return self._semicolon_statement_span(stmt.line, stmt.col)
        if isinstance(stmt, ast.ExprStmt):
            return self._expression_statement_span(stmt.expr)
        if isinstance(stmt, (ast.GuardLet, ast.GuardCond)):
            index = self.token_index_at(stmt.line, stmt.col)
            if index is not None:
                return self._block_statement_span(index)
        if isinstance(stmt, (ast.CatchBlock, ast.DeferStmt, ast.ErrDeferStmt)):
            index = self.token_index_at(stmt.line, stmt.col)
            if index is not None:
                return self._block_statement_span(index)
        if isinstance(stmt, ast.ItemStmt):
            return self.item_span(stmt.item)
        span = getattr(stmt, "span", None)
        if span is not None:
            return span
        start = self.offset(stmt.line, stmt.col)
        return (start, start)

    def _semicolon_statement_span(
        self, line: int, col: int
    ) -> tuple[int, int] | None:
        index = self.token_index_at(line, col)
        if index is None:
            return None
        start = self.tokens[index].pos
        stack: list[TokenType] = []
        for token in self.tokens[index:]:
            if token.type in _OPEN_TO_CLOSE:
                stack.append(_OPEN_TO_CLOSE[token.type])
            elif token.type in _CLOSE_TO_OPEN:
                if stack and stack[-1] is token.type:
                    stack.pop()
            elif token.type is TokenType.SEMI and not stack:
                return (start, token.pos + len(token.value))
        return None

    def _block_statement_span(self, index: int) -> tuple[int, int] | None:
        start = self.tokens[index].pos
        stack: list[TokenType] = []
        previous_end = start
        for token in self.tokens[index:]:
            if token.type in _OPEN_TO_CLOSE:
                stack.append(_OPEN_TO_CLOSE[token.type])
            elif token.type in _CLOSE_TO_OPEN:
                if stack and stack[-1] is token.type:
                    stack.pop()
                elif not stack:
                    return (start, previous_end)
                if not stack and token.type is TokenType.RBRACE:
                    nxt = self._next_token(token)
                    if nxt is not None and (
                        nxt.type is TokenType.ELSE
                        or nxt.type is TokenType.SEMI
                        or nxt.type in _CONTINUATION_TOKENS
                    ):
                        previous_end = token.pos + len(token.value)
                        continue
                    return (start, token.pos + len(token.value))
            elif not stack:
                if token.type is TokenType.SEMI:
                    return (start, token.pos + len(token.value))
                if token.type is TokenType.RBRACE:
                    return (start, previous_end)
            previous_end = token.pos + len(token.value)
        return (start, previous_end)

    def _next_token(self, token: Token) -> Token | None:
        for index, candidate in enumerate(self.tokens):
            if candidate is token:
                return self.tokens[index + 1] if index + 1 < len(self.tokens) else None
        return None

    def _expression_statement_span(self, expr: ast.Node) -> tuple[int, int] | None:
        span = getattr(expr, "span", None)
        start = None
        if isinstance(span, (tuple, list)) and len(span) == 2:
            start = int(span[0])
        if start is None:
            start = self.offset(expr.line, expr.col)
        index = self.token_index_with_pos(start)
        if index is None:
            index = self.token_index_at(expr.line, expr.col)
        if index is None:
            return (start, start)
        return self._block_statement_span(index)

    def item_span(self, item: ast.Node) -> tuple[int, int] | None:
        """Span of an item including attributes and modifiers (``pub``)."""
        if isinstance(item, ast.FnDecl):
            body_span = getattr(item, "span", None)
            if body_span is None and item.body is not None:
                braces = self.block_braces(item.body)
                if braces is not None:
                    body_span = (braces[0], braces[3])
            if body_span is None:
                body_span = (self.offset(item.line, item.col),) * 2
            start = int(body_span[0])
            fn_index = self.token_index_with_pos(start)
            if fn_index is None:
                fn_index = self.token_index_at(item.line, item.col)
            if fn_index is not None:
                cursor = fn_index - 1
                modifier_types = {
                    TokenType.PUB,
                    TokenType.ASYNC,
                    TokenType.UNSAFE,
                    TokenType.CONST,
                    TokenType.EXTERN,
                    TokenType.STRING,
                }
                while cursor >= 0 and self.tokens[cursor].type in modifier_types:
                    start = min(start, self.tokens[cursor].pos)
                    cursor -= 1
            for attr in getattr(item, "attributes", []) or []:
                attr_span = getattr(attr, "span", None)
                if attr_span is not None:
                    start = min(start, int(attr_span[0]))
            return (start, int(body_span[1]))
        span = getattr(item, "span", None)
        if span is not None:
            return span
        start = self.offset(item.line, item.col)
        return (start, start)

    def fn_name_span(self, fn: ast.FnDecl) -> tuple[int, int] | None:
        span = getattr(fn, "span", None)
        start = int(span[0]) if span is not None else self.offset(fn.line, fn.col)
        token = self.find_ident_token(fn.name, start)
        return (token.pos, token.pos + len(token.value)) if token else None


_CONTINUATION_TOKENS = frozenset(
    {
        TokenType.ELSE,
        TokenType.DOT,
        TokenType.QUESTION,
        TokenType.LPAREN,
        TokenType.LBRACKET,
        TokenType.PLUS,
        TokenType.MINUS,
        TokenType.STAR,
        TokenType.SLASH,
        TokenType.PERCENT,
        TokenType.PLUS_PIPE,
        TokenType.MINUS_PIPE,
        TokenType.STAR_PIPE,
        TokenType.EQEQ,
        TokenType.NEQ,
        TokenType.LT,
        TokenType.GT,
        TokenType.LE,
        TokenType.GE,
        TokenType.ANDAND,
        TokenType.OROR,
        TokenType.AMP,
        TokenType.PIPE,
        TokenType.CARET,
        TokenType.AS,
        TokenType.DOTDOT,
        TokenType.DOTDOTEQ,
    }
)


# ---------------------------------------------------------------------------
# Model records
# ---------------------------------------------------------------------------


@dataclass
class Reference:
    id: int
    name: str
    kind: str  # "read", "write", "mutate"
    scope_id: int
    binding_id: int | None
    line: int
    col: int
    span: tuple[int, int] | None = None


@dataclass
class Binding:
    id: int
    name: str
    kind: str
    scope_id: int
    owner: str | None
    line: int
    col: int
    mutable: bool = False
    ident_span: tuple[int, int] | None = None
    declaration_span: tuple[int, int] | None = None
    type_node: Any = None
    initializer: Any = None
    node: Any = None
    statement: Any = None
    shadowed: int | None = None
    assigned: bool = False
    reference_ids: list[int] = field(default_factory=list)


@dataclass
class Scope:
    id: int
    parent: int | None
    kind: str
    owner: str | None
    start: int | None = None
    end: int | None = None
    bindings: dict[str, int] = field(default_factory=dict)
    children: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class OpaqueMacro:
    path: str
    raw: str
    scope_id: int
    owner: str | None
    line: int
    col: int
    span: tuple[int, int] | None = None


# ---------------------------------------------------------------------------
# Builder
# ---------------------------------------------------------------------------


class _Builder:
    def __init__(
        self, program: ast.Program, source: str | None
    ) -> None:
        self.program = program
        self.source = source
        self.index = SourceIndex(source) if source is not None else None
        self.scopes: dict[int, Scope] = {}
        self.bindings: list[Binding] = []
        self.references: list[Reference] = []
        self.opaque_macros: list[OpaqueMacro] = []
        self._next_scope = 0
        self._next_binding = 0
        self._next_reference = 0
        self._current_owner: str | None = None
        self._current_function: str | None = None
        self._scope_stack: list[int] = []
        self.global_scope = self.new_scope("global", None, None, 0, len(source) if source else None)

    # -- scopes / bindings -------------------------------------------------

    def new_scope(
        self,
        kind: str,
        parent: int | None,
        owner: str | None,
        start: int | None = None,
        end: int | None = None,
    ) -> int:
        scope_id = self._next_scope
        self._next_scope += 1
        scope = Scope(scope_id, parent, kind, owner, start, end)
        self.scopes[scope_id] = scope
        if parent is not None:
            self.scopes[parent].children.append(scope_id)
        return scope_id

    def _span_pair(
        self, node: ast.Node, *, full_span: tuple[int, int] | None = None
    ) -> tuple[int, int] | None:
        if full_span is not None:
            return full_span
        if self.index is None:
            return None
        span = getattr(node, "span", None)
        if isinstance(span, (tuple, list)) and len(span) == 2:
            return (int(span[0]), int(span[1]))
        start = self.index.offset(node.line, node.col)
        return (start, start)

    def _block_scope_span(self, block: ast.Block) -> tuple[int, int] | None:
        if self.index is None:
            return None
        braces = self.index.block_braces(block)
        if braces is None:
            return None
        return (braces[0], braces[3])

    def bind(
        self,
        name: str,
        kind: str,
        scope_id: int,
        *,
        line: int,
        col: int,
        mutable: bool = False,
        ident_span: tuple[int, int] | None = None,
        declaration_span: tuple[int, int] | None = None,
        type_node: Any = None,
        initializer: Any = None,
        node: Any = None,
        statement: Any = None,
        owner: str | None = None,
    ) -> Binding:
        scope = self.scopes[scope_id]
        previous = scope.bindings.get(name)
        binding = Binding(
            id=self._next_binding,
            name=name,
            kind=kind,
            scope_id=scope_id,
            owner=owner if owner is not None else scope.owner,
            line=line,
            col=col,
            mutable=mutable,
            ident_span=ident_span,
            declaration_span=declaration_span,
            type_node=type_node,
            initializer=initializer,
            node=node,
            statement=statement,
            shadowed=previous,
        )
        self._next_binding += 1
        scope.bindings[name] = binding.id
        self.bindings.append(binding)
        return binding

    def _pattern_ident_span(
        self, name: str, line: int, col: int
    ) -> tuple[int, int] | None:
        if self.index is None:
            return None
        span = self.index.ident_span(name, line, col)
        if span is not None:
            return span
        start = self.index.offset(line, col)
        return (start, start + len(name))

    def bind_pattern(
        self,
        pattern: ast.Pattern | None,
        scope_id: int,
        kind: str,
        *,
        mutable: bool = False,
        type_node: Any = None,
        initializer: Any = None,
        node: Any = None,
        statement: Any = None,
        declaration_span: tuple[int, int] | None = None,
        owner: str | None = None,
    ) -> list[Binding]:
        created: list[Binding] = []
        seen: set[str] = set()

        def visit(pat: ast.Pattern | None, *, inherited_mutable: bool = False) -> None:
            if pat is None:
                return
            if isinstance(pat, ast.PatIdent):
                if pat.name in seen:
                    return
                seen.add(pat.name)
                created.append(
                    self.bind(
                        pat.name,
                        kind,
                        scope_id,
                        line=pat.line,
                        col=pat.col,
                        mutable=bool(mutable or inherited_mutable or pat.mutable),
                        ident_span=self._pattern_ident_span(
                            pat.name, pat.line, pat.col
                        ),
                        declaration_span=declaration_span,
                        type_node=type_node,
                        initializer=initializer,
                        node=node,
                        statement=statement,
                        owner=owner,
                    )
                )
            elif isinstance(pat, ast.PatBinding):
                if pat.name not in seen:
                    seen.add(pat.name)
                    created.append(
                        self.bind(
                            pat.name,
                            kind,
                            scope_id,
                            line=pat.line,
                            col=pat.col,
                            mutable=bool(mutable or inherited_mutable),
                            ident_span=self._pattern_ident_span(
                                pat.name, pat.line, pat.col
                            ),
                            declaration_span=declaration_span,
                            type_node=type_node,
                            initializer=initializer,
                            node=node,
                            statement=statement,
                            owner=owner,
                        )
                    )
                visit(pat.inner, inherited_mutable=inherited_mutable)
            elif isinstance(pat, ast.PatTuple):
                for elem in pat.elems:
                    visit(elem, inherited_mutable=inherited_mutable)
            elif isinstance(pat, ast.PatStruct):
                for _field_name, field_pat in pat.fields:
                    visit(field_pat, inherited_mutable=inherited_mutable)
            elif isinstance(pat, ast.PatEnum):
                for arg in pat.args:
                    visit(arg, inherited_mutable=inherited_mutable)
            elif isinstance(pat, ast.PatOr):
                for alt in pat.alts:
                    visit(alt, inherited_mutable=inherited_mutable)
            elif isinstance(pat, ast.PatRef):
                visit(pat.inner, inherited_mutable=True)
            elif isinstance(pat, (ast.PatSlice,)):
                for elem in pat.elems:
                    visit(elem, inherited_mutable=inherited_mutable)
            elif isinstance(pat, ast.PatBox):
                visit(pat.inner, inherited_mutable=inherited_mutable)
            elif isinstance(pat, ast.PatRange):
                if pat.start is not None:
                    self.walk_expr(pat.start, scope_id)
                if pat.end is not None:
                    self.walk_expr(pat.end, scope_id)

        visit(pattern)
        return created

    def resolve(self, name: str, scope_id: int) -> Binding | None:
        current: int | None = scope_id
        while current is not None:
            binding_id = self.scopes[current].bindings.get(name)
            if binding_id is not None:
                return self.bindings[binding_id]
            current = self.scopes[current].parent
        return None

    def use(
        self,
        name: str,
        node: ast.Node,
        scope_id: int,
        *,
        kind: str = "read",
        span_override: tuple[int, int] | None = None,
    ) -> Reference:
        span = span_override
        if span is None:
            if self.index is not None:
                node_span = getattr(node, "span", None)
                if isinstance(node_span, (tuple, list)) and len(node_span) == 2:
                    span = (int(node_span[0]), int(node_span[1]))
                else:
                    start = self.index.offset(node.line, node.col)
                    span = (start, start + len(name))
        binding = self.resolve(name, scope_id)
        reference = Reference(
            id=self._next_reference,
            name=name,
            kind=kind,
            scope_id=scope_id,
            binding_id=binding.id if binding is not None else None,
            line=int(node.line),
            col=int(node.col),
            span=span,
        )
        self._next_reference += 1
        self.references.append(reference)
        if binding is not None:
            binding.reference_ids.append(reference.id)
            if kind in {"write", "mutate"}:
                binding.assigned = True
        return reference

    # -- top level ---------------------------------------------------------

    def build(self) -> None:
        global_scope = self.global_scope
        # Declare every top-level name before walking bodies so forward calls
        # and recursion resolve to their item rather than to None.
        for item in self.program.items:
            self._declare_item(item, global_scope)
        for item in self.program.items:
            self._walk_item(item, global_scope, declare=False)

    def _declare_item(self, item: ast.Item, scope_id: int) -> Binding | None:
        if isinstance(item, ast.FnDecl):
            ident = self.index.fn_name_span(item) if self.index else None
            return self.bind(
                item.name,
                "function",
                scope_id,
                line=item.line,
                col=item.col,
                ident_span=ident,
                declaration_span=(
                    self.index.item_span(item) if self.index else None
                ),
                node=item,
                statement=item,
                owner=None,
            )
        if isinstance(item, ast.ConstDecl):
            ident = None
            if self.index:
                span = item.span
                start = int(span[0]) if span else self.index.offset(item.line, item.col)
                token = self.index.find_ident_token(item.name, start)
                ident = (token.pos, token.pos + len(token.value)) if token else None
            return self.bind(
                item.name,
                "const",
                scope_id,
                line=item.line,
                col=item.col,
                ident_span=ident,
                declaration_span=item.span,
                node=item,
                statement=item,
            )
        if isinstance(item, ast.EnumDecl):
            first: Binding | None = None
            for variant in item.variants:
                binding = self.bind(
                    variant.name,
                    "variant",
                    scope_id,
                    line=variant.line,
                    col=variant.col,
                    node=variant,
                    statement=item,
                )
                if first is None:
                    first = binding
            return first
        if isinstance(
            item,
            (
                ast.StructDecl,
                ast.UnionDecl,
                ast.TraitDecl,
                ast.TypeAlias,
                ast.ExceptionDecl,
            ),
        ):
            ident = None
            if self.index:
                span = getattr(item, "span", None)
                start = (
                    int(span[0])
                    if span is not None
                    else self.index.offset(item.line, item.col)
                )
                token = self.index.find_ident_token(item.name, start)
                ident = (token.pos, token.pos + len(token.value)) if token else None
            return self.bind(
                item.name,
                "type",
                scope_id,
                line=item.line,
                col=item.col,
                ident_span=ident,
                declaration_span=getattr(item, "span", None),
                node=item,
                statement=item,
            )
        if isinstance(item, ast.UseDecl):
            name = item.alias or item.path.split("::")[-1]
            return self.bind(
                name,
                "import",
                scope_id,
                line=item.line,
                col=item.col,
                node=item,
                statement=item,
            )
        if isinstance(item, ast.ImportDecl):
            return self.bind(
                item.name,
                "import",
                scope_id,
                line=item.line,
                col=item.col,
                node=item,
                statement=item,
            )
        if isinstance(item, ast.ModDecl):
            return self.bind(
                item.name,
                "item",
                scope_id,
                line=item.line,
                col=item.col,
                node=item,
                statement=item,
            )
        return None

    def _walk_item(
        self, item: ast.Item, scope_id: int, *, declare: bool = True
    ) -> None:
        if isinstance(item, ast.FnDecl):
            self._walk_fn(item, scope_id)
        elif isinstance(item, ast.ImplBlock):
            for member in item.items:
                if isinstance(member, ast.FnDecl):
                    self._walk_fn(member, scope_id)
                elif isinstance(member, ast.ConstDecl):
                    self._walk_const(member, scope_id)
        elif isinstance(item, ast.TraitDecl):
            for trait_item in item.items:
                if trait_item.fn is not None:
                    self._walk_fn(trait_item.fn, scope_id)
        elif isinstance(item, ast.ModDecl):
            if item.items:
                for nested in item.items:
                    if declare:
                        self._declare_item(nested, scope_id)
                    self._walk_item(nested, scope_id, declare=declare)
        elif isinstance(item, ast.ConstDecl):
            self._walk_const(item, scope_id)
        elif isinstance(item, ast.Block):
            self.walk_block(item, scope_id)

    def _walk_const(self, item: ast.ConstDecl, scope_id: int) -> None:
        if item.value is not None:
            self.walk_expr(item.value, scope_id)

    def _walk_fn(self, fn: ast.FnDecl, parent_scope: int) -> None:
        span = None
        if self.index is not None:
            span = getattr(fn, "span", None)
            if span is None and fn.body is not None:
                span = self._block_scope_span(fn.body)
            if span is None:
                span = (self.index.offset(fn.line, fn.col),) * 2
        scope_id = self.new_scope(
            "function",
            parent_scope,
            fn.name,
            int(span[0]) if span is not None else None,
            int(span[1]) if span is not None else None,
        )
        previous_owner = self._current_owner
        previous_function = self._current_function
        self._current_owner = fn.name
        self._current_function = fn.name
        self._scope_stack.append(scope_id)
        try:
            for param in fn.params:
                self.bind_pattern(
                    param.pattern,
                    scope_id,
                    "param",
                    mutable=bool(
                        getattr(param.pattern, "mutable", False)
                    ),
                    type_node=param.ty,
                    initializer=param.default,
                    node=param,
                    statement=fn,
                    declaration_span=self._pattern_ident_span(
                        getattr(param.pattern, "name", ""),
                        param.pattern.line,
                        param.pattern.col,
                    )
                    if isinstance(param.pattern, ast.PatIdent)
                    else None,
                    owner=fn.name,
                )
                if param.default is not None:
                    self.walk_expr(param.default, scope_id)
            if fn.body is not None:
                self.walk_block(fn.body, scope_id, reuse_scope=True)
        finally:
            self._scope_stack.pop()
            self._current_owner = previous_owner
            self._current_function = previous_function

    # -- blocks / statements ----------------------------------------------

    def walk_block(
        self,
        block: ast.Block,
        parent_scope: int,
        *,
        reuse_scope: bool = False,
        scope_kind: str = "block",
    ) -> int:
        if reuse_scope:
            scope_id = parent_scope
        else:
            span = self._block_scope_span(block)
            scope_id = self.new_scope(
                scope_kind,
                parent_scope,
                self._current_owner,
                span[0] if span else None,
                span[1] if span else None,
            )
        for stmt in block.stmts:
            self.walk_stmt(stmt, scope_id)
        if block.tail is not None:
            self.walk_expr(block.tail, scope_id)
        return scope_id

    def walk_stmt(self, stmt: ast.Stmt, scope_id: int) -> None:
        if isinstance(stmt, ast.LetStmt):
            if stmt.value is not None:
                self.walk_expr(stmt.value, scope_id)
            if stmt.else_branch is not None:
                self.walk_block(stmt.else_branch, scope_id)
            decl_span = self.index.statement_span(stmt) if self.index else None
            self.bind_pattern(
                stmt.pattern,
                scope_id,
                "let",
                mutable=stmt.mutable,
                type_node=stmt.ty,
                initializer=stmt.value,
                node=stmt,
                statement=stmt,
                declaration_span=decl_span,
                owner=self._current_owner,
            )
        elif isinstance(stmt, ast.ExprStmt):
            self.walk_expr(stmt.expr, scope_id)
        elif isinstance(stmt, ast.ItemStmt):
            self._walk_item(stmt.item, self.global_scope, declare=False)
        elif isinstance(stmt, (ast.DeferStmt, ast.ErrDeferStmt)):
            if isinstance(stmt.body, ast.Block):
                self.walk_block(stmt.body, scope_id, scope_kind="defer")
            else:
                self.walk_expr(stmt.body, scope_id)
        elif isinstance(stmt, ast.CatchBlock):
            self.walk_block(stmt.body, scope_id, scope_kind="catch-body")
            span = (
                self._block_scope_span(stmt.handler)
                if self.index is not None
                else None
            )
            handler_scope = self.new_scope(
                "catch-handler",
                scope_id,
                self._current_owner,
                span[0] if span else None,
                span[1] if span else None,
            )
            ident_span = None
            if self.index is not None:
                body_braces = self.index.block_braces(stmt.body)
                search_from = body_braces[3] if body_braces else 0
                token = self.index.find_ident_token(stmt.name, search_from)
                if token is not None:
                    ident_span = (token.pos, token.pos + len(token.value))
            self.bind(
                stmt.name,
                "catch",
                handler_scope,
                line=stmt.line,
                col=stmt.col,
                ident_span=ident_span,
                node=stmt,
                statement=stmt,
                owner=self._current_owner,
            )
            self.walk_block(stmt.handler, handler_scope, reuse_scope=True)
        elif isinstance(stmt, ast.GuardLet):
            self.walk_expr(stmt.value, scope_id)
            self.walk_block(stmt.else_block, scope_id, scope_kind="guard-else")
            decl_span = self.index.statement_span(stmt) if self.index else None
            self.bind_pattern(
                stmt.pattern,
                scope_id,
                "guard",
                node=stmt,
                statement=stmt,
                declaration_span=decl_span,
                owner=self._current_owner,
            )
        elif isinstance(stmt, ast.GuardCond):
            self.walk_expr(stmt.cond, scope_id)
            self.walk_block(stmt.else_block, scope_id, scope_kind="guard-else")

    # -- expressions -------------------------------------------------------

    def _mark_target(self, expr: ast.Expr, scope_id: int) -> None:
        if isinstance(expr, ast.Ident):
            self.use(expr.name, expr, scope_id, kind="write")
        elif isinstance(expr, ast.Field):
            self._mark_target(expr.receiver, scope_id)
        elif isinstance(expr, ast.Index):
            self._mark_target(expr.receiver, scope_id)
            self.walk_expr(expr.index, scope_id)
        elif isinstance(expr, ast.Paren):
            self._mark_target(expr.inner, scope_id)
        elif isinstance(expr, ast.Unary) and expr.op in {"*", "&mut"}:
            self._mark_target(expr.operand, scope_id)
        else:
            self.walk_expr(expr, scope_id)

    def walk_expr(self, expr: ast.Expr | None, scope_id: int) -> None:
        if expr is None:
            return
        if isinstance(expr, ast.Ident):
            self.use(expr.name, expr, scope_id)
        elif isinstance(expr, ast.Path):
            return
        elif isinstance(expr, ast.Block):
            self.walk_block(expr, scope_id)
        elif isinstance(expr, ast.Assign):
            self._mark_target(expr.target, scope_id)
            self.walk_expr(expr.value, scope_id)
        elif isinstance(expr, ast.CompoundAssign):
            self._mark_target(expr.target, scope_id)
            self.walk_expr(expr.value, scope_id)
        elif isinstance(expr, ast.Unary):
            if expr.op == "&mut" and isinstance(expr.operand, ast.Ident):
                self.use(expr.operand.name, expr.operand, scope_id, kind="mutate")
            else:
                self.walk_expr(expr.operand, scope_id)
        elif isinstance(expr, ast.Binary):
            self.walk_expr(expr.left, scope_id)
            self.walk_expr(expr.right, scope_id)
        elif isinstance(expr, ast.Call):
            self.walk_expr(expr.func, scope_id)
            for arg in expr.args:
                self.walk_expr(arg, scope_id)
        elif isinstance(expr, ast.MethodCall):
            self.walk_expr(expr.receiver, scope_id)
            for arg in expr.args:
                self.walk_expr(arg, scope_id)
        elif isinstance(expr, ast.Field):
            self.walk_expr(expr.receiver, scope_id)
        elif isinstance(expr, ast.Index):
            self.walk_expr(expr.receiver, scope_id)
            self.walk_expr(expr.index, scope_id)
        elif isinstance(expr, ast.MethodRef):
            return
        elif isinstance(expr, ast.OptChain):
            self.walk_expr(expr.base, scope_id)
            for step_kind, payload in expr.steps:
                if step_kind == "call":
                    if isinstance(payload, tuple):
                        name, args = payload
                        if isinstance(args, (list, tuple)):
                            for arg in args:
                                self.walk_expr(arg, scope_id)
                elif step_kind == "index":
                    if isinstance(payload, ast.Expr):
                        self.walk_expr(payload, scope_id)
        elif isinstance(expr, ast.StructUpdate):
            self.walk_expr(expr.base, scope_id)
            for _name, value in expr.fields:
                self.walk_expr(value, scope_id)
        elif isinstance(expr, (ast.TupleExpr, ast.ArrayExpr)):
            for elem in expr.elems:
                self.walk_expr(elem, scope_id)
        elif isinstance(expr, ast.RepeatArray):
            self.walk_expr(expr.elem, scope_id)
            self.walk_expr(expr.count, scope_id)
        elif isinstance(expr, ast.StructLiteral):
            for _name, value in expr.fields:
                self.walk_expr(value, scope_id)
            if expr.rest is not None:
                self.walk_expr(expr.rest, scope_id)
        elif isinstance(expr, ast.IfExpr):
            self.walk_expr(expr.cond, scope_id)
            self.walk_block(expr.then_block, scope_id, scope_kind="if-then")
            self._walk_else(expr.else_branch, scope_id)
        elif isinstance(expr, ast.IfLet):
            self.walk_expr(expr.value, scope_id)
            span = (
                self._block_scope_span(expr.then_block)
                if self.index is not None
                else None
            )
            then_scope = self.new_scope(
                "if-let",
                scope_id,
                self._current_owner,
                span[0] if span else None,
                span[1] if span else None,
            )
            self.bind_pattern(
                expr.pattern, then_scope, "if-let", node=expr, statement=expr
            )
            self.walk_block(
                expr.then_block, then_scope, reuse_scope=True
            )
            self._walk_else(expr.else_branch, scope_id)
        elif isinstance(expr, ast.MatchExpr):
            self.walk_expr(expr.scrutinee, scope_id)
            for arm in expr.arms:
                arm_scope = self.new_scope(
                    "match-arm", scope_id, self._current_owner
                )
                self.bind_pattern(arm.pattern, arm_scope, "match", node=arm)
                if arm.guard is not None:
                    self.walk_expr(arm.guard, arm_scope)
                self.walk_expr(arm.body, arm_scope)
        elif isinstance(expr, ast.For):
            self.walk_expr(expr.iter, scope_id)
            span = (
                self._block_scope_span(expr.body)
                if self.index is not None
                else None
            )
            loop_scope = self.new_scope(
                "for",
                scope_id,
                self._current_owner,
                span[0] if span else None,
                span[1] if span else None,
            )
            self.bind_pattern(expr.pattern, loop_scope, "for", node=expr)
            self.walk_block(expr.body, loop_scope, scope_kind="loop-body")
        elif isinstance(expr, ast.While):
            self.walk_expr(expr.cond, scope_id)
            self.walk_block(expr.body, scope_id, scope_kind="loop-body")
        elif isinstance(expr, ast.WhileLet):
            self.walk_expr(expr.value, scope_id)
            span = (
                self._block_scope_span(expr.body)
                if self.index is not None
                else None
            )
            loop_scope = self.new_scope(
                "while-let",
                scope_id,
                self._current_owner,
                span[0] if span else None,
                span[1] if span else None,
            )
            self.bind_pattern(expr.pattern, loop_scope, "while-let", node=expr)
            if expr.guard is not None:
                self.walk_expr(expr.guard, loop_scope)
            self.walk_block(expr.body, loop_scope, scope_kind="loop-body")
        elif isinstance(expr, ast.Loop):
            self.walk_block(expr.body, scope_id, scope_kind="loop-body")
        elif isinstance(expr, ast.Closure):
            span = self._span_pair(expr)
            closure_scope = self.new_scope(
                "closure",
                scope_id,
                self._current_owner,
                span[0] if span else None,
                span[1] if span else None,
            )
            for pattern, ty in expr.params:
                self.bind_pattern(
                    pattern,
                    closure_scope,
                    "closure-param",
                    type_node=ty,
                    node=expr,
                    statement=expr,
                )
            self.walk_expr(expr.body, closure_scope)
        elif isinstance(expr, ast.Range):
            self.walk_expr(expr.start, scope_id)
            self.walk_expr(expr.end, scope_id)
        elif isinstance(expr, ast.Cast):
            self.walk_expr(expr.expr, scope_id)
        elif isinstance(expr, ast.MacroCall):
            if isinstance(expr.args, list):
                for arg in expr.args:
                    self.walk_expr(arg, scope_id)
            else:
                span = self._span_pair(expr)
                self.opaque_macros.append(
                    OpaqueMacro(
                        path=expr.path,
                        raw=str(expr.args),
                        scope_id=scope_id,
                        owner=self._current_owner,
                        line=expr.line,
                        col=expr.col,
                        span=span,
                    )
                )
        elif isinstance(expr, ast.TryBlock):
            self.walk_block(expr.block, scope_id, scope_kind="try")
        elif isinstance(expr, (ast.CatchBlock,)):
            self.walk_stmt(expr, scope_id)  # type: ignore[arg-type]
        elif isinstance(expr, (ast.Return, ast.Break)):
            if expr.value is not None:
                self.walk_expr(expr.value, scope_id)
        elif isinstance(expr, ast.Yield):
            if expr.value is not None:
                self.walk_expr(expr.value, scope_id)
        elif isinstance(expr, ast.YieldFrom):
            self.walk_expr(expr.value, scope_id)
        elif isinstance(expr, ast.Paren):
            self.walk_expr(expr.inner, scope_id)
        elif isinstance(expr, (ast.Await, ast.Try, ast.OptionSome,
                               ast.ResultOk, ast.ResultErr)):
            self.walk_expr(expr.expr if hasattr(expr, "expr") else expr.value, scope_id)  # type: ignore[attr-defined]
        elif isinstance(expr, (ast.OptionNone, ast.Continue)):
            return
        else:
            # Fallback for any expression node added later: walk dataclass
            # fields, but never Patterns or Types (those are not references).
            import dataclasses

            for field_info in dataclasses.fields(expr):
                if field_info.name in {"line", "col", "span", "ty", "generic_args"}:
                    continue
                value = getattr(expr, field_info.name)
                self._walk_unknown(value, scope_id)

    def _walk_unknown(self, value: Any, scope_id: int) -> None:
        if isinstance(value, ast.Pattern) or isinstance(
            value,
            (
                ast.TypeName,
                ast.TypeRef,
                ast.TypeSlice,
                ast.TypeArray,
                ast.TypeTuple,
                ast.TypeFn,
                ast.TypeUnit,
            ),
        ):
            return
        if isinstance(value, ast.Expr):
            self.walk_expr(value, scope_id)
        elif isinstance(value, ast.Stmt):
            self.walk_stmt(value, scope_id)
        elif isinstance(value, (list, tuple)):
            for item in value:
                self._walk_unknown(item, scope_id)

    def _walk_else(
        self, branch: ast.Expr | ast.Block | ast.IfExpr | ast.IfLet | None, scope_id: int
    ) -> None:
        if branch is None:
            return
        if isinstance(branch, ast.Block):
            self.walk_block(branch, scope_id, scope_kind="if-else")
        elif isinstance(branch, (ast.IfExpr, ast.IfLet)):
            self.walk_expr(branch, scope_id)
        else:
            self.walk_expr(branch, scope_id)


class ScopeModel:
    """Resolved lexical scopes plus queries used by refactor/fix planners."""

    def __init__(
        self,
        source: str | None,
        scopes: dict[int, Scope],
        bindings: list[Binding],
        references: list[Reference],
        opaque_macros: list[OpaqueMacro] | None = None,
    ) -> None:
        self.source = source
        self.scopes = scopes
        self.bindings = bindings
        self.bindings_by_id = {binding.id: binding for binding in bindings}
        self.references = references
        self.references_by_id = {ref.id: ref for ref in references}
        self.opaque_macros = opaque_macros or []
        self.index = SourceIndex(source) if source is not None else None

    @classmethod
    def analyze(
        cls, program: ast.Program, source: str | None = None
    ) -> "ScopeModel":
        builder = _Builder(program, source)
        builder.build()
        return cls(
            source,
            builder.scopes,
            builder.bindings,
            builder.references,
            builder.opaque_macros,
        )

    @classmethod
    def from_source(cls, source: str) -> "ScopeModel":
        return cls.analyze(parse(lex(source)), source)

    @property
    def global_scope(self) -> Scope:
        return self.scopes[GLOBAL_SCOPE]

    def scope_ancestors(self, scope_id: int) -> list[int]:
        chain: list[int] = []
        current: int | None = scope_id
        while current is not None:
            chain.append(current)
            current = self.scopes[current].parent
        return chain

    def is_ancestor_scope(self, ancestor: int, descendant: int) -> bool:
        return ancestor in self.scope_ancestors(descendant)

    def resolve_name(self, name: str, scope_id: int) -> Binding | None:
        current: int | None = scope_id
        while current is not None:
            binding_id = self.scopes[current].bindings.get(name)
            if binding_id is not None:
                return self.bindings_by_id[binding_id]
            current = self.scopes[current].parent
        return None

    def scope_at(self, offset: int) -> Scope:
        best = self.scopes[GLOBAL_SCOPE]
        best_depth = 0
        depths: dict[int, int] = {}

        def depth(scope_id: int) -> int:
            if scope_id in depths:
                return depths[scope_id]
            parent = self.scopes[scope_id].parent
            value = 0 if parent is None else depth(parent) + 1
            depths[scope_id] = value
            return value

        for scope in self.scopes.values():
            if scope.start is None or scope.end is None:
                continue
            if scope.start <= offset <= scope.end:
                candidate_depth = depth(scope.id)
                if candidate_depth > best_depth:
                    best = scope
                    best_depth = candidate_depth
        return best

    def reference_at(self, offset: int) -> Reference | None:
        for reference in self.references:
            if reference.span is not None and reference.span[0] <= offset < reference.span[1]:
                return reference
        return None

    def binding_at_offset(self, offset: int) -> Binding | None:
        for binding in self.bindings:
            if binding.ident_span is not None and binding.ident_span[0] <= offset < binding.ident_span[1]:
                return binding
        return None

    def resolve_at(
        self, offset: int, name: str | None = None
    ) -> Binding | Reference | None:
        """Resolve the identifier at a character offset.

        Returns a :class:`Binding` when the cursor is on a declaration, a
        :class:`Reference` when on a use, and ``None`` when nothing resolves.
        """
        binding = self.binding_at_offset(offset)
        if binding is not None and (name is None or binding.name == name):
            return binding
        reference = self.reference_at(offset)
        if reference is not None and (name is None or reference.name == name):
            return reference
        return None

    def references_to(self, binding_id: int) -> list[Reference]:
        binding = self.bindings_by_id.get(binding_id)
        if binding is None:
            return []
        return [self.references_by_id[rid] for rid in binding.reference_ids]

    def bindings_named(self, name: str) -> list[Binding]:
        return [binding for binding in self.bindings if binding.name == name]

    def references_named(self, name: str) -> list[Reference]:
        return [reference for reference in self.references if reference.name == name]

    def _declared_inside(self, binding: Binding, start: int, end: int) -> bool:
        if binding.kind in GLOBAL_BINDING_KINDS:
            return False
        span = binding.ident_span or binding.declaration_span
        if span is None:
            return False
        return start <= span[0] < end

    def references_in(self, start: int, end: int) -> list[Reference]:
        return [
            reference
            for reference in self.references
            if reference.span is not None
            and start <= reference.span[0] < end
            and reference.span[1] <= end
        ]

    def bindings_in(self, start: int, end: int) -> list[Binding]:
        return [
            binding
            for binding in self.bindings
            if self._declared_inside(binding, start, end)
        ]

    def free_variables(self, start: int, end: int) -> list[Binding]:
        """Outer local bindings read or written by ``source[start:end]``."""
        seen: dict[int, int] = {}
        for reference in self.references_in(start, end):
            if reference.binding_id is None:
                continue
            binding = self.bindings_by_id[reference.binding_id]
            if binding.kind in GLOBAL_BINDING_KINDS:
                continue
            if self._declared_inside(binding, start, end):
                continue
            first = seen.get(binding.id)
            offset = reference.span[0] if reference.span else 0
            if first is None or offset < first:
                seen[binding.id] = offset
        ordered = sorted(seen.items(), key=lambda item: (item[1], item[0]))
        return [self.bindings_by_id[binding_id] for binding_id, _ in ordered]

    def free_names(self, start: int, end: int) -> list[str]:
        names: list[str] = []
        for binding in self.free_variables(start, end):
            if binding.name not in names:
                names.append(binding.name)
        return names

    def mutated_free_variables(self, start: int, end: int) -> list[Binding]:
        free_ids = {binding.id for binding in self.free_variables(start, end)}
        mutated: set[int] = set()
        for reference in self.references_in(start, end):
            if (
                reference.binding_id in free_ids
                and reference.kind in {"write", "mutate"}
            ):
                mutated.add(reference.binding_id)
        return [
            binding
            for binding in self.free_variables(start, end)
            if binding.id in mutated
        ]

    def escaping_bindings(self, start: int, end: int) -> list[Binding]:
        """Bindings declared inside ``start:end`` and referenced outside it."""
        local_ids = {
            binding.id
            for binding in self.bindings
            if self._declared_inside(binding, start, end)
        }
        escaping: dict[int, int] = {}
        for reference in self.references:
            if reference.binding_id not in local_ids:
                continue
            if reference.span is None:
                continue
            offset = reference.span[0]
            if not (start <= offset < end):
                escaping[reference.binding_id] = min(
                    escaping.get(reference.binding_id, offset), offset
                )
        ordered = sorted(escaping.items(), key=lambda item: item[1])
        return [self.bindings_by_id[binding_id] for binding_id, _ in ordered]

    def opaque_macro_mentions(self, name: str, start: int, end: int) -> bool:
        import re

        pattern = re.compile(rf"\b{re.escape(name)}\b")
        for macro in self.opaque_macros:
            if macro.span is not None and not (
                start <= macro.span[0] and macro.span[1] <= end
            ):
                continue
            if pattern.search(macro.raw):
                return True
        return False

    def with_splices(
        self, splices: list[DeclarationSplice] | tuple[DeclarationSplice, ...]
    ) -> "ScopeModel":
        if self.source is None:
            raise ValueError("cannot splice a model built without source text")
        rewritten = apply_declaration_splices(self.source, splices)
        return ScopeModel.from_source(rewritten)


def analyze_scopes(
    program: ast.Program, source: str | None = None
) -> ScopeModel:
    return ScopeModel.analyze(program, source)


def analyze_source(source: str) -> ScopeModel:
    return ScopeModel.from_source(source)


__all__ = [
    "Binding",
    "DeclarationSplice",
    "GLOBAL_BINDING_KINDS",
    "GLOBAL_SCOPE",
    "OpaqueMacro",
    "Reference",
    "Scope",
    "ScopeModel",
    "SourceIndex",
    "Splice",
    "analyze_scopes",
    "analyze_source",
    "apply_declaration_splices",
]
