from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Token:
    """Represents one lexical token from source code."""

    kind: str  # Token type: FN, LET, INT_LIT, PLUS, etc.
    value: str  # Raw text of this token
    pos: int  # Byte offset in source string
    line: int = 0  # 1-based line number, 0 when unknown
    col: int = 0  # 1-based column number, 0 when unknown


class Lexer:
    """Lexer splits raw source text into a stream of tokens."""

    def __init__(self, src: str):
        self.src = src
        self.idx = 0
        self.length = len(src)
        self.line = 1
        self.col = 1

    def peek(self) -> str | None:
        """Return the current character without consuming it. None if EOF."""
        if self.idx < self.length:
            return self.src[self.idx]
        return None

    def consume(self) -> str:
        """Consume and return the current character, advance cursor."""
        ch = self.src[self.idx]
        self.idx += 1
        if ch == "\n":
            self.line += 1
            self.col = 1
        else:
            self.col += 1
        return ch

    def skip_whitespace(self):
        """Skip whitespace and comment lines. Comments run from // to end of line."""
        while True:
            ch = self.peek()
            if ch is None:
                break
            if ch.isspace():
                self.consume()
                continue
            if (
                ch == "/"
                and self.idx + 1 < self.length
                and self.src[self.idx + 1] == "/"
            ):
                while self.peek() is not None and self.peek() != "\n":
                    self.consume()
                continue
            break

    def scan_identifier(self) -> Token:
        """Scan an identifier or keyword. Keywords get special token kinds."""
        start = self.idx
        start_line, start_col = self.line, self.col
        while True:
            ch = self.peek()
            if ch is None or not (ch.isalnum() or ch == "_"):
                break
            self.consume()
        text = self.src[start : self.idx]

        keyword_map = {
            "fn": "FN",
            "let": "LET",
            "return": "RETURN",
            "if": "IF",
            "else": "ELSE",
            "while": "WHILE",
            "struct": "STRUCT",
        }
        token_kind = keyword_map.get(text, "IDENT")
        return Token(
            kind=token_kind, value=text, pos=start, line=start_line, col=start_col
        )

    def scan_integer(self) -> Token:
        """Scan a decimal integer literal."""
        start = self.idx
        start_line, start_col = self.line, self.col
        while True:
            ch = self.peek()
            if ch is None or not ch.isdigit():
                break
            self.consume()
        return Token(
            kind="INT_LIT",
            value=self.src[start : self.idx],
            pos=start,
            line=start_line,
            col=start_col,
        )

    def next_token(self) -> Token:
        """Read one token from the current position."""
        self.skip_whitespace()
        ch = self.peek()
        line, col = self.line, self.col
        if ch is None:
            return Token("EOF", "", self.idx, line, col)

        # Identifiers / keywords
        if ch.isalpha() or ch == "_":
            return self.scan_identifier()
        # Integer literals
        if ch.isdigit():
            return self.scan_integer()

        self.consume()
        # Two-character operators first
        two_char = ch
        next_ch = self.peek()
        if next_ch is not None:
            two_char += next_ch
        two_op_map = {
            "==": "EQEQ",
            "!=": "NEQ",
            "<=": "LE",
            ">=": "GE",
        }
        if two_char in two_op_map:
            self.consume()
            return Token(two_op_map[two_char], two_char, self.idx - 2, line, col)

        single_op_map = {
            "(": "LPAREN",
            ")": "RPAREN",
            "{": "LBRACE",
            "}": "RBRACE",
            ",": "COMMA",
            ":": "COLON",
            ";": "SEMI",
            "=": "EQ",
            "+": "PLUS",
            "-": "MINUS",
            "*": "STAR",
            "/": "SLASH",
            "<": "LT",
            ">": "GT",
            ".": "DOT",
        }
        if ch in single_op_map:
            return Token(single_op_map[ch], ch, self.idx - 1, line, col)

        raise ValueError(f"unexpected character {ch!r} at line {line}, col {col}")

    def tokenize(self) -> list[Token]:
        """Produce the full list of tokens until EOF."""
        tokens = []
        while True:
            token = self.next_token()
            tokens.append(token)
            if token.kind == "EOF":
                break
        return tokens
