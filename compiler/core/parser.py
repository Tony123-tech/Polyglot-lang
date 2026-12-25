"""
Recursive-descent + Pratt parser for Polyglot.

Imports the lexer from compiler/core/lexer.py:
    from compiler.core.lexer import KEYWORDS, Token, TokenType, lex as lex_source

Covers roadmap layer 2:

Statement layer:
- let x = expr; / let mut x = expr;
- x = expr;
- return expr;
- if cond { ... } else { ... }
- while cond { ... }
- for x in iter { ... }
- loop { ... }
- break; / continue;
- block expression { ... }
- match expr { pattern => expr, ... }

Expression layer:
- unary -x / !x / *x / &x / &mut x
- comparison / logical / arithmetic
- function call / method call / field access / index
- tuple / array / struct literal
- closure |x| x + 1
- cast x as i64
- range a..b / a..=b

Type layer:
- type annotation let x: i64 = 1;
- function signature fn f(a: i64) -> i64
- generic Vec<T> / HashMap<K, V>
"""

from __future__ import annotations

import copy
import re
from dataclasses import fields as dataclass_fields
from dataclasses import is_dataclass
from typing import NoReturn

from compiler.core.ast_nodes import (
    ArrayExpr,
    Assign,
    Attr,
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
    EnumVariant,
    ErrDeferStmt,
    ExceptionDecl,
    Expr,
    ExprStmt,
    Field,
    FnDecl,
    FnParam,
    For,
    GenericParam,
    GuardCond,
    GuardLet,
    Ident,
    IfExpr,
    IfLet,
    ImplBlock,
    Index,
    Item,
    ItemStmt,
    LetStmt,
    LitBool,
    LitBytes,
    LitChar,
    LitFloat,
    LitInt,
    LitStr,
    Loop,
    MacroCall,
    MatchArm,
    MatchExpr,
    MethodCall,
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
    TraitItem,
    Try,
    TryBlock,
    TupleExpr,
    Type,
    TypeAlias,
    TypeArray,
    TypeBoundFn,
    TypeDynTrait,
    TypeFn,
    TypeHigherRanked,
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
)
from compiler.core.lexer import KEYWORDS, Token, TokenType
from compiler.core.lexer import lex as lex_source

#: Primitive types that may carry a unit of measure (R1-4).
_UNIT_BASE_TYPES = frozenset({"i64", "f64", "usize", "isize"})

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ParseError(Exception):
    code = "E003"

    def __init__(
        self,
        msg: str,
        line: int,
        col: int,
        *,
        suggestions: list[str] | None = None,
    ):
        super().__init__(f"{msg} at {line}:{col}")
        self.msg = msg
        self.line = line
        self.col = col
        self.suggestions = suggestions or []

    def format(self) -> str:
        """The shared five-line block, so a syntax error has a code too.

        A near-miss keyword gets a `did you mean` help line, using the same
        catalog and threshold as the name hints (R1-5) so the wording matches.
        """
        if self.suggestions:
            from compiler.core.suggest import suggestion_text

            hint = suggestion_text(self.msg_name(), self.suggestions)
            help_line = (
                f"  help: {hint}\n"
                if hint
                else ("  help: check the syntax at the reported location\n")
            )
        else:
            help_line = "  help: check the syntax at the reported location\n"
        return (
            f"error[{self.code}]: {self.msg}\n"
            f"  reason: {self.msg}\n"
            f"{help_line}"
            "  note: the parser stopped where the grammar expected the next item\n"
            f"  at: line {self.line}, column {self.col}"
        )

    def msg_name(self) -> str | None:
        """The token value this syntax error is about, if it is a bare name."""
        match = re.search(r"got IDENT '([^']+)'", self.msg)
        return match.group(1) if match else None


# ---------------------------------------------------------------------------
# Precedence tables (Pratt)
# ---------------------------------------------------------------------------

# Higher numbers bind tighter.  Bitwise operators sit between the
# comparisons and the arithmetic operators, matching Rust:
#
#     ||  <  &&  <  comparisons  <  |  <  ^  <  &  <  + -  <  * / %  <  as
#
INFIX_PREC: dict[TokenType, int] = {
    TokenType.OROR: 1,
    TokenType.ANDAND: 2,
    TokenType.EQEQ: 3,
    TokenType.NEQ: 3,
    TokenType.LT: 4,
    TokenType.GT: 4,
    TokenType.LE: 4,
    TokenType.GE: 4,
    TokenType.PIPE: 5,
    TokenType.CARET: 6,
    TokenType.AMP: 7,
    TokenType.PLUS: 8,
    TokenType.MINUS: 8,
    TokenType.PLUS_PIPE: 8,
    TokenType.MINUS_PIPE: 8,
    TokenType.STAR: 9,
    TokenType.SLASH: 9,
    TokenType.PERCENT: 9,
    TokenType.STAR_PIPE: 9,
}

PREFIX_PREC = 10
POSTFIX_PREC = 11
ASSIGN_PREC = 0
CAST_PREC = 12


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


# The JavaScript spellings that name the same containers as the Rust ones.
_CONTAINER_ALIASES = {"Map": "HashMap", "Set": "HashSet", "Array": "Vec"}


class Parser:
    _ITEM_STARTS = frozenset(
        {
            TokenType.FN,
            TokenType.STRUCT,
            TokenType.EXCEPTION,
            TokenType.ENUM,
            TokenType.IMPL,
            TokenType.TRAIT,
            TokenType.USE,
            TokenType.MOD,
            TokenType.CONST,
            TokenType.STATIC,
            TokenType.TYPE,
            TokenType.PUB,
            TokenType.ASYNC,
            TokenType.UNSAFE,
            TokenType.HASH,
        }
    )

    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.i = 0
        self._parsing_for_iter = False
        self._parsing_iflet_value = False
        # `if let A = x && let B = y` stops the first value at `&& let`.
        self._stop_before_let_chain = False
        # Rust-style restriction: a `{` in a control-flow condition starts the
        # body, never a struct literal. Without this, `if a < b { a } else { b }`
        # parses the `b { a }` part as a struct literal.
        self._no_struct_literal = 0
        # Depth of `result {}` / `option {}` scopes being parsed. `?` inside one
        # would exit the enclosing function rather than the scope, so it is
        # refused there instead of quietly meaning something else (R2-1).
        self._scope_depth = 0
        # Labelled blocks currently being parsed: (source name, unique id,
        # closure depth). A `return 'label` may only target a block in the same
        # closure; the depth check keeps an exit from escaping a closure body.
        self._block_labels: list[tuple[str, str, int]] = []
        self._label_counter = 0
        self._closure_depth = 0

    # ---- token helpers -----------------------------------------------------

    def at_end(self) -> bool:
        return self.peek().type == TokenType.EOF

    def peek(self, offset: int = 0) -> Token:
        j = self.i + offset
        if j >= len(self.tokens):
            return self.tokens[-1]  # EOF
        return self.tokens[j]

    def check(self, ttype: TokenType) -> bool:
        return self.peek().type == ttype

    def check_soft(self, word: str) -> bool:
        """True when the next token is the identifier `word` used as a keyword.

        `guard`, `with` and `unit` are soft keywords: they only mean something
        at the position that consumes them, so a function or field may keep
        those names.
        """
        tok = self.peek()
        return tok.type == TokenType.IDENT and tok.value == word

    def _peek_type(self, offset: int) -> TokenType:
        """Token type `offset` ahead, or the current one at end of input."""
        return self.peek(offset).type

    def _unit_decl_ahead(self) -> bool:
        """`unit NAME;` / `unit NAME = ...`: the only shape that is a decl."""
        return self._peek_type(1) == TokenType.IDENT and self._peek_type(2) in (
            TokenType.SEMI,
            TokenType.EQ,
        )

    def _with_update_ahead(self) -> bool:
        """A record update always continues with the brace of field changes."""
        return self._peek_type(1) == TokenType.LBRACE

    def advance(self) -> Token:
        tok = self.tokens[self.i]
        if tok.type != TokenType.EOF:
            self.i += 1
        return tok

    def eat(self, ttype: TokenType) -> Token | None:
        if self.check(ttype):
            return self.advance()
        return None

    def expect(self, ttype: TokenType, msg: str | None = None) -> Token:
        if self.check(ttype):
            return self.advance()
        tok = self.peek()
        want = msg or ttype.name
        self.error(f"expected {want}, got {tok.type.name} {tok.value!r}", tok)
        raise AssertionError("unreachable")  # for type checkers

    def _reject_duplicate_bounds(self, bounds: list[TypeName], context: str) -> None:
        seen: set[str] = set()
        for bound in bounds:
            if bound.name in seen:
                raise ParseError(
                    f"duplicate bound `{bound.name}` in `{context}`",
                    bound.line,
                    bound.col,
                )
            seen.add(bound.name)

    def error(self, msg: str, tok: Token | None = None) -> NoReturn:
        tok = tok or self.peek()
        raise ParseError(msg, tok.line, tok.col)

    # ---- entry -------------------------------------------------------------

    def parse_program(self) -> Program:
        items: list[Item] = []
        while not self.at_end():
            items.append(self.parse_item())
        seen: dict[str, FnDecl] = {}
        for item in items:
            if isinstance(item, FnDecl) and item.body is not None and not item.is_pub:
                previous = seen.get(item.name)
                if previous is not None:
                    raise ParseError(
                        _duplicate_function_message(previous, item),
                        item.line,
                        item.col,
                    )
                seen[item.name] = item
        first = self.tokens[0] if self.tokens else Token(TokenType.EOF, "", 1, 1, 0)
        source_lines = {
            token.line: token.source_line_text
            for token in self.tokens
            if token.source_line_text is not None
        }
        return Program(first.line, first.col, items, source_lines)

    def recover_to_item_boundary(self) -> None:
        """Skip a broken item and stop at the next plausible item start.

        Recovery is panic-mode: after a parse error the parser advances past
        the offending token, tracks bracket depth, and resumes at the next
        top-level item keyword. This keeps one syntax error from hiding the
        rest of the file.
        """
        if not self.at_end():
            self.advance()
        depth = 0
        while not self.at_end():
            token = self.peek()
            if token.type in (TokenType.LBRACE, TokenType.LPAREN, TokenType.LBRACKET):
                depth += 1
            elif token.type in (
                TokenType.RBRACE,
                TokenType.RPAREN,
                TokenType.RBRACKET,
            ):
                if depth == 0:
                    self.advance()
                    continue
                depth -= 1
            elif depth == 0 and token.type in self._ITEM_STARTS:
                return
            self.advance()

    # ---- attributes --------------------------------------------------------

    def parse_attrs(self) -> list[Attr]:
        attrs: list[Attr] = []
        while self.check(TokenType.HASH):
            tok = self.advance()  # '#'
            self.expect(TokenType.LBRACKET)
            # Capture name and optional (args) as raw text
            name_tok = self.expect(TokenType.IDENT)
            args = None
            keyed = False
            if self.check(TokenType.EQ):
                # `#[must_use = "why"]` and `#[doc = "..."]`: the value keeps
                # its quotes so the Rust emitter can reproduce the attribute.
                keyed = True
                self.advance()
                value = self.advance()
                args = value.value
            if self.check(TokenType.LPAREN):
                depth = 0
                start = self.i
                while not self.at_end():
                    if self.check(TokenType.LPAREN):
                        depth += 1
                    elif self.check(TokenType.RPAREN):
                        depth -= 1
                        if depth == 0:
                            self.advance()
                            break
                    self.advance()
                inner = self.tokens[start + 1 : self.i - 1]
                args = "".join(
                    f'"{token.value}"'
                    if token.type == TokenType.STRING
                    else token.value
                    for token in inner
                )
            self.expect(TokenType.RBRACKET)
            end_tok = self.tokens[self.i - 1]
            attrs.append(
                Attr(
                    tok.line,
                    tok.col,
                    name_tok.value,
                    args,
                    span=(tok.pos, end_tok.pos + len(end_tok.value)),
                    keyed=keyed,
                )
            )
        return attrs

    # ---- items -------------------------------------------------------------

    def parse_item(self) -> Item:
        attrs = self.parse_attrs()
        terminates = any(attr.name == "terminates" for attr in attrs)

        is_pub = False
        if self.check(TokenType.PUB):
            self.advance()
            is_pub = True

        is_async = False
        is_unsafe = False
        is_const = False
        while True:
            if self.check(TokenType.ASYNC):
                self.advance()
                is_async = True
            elif self.check(TokenType.UNSAFE):
                self.advance()
                is_unsafe = True
            elif self.check(TokenType.CONST) and self.peek(1).type == TokenType.FN:
                # `const fn` is a function item, not a `const NAME = value`
                # declaration; the `fn` token decides which one this is.
                self.advance()
                is_const = True
            else:
                break

        abi: str | None = None
        if self.check(TokenType.EXTERN):
            extern_tok = self.advance()
            abi = "C"
            if self.check(TokenType.STRING):
                abi = self.advance().value
            if not self.check(TokenType.FN):
                raise ParseError(
                    "`extern` must be followed by a `fn` declaration",
                    extern_tok.line,
                    extern_tok.col,
                )

        tok = self.peek()

        if tok.type == TokenType.FN:
            return self.parse_fn(
                is_pub,
                is_async,
                is_unsafe,
                terminates=terminates,
                attributes=attrs,
                abi=abi,
                is_const=is_const,
            )
        if tok.type == TokenType.STRUCT:
            return self.parse_struct(is_pub, attributes=attrs)
        if tok.type == TokenType.EXCEPTION:
            return self.parse_exception()
        if tok.type == TokenType.UNION:
            return self.parse_union(is_pub, attributes=attrs)
        if tok.type == TokenType.ENUM:
            return self.parse_enum(is_pub, attributes=attrs)
        if tok.type == TokenType.IMPL:
            return self.parse_impl(attributes=attrs)
        if (
            tok.type == TokenType.IDENT
            and tok.value == "unit"
            and self._unit_decl_ahead()
        ):
            return self.parse_unit_decl()
        if tok.type == TokenType.TRAIT:
            return self.parse_trait(is_pub)
        if tok.type == TokenType.USE:
            return self.parse_use(is_pub=is_pub)
        if tok.type == TokenType.MOD:
            return self.parse_mod()
        if tok.type == TokenType.CONST:
            return self.parse_const(is_static=False, is_pub=is_pub)
        if tok.type == TokenType.STATIC:
            return self.parse_const(is_static=True, is_pub=is_pub)
        if tok.type == TokenType.TYPE:
            return self.parse_type_alias(is_pub)
        if (
            tok.type == TokenType.IDENT
            and tok.value == "include"
            and self.peek(1).type in (TokenType.BANG, TokenType.LPAREN)
        ):
            return self.parse_include_item()
        if tok.type == TokenType.IDENT and tok.value == "import":
            return self.parse_import_item()

        if tok.type == TokenType.IDENT:
            # A top-level statement is never legal, so a near-miss here is a
            # misspelled keyword rather than an identifier the grammar forgot.
            from compiler.core.suggest import did_you_mean

            keyword_typos = did_you_mean(
                tok.value,
                (
                    "fn",
                    "struct",
                    "enum",
                    "impl",
                    "trait",
                    "use",
                    "mod",
                    "const",
                    "static",
                    "type",
                    "union",
                    "exception",
                    "pub",
                    "extern",
                    "async",
                    "unsafe",
                    "unit",
                ),
            )
            if keyword_typos:
                raise ParseError(
                    f"expected item, got IDENT {tok.value!r}",
                    tok.line,
                    tok.col,
                    suggestions=keyword_typos,
                )
        self.error(f"expected item, got {tok.type.name} {tok.value!r}")
        raise AssertionError("unreachable")

    # ---- fn ----------------------------------------------------------------

    def parse_fn(
        self,
        is_pub: bool,
        is_async: bool,
        is_unsafe: bool,
        *,
        terminates: bool = False,
        attributes: list[Attr] | None = None,
        abi: str | None = None,
        is_const: bool = False,
    ) -> FnDecl:
        tok = self.expect(TokenType.FN)
        name = self.expect(TokenType.IDENT).value
        generics = self.parse_generics()
        self.expect(TokenType.LPAREN)
        params: list[FnParam] = []
        saw_default = False
        while not self.check(TokenType.RPAREN):
            param = self.parse_fn_param()
            if param.default is not None:
                saw_default = True
            elif saw_default:
                raise ParseError(
                    "a parameter after one with a default needs its own default",
                    param.line,
                    param.col,
                )
            params.append(param)
            if not self.eat(TokenType.COMMA):
                break
        self.expect(TokenType.RPAREN)
        ret = None
        if self.eat(TokenType.ARROW):
            ret = self.parse_type()
        generics = self.parse_where(generics)
        body = None
        if self.check(TokenType.LBRACE):
            body = self.parse_block()
        else:
            self.expect(TokenType.SEMI)
        end_tok = self.tokens[self.i - 1] if self.i > 0 else tok
        span = (tok.pos, end_tok.pos + len(end_tok.value))
        return FnDecl(
            tok.line,
            tok.col,
            name,
            params,
            ret,
            body,
            generics,
            is_pub,
            is_async,
            is_unsafe,
            terminates,
            attributes or [],
            span=span,
            abi=abi,
            is_const=is_const,
        )

    def parse_where(self, generics: list[GenericParam]) -> list[GenericParam]:
        """Fold a trailing `where T: A + B` clause into the generic bounds.

        The bounds are the same list the checker already reads, so a where
        clause adds no second enforcement path.
        """
        if not self.check(TokenType.WHERE):
            return generics
        self.advance()
        while True:
            if self.check(TokenType.LBRACE):
                break
            tok = self.peek()
            if self.check(TokenType.LIFETIME):
                self.advance()
            else:
                name = self.expect(TokenType.IDENT).value
                bounds: list[TypeName] = []
                hrtb_bounds: list[TypeHigherRanked] = []
                if self.eat(TokenType.COLON):
                    while True:
                        if self.check(TokenType.FOR):
                            hrtb = self.parse_type()
                            if isinstance(hrtb, TypeHigherRanked):
                                hrtb_bounds.append(hrtb)
                        else:
                            bounds.append(self.parse_type_name())
                        if not self.eat(TokenType.PLUS):
                            break
                for param in generics:
                    if param.name == name:
                        param.bounds.extend(bounds)
                        param.hrtb_bounds.extend(hrtb_bounds)
                        break
                else:
                    generics.append(
                        GenericParam(
                            tok.line, tok.col, name, bounds, "type", hrtb_bounds
                        )
                    )
            if not self.eat(TokenType.COMMA):
                break
        return generics

    def parse_fn_param(self) -> FnParam:
        tok = self.peek()
        is_owned = False
        if (
            self.check(TokenType.IDENT)
            and tok.value == "own"
            and self.tokens[self.i + 1].type == TokenType.IDENT
            and self.tokens[self.i + 1].value != "self"
        ):
            self.advance()
            is_owned = True
            tok = self.peek()
        pattern = self.parse_pattern()

        # Method receiver: &self, &mut, self, self - no `: type` follows.
        if self._is_self_pattern(pattern):
            return FnParam(tok.line, tok.col, pattern, None)

        self.expect(TokenType.COLON)
        ty = self.parse_type()
        default = None
        if self.eat(TokenType.EQ):
            default = self.parse_expr()
            if not _is_literal_default(default):
                raise ParseError(
                    "a default argument must be a literal or a signed literal",
                    default.line,
                    default.col,
                )
        return FnParam(tok.line, tok.col, pattern, ty, is_owned, default)

    def _is_self_pattern(self, pattern: Pattern) -> bool:
        """True if the pattern is `self`, `&self, or `&mut self."""
        if isinstance(pattern, PatIdent) and pattern.name == "self":
            return True
        if isinstance(pattern, PatRef):
            return self._is_self_pattern(pattern.inner)
        return False

    def parse_generics(self, *, retain_lifetimes: bool = False) -> list[GenericParam]:
        params: list[GenericParam] = []
        if not self.eat(TokenType.LT):
            return params
        while not self.check(TokenType.GT) and not self.at_end():
            tok = self.peek()
            if self.check(TokenType.LIFETIME):
                lifetime = self.advance().value
                bounds: list[TypeName] = []
                if self.eat(TokenType.COLON):
                    while self.check(TokenType.LIFETIME):
                        bounds.append(
                            TypeName(
                                tok.line,
                                tok.col,
                                self.advance().value,
                            )
                        )
                        if not self.eat(TokenType.PLUS):
                            break
                if retain_lifetimes:
                    params.append(
                        GenericParam(tok.line, tok.col, lifetime, bounds, "lifetime")
                    )
            else:
                name = self.expect(TokenType.IDENT).value
                bounds: list[TypeName] = []
                hrtb_bounds: list[TypeHigherRanked] = []
                if self.eat(TokenType.COLON):
                    while True:
                        if self.check(TokenType.FOR):
                            hrtb = self.parse_type()
                            if isinstance(hrtb, TypeHigherRanked):
                                hrtb_bounds.append(hrtb)
                        else:
                            bounds.append(self.parse_type_name())
                        if not self.eat(TokenType.PLUS):
                            break
                params.append(
                    GenericParam(tok.line, tok.col, name, bounds, "type", hrtb_bounds)
                )
            if not self.eat(TokenType.COMMA):
                break
        self.expect(TokenType.GT)
        return params

    # ---- struct / enum -----------------------------------------------------

    def parse_unit_decl(self) -> UnitDecl:
        """`unit s;` or `unit ms = 0.001 s;` (R1-4)."""
        tok = self.advance()
        name = self.expect(TokenType.IDENT).value
        scale: Expr | None = None
        base: str | None = None
        if self.eat(TokenType.EQ):
            if not self.check(TokenType.NUMBER):
                self.error("a unit definition needs a numeric scale")
            number_tok = self.advance()
            unit_suffix = None
            if self.check(TokenType.UNIT_SUFFIX):
                unit_suffix = self.advance().value
            scale = self._make_number(number_tok, unit=unit_suffix)
            if unit_suffix is not None:
                # `unit ms = 0.001_s;` names the base with the suffix form.
                base = unit_suffix
            else:
                base = self.expect(TokenType.IDENT).value
                while self.eat(TokenType.COLONCOLON):
                    base += "::" + self.expect(TokenType.IDENT).value
        self.eat(TokenType.SEMI)
        return UnitDecl(
            tok.line, tok.col, name, scale, base, span=(tok.pos, tok.pos + 4)
        )

    def parse_struct(
        self, is_pub: bool, *, attributes: list[Attr] | None = None
    ) -> StructDecl:
        tok = self.expect(TokenType.STRUCT)
        name = self.expect(TokenType.IDENT).value
        generics = self.parse_where(self.parse_generics())
        fields: list[tuple[str, Type, bool]] = []
        if self.eat(TokenType.LBRACE):
            while not self.check(TokenType.RBRACE):
                field_pub = bool(self.eat(TokenType.PUB))
                fname = self.expect(TokenType.IDENT).value
                self.expect(TokenType.COLON)
                fty = self.parse_type()
                fields.append((fname, fty, field_pub))
                if not self.eat(TokenType.COMMA):
                    break
            self.expect(TokenType.RBRACE)
        else:
            self.expect(TokenType.SEMI)
        return StructDecl(
            tok.line,
            tok.col,
            name,
            fields,
            generics,
            is_pub,
            attributes or [],
        )

    def parse_exception(self) -> ExceptionDecl:
        """`exception Name { field: Type, .. }`; the body must have a field."""
        tok = self.expect(TokenType.EXCEPTION)
        name = self.expect(TokenType.IDENT).value
        fields: list[tuple[str, Type, bool]] = []
        self.expect(TokenType.LBRACE)
        while not self.check(TokenType.RBRACE):
            field_pub = bool(self.eat(TokenType.PUB))
            fname = self.expect(TokenType.IDENT).value
            self.expect(TokenType.COLON)
            fty = self.parse_type()
            fields.append((fname, fty, field_pub))
            if not self.eat(TokenType.COMMA):
                break
        self.expect(TokenType.RBRACE)
        if not fields:
            self.error("an exception needs at least one field", tok)
        return ExceptionDecl(tok.line, tok.col, name, fields)

    def parse_union(
        self, is_pub: bool, *, attributes: list[Attr] | None = None
    ) -> UnionDecl:
        tok = self.expect(TokenType.UNION)
        name = self.expect(TokenType.IDENT).value
        if self.check(TokenType.LT):
            self.error(
                f"union {name} cannot be generic: a union has one layout, so "
                "there is nothing to instantiate"
            )
        self.expect(TokenType.LBRACE)
        fields: list[tuple[str, Type, bool]] = []
        while not self.check(TokenType.RBRACE):
            field_pub = bool(self.eat(TokenType.PUB))
            fname = self.expect(TokenType.IDENT).value
            self.expect(TokenType.COLON)
            fty = self.parse_type()
            fields.append((fname, fty, field_pub))
            if not self.eat(TokenType.COMMA):
                break
        self.expect(TokenType.RBRACE)
        if not fields:
            self.error(f"union {name} needs at least one field")
        return UnionDecl(tok.line, tok.col, name, fields, is_pub, attributes or [])

    def parse_enum(
        self, is_pub: bool, *, attributes: list[Attr] | None = None
    ) -> EnumDecl:
        tok = self.expect(TokenType.ENUM)
        name = self.expect(TokenType.IDENT).value
        generics = self.parse_generics()
        self.expect(TokenType.LBRACE)
        variants: list[EnumVariant] = []
        while not self.check(TokenType.RBRACE):
            vtok = self.expect(TokenType.IDENT)
            fields: list[Type] | None = None
            if self.check(TokenType.LPAREN):
                self.advance()
                fields = []
                while not self.check(TokenType.RPAREN):
                    fields.append(self.parse_type())
                    if not self.eat(TokenType.COMMA):
                        break
                self.expect(TokenType.RPAREN)
            elif self.check(TokenType.LBRACE):
                self.advance()
                fields = []
                while not self.check(TokenType.RBRACE):
                    self.expect(TokenType.IDENT)
                    self.expect(TokenType.COLON)
                    fields.append(self.parse_type())
                    if not self.eat(TokenType.COMMA):
                        break
                self.expect(TokenType.RBRACE)
            variants.append(EnumVariant(vtok.line, vtok.col, vtok.value, fields))
            if not self.eat(TokenType.COMMA):
                break
        self.expect(TokenType.RBRACE)
        return EnumDecl(
            tok.line,
            tok.col,
            name,
            variants,
            generics,
            is_pub,
            attributes or [],
        )

    # ---- impl / trait ------------------------------------------------------

    def parse_impl(self, *, attributes: list[Attr] | None = None) -> ImplBlock:
        tok = self.expect(TokenType.IMPL)
        generics = self.parse_generics()
        first_ty = self.parse_type()
        trait: Type | None = None
        if self.eat(TokenType.FOR):
            trait = first_ty
            target_ty = self.parse_type()
        else:
            target_ty = first_ty
        generics = self.parse_where(generics)
        self.expect(TokenType.LBRACE)
        items: list[Item] = []
        while not self.check(TokenType.RBRACE):
            items.append(self.parse_item())
        self.expect(TokenType.RBRACE)
        return ImplBlock(
            tok.line,
            tok.col,
            target_ty,
            trait,
            items,
            generics,
            attributes or [],
        )

    def parse_trait(self, is_pub: bool) -> TraitDecl:
        tok = self.expect(TokenType.TRAIT)
        name = self.expect(TokenType.IDENT).value
        generics = self.parse_generics()
        self.expect(TokenType.LBRACE)
        items: list[TraitItem] = []
        while not self.check(TokenType.RBRACE):
            attrs = self.parse_attrs()
            is_async = False
            if self.check(TokenType.ASYNC):
                self.advance()
                is_async = True
            if self.check(TokenType.FN):
                fn = self.parse_fn(
                    False,
                    is_async,
                    False,
                    terminates=any(attr.name == "terminates" for attr in attrs),
                    attributes=attrs,
                )
                items.append(TraitItem(fn.line, fn.col, fn, None))
            elif self.check(TokenType.TYPE):
                t = self.expect(TokenType.TYPE)
                assoc = self.expect(TokenType.IDENT).value
                assoc_generics = self.parse_generics(retain_lifetimes=True)
                ty = None
                if self.eat(TokenType.EQ):
                    ty = self.parse_type()
                self.expect(TokenType.SEMI)
                items.append(TraitItem(t.line, t.col, None, ty, assoc, assoc_generics))
            else:
                self.error("expected trait item")
        self.expect(TokenType.RBRACE)
        return TraitDecl(tok.line, tok.col, name, items, generics, is_pub)

    # ---- use / mod / const / type alias ------------------------------------

    def parse_use(self, is_pub: bool = False) -> UseDecl:
        tok = self.expect(TokenType.USE)
        parts: list[str] = []
        while (
            not self.check(TokenType.SEMI)
            and not self.check(TokenType.AS)
            and not self.at_end()
        ):
            t = self.advance()
            parts.append(t.value)
        alias: str | None = None
        if self.eat(TokenType.AS):
            alias = self.expect(TokenType.IDENT).value
        self.expect(TokenType.SEMI)
        return UseDecl(tok.line, tok.col, "".join(parts), alias, is_pub)

    def parse_mod(self) -> ModDecl:
        tok = self.expect(TokenType.MOD)
        name = self.expect(TokenType.IDENT).value
        if self.eat(TokenType.SEMI):
            return ModDecl(tok.line, tok.col, name, None)
        self.expect(TokenType.LBRACE)
        items: list[Item] = []
        while not self.check(TokenType.RBRACE):
            items.append(self.parse_item())
        self.expect(TokenType.RBRACE)
        return ModDecl(tok.line, tok.col, name, items)

    def parse_const(self, is_static: bool, is_pub: bool) -> ConstDecl:
        tok = self.advance()  # CONST or STATIC
        is_mut = self.eat(TokenType.MUT)
        name = self.expect(TokenType.IDENT).value
        ty = None
        if self.eat(TokenType.COLON):
            ty = self.parse_type()
        self.expect(TokenType.EQ)
        value = self.parse_expr()
        self.expect(TokenType.SEMI)
        return ConstDecl(tok.line, tok.col, name, ty, value, is_static, is_pub, is_mut)

    def parse_type_alias(self, is_pub: bool) -> TypeAlias:
        tok = self.expect(TokenType.TYPE)
        name = self.expect(TokenType.IDENT).value
        generics = self.parse_generics(retain_lifetimes=True)
        self.expect(TokenType.EQ)
        ty = self.parse_type()
        self.expect(TokenType.SEMI)
        return TypeAlias(tok.line, tok.col, name, ty, generics, is_pub)

    def parse_import_item(self):
        """Parse ``import name;`` / ``import name.poly;`` without quotes."""
        from compiler.core.ast_nodes import ImportDecl

        tok = self.expect(TokenType.IDENT, "import")
        parts = [self.expect(TokenType.IDENT, "module name").value]
        while self.eat(TokenType.DOT):
            parts.append(self.expect(TokenType.IDENT, "module name").value)
        semi = self.expect(TokenType.SEMI)
        explicit_file = len(parts) > 1 and parts[-1] == "poly"
        if explicit_file and len(parts) != 2:
            self.error(
                "an explicit import must name one file, such as `import utils.poly;`"
            )
        if not explicit_file and len(parts) != 1:
            self.error(
                "dotted module paths are not supported yet; "
                "import one module name or a .poly file"
            )
        name = parts[0]
        end = semi.pos
        return ImportDecl(
            tok.line,
            tok.col,
            name,
            explicit_file,
            span=(tok.pos, end),
        )

    def parse_include_item(self):
        from compiler.core.ast_nodes import IncludeDecl

        tok = self.expect(TokenType.IDENT)
        self.eat(TokenType.BANG)
        self.expect(TokenType.LPAREN)
        path_tok = self.expect(TokenType.STRING, "include path string")
        self.expect(TokenType.RPAREN)
        self.expect(TokenType.SEMI)
        end = path_tok.pos + len(path_tok.value) + 2
        span = (tok.pos, end)
        return IncludeDecl(tok.line, tok.col, path_tok.value, span=span)

    # ---- types -------------------------------------------------------------

    def parse_type(self) -> Type:
        tok = self.peek()

        # &
        if self.check(TokenType.AMP):
            self.advance()
            lifetime = None
            if self.check(TokenType.LIFETIME):
                lifetime = self.advance().value
            mutable = bool(self.eat(TokenType.MUT))
            if lifetime is None and self.check(TokenType.LIFETIME):
                # Accept the older `&mut 'a T` spelling as well.
                lifetime = self.advance().value
            inner = self.parse_type()
            return TypeRef(tok.line, tok.col, inner, mutable, lifetime)

        # Higher-ranked trait bound: for<'a> Fn(&'a T) -> U
        if self.check(TokenType.FOR):
            self.advance()
            self.expect(TokenType.LT)
            lifetimes: list[str] = []
            while not self.check(TokenType.GT):
                lifetimes.append(self.expect(TokenType.LIFETIME).value)
                if not self.eat(TokenType.COMMA):
                    break
            self.expect(TokenType.GT)
            if not lifetimes:
                self.error("for<> needs at least one lifetime")
            inner = self.parse_type()
            return TypeHigherRanked(tok.line, tok.col, lifetimes, inner)

        # impl Trait
        if self.check(TokenType.IMPL):
            self.advance()
            bounds = [self.parse_type_name()]
            while self.eat(TokenType.PLUS):
                bounds.append(self.parse_type_name())
            self._reject_duplicate_bounds(bounds, "impl")
            return TypeImplTrait(tok.line, tok.col, bounds)

        # dyn Trait
        if self.check(TokenType.DYN):
            self.advance()
            bounds = [self.parse_type_name()]
            while self.eat(TokenType.PLUS):
                bounds.append(self.parse_type_name())
            self._reject_duplicate_bounds(bounds, "dyn")
            return TypeDynTrait(tok.line, tok.col, bounds)

        # ( ) or tuple
        if self.check(TokenType.LPAREN):
            self.advance()
            if self.check(TokenType.RPAREN):
                self.advance()
                return TypeUnit(tok.line, tok.col)
            elems = [self.parse_type()]
            while self.eat(TokenType.COMMA) and not self.check(TokenType.RPAREN):
                elems.append(self.parse_type())
            self.expect(TokenType.RPAREN)
            return TypeTuple(tok.line, tok.col, elems)

        # [ ] slice or array
        if self.check(TokenType.LBRACKET):
            self.advance()
            inner = self.parse_type()
            if self.eat(TokenType.SEMI):
                size = self.parse_expr()
                self.expect(TokenType.RBRACKET)
                return TypeArray(tok.line, tok.col, inner, size)
            self.expect(TokenType.RBRACKET)
            return TypeSlice(tok.line, tok.col, inner)

        # Vector<T, N> / Mask<N>
        if (
            self.check(TokenType.IDENT)
            and self.peek().value in ("Vector", "Mask")
            and self.peek(1).type == TokenType.LT
        ):
            return self.parse_lane_type()

        # fn pointer
        if self.check(TokenType.FN):
            self.advance()
            self.expect(TokenType.LPAREN)
            params: list[Type] = []
            while not self.check(TokenType.RPAREN):
                params.append(self.parse_type())
                if not self.eat(TokenType.COMMA):
                    break
            self.expect(TokenType.RPAREN)
            ret = None
            if self.eat(TokenType.ARROW):
                ret = self.parse_type()
            return TypeFn(tok.line, tok.col, params, ret)

        return self.parse_type_name()

    def parse_lane_count(self) -> Expr:
        """A lane count is a literal or a const name, never `a > b`."""
        return self.parse_prefix()

    def parse_lane_type(self) -> Type:
        """`Vector<T, N>` and `Mask<N>`: a lane count is a value, not a type.

        Generic arguments here are parsed as types everywhere else, and a lane
        count is an expression, so both spellings are recognised before
        `parse_type_name` would try to read `4` as a type name.
        """
        tok = self.advance()
        name = tok.value
        self.expect(TokenType.LT)
        if name == "Mask":
            size = self.parse_lane_count()
            self.expect(TokenType.GT)
            return TypeMask(tok.line, tok.col, size)
        elem = self.parse_type()
        self.expect(TokenType.COMMA)
        size = self.parse_lane_count()
        self.expect(TokenType.GT)
        return TypeVector(tok.line, tok.col, elem, size)

    def parse_type_name(self) -> TypeName:
        # `Self` is a keyword, and `Self::Item` names an associated type.
        if self.check(TokenType.SELF):
            tok = self.advance()
            name = "Self"
        else:
            tok = self.expect(TokenType.IDENT)
            name = tok.value
        while self.eat(TokenType.COLONCOLON):
            name += "::" + self.expect(TokenType.IDENT).value
        if "::" not in name:
            name = _CONTAINER_ALIASES.get(name, name)
        if name in {"Fn", "FnMut", "FnOnce"} and self.check(TokenType.LPAREN):
            self.advance()
            params: list[Type] = []
            while not self.check(TokenType.RPAREN):
                params.append(self.parse_type())
                if not self.eat(TokenType.COMMA):
                    break
            self.expect(TokenType.RPAREN)
            ret = None
            if self.eat(TokenType.ARROW):
                ret = self.parse_type()
            return TypeBoundFn(tok.line, tok.col, name, params, ret)
        # Unit of measure on a numeric primitive: `f64<m>`, `i64<ms>`,
        # `f64<m/s>` (R1-4). Only primitives take this form, so `Vec<i64>`
        # keeps the generic path below.
        if name in _UNIT_BASE_TYPES and self.check(TokenType.LT):
            self.advance()
            parts: list[str] = []
            while True:
                if not self.check(TokenType.IDENT):
                    self.error("expected a unit name")
                term = self.advance().value
                while self.eat(TokenType.COLONCOLON):
                    term += "::" + self.expect(TokenType.IDENT).value
                parts.append(term)
                if self.check(TokenType.SLASH) or self.check(TokenType.STAR):
                    parts.append(self.advance().value)
                    continue
                break
            self.expect(TokenType.GT)
            return TypeName(tok.line, tok.col, name, [], unit="".join(parts))
        args: list[Type] = []
        if self.check(TokenType.LT):
            self.advance()
            while not self.check(TokenType.GT):
                # A lifetime argument (`Self::Item<'a>`, `Foo<'a, T>`) is not a
                # type, but it occupies the same slot. Keeping it as a `TypeName`
                # whose name is the lifetime lets the arity check count it
                # without a new node that every pass would have to learn.
                if self.check(TokenType.LIFETIME):
                    life = self.advance()
                    args.append(TypeName(life.line, life.col, life.value, []))
                else:
                    args.append(self.parse_type())
                if not self.eat(TokenType.COMMA):
                    break
            self.expect(TokenType.GT)
        return TypeName(tok.line, tok.col, name, args)

    # ---- patterns ----------------------------------------------------------

    def parse_pattern(self) -> Pattern:
        tok = self.peek()
        alternatives = [self.parse_pattern_atom()]
        while self.eat(TokenType.PIPE):
            alternatives.append(self.parse_pattern_atom())
        if len(alternatives) == 1:
            return alternatives[0]
        return PatOr(tok.line, tok.col, alternatives)

    def parse_pattern_atom(self) -> Pattern:
        tok = self.peek()

        if self.check(TokenType.DOTDOT):
            self.advance()
            rest = PatRest(tok.line, tok.col)
            # `..rest` binds the tail instead of discarding it. The backends
            # already read `PatBinding(inner=PatRest)`; every `..` used to be a
            # bare rest, so the name was never consumed and `[a, ..rest]` was a
            # parse error.
            if self.check(TokenType.IDENT):
                name = self.advance().value
                return PatBinding(tok.line, tok.col, name, rest)
            return rest

        if self.check(TokenType.DOTDOTEQ):
            inclusive = self.advance().type == TokenType.DOTDOTEQ
            end = None if self._pattern_ends_here() else self.parse_prefix()
            return PatRange(tok.line, tok.col, None, end, inclusive)

        if self.check(TokenType.UNDERSCORE):
            self.advance()
            return PatWildcard(tok.line, tok.col)

        if self.check(TokenType.CONST):
            self.advance()
            path = self._parse_pattern_path()
            return PatConst(tok.line, tok.col, path)

        # `self` is a keyword token but valid as a pattern (method receiver).
        if self.check(TokenType.SELF):
            self.advance()
            return PatIdent(tok.line, tok.col, "self", False)

        if self.check(TokenType.MUT) or self.check(TokenType.IDENT):
            mutable = bool(self.eat(TokenType.MUT))
            if self.check(TokenType.IDENT):
                name_tok = self.advance()
                name = name_tok.value
                while self.eat(TokenType.COLONCOLON):
                    name += "::" + self.expect(TokenType.IDENT).value
                if name_tok.value == "box" and "::" not in name:
                    return PatBox(
                        tok.line,
                        tok.col,
                        self.parse_pattern_atom(),
                    )
                if self.check(TokenType.AT):
                    self.advance()
                    inner = self.parse_pattern()
                    return PatBinding(tok.line, tok.col, name, inner)
                if self.eat(TokenType.BANG):
                    open_type = self.peek().type
                    delimiters = {
                        TokenType.LPAREN: TokenType.RPAREN,
                        TokenType.LBRACE: TokenType.RBRACE,
                        TokenType.LBRACKET: TokenType.RBRACKET,
                    }
                    closing = delimiters.get(open_type)
                    if closing is None:
                        self.error("expected delimiter after pattern macro '!'", tok)
                    delimiter = {
                        TokenType.LPAREN: "()",
                        TokenType.LBRACE: "{}",
                        TokenType.LBRACKET: "[]",
                    }[open_type]
                    self.advance()
                    token_parts: list[str] = []
                    opening_types = {
                        TokenType.LPAREN: TokenType.RPAREN,
                        TokenType.LBRACE: TokenType.RBRACE,
                        TokenType.LBRACKET: TokenType.RBRACKET,
                    }
                    closing_stack = [closing]
                    while closing_stack and not self.at_end():
                        current = self.advance()
                        if current.type in opening_types:
                            closing_stack.append(opening_types[current.type])
                        elif current.type == closing_stack[-1]:
                            closing_stack.pop()
                            if not closing_stack:
                                break
                        token_parts.append(current.value)
                    if closing_stack:
                        self.error("unterminated pattern macro invocation", tok)
                    return PatMacro(
                        tok.line,
                        tok.col,
                        name,
                        "".join(token_parts),
                        delimiter,
                    )
                if self.check(TokenType.LBRACE):
                    self.advance()
                    fields: list[tuple[str, Pattern]] = []
                    rest = False
                    while not self.check(TokenType.RBRACE):
                        if self.eat(TokenType.DOTDOT):
                            if rest:
                                self.error(
                                    "struct pattern may contain only one rest",
                                )
                            rest = True
                            self.eat(TokenType.COMMA)
                            if self.check(TokenType.DOTDOT):
                                self.error(
                                    "struct pattern may contain only one rest",
                                )
                            break
                        field_tok = self.expect(TokenType.IDENT)
                        if self.eat(TokenType.COLON):
                            field_pattern = self.parse_pattern()
                        else:
                            field_pattern = PatIdent(
                                field_tok.line,
                                field_tok.col,
                                field_tok.value,
                            )
                        fields.append((field_tok.value, field_pattern))
                        if not self.eat(TokenType.COMMA):
                            break
                    self.expect(TokenType.RBRACE)
                    return PatStruct(tok.line, tok.col, name, fields, rest)
                if self.check(TokenType.LPAREN):
                    self.advance()
                    args: list[Pattern] = []
                    while not self.check(TokenType.RPAREN):
                        args.append(self.parse_pattern())
                        if not self.eat(TokenType.COMMA):
                            break
                    self.expect(TokenType.RPAREN)
                    return PatEnum(tok.line, tok.col, name, args)
                if name == "box":
                    return PatBox(
                        tok.line,
                        tok.col,
                        self.parse_pattern_atom(),
                    )
                if "::" in name or name[0].isupper():
                    return PatPath(tok.line, tok.col, name)
                return PatIdent(tok.line, tok.col, name, mutable)

        if (
            self.check(TokenType.NUMBER)
            or self.check(TokenType.STRING)
            or self.check(TokenType.CHAR)
            or self.check(TokenType.TRUE)
            or self.check(TokenType.FALSE)
            or self.check(TokenType.MINUS)
        ):
            start = self.parse_prefix()
            if self.check(TokenType.DOTDOT) or self.check(TokenType.DOTDOTEQ):
                dot = self.advance()
                inclusive = dot.type == TokenType.DOTDOTEQ
                if (
                    not inclusive
                    and self.check(TokenType.LT)
                    and self.tokens[self.i].pos == dot.pos + 2
                ):
                    self.advance()
                end = None if self._pattern_ends_here() else self.parse_prefix()
                return PatRange(tok.line, tok.col, start, end, inclusive)
            return PatLiteral(tok.line, tok.col, start)

        if self.check(TokenType.LPAREN):
            self.advance()
            if self.check(TokenType.RPAREN):
                self.advance()
                return PatTuple(tok.line, tok.col, [])
            elems: list[Pattern] = []
            elems.append(self.parse_pattern())
            has_comma = bool(self.eat(TokenType.COMMA))
            while has_comma and not self.check(TokenType.RPAREN):
                elems.append(self.parse_pattern())
                has_comma = bool(self.eat(TokenType.COMMA))
            self.expect(TokenType.RPAREN)
            if len(elems) == 1 and not has_comma:
                return elems[0]
            return PatTuple(tok.line, tok.col, elems)

        if self.check(TokenType.AMP):
            self.advance()
            if self.check(TokenType.LIFETIME):
                # `&'a self` / `&'a x`: a parameter may name the lifetime of the
                # reference it binds. The pattern does not need the name; the
                # type side already carries it for the signature.
                self.advance()
            mutable = bool(self.eat(TokenType.MUT))
            inner = self.parse_pattern()
            return PatRef(tok.line, tok.col, inner, mutable)

        if self.check(TokenType.LBRACKET):
            self.advance()
            elems: list[Pattern] = []
            rest_count = 0
            while not self.check(TokenType.RBRACKET):
                elem = self.parse_pattern()
                if isinstance(elem, PatRest) or (
                    isinstance(elem, PatBinding) and isinstance(elem.inner, PatRest)
                ):
                    rest_count += 1
                    if rest_count > 1:
                        raise ParseError(
                            "slice pattern may contain only one rest pattern",
                            elem.line,
                            elem.col,
                        )
                elems.append(elem)
                if not self.eat(TokenType.COMMA):
                    break
            self.expect(TokenType.RBRACKET)
            return PatSlice(tok.line, tok.col, elems)

        if isinstance(tok.value, str) and tok.value in KEYWORDS:
            raise ParseError(
                f"`{tok.value}` is a reserved word and cannot name a binding",
                tok.line,
                tok.col,
            )
        self.error(f"expected pattern, got {tok.type.name}")
        raise AssertionError("unreachable")

    def _parse_pattern_path(self) -> str:
        path = self.expect(TokenType.IDENT, "constant path").value
        while self.eat(TokenType.COLONCOLON):
            path += "::" + self.expect(TokenType.IDENT, "path segment").value
        return path

    def _pattern_ends_here(self) -> bool:
        return self.peek().type in {
            TokenType.COMMA,
            TokenType.FATARROW,
            TokenType.RPAREN,
            TokenType.RBRACKET,
            TokenType.RBRACE,
            TokenType.PIPE,
            TokenType.IF,
            TokenType.EOF,
        }

    # ---- statements --------------------------------------------------------

    def parse_catch(self) -> CatchBlock:
        """`catch { body } handle name: T { handler }`."""
        tok = self.expect(TokenType.CATCH)
        body = self.parse_block()
        self.expect(TokenType.HANDLE)
        name = self.expect(TokenType.IDENT).value
        self.expect(TokenType.COLON)
        ty = self.parse_type()
        handler = self.parse_block()
        return CatchBlock(tok.line, tok.col, body, name, ty, handler)

    def parse_block(self) -> Block:
        tok = self.expect(TokenType.LBRACE)
        stmts: list[Stmt] = []
        tail: Expr | None = None
        while not self.check(TokenType.RBRACE) and not self.at_end():
            if self.peek().type in {
                TokenType.FN,
                TokenType.STRUCT,
                TokenType.ENUM,
                TokenType.IMPL,
                TokenType.TRAIT,
                TokenType.USE,
                TokenType.MOD,
                TokenType.CONST,
                TokenType.STATIC,
                TokenType.TYPE,
                TokenType.PUB,
                TokenType.HASH,
            }:
                item = self.parse_item()
                stmts.append(ItemStmt(item.line, item.col, item))
                continue

            if self.check(TokenType.LET):
                stmts.append(self.parse_let())
                continue

            if self.check_soft("guard"):
                guard_stmt = self.parse_guard()
                self.eat(TokenType.SEMI)
                stmts.append(guard_stmt)
                continue

            if self.check(TokenType.ERRDEFER):
                stmts.append(self.parse_errdefer())
                continue

            if self.check(TokenType.DEFER):
                stmts.append(self.parse_defer())
                continue

            if self.check(TokenType.CATCH):
                stmts.append(self.parse_catch())
                continue

            e = self.parse_expr()
            if (
                self.eat(TokenType.SEMI)
                or isinstance(e, IfLet)
                and not self._iflet_has_tail(e)
            ):
                stmts.append(ExprStmt(e.line, e.col, e))
            elif (
                self.check(TokenType.RBRACE)
                and not isinstance(e, (For, While, Loop))
                # `return`, `break` and `continue` never produce a value, so
                # `{ return x }` is a statement body and not a tail expression.
                and not isinstance(e, (Return, Break, Continue, Raise))
                and not isinstance(e, WhileLet)
                and not self._ifexpr_has_stmts(e)
            ):
                tail = e
                break
            else:
                stmts.append(ExprStmt(e.line, e.col, e))
        self.expect(TokenType.RBRACE)
        return Block(tok.line, tok.col, stmts, tail)

    def _iflet_has_tail(self, e) -> bool:
        if not isinstance(e, IfLet):
            return False
        if e.then_block.tail is not None:
            return True
        return bool(isinstance(e.else_branch, Block) and e.else_branch.tail is not None)

    def _ifexpr_has_stmts(self, e) -> bool:
        if not isinstance(e, IfExpr):
            return False
        if e.then_block.stmts:
            return True
        if e.else_branch is not None:
            if isinstance(e.else_branch, Block) and e.else_branch.stmts:
                return True
            if isinstance(e.else_branch, IfExpr) and self._ifexpr_has_stmts(
                e.else_branch
            ):
                return True
        return False

    def parse_guard(self) -> Stmt:
        """`guard let PAT = EXPR else BLOCK` / `guard COND else BLOCK` (R1-1).

        The `else` block must leave the enclosing scope; the check that it
        does lives in the front-end divergence helper so both backends agree.
        """
        tok = self.advance()
        if self.eat(TokenType.LET):
            pattern = self.parse_pattern()
            self.expect(TokenType.EQ)
            self._no_struct_literal += 1
            try:
                value = self.parse_expr()
            finally:
                self._no_struct_literal -= 1
            self.expect(TokenType.ELSE)
            else_block = self.parse_block()
            return GuardLet(
                tok.line,
                tok.col,
                pattern,
                value,
                else_block,
                span=(tok.pos, tok.pos + 5),
            )
        self._no_struct_literal += 1
        try:
            cond = self.parse_expr()
        finally:
            self._no_struct_literal -= 1
        self.expect(TokenType.ELSE)
        else_block = self.parse_block()
        return GuardCond(
            tok.line, tok.col, cond, else_block, span=(tok.pos, tok.pos + 5)
        )

    def parse_errdefer(self) -> ErrDeferStmt:
        tok = self.expect(TokenType.ERRDEFER)
        if self.check(TokenType.LBRACE):
            body: Block | Expr = self.parse_block()
        else:
            body = self.parse_expr()
            self.expect(TokenType.SEMI)
        return ErrDeferStmt(tok.line, tok.col, body)

    def parse_defer(self) -> DeferStmt:
        tok = self.expect(TokenType.DEFER)
        if self.check(TokenType.LBRACE):
            body: Block | Expr = self.parse_block()
        else:
            body = self.parse_expr()
            self.expect(TokenType.SEMI)
        return DeferStmt(tok.line, tok.col, body)

    def _take_control_label(self) -> str | None:
        """Consume an optional ``'label`` control-flow label."""
        if not self.check(TokenType.LIFETIME):
            return None
        return self.advance().value.lstrip("'")

    def parse_let(self) -> LetStmt:
        tok = self.expect(TokenType.LET)
        # `let!` is `let` with a `!` written against it. Adjacency is required
        # so `let x = a ! b` (whatever that means elsewhere) cannot be read as
        # a scope binding, the same rule the unit suffix uses.
        bang = self.check(TokenType.BANG) and self.peek().pos == tok.pos + len(
            tok.value
        )
        if bang:
            self.advance()
        mutable = bool(self.eat(TokenType.MUT))
        pattern = self.parse_pattern()
        ty = None
        if self.eat(TokenType.COLON):
            ty = self.parse_type()
        value = None
        if self.eat(TokenType.EQ):
            value = self.parse_expr()
        else_branch = None
        if value is not None and self.eat(TokenType.ELSE):
            else_branch = self.parse_block()
        self.expect(TokenType.SEMI)
        if bang and self._scope_depth == 0:
            raise ParseError(
                "`let!` is only valid inside a `result` or `option` scope",
                tok.line,
                tok.col,
            )
        return LetStmt(
            tok.line,
            tok.col,
            pattern,
            ty,
            value,
            mutable,
            else_branch,
            bang,
        )

    # ---- expressions (Pratt) ----------------------------------------------

    def _parse_format_string(self, tok: Token) -> Expr:
        """Turn `f"hi {name}, {n}"` into `"hi " + _fmt(name) + ", " + _fmt(n)`.

        Each hole is source text, so it is lexed and parsed as a normal
        expression and the result is an ordinary string concatenation that
        every backend already lowers.
        """
        text = tok.value
        parts: list[tuple[str, str]] = []
        buf: list[str] = []
        index = 0
        while index < len(text):
            ch = text[index]
            if ch == "{":
                if index + 1 < len(text) and text[index + 1] == "{":
                    buf.append("{")
                    index += 2
                    continue
                depth = 1
                cursor = index + 1
                in_string = False
                while cursor < len(text):
                    ch2 = text[cursor]
                    if in_string:
                        if ch2 == "\\":
                            cursor += 2
                            continue
                        if ch2 == '"':
                            in_string = False
                    elif ch2 == '"':
                        in_string = True
                    elif ch2 == "{":
                        depth += 1
                    elif ch2 == "}":
                        depth -= 1
                        if depth == 0:
                            break
                    cursor += 1
                if depth != 0:
                    self.error("unterminated `{` in format string", tok)
                source = text[index + 1 : cursor]
                if not source.strip():
                    self.error("empty `{}` in format string", tok)
                if buf:
                    parts.append(("lit", "".join(buf)))
                    buf = []
                parts.append(("expr", source))
                index = cursor + 1
                continue
            if ch == "}" and index + 1 < len(text) and text[index + 1] == "}":
                buf.append("}")
                index += 2
                continue
            buf.append(ch)
            index += 1
        if buf:
            parts.append(("lit", "".join(buf)))

        result: Expr | None = None
        for kind, value in parts:
            piece: Expr = (
                LitStr(tok.line, tok.col, value)
                if kind == "lit"
                else self._parse_hole(value, tok)
            )
            if result is None:
                result = piece
            else:
                result = Binary(tok.line, tok.col, "+", result, piece)
        if result is None:
            result = LitStr(tok.line, tok.col, "")
        return result

    def _parse_hole(self, source: str, tok: Token) -> Expr:
        """Parse one hole's source as an expression, and wrap it for printing."""
        inner = Parser(lex_source(source))
        if not inner.tokens:
            self.error("empty `{}` in format string", tok)
        try:
            expr = inner.parse_expr()
        except ParseError as exc:
            self.error(f"in format string hole: {exc.msg}", tok)
        while (
            inner.i < len(inner.tokens) and inner.tokens[inner.i].type == TokenType.EOF
        ):
            inner.i += 1
        if inner.i < len(inner.tokens):
            self.error("trailing tokens in format string hole", tok)
        return Call(tok.line, tok.col, Ident(tok.line, tok.col, "_fmt"), [expr])

    def parse_expr(self, min_prec: int = 0) -> Expr:
        left = self.parse_prefix()

        while True:
            tok = self.peek()

            # Statement-only nodes (For/While/Loop) cannot be a binary operand.
            if isinstance(left, (For, While, WhileLet, Loop)) and tok.type not in (
                TokenType.SEMI,
                TokenType.RBRACE,
            ):
                break

            # A block-form statement without an `else` branch cannot be a
            # postfix target: `if c { return x; } (a - 1) / 2` must parse as a
            # statement followed by an expression, not as a call on the `if`.
            if (
                isinstance(left, (IfExpr, IfLet))
                and left.else_branch is None
                and tok.type
                in (
                    TokenType.LPAREN,
                    TokenType.DOT,
                    TokenType.LBRACKET,
                    TokenType.QUESTION,
                )
            ):
                break

            # Assignment (right-associative, lowest precedence)
            if (
                tok.type
                in (
                    TokenType.EQ,
                    TokenType.PLUSEQ,
                    TokenType.MINUSEQ,
                    TokenType.STAREQ,
                    TokenType.SLASHEQ,
                    TokenType.PLUS_PIPE_EQ,
                    TokenType.MINUS_PIPE_EQ,
                    TokenType.STAR_PIPE_EQ,
                )
                and min_prec <= ASSIGN_PREC
            ):
                op = tok.value
                self.advance()
                right = self.parse_expr(ASSIGN_PREC)
                if tok.type == TokenType.EQ:
                    left = Assign(tok.line, tok.col, left, right)
                else:
                    left = CompoundAssign(tok.line, tok.col, op, left, right)
                continue

            # Cast
            if tok.type == TokenType.AS and min_prec <= CAST_PREC:
                self.advance()
                ty = self.parse_type()
                node = Cast(tok.line, tok.col, left, ty)
                start = left.span[0] if getattr(left, "span", None) else tok.pos
                end_tok = self.tokens[self.i - 1] if self.i > 0 else tok
                end = end_tok.pos + len(end_tok.value)
                node.span = (start, end)
                left = node
                continue

            # Range
            if tok.type in (TokenType.DOTDOT, TokenType.DOTDOTEQ) and min_prec <= 1:
                self.advance()
                inclusive = tok.type == TokenType.DOTDOTEQ
                # `a..<b` is the half-open range: the lexer produces DOTDOT
                # followed by LT, and only the adjacent spelling counts, so a
                # later comparison is never mistaken for a range end.
                if (
                    not inclusive
                    and self.check(TokenType.LT)
                    and self.tokens[self.i].pos == tok.pos + 2
                ):
                    self.advance()
                end = None
                if not self._at_expr_end():
                    end = self.parse_expr(2)
                left = Range(tok.line, tok.col, left, end, inclusive)
                continue

            # Postfix: call
            if tok.type == TokenType.LPAREN:
                self.advance()
                args: list[Expr] = []
                arg_names: list[str | None] = []
                while not self.check(TokenType.RPAREN):
                    if (
                        self.check(TokenType.IDENT)
                        and self.tokens[self.i + 1].type == TokenType.EQ
                    ):
                        name = self.advance().value
                        self.advance()
                        args.append(self.parse_expr())
                        arg_names.append(name)
                    else:
                        if arg_names and arg_names[-1] is not None:
                            raise ParseError(
                                "a positional argument cannot follow a named one",
                                tok.line,
                                tok.col,
                            )
                        args.append(self.parse_expr())
                        arg_names.append(None)
                    if not self.eat(TokenType.COMMA):
                        break
                self.expect(TokenType.RPAREN)
                left = Call(tok.line, tok.col, left, args, arg_names)
                left = self._maybe_trailing_block(left)
                continue

            # Postfix: field / method
            if tok.type == TokenType.DOT:
                self.advance()
                if self.check(TokenType.NUMBER):
                    # Tuple field access: `pair.0` is a Field with a numeric
                    # name, so it keeps the same AST shape as a named field.
                    # A nested access such as `pair.0.1` arrives as one float
                    # token (`0.1`), so it is split back into its components.
                    index = self.advance()
                    for part in str(index.value).split("."):
                        if part:
                            left = Field(tok.line, tok.col, left, part)
                    continue
                # `expr.await` is a postfix operator, so `work().await` binds
                # the await to the call result. Without this branch `await`
                # (a keyword token, not an IDENT) was a parse error and the
                # only working form was the prefix `await expr`.
                if self.check(TokenType.AWAIT):
                    self.advance()
                    left = Await(tok.line, tok.col, left)
                    continue
                if self.check(TokenType.IDENT):
                    m = self.advance()
                elif _is_word_like(self.tokens[self.i]):
                    # A keyword such as `union`, `type` or `move` is still a
                    # legal member name after `.`: the position decides, so
                    # `set.union(other)` must not be a parse error just because
                    # `union` is also how a tagged union is declared.
                    m = self.advance()
                else:
                    self.error("expected field or method name after '.'")
                generic_args: list[Type] = []
                if self.eat(TokenType.COLONCOLON):
                    self.expect(TokenType.LT)
                    while not self.check(TokenType.GT):
                        generic_args.append(self.parse_type())
                        if not self.eat(TokenType.COMMA):
                            break
                    self.expect(TokenType.GT)
                if self.check(TokenType.LPAREN):
                    self.advance()
                    args: list[Expr] = []
                    while not self.check(TokenType.RPAREN):
                        args.append(self.parse_expr())
                        if not self.eat(TokenType.COMMA):
                            break
                    self.expect(TokenType.RPAREN)
                    left = MethodCall(
                        tok.line,
                        tok.col,
                        left,
                        m.value,
                        args,
                        generic_args,
                    )
                    left = self._maybe_trailing_block(left)
                else:
                    field_expr = Field(tok.line, tok.col, left, m.value)
                    if self.check(TokenType.LBRACE) and not self._no_struct_literal:
                        # `list.map { ... }`: a method name without parentheses
                        # plus a trailing block is the same call as `map(...)`.
                        left = MethodCall(
                            tok.line,
                            tok.col,
                            field_expr.receiver,
                            m.value,
                            [self._parse_trailing_closure()],
                            [],
                        )
                    else:
                        left = field_expr
                continue

            # Postfix: index
            if tok.type == TokenType.LBRACKET:
                self.advance()
                idx = self.parse_expr()
                self.expect(TokenType.RBRACKET)
                left = Index(tok.line, tok.col, left, idx)
                continue

            # Postfix: try (?)
            if tok.type == TokenType.QUESTION:
                # Inside a scope `?` is not the function's early return: the
                # desugaring below turns `let x = e?;` into the same bang-let
                # `let! x = e;` already means, and refuses any other placement.
                self.advance()
                left = Try(tok.line, tok.col, left)
                continue

            # Postfix: optional chain `?.field` / `?.method(..)` / `?[index]`
            if tok.type == TokenType.QUESTIONDOT:
                self.advance()
                if self.check(TokenType.IDENT) or _is_word_like(self.peek()):
                    member = self.advance().value
                else:
                    self.error("expected a field name after '?.'")
                # `a?.m()` is a method *step*: the call belongs to the chain, so
                # a `None` base skips it instead of calling the chain's result.
                # The parenthesis and the brace are read here rather than left
                # to the generic postfix call, which would wrap the chain in a
                # `Call` and ask the `Option` itself to be callable.
                if self.check(TokenType.LPAREN):
                    self.advance()
                    call_args: list[Expr] = []
                    while not self.check(TokenType.RPAREN):
                        call_args.append(self.parse_expr())
                        if not self.eat(TokenType.COMMA):
                            break
                    self.expect(TokenType.RPAREN)
                    step: tuple[str, object] = ("call", (member, call_args))
                elif self.check(TokenType.LBRACE) and not self._no_struct_literal:
                    # `a?.m { .. }`: the same trailing-block convention as
                    # `xs.map { .. }`, where a bare member name plus a block is
                    # a call with the block as its last argument.
                    step = ("call", (member, [self._parse_trailing_closure()]))
                else:
                    step = ("field", member)
                if isinstance(left, OptChain):
                    left.steps.append(step)
                else:
                    left = OptChain(tok.line, tok.col, left, [step])
                continue

            if tok.type == TokenType.QUESTIONBRACKET:
                self.advance()
                index = self.parse_expr()
                self.expect(TokenType.RBRACKET)
                index_step: tuple[str, object] = ("index", index)
                if isinstance(left, OptChain):
                    left.steps.append(index_step)
                else:
                    left = OptChain(tok.line, tok.col, left, [index_step])
                continue

            # Postfix: record update `expr with { field: value, .. }` (R1-3)
            if (
                tok.type == TokenType.IDENT
                and tok.value == "with"
                and self._with_update_ahead()
            ):
                self.advance()
                self.expect(TokenType.LBRACE)
                changes: list[tuple[str, Expr]] = []
                while not self.check(TokenType.RBRACE):
                    field_name = self.expect(TokenType.IDENT).value
                    self.expect(TokenType.COLON)
                    changes.append((field_name, self.parse_expr()))
                    if not self.eat(TokenType.COMMA):
                        break
                self.expect(TokenType.RBRACE)
                left = StructUpdate(tok.line, tok.col, left, changes)
                continue

            # `if let A = x && let B = y`: the `&&` introduces the next
            # binding, not a boolean operand.
            if (
                self._stop_before_let_chain
                and tok.type == TokenType.ANDAND
                and self.peek(1).type == TokenType.LET
            ):
                break

            # Infix
            prec = INFIX_PREC.get(tok.type)
            if prec is None or prec < min_prec:
                break
            op_tok = self.advance()
            right = self.parse_expr(prec + 1)
            op = self._infix_op(op_tok.type)
            node = Binary(op_tok.line, op_tok.col, op, left, right)
            start = left.span[0] if getattr(left, "span", None) else op_tok.pos
            end_tok = self.tokens[self.i - 1] if self.i > 0 else op_tok
            end = (
                right.span[1]
                if getattr(right, "span", None)
                else (end_tok.pos + len(end_tok.value))
            )
            node.span = (start, end)
            left = node

        return left

    def _infix_op(self, ttype: TokenType) -> str:
        return {
            TokenType.PLUS: "+",
            TokenType.MINUS: "-",
            TokenType.STAR: "*",
            TokenType.SLASH: "/",
            TokenType.PERCENT: "%",
            TokenType.EQEQ: "==",
            TokenType.NEQ: "!=",
            TokenType.LT: "<",
            TokenType.GT: ">",
            TokenType.LE: "<=",
            TokenType.GE: ">=",
            TokenType.ANDAND: "&&",
            TokenType.OROR: "||",
            TokenType.AMP: "&",
            TokenType.CARET: "^",
            TokenType.PIPE: "|",
            TokenType.PLUS_PIPE: "+|",
            TokenType.MINUS_PIPE: "-|",
            TokenType.STAR_PIPE: "*|",
        }[ttype]

    def _at_expr_end(self) -> bool:
        return self.peek().type in {
            TokenType.SEMI,
            TokenType.RPAREN,
            TokenType.RBRACKET,
            TokenType.RBRACE,
            TokenType.COMMA,
            TokenType.EOF,
        }

    # ---- prefix ------------------------------------------------------------

    def _parse_bracket_items(self, tok: Token) -> ArrayExpr | RepeatArray:
        """Parse the inside of ``[...]`` (also used by ``vec![...]``).

        Returns the same AST nodes as an array literal so both backends share
        one lowering path for element lists and repeat expressions.
        """
        self.advance()  # '['
        if self.check(TokenType.RBRACKET):
            self.advance()
            return ArrayExpr(tok.line, tok.col, [])
        first = self.parse_expr()
        if self.check(TokenType.FOR):
            clauses = self._parse_comprehension_clauses()
            self.expect(TokenType.RBRACKET)
            return self._desugar_comprehension(tok, first, clauses)
        if self.eat(TokenType.SEMI):
            count = self.parse_expr()
            self.expect(TokenType.RBRACKET)
            return RepeatArray(tok.line, tok.col, first, count)
        elems = [first]
        while self.eat(TokenType.COMMA):
            if self.check(TokenType.RBRACKET):
                break
            elems.append(self.parse_expr())
        self.expect(TokenType.RBRACKET)
        return ArrayExpr(tok.line, tok.col, elems)

    def _parse_comprehension_clauses(self) -> list[tuple[str, Pattern | None, Expr]]:
        """Read `for PAT in EXPR` and trailing `if EXPR` clauses."""
        clauses: list[tuple[str, Pattern | None, Expr]] = []
        while self.eat(TokenType.FOR):
            pattern = self.parse_pattern()
            self.expect(TokenType.IN)
            iterable = self.parse_expr()
            clauses.append(("for", pattern, iterable))
            while self.eat(TokenType.IF):
                clauses.append(("if", None, self.parse_expr()))
        return clauses

    def _dict_comprehension_ahead(self) -> bool:
        """True when the `{` at the cursor is `{key => value for ...}`.

        A `=>` at depth one (directly inside this brace) cannot occur in an
        ordinary block: match arms sit one level deeper in their own braces.
        """
        depth = 0
        j = self.i
        while j < len(self.tokens):
            token = self.tokens[j]
            if token.type in (TokenType.LBRACE, TokenType.LPAREN, TokenType.LBRACKET):
                depth += 1
            elif token.type in (
                TokenType.RBRACE,
                TokenType.RPAREN,
                TokenType.RBRACKET,
            ):
                depth -= 1
                if depth == 0:
                    return False
            elif token.type == TokenType.FATARROW and depth == 1:
                return True
            j += 1
        return False

    def _parse_dict_comprehension(self, tok: Token) -> Expr:
        """Parse `{key => value for ...}` and lower it onto `dict_from_pairs`."""
        self.advance()  # '{'
        key = self.parse_expr()
        self.expect(TokenType.FATARROW)
        value = self.parse_expr()
        if not self.check(TokenType.FOR):
            self.error("expected `for` in a dictionary comprehension")
        clauses = self._parse_comprehension_clauses()
        self.expect(TokenType.RBRACE)
        # A bare variable used as the key would be moved into the tuple before
        # the value expression can read it, so keep the key by cloning it.
        if isinstance(key, Ident):
            key = MethodCall(key.line, key.col, key, "clone", [])
        pair = TupleExpr(tok.line, tok.col, [key, value])
        items = self._desugar_comprehension(tok, pair, clauses)
        return Call(
            tok.line, tok.col, Ident(tok.line, tok.col, "dict_from_pairs"), [items]
        )

    def _desugar_comprehension(
        self,
        tok: Token,
        head: Expr,
        clauses: list[tuple[str, Pattern | None, Expr]],
    ) -> Expr:
        """Lower `[head for pat in source if cond ...]` onto iterator adapters.

        The expression becomes `source.filter(..).map(..)`; a nested `for`
        becomes `map(..).flatten()`, which the Vec adapters already lower. This
        keeps one AST shape and lets every backend that supports those adapters
        run it.
        """
        line, col = tok.line, tok.col

        def pipeline(index: int, pattern: Pattern, source: Expr) -> Expr:
            while index < len(clauses) and clauses[index][0] == "if":
                cond = clauses[index][2]
                source = MethodCall(
                    line,
                    col,
                    source,
                    "filter",
                    [Closure(line, col, [(pattern, None)], cond)],
                )
                index += 1
            if index == len(clauses):
                return MethodCall(
                    line,
                    col,
                    source,
                    "map",
                    [Closure(line, col, [(pattern, None)], head)],
                )
            inner_pattern = clauses[index][1]
            assert inner_pattern is not None
            inner = pipeline(index + 1, inner_pattern, clauses[index][2])
            nested = MethodCall(
                line,
                col,
                source,
                "map",
                [Closure(line, col, [(pattern, None)], inner)],
            )
            return MethodCall(line, col, nested, "flatten", [])

        first_pattern = clauses[0][1]
        assert first_pattern is not None
        return pipeline(1, first_pattern, clauses[0][2])

    def parse_prefix(self) -> Expr:
        tok = self.peek()

        # Unary - and !
        if tok.type in (TokenType.MINUS, TokenType.BANG):
            self.advance()
            operand = self.parse_expr(PREFIX_PREC)
            return Unary(tok.line, tok.col, tok.value, operand)

        # Deref
        if tok.type == TokenType.STAR:
            self.advance()
            operand = self.parse_expr(PREFIX_PREC)
            return Unary(tok.line, tok.col, "*", operand)

        # Reference
        if tok.type == TokenType.AMP:
            self.advance()
            mutable = bool(self.eat(TokenType.MUT))
            operand = self.parse_expr(PREFIX_PREC)
            return Unary(
                tok.line, tok.col, "&mut" if mutable else "&", operand, mutable
            )

        # Method reference `&.name` (R1-2): a one-argument callable.
        if tok.type == TokenType.AMP_DOT:
            self.advance()
            name = self.expect(TokenType.IDENT).value
            # `&.m` is a method reference; it lowers to the same closure the
            # surface spells out: `{ |_r| _r.m() }`. Keeping one node for both
            # means every backend that already lowers closures gets `&.m` free.
            receiver_pattern = PatIdent(tok.line, tok.col, "_method_ref")
            body = MethodCall(
                tok.line,
                tok.col,
                Ident(tok.line, tok.col, "_method_ref"),
                name,
                [],
                [],
            )
            return Closure(
                tok.line,
                tok.col,
                [(receiver_pattern, None)],
                body,
                span=(tok.pos, tok.pos + len(name) + 2),
            )

        # yield suspends a generator frame
        if tok.type == TokenType.YIELD:
            self.advance()
            if self.peek().type == TokenType.IDENT and self.peek().value == "from":
                self.advance()
                inner = self.parse_expr()
                inner_span = getattr(inner, "span", None)
                return YieldFrom(
                    tok.line,
                    tok.col,
                    inner,
                    span=(
                        tok.pos,
                        inner_span[1] if inner_span else tok.pos + len(tok.value),
                    ),
                )
            value = None if self._at_expr_end() else self.parse_expr()
            end = (
                value.span[1]
                if value is not None and getattr(value, "span", None)
                else tok.pos + len(tok.value)
            )
            return Yield(tok.line, tok.col, value, span=(tok.pos, end))

        # return / break / continue
        if tok.type == TokenType.RETURN:
            self.advance()
            bang = self.check(TokenType.BANG) and self.peek().pos == tok.pos + len(
                tok.value
            )
            if bang:
                self.advance()
            if bang and self._scope_depth == 0:
                raise ParseError(
                    "`return!` is only valid inside a `result` or `option` scope",
                    tok.line,
                    tok.col,
                )
            label_name = None
            label_id = None
            if not bang and self.check(TokenType.LIFETIME):
                label_tok = self.advance()
                label_name = label_tok.value.lstrip("'")
                binding = next(
                    (
                        entry
                        for entry in reversed(self._block_labels)
                        if entry[0] == label_name
                    ),
                    None,
                )
                if binding is None:
                    raise ParseError(
                        f"`return '{label_name}` does not name an enclosing "
                        "labelled block",
                        label_tok.line,
                        label_tok.col,
                    )
                if binding[2] != self._closure_depth:
                    raise ParseError(
                        f"`return '{label_name}` cannot cross a closure boundary",
                        label_tok.line,
                        label_tok.col,
                    )
                label_id = binding[1]
            value = None if self._at_expr_end() else self.parse_expr()
            end = (
                value.span[1]
                if value is not None and getattr(value, "span", None)
                else tok.pos + len(tok.value)
            )
            return Return(
                tok.line,
                tok.col,
                value,
                bang,
                label_name,
                label_id,
                span=(tok.pos, end),
            )

        if tok.type == TokenType.BREAK:
            self.advance()
            label = self._take_control_label()
            value = None if self._at_expr_end() else self.parse_expr()
            end = (
                value.span[1]
                if value is not None and getattr(value, "span", None)
                else tok.pos + len(tok.value)
            )
            return Break(tok.line, tok.col, value, label, span=(tok.pos, end))

        if tok.type == TokenType.CONTINUE:
            self.advance()
            label = self._take_control_label()
            return Continue(
                tok.line,
                tok.col,
                label,
                span=(tok.pos, tok.pos + len(tok.value)),
            )

        # if
        if tok.type == TokenType.IF:
            return self.parse_if()

        # match
        if tok.type == TokenType.MATCH:
            return self.parse_match()

        # labelled loops: 'outer: loop { ... } / while / for
        loop_label = None
        label_tok = None
        if tok.type == TokenType.LIFETIME:
            label_tok = tok
            loop_label = self._take_control_label()
            self.expect(TokenType.COLON)
            tok = self.peek()
            if tok.type == TokenType.LBRACE:
                self._label_counter += 1
                label_id = f"poly_label_{self._label_counter}"
                self._block_labels.append(
                    (loop_label or "", label_id, self._closure_depth)
                )
                try:
                    block = self.parse_block()
                finally:
                    self._block_labels.pop()
                block.label = loop_label
                block.label_id = label_id
                block.line = label_tok.line
                block.col = label_tok.col
                return block

        # loop
        if tok.type == TokenType.LOOP:
            self.advance()
            body = self.parse_block()
            return Loop(tok.line, tok.col, body, loop_label)

        # while / while let
        if tok.type == TokenType.WHILE:
            self.advance()
            if self.eat(TokenType.LET):
                pattern = self.parse_pattern()
                self.expect(TokenType.EQ)
                was_while_let = self._parsing_iflet_value
                self._parsing_iflet_value = True
                self._no_struct_literal += 1
                try:
                    value = self.parse_expr()
                finally:
                    self._parsing_iflet_value = was_while_let
                    self._no_struct_literal -= 1
                guard = None
                if self.check(TokenType.IF):
                    self.advance()
                    self._no_struct_literal += 1
                    try:
                        guard = self.parse_expr()
                    finally:
                        self._no_struct_literal -= 1
                body = self.parse_block()
                return WhileLet(
                    tok.line, tok.col, pattern, value, body, loop_label, guard
                )
            self._no_struct_literal += 1
            try:
                cond = self.parse_expr()
            finally:
                self._no_struct_literal -= 1
            body = self.parse_block()
            return While(tok.line, tok.col, cond, body, loop_label)

        # for
        if tok.type == TokenType.FOR:
            self.advance()
            pattern = self.parse_pattern()
            self.expect(TokenType.IN)
            was_parsing_for_iter = self._parsing_for_iter
            self._parsing_for_iter = True
            self._no_struct_literal += 1
            try:
                iter_expr = self.parse_expr()
            finally:
                self._parsing_for_iter = was_parsing_for_iter
                self._no_struct_literal -= 1
            body = self.parse_block()
            return For(tok.line, tok.col, pattern, iter_expr, body, loop_label)

        # dictionary comprehension, before the ordinary block reading
        if tok.type == TokenType.LBRACE and self._dict_comprehension_ahead():
            return self._parse_dict_comprehension(tok)

        # block expression
        if tok.type == TokenType.LBRACE:
            return self.parse_block()

        # `try { ... }`: a block whose `?` returns from the block, not the fn.
        if tok.type == TokenType.RAISE:
            self.advance()
            value = self.parse_expr()
            return Raise(tok.line, tok.col, value)

        if tok.type == TokenType.TRY:
            self.advance()
            if not self.check(TokenType.LBRACE):
                self.error("expected a block after `try`")
            block = self.parse_block()
            return TryBlock(tok.line, tok.col, block)

        # closure, optionally introduced by `move`
        if (
            tok.type == TokenType.IDENT
            and tok.value == "move"
            and self.tokens[self.i + 1].type in (TokenType.PIPE, TokenType.OROR)
        ):
            self.advance()
            return self.parse_closure(is_move=True)
        if tok.type in (TokenType.PIPE, TokenType.OROR):
            return self.parse_closure()

        # async block
        if tok.type == TokenType.ASYNC:
            self.advance()
            if self.check(TokenType.LBRACE):
                return self.parse_block()
            self.error("expected block after async")

        # prefix await
        if tok.type == TokenType.AWAIT:
            self.advance()
            operand = self.parse_expr(PREFIX_PREC)
            return Await(tok.line, tok.col, operand)

        # Option / Result constructors
        if (
            tok.type == TokenType.IDENT
            and tok.value in ("Some", "Ok", "Err")
            and self.peek(1).type == TokenType.LPAREN
        ):
            self.advance()
            self.expect(TokenType.LPAREN)
            value = self.parse_expr()
            # A trailing comma is allowed after an ordinary call's arguments, so
            # it is allowed here too: the three constructors are calls in
            # everything but name, and `Err(msg,)` in a `match` arm is what a
            # rustfmt-shaped diff produces.
            self.eat(TokenType.COMMA)
            self.expect(TokenType.RPAREN)
            cls = {
                "Some": OptionSome,
                "Ok": ResultOk,
                "Err": ResultErr,
            }[tok.value]
            return cls(tok.line, tok.col, value)

        if tok.type == TokenType.IDENT and tok.value == "None":
            self.advance()
            return OptionNone(tok.line, tok.col)
        # include(...) without the macro bang is also item-position only.
        if (
            tok.type == TokenType.IDENT
            and tok.value == "include"
            and self.peek(1).type == TokenType.LPAREN
        ):
            self.error(
                "include is only allowed at item position, not inside a block",
                tok,
            )
        # macro: name ! ( ... ) / [ ... ] / { ... }
        if tok.type == TokenType.IDENT and self.peek(1).type == TokenType.BANG:
            name = tok.value
            if name == "include":
                self.error(
                    "include! is only allowed at item position, not inside a block",
                    tok,
                )
            self.advance()
            self.advance()  # '!'
            if self.check(TokenType.LPAREN):
                start = self.i
                self.advance()
                args: list[Expr] = []
                while not self.check(TokenType.RPAREN):
                    args.append(self.parse_expr())
                    if not self.eat(TokenType.COMMA):
                        break
                self.expect(TokenType.RPAREN)
                inner = self.tokens[start + 1 : self.i - 1]
                raw = "".join(
                    f'"{token.value}"'
                    if token.type == TokenType.STRING
                    else token.value
                    for token in inner
                )
                return MacroCall(tok.line, tok.col, name, args, raw)
            if self.check(TokenType.LBRACKET):
                if name == "vec":
                    # Lower vec![a, b] / vec![value; count] to the same AST as
                    # array literals; both backends already support both forms.
                    return self._parse_bracket_items(tok)
                self.advance()
                start = self.i
                while not self.check(TokenType.RBRACKET) and not self.at_end():
                    self.advance()
                raw = "".join(t.value for t in self.tokens[start : self.i])
                self.expect(TokenType.RBRACKET)
                return MacroCall(tok.line, tok.col, name, raw)
            if self.check(TokenType.LBRACE):
                self.advance()
                start = self.i
                while not self.check(TokenType.RBRACE) and not self.at_end():
                    self.advance()
                raw = "".join(t.value for t in self.tokens[start : self.i])
                self.expect(TokenType.RBRACE)
                return MacroCall(tok.line, tok.col, name, raw)
            self.error("expected ( [ or { after macro name")

        return self.parse_primary()

    # ---- primary -----------------------------------------------------------

    def parse_primary(self) -> Expr:
        tok = self.peek()

        if tok.type == TokenType.NUMBER:
            self.advance()
            suffix = None
            unit = None
            if self.check(TokenType.UNIT_SUFFIX):
                unit_tok = self.advance()
                lowered = tok.value.lower()
                if lowered.startswith(("0x", "0b", "0o")):
                    # The spec refuses suffixes on hex/binary/octal literals;
                    # E017 says so instead of the parse error a stray
                    # identifier used to produce.
                    from backends.errors import UnitMismatchError

                    raise UnitMismatchError(
                        "hex, binary and octal literals do not take unit "
                        "suffixes; write the literal in decimal",
                        unit_tok.line,
                        unit_tok.col,
                        (tok.pos, unit_tok.pos + len(unit_tok.value) + 1),
                    )
                unit = unit_tok.value
            elif self.check(TokenType.IDENT) and self.peek().value in {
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
            }:
                suffix = self.advance().value
            return self._make_number(tok, suffix=suffix, unit=unit)

        if tok.type == TokenType.STRING:
            self.advance()
            span = (tok.pos, tok.pos + len(tok.value) + 2)
            return LitStr(tok.line, tok.col, tok.value, span=span)

        if tok.type == TokenType.FSTRING:
            self.advance()
            return self._parse_format_string(tok)

        if tok.type == TokenType.BYTES:
            self.advance()
            span = (tok.pos, tok.pos + len(tok.value) + 3)
            return LitBytes(tok.line, tok.col, tok.value, span=span)

        if tok.type == TokenType.CHAR:
            self.advance()
            span = (tok.pos, tok.pos + len(tok.value) + 2)
            return LitChar(tok.line, tok.col, tok.value, span=span)

        if tok.type == TokenType.TRUE:
            self.advance()
            span = (tok.pos, tok.pos + len(tok.value))
            return LitBool(tok.line, tok.col, True, span=span)

        if tok.type == TokenType.FALSE:
            self.advance()
            span = (tok.pos, tok.pos + len(tok.value))
            return LitBool(tok.line, tok.col, False, span=span)

        # unsafe { ... } is a block expression; the block carries the checks
        if tok.type == TokenType.UNSAFE and self.peek(1).type == TokenType.LBRACE:
            self.advance()
            return self.parse_block()

        # tuple / paren
        if tok.type == TokenType.LPAREN:
            self.advance()
            if self.check(TokenType.RPAREN):
                self.advance()
                return TupleExpr(tok.line, tok.col, [])
            first = self.parse_expr()
            if self.check(TokenType.COMMA):
                elems = [first]
                while self.eat(TokenType.COMMA):
                    if self.check(TokenType.RPAREN):
                        break
                    elems.append(self.parse_expr())
                self.expect(TokenType.RPAREN)
                return TupleExpr(tok.line, tok.col, elems)
            self.expect(TokenType.RPAREN)
            return Paren(tok.line, tok.col, first)

        # array
        if tok.type == TokenType.LBRACKET:
            return self._parse_bracket_items(tok)

        # ident / path / struct literal
        if tok.type == TokenType.IDENT:
            self.advance()
            segments = [tok.value]
            generic_args: list[Type] = []
            end_tok = tok
            while True:
                if (
                    self.check(TokenType.COLONCOLON)
                    and self.peek(1).type == TokenType.IDENT
                ):
                    self.advance()
                    end_tok = self.advance()
                    segments.append(end_tok.value)
                    continue
                # Turbofish: `foo::<i64>` or `Box::<String>::new`.
                if (
                    self.check(TokenType.COLONCOLON)
                    and self.peek(1).type == TokenType.LT
                ):
                    self.advance()
                    self.expect(TokenType.LT)
                    while not self.check(TokenType.GT):
                        generic_args.append(self.parse_type())
                        if not self.eat(TokenType.COMMA):
                            break
                    self.expect(TokenType.GT)
                    continue
                break
            if (
                len(segments) == 1
                and segments[0] in _SCOPE_CARRIERS
                and self.check(TokenType.LBRACE)
                and not self._no_struct_literal
                and self._scope_body_ahead()
            ):
                return self.parse_scope(tok, segments[0])
            if (
                not self._parsing_for_iter
                and self.check(TokenType.LBRACE)
                and self._looks_like_struct_literal()
            ):
                return self.parse_struct_literal(tok, segments, generic_args)
            span = (tok.pos, end_tok.pos + len(end_tok.value))
            if len(segments) > 1:
                # `Map::new()` and `Set::new()` name the same containers the
                # Rust spelling does; one alias here keeps every later pass
                # (checks, monomorphisation, codegen) on one name.
                segments = [_CONTAINER_ALIASES.get(segments[0], segments[0])] + (
                    segments[1:]
                )
            if len(segments) > 1 or generic_args:
                return Path(
                    tok.line,
                    tok.col,
                    segments,
                    generic_args,
                    span=span,
                )
            return Ident(tok.line, tok.col, segments[0], span=span)

        if tok.type == TokenType.SELF:
            self.advance()
            span = (tok.pos, tok.pos + len(tok.value))
            return Ident(tok.line, tok.col, "self", span=span)

        self.error(f"expected expression, got {tok.type.name} {tok.value!r}")
        raise AssertionError("unreachable")

    def _scope_body_ahead(self) -> bool:
        """Decide scope vs struct literal by what is inside the brace.

        `let!` (adjacent `!`) or a `return` can start nothing but a scope; an
        empty or field-shaped body stays a struct literal.
        """
        first = self.peek(1)
        # A struct literal body always starts with a field: `name:`, `name,`,
        # `name`, `..rest` or `}`. Anything else after a carrier name is a
        # scope. Without this rule `result { let x = 1; .. }` parsed as an
        # identifier followed by a separate block statement, which is exactly
        # the silent misparse this shape must not allow.
        if first.type in (TokenType.RBRACE, TokenType.DOTDOT):
            return False
        if first.type == TokenType.IDENT:
            after = self.peek(2).type
            if after in (TokenType.COLON, TokenType.COMMA, TokenType.RBRACE):
                return False
        return True

    def parse_scope(self, tok: Token, carrier: str) -> Expr:
        """`result { .. }` / `option { .. }`: parse the body, then desugar it.

        The desugaring happens here, in the parser, so no later pass has to know
        that a scope existed and both backends see an ordinary `match`.
        """
        self._scope_depth += 1
        try:
            block = self.parse_block()
        finally:
            self._scope_depth -= 1
        return self._desugar_scope(tok, carrier, block)

    def _desugar_scope(self, tok: Token, carrier: str, block: Block) -> Expr:
        ok_name, err_name = _SCOPE_CARRIERS[carrier]
        stmts = list(block.stmts)
        # `let x = e?;` means `let! x = e;`: bind on success, leave the scope
        # with the error otherwise. Anything else that carries `?` has no
        # scope-level meaning, so it is refused here rather than lowered wrong.
        for stmt in stmts:
            if isinstance(stmt, LetStmt) and isinstance(stmt.value, Try):
                stmt.value = stmt.value.expr
                stmt.bang = True

        if block.tail is not None:
            node = self._scope_value(tok, carrier, block.tail)
        else:
            if not stmts:
                raise ParseError("a scope needs a value", tok.line, tok.col)
            last = stmts[-1]
            if isinstance(last, ExprStmt) and isinstance(last.expr, Return):
                # A scope-level `return` usually ends with a semicolon, which
                # makes it a statement rather than a tail expression.
                last = last.expr
            if not isinstance(last, Return):
                raise ParseError(
                    "a `result`/`option` scope must end with a value or `return`",
                    last.line,
                    last.col,
                )
            if last.value is None:
                raise ParseError(
                    "`return` inside a scope needs a value", last.line, last.col
                )
            # `return!` yields the expression itself; `return` wraps it.
            node = (
                last.value
                if last.bang
                else self._scope_value(last, carrier, last.value)
            )
            stmts.pop()

        pending: list[Stmt] = []
        for stmt in reversed(stmts):
            if isinstance(stmt, ExprStmt) and isinstance(stmt.expr, Return):
                raise ParseError(
                    "`return` inside a scope must be its last statement",
                    stmt.line,
                    stmt.col,
                )
            if isinstance(stmt, Return):
                raise ParseError(
                    "`return` inside a scope must be its last statement",
                    stmt.line,
                    stmt.col,
                )
            if isinstance(stmt, LetStmt) and stmt.bang:
                if stmt.value is None:
                    raise ParseError("`let!` needs a value", stmt.line, stmt.col)
                body: Expr = node
                if pending:
                    body = Block(stmt.line, stmt.col, list(reversed(pending)), body)
                    pending = []
                node = self._scope_match(
                    stmt.line,
                    stmt.col,
                    ok_name,
                    err_name,
                    stmt.value,
                    stmt.pattern,
                    body,
                )
                continue
            pending.append(stmt)

        if pending:
            node = Block(tok.line, tok.col, list(reversed(pending)), node)
        return node

    def _scope_match(
        self,
        line: int,
        col: int,
        ok_name: str,
        err_name: str,
        value: Expr,
        pattern: Pattern,
        body: Expr,
    ) -> MatchExpr:
        """`Ok(pat) => body, Err(e) => Err(e)` — the one step of the desugaring."""
        inner = PatIdent(line, col, "__scope_err")
        err_body: Expr = (
            ResultErr(line, col, Ident(line, col, "__scope_err"))
            if err_name == "Err"
            else OptionNone(line, col)
        )
        err_args: list[Pattern] = [inner] if err_name == "Err" else []
        arms = [
            MatchArm(line, col, PatEnum(line, col, ok_name, [pattern]), None, body),
            MatchArm(line, col, PatEnum(line, col, err_name, err_args), None, err_body),
        ]
        return MatchExpr(line, col, value, arms)

    def _scope_value(self, node: object, carrier: str, value: Expr) -> Expr:
        """Wrap the scope's value, unless the writer already wrapped it."""
        if carrier == "result":
            if isinstance(value, ResultOk):
                return value
            if isinstance(value, ResultErr):
                raise ParseError(
                    "a `result` scope cannot end in `Err`; use `return!`",
                    node.line,
                    node.col,
                )
            return ResultOk(node.line, node.col, value)
        if isinstance(value, (OptionSome, OptionNone)):
            return value
        return OptionSome(node.line, node.col, value)

    def _looks_like_struct_literal(self) -> bool:
        if self._no_struct_literal:
            return False
        if self._parsing_iflet_value:
            return False
        if not self.check(TokenType.LBRACE):
            return False
        nxt = self.peek(1)
        if nxt.type == TokenType.DOTDOT or nxt.type == TokenType.RBRACE:
            return True
        if nxt.type == TokenType.IDENT:
            after = self.peek(2)
            return after.type in (TokenType.COLON, TokenType.COMMA, TokenType.RBRACE)
        return False

    def parse_struct_literal(
        self,
        tok: Token,
        segments: list[str],
        generic_args: list[Type] | None = None,
    ) -> StructLiteral:
        self.expect(TokenType.LBRACE)
        fields: list[tuple[str, Expr]] = []
        rest: Expr | None = None
        while not self.check(TokenType.RBRACE):
            if self.check(TokenType.DOTDOT):
                self.advance()
                rest = self.parse_expr()
                break
            fname = self.expect(TokenType.IDENT).value
            if self.eat(TokenType.COLON):
                value = self.parse_expr()
            else:
                value = Ident(tok.line, tok.col, fname)
            fields.append((fname, value))
            if not self.eat(TokenType.COMMA):
                break
        self.expect(TokenType.RBRACE)
        return StructLiteral(
            tok.line,
            tok.col,
            "::".join(segments),
            fields,
            rest,
            generic_args or [],
        )

    def _make_number(
        self, tok: Token, suffix: str | None = None, unit: str | None = None
    ) -> Expr:
        raw = tok.value
        clean = raw.replace("_", "")
        low = clean.lower()
        end = tok.pos + len(raw)
        if suffix:
            raw = raw + suffix
            end += len(suffix)
        if unit:
            end += len(unit) + 1
        span = (tok.pos, end)
        if low.startswith("0x"):
            return LitInt(tok.line, tok.col, int(clean, 16), raw, unit=unit, span=span)
        if low.startswith("0b"):
            return LitInt(tok.line, tok.col, int(clean, 2), raw, unit=unit, span=span)
        if low.startswith("0o"):
            return LitInt(tok.line, tok.col, int(clean, 8), raw, unit=unit, span=span)
        if "." in clean or "e" in low:
            return LitFloat(tok.line, tok.col, float(clean), raw, unit=unit, span=span)
        return LitInt(tok.line, tok.col, int(clean), raw, unit=unit, span=span)

    # ---- control flow ------------------------------------------------------

    def _parse_iflet_value(self) -> Expr:
        """Parse the value of a `let` pattern test, stopping at `&& let`."""
        was_iflet = self._parsing_iflet_value
        was_stop = self._stop_before_let_chain
        self._parsing_iflet_value = True
        self._stop_before_let_chain = True
        self._no_struct_literal += 1
        try:
            return self.parse_expr()
        finally:
            self._parsing_iflet_value = was_iflet
            self._stop_before_let_chain = was_stop
            self._no_struct_literal -= 1

    def _parse_let_chain(self, bindings: list) -> None:
        while self.check(TokenType.ANDAND) and self.peek(1).type == TokenType.LET:
            self.advance()
            self.advance()
            pattern = self.parse_pattern()
            self.expect(TokenType.EQ)
            bindings.append((pattern, self._parse_iflet_value()))

    def parse_if(self) -> IfExpr | IfLet:
        tok = self.expect(TokenType.IF)
        if self.eat(TokenType.LET):
            bindings: list[tuple[Pattern, Expr]] = []
            more = self.parse_pattern()
            self.expect(TokenType.EQ)
            bindings.append((more, self._parse_iflet_value()))
            self._parse_let_chain(bindings)
            then_block = self.parse_block()
            else_branch: Expr | Block | IfExpr | IfLet | None = None
            if self.eat(TokenType.ELSE):
                if self.check(TokenType.IF):
                    else_branch = self.parse_if()
                else:
                    else_branch = self.parse_block()
            pattern, value = bindings[-1]
            node: IfLet = IfLet(
                tok.line,
                tok.col,
                pattern,
                value,
                then_block,
                else_branch,
            )
            # A chain is a nesting: each binding is tested only after the
            # previous pattern matched, and any failure runs the `else`.
            for pattern, value in reversed(bindings[:-1]):
                node = IfLet(
                    pattern.line,
                    pattern.col,
                    pattern,
                    value,
                    Block(0, 0, [], node),
                    copy.deepcopy(else_branch),
                )
            return node
        self._no_struct_literal += 1
        try:
            cond = self.parse_expr()
        finally:
            self._no_struct_literal -= 1
        then_block = self.parse_block()
        else_branch: Expr | Block | IfExpr | None = None
        if self.eat(TokenType.ELSE):
            if self.check(TokenType.IF):
                else_branch = self.parse_if()
            else:
                else_branch = self.parse_block()
        return IfExpr(tok.line, tok.col, cond, then_block, else_branch)

    def parse_match(self) -> MatchExpr:
        tok = self.expect(TokenType.MATCH)
        self._no_struct_literal += 1
        try:
            scrutinee = self.parse_expr()
        finally:
            self._no_struct_literal -= 1
        self.expect(TokenType.LBRACE)
        arms: list[MatchArm] = []
        while not self.check(TokenType.RBRACE):
            arm_tok = self.peek()
            pattern = self.parse_pattern()
            self._validate_rest_pattern(pattern)
            guard = None
            if self.eat(TokenType.IF):
                guard = self.parse_expr()
            self.expect(TokenType.FATARROW)
            body = self.parse_expr()
            arms.append(MatchArm(arm_tok.line, arm_tok.col, pattern, guard, body))
            if self.eat(TokenType.COMMA):
                continue
            if self.check(TokenType.RBRACE):
                break
            if isinstance(body, Block):
                continue
            self.error("expected ',' or '}' after match arm")
        self.expect(TokenType.RBRACE)
        return MatchExpr(tok.line, tok.col, scrutinee, arms)

    def _validate_rest_pattern(
        self,
        pattern: Pattern,
        *,
        allowed: bool = False,
    ) -> None:
        if isinstance(pattern, PatRest):
            if not allowed:
                raise ParseError(
                    "rest pattern is only valid in a slice or struct",
                    pattern.line,
                    pattern.col,
                )
            return
        if isinstance(pattern, PatSlice):
            for elem in pattern.elems:
                self._validate_rest_pattern(elem, allowed=True)
            return
        if isinstance(pattern, PatBinding):
            self._validate_rest_pattern(pattern.inner, allowed=allowed)
            return
        if isinstance(pattern, (PatTuple, PatOr, PatEnum)):
            children = (
                pattern.elems
                if isinstance(pattern, PatTuple)
                else pattern.alts
                if isinstance(pattern, PatOr)
                else pattern.args
            )
            for child in children:
                self._validate_rest_pattern(child)
            return
        if isinstance(pattern, PatStruct):
            for _name, child in pattern.fields:
                self._validate_rest_pattern(child)

    def _maybe_trailing_block(self, call):
        """Attach a trailing `{ ... }` block to a call as its last argument.

        `list.each |x| { ... }` and `items.map { ... }` are the same surface:
        a call followed by a block passes the block as a closure in the
        final parameter slot. The block is only read here, when the parser is
        not in a condition (where `{` opens the body instead) and the call
        already ended, so `if f() {` keeps its meaning.
        """
        if not self.check(TokenType.LBRACE) or self._no_struct_literal:
            return call
        args = getattr(call, "args", None)
        if args is None:
            return call
        args.append(self._parse_trailing_closure())
        return call

    def _parse_trailing_closure(self) -> Closure:
        """Read a trailing closure while tracking the closure boundary."""
        self._closure_depth += 1
        try:
            return self._parse_trailing_closure_body()
        finally:
            self._closure_depth -= 1

    def _parse_trailing_closure_body(self) -> Closure:
        """Read `{ |x| ... }` as a closure: optional params, then a block."""
        tok = self.expect(TokenType.LBRACE)
        params: list[tuple[Pattern, Type | None]] = []
        if self.check(TokenType.OROR):
            self.advance()
        elif self.check(TokenType.PIPE):
            self.advance()
            while not self.check(TokenType.PIPE):
                atom = self.parse_pattern_atom()
                param_ty = None
                if self.eat(TokenType.COLON):
                    param_ty = self.parse_type()
                params.append((atom, param_ty))
                if not self.eat(TokenType.COMMA):
                    break
            self.expect(TokenType.PIPE)
        stmts: list[Stmt] = []
        tail: Expr | None = None
        while not self.check(TokenType.RBRACE) and not self.at_end():
            if self.eat(TokenType.SEMI):
                continue
            expr = self.parse_expr()
            if self.eat(TokenType.SEMI):
                stmts.append(ExprStmt(expr.line, expr.col, expr))
                continue
            if self.check(TokenType.RBRACE):
                tail = expr
                break
            stmts.append(ExprStmt(expr.line, expr.col, expr))
        end = self.expect(TokenType.RBRACE)
        block = Block(
            tok.line,
            tok.col,
            stmts=stmts,
            tail=tail,
            span=(tok.pos, end.pos),
        )
        # A body with no statements and one tail expression is an expression
        # body, exactly like `{ |x| x * 2 }` written with parentheses.
        body: Expr = block
        if not block.stmts and block.tail is not None:
            body = block.tail
        return Closure(tok.line, tok.col, params, body, span=(tok.pos, end.pos))

    def parse_closure(self, *, is_move: bool = False) -> Closure:
        self._closure_depth += 1
        try:
            return self._parse_closure_body(is_move=is_move)
        finally:
            self._closure_depth -= 1

    def _parse_closure_body(self, *, is_move: bool = False) -> Closure:
        tok = self.peek()
        params: list[tuple[Pattern, Type | None]] = []
        if self.check(TokenType.OROR):
            self.advance()
        else:
            self.expect(TokenType.PIPE)
            while not self.check(TokenType.PIPE):
                p = self.parse_pattern_atom()
                ty = None
                if self.eat(TokenType.COLON):
                    ty = self.parse_type()
                params.append((p, ty))
                if not self.eat(TokenType.COMMA):
                    break
            self.expect(TokenType.PIPE)
        ret = None
        if self.eat(TokenType.ARROW):
            ret = self.parse_type()
        body: Expr = (
            self.parse_block() if self.check(TokenType.LBRACE) else self.parse_expr()
        )
        return Closure(tok.line, tok.col, params, body, ret, is_move)


# ---------------------------------------------------------------------------
# Convenience
# ---------------------------------------------------------------------------


def _is_ast_node(value: object) -> bool:
    return is_dataclass(value) and hasattr(value, "span") and hasattr(value, "line")


def _child_nodes(value: object):
    if _is_ast_node(value):
        yield value
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _child_nodes(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _child_nodes(item)


def _fill_node_spans(node) -> None:
    """Populate missing spans bottom-up from already-spanned children."""
    children: list[object] = []
    for field in dataclass_fields(node):
        if field.name in {"line", "col", "span"}:
            continue
        children.extend(_child_nodes(getattr(node, field.name)))
    for child in children:
        _fill_node_spans(child)
    if node.span is not None:
        return
    spans = [child.span for child in children if child.span is not None]
    if spans:
        node.span = (min(span[0] for span in spans), max(span[1] for span in spans))


_WORD_LIKE_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


# `result { .. }` and `option { .. }` are the two carriers R2-1 ships with. A
# scope is recognised by its body, not by the name alone, so a struct literally
# named `result` can still be built with braces.
_SCOPE_CARRIERS = {
    "result": ("Ok", "Err"),
    "option": ("Some", "None"),
}


def _is_word_like(token: Token) -> bool:
    """True when a token still carries a word-shaped spelling."""
    return bool(_WORD_LIKE_RE.fullmatch(str(token.value or "")))


def parse(tokens: list[Token]) -> Program:
    program = Parser(tokens).parse_program()
    _fill_node_spans(program)
    return program


def parse_recovering(tokens: list[Token]) -> tuple[Program, list[ParseError]]:
    """Parse as much as possible, returning collected syntax errors.

    Unlike :func:`parse`, which stops at the first error, this entry point
    skips broken top-level items and continues. The returned program contains
    only the items that parsed successfully.
    """
    parser = Parser(tokens)
    items: list[Item] = []
    errors: list[ParseError] = []
    while not parser.at_end():
        try:
            items.append(parser.parse_item())
        except ParseError as error:
            errors.append(error)
            parser.recover_to_item_boundary()
    first = parser.tokens[0] if parser.tokens else Token(TokenType.EOF, "", 1, 1, 0)
    source_lines = {
        token.line: token.source_line_text
        for token in parser.tokens
        if token.source_line_text is not None
    }
    program = Program(first.line, first.col, items, source_lines)
    _fill_node_spans(program)
    return program, errors


def _is_literal_default(node: Expr) -> bool:
    """True for the values a default may carry without name resolution."""
    if isinstance(node, (LitInt, LitFloat, LitStr, LitBytes, LitChar, LitBool)):
        return True
    return isinstance(node, Unary) and isinstance(node.operand, (LitInt, LitFloat))


def _type_key(node: Type | None) -> str:
    """A comparable shape for one type, tolerant of which node carries it."""
    if node is None:
        return ""
    name = getattr(node, "name", None) or type(node).__name__
    args = getattr(node, "args", None) or getattr(node, "generic_args", None) or ()
    if not args:
        return str(name)
    return f"{name}<{', '.join(_type_key(arg) for arg in args)}>"


def _signature_key(fn: FnDecl) -> tuple[int, tuple[str, ...]]:
    return (len(fn.params), tuple(_type_key(param.ty) for param in fn.params))


def _duplicate_function_message(previous: FnDecl, item: FnDecl) -> str:
    """Say which of the two mistakes this is; both have different fixes.

    The same signature twice is a copy-paste, and the fix is to delete one. Two
    different signatures are an attempt at overloading, which the calling model
    does not have, and the fix is to rename. One message for both left the
    reader guessing which rule they had hit.
    """
    if _signature_key(previous) == _signature_key(item):
        return (
            f"function `{item.name}` is defined twice with the same signature; "
            f"the first definition is at line {previous.line}"
        )
    return (
        f"function `{item.name}` is already defined at line {previous.line}; "
        "overloading by parameter type is not supported, so two signatures "
        "cannot share one name"
    )
