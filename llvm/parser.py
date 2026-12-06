from __future__ import annotations

from ast_nodes import (
    Assign,
    BinOp,
    Call,
    FieldAccess,
    FieldAssign,
    FnDef,
    If,
    IntLit,
    Let,
    Program,
    Return,
    StructDef,
    StructInit,
    Var,
    While,
)
from errors import where
from lexer import Lexer, Token


class Parser:
    """Recursive descent parser for our polyglot language."""
    def __init__(self, lexer: Lexer):
        self.lex = lexer
        self.tok: Token = self.lex.next_token()
        # While parsing an if/while condition the upcoming `{` opens the body,
        # not a struct literal, so `if x {` must not be read as `X { ... }`.
        self.suppress_struct_init = False

    def advance(self):
        self.tok = self.lex.next_token()

    def fail(self, message: str) -> SyntaxError:
        """Build a SyntaxError carrying the current token's position."""
        return SyntaxError(f"{message}{where(self.tok.line, self.tok.col)}")

    @staticmethod
    def stamp(node, token: Token):
        """Record where a node began so later passes can point at source."""
        node.line = token.line
        node.col = token.col
        return node

    def expect(self, kind: str):
        if self.tok.kind != kind:
            raise self.fail(f"expected {kind}, got {self.tok.kind}")
        self.advance()

    def parse_program(self) -> Program:
        structs = []
        funcs = []
        while self.tok.kind != "EOF":
            if self.tok.kind == "STRUCT":
                structs.append(self.parse_struct())
            elif self.tok.kind == "FN":
                funcs.append(self.parse_fn())
            else:
                raise self.fail(f"unexpected top-level token {self.tok.kind}")
        return Program(structs=structs, functions=funcs)

    def parse_struct(self) -> StructDef:
        start = self.tok
        self.expect("STRUCT")
        name = self.tok.value
        self.expect("IDENT")
        self.expect("LBRACE")
        fields = []
        while self.tok.kind != "RBRACE":
            fname = self.tok.value
            self.expect("IDENT")
            self.expect("COLON")
            tname = self.tok.value
            self.expect("IDENT")
            fields.append((fname, tname))
            if self.tok.kind == "COMMA":
                self.advance()
        self.expect("RBRACE")
        return self.stamp(StructDef(name=name, fields=fields), start)

    def parse_fn(self) -> FnDef:
        start = self.tok
        self.expect("FN")
        name = self.tok.value
        self.expect("IDENT")
        self.expect("LPAREN")
        params = []
        while self.tok.kind != "RPAREN":
            pname = self.tok.value
            self.expect("IDENT")
            self.expect("COLON")
            tname = self.tok.value
            self.expect("IDENT")
            params.append((pname, tname))
            if self.tok.kind == "COMMA":
                self.advance()
        self.expect("RPAREN")
        self.expect("COLON")
        ret_type = self.tok.value
        self.expect("IDENT")
        self.expect("LBRACE")
        body = []
        while self.tok.kind != "RBRACE":
            body.append(self.parse_stmt())
        self.expect("RBRACE")
        return self.stamp(
            FnDef(name=name, params=params, ret_type=ret_type, body=body), start
        )

    def parse_stmt(self):
        if self.tok.kind == "LET":
            start = self.tok
            self.expect("LET")
            var_name = self.tok.value
            self.expect("IDENT")
            self.expect("COLON")
            type_name = self.tok.value
            self.expect("IDENT")
            self.expect("EQ")
            expr = self.parse_expr()
            self.expect("SEMI")
            return self.stamp(
                Let(name=var_name, type_name=type_name, init=expr), start
            )
        if self.tok.kind == "RETURN":
            start = self.tok
            self.expect("RETURN")
            e = self.parse_expr()
            self.expect("SEMI")
            return self.stamp(Return(expr=e), start)
        if self.tok.kind == "IF":
            start = self.tok
            self.expect("IF")
            self.suppress_struct_init = True
            cond = self.parse_expr()
            self.suppress_struct_init = False
            self.expect("LBRACE")
            then_body = []
            while self.tok.kind != "RBRACE":
                then_body.append(self.parse_stmt())
            self.expect("RBRACE")
            else_body = None
            if self.tok.kind == "ELSE":
                self.expect("ELSE")
                self.expect("LBRACE")
                else_body = []
                while self.tok.kind != "RBRACE":
                    else_body.append(self.parse_stmt())
                self.expect("RBRACE")
            return self.stamp(
                If(cond=cond, then_body=then_body, else_body=else_body), start
            )
        if self.tok.kind == "WHILE":
            start = self.tok
            self.expect("WHILE")
            self.suppress_struct_init = True
            cond = self.parse_expr()
            self.suppress_struct_init = False
            self.expect("LBRACE")
            body = []
            while self.tok.kind != "RBRACE":
                body.append(self.parse_stmt())
            self.expect("RBRACE")
            return self.stamp(While(cond=cond, body=body), start)

        # Assignment / field assignment
        start = self.tok
        lhs = self.parse_expr()
        self.expect("EQ")
        rhs = self.parse_expr()
        self.expect("SEMI")

        if isinstance(lhs, Var):
            return self.stamp(Assign(name=lhs.name, value=rhs), start)
        elif isinstance(lhs, FieldAccess):
            if not isinstance(lhs.target, Var):
                raise self.fail("only variable.field assignment is supported")
            return self.stamp(
                FieldAssign(
                    var_name=lhs.target.name, field_name=lhs.field, value=rhs
                ),
                start,
            )
        raise self.fail("cannot assign to this expression")

    def parse_expr(self):
        return self.parse_cmp()

    CMP_TOKENS = {
        "EQEQ": "==",
        "NEQ": "!=",
        "LT": "<",
        "LE": "<=",
        "GT": ">",
        "GE": ">=",
    }

    def parse_cmp(self):
        start = self.tok
        node = self.parse_add()
        while self.tok.kind in self.CMP_TOKENS:
            op = self.CMP_TOKENS[self.tok.kind]
            self.advance()
            right = self.parse_add()
            node = self.stamp(BinOp(op=op, left=node, right=right), start)
        return node

    def parse_add(self):
        start = self.tok
        node = self.parse_mul()
        while self.tok.kind in ("PLUS", "MINUS"):
            op = self.tok.value
            self.advance()
            right = self.parse_mul()
            node = self.stamp(BinOp(op=op, left=node, right=right), start)
        return node

    def parse_mul(self):
        start = self.tok
        node = self.parse_primary()
        while self.tok.kind in ("STAR", "SLASH"):
            op = self.tok.value
            self.advance()
            right = self.parse_primary()
            node = self.stamp(BinOp(op=op, left=node, right=right), start)
        return node

    def parse_primary(self):
        if self.tok.kind == "INT_LIT":
            start = self.tok
            val = int(start.value)
            self.advance()
            return self.stamp(IntLit(value=val), start)
        if self.tok.kind == "IDENT":
            start = self.tok
            name = start.value
            self.advance()
            # function call
            if self.tok.kind == "LPAREN":
                self.expect("LPAREN")
                args = []
                while self.tok.kind != "RPAREN":
                    args.append(self.parse_expr())
                    if self.tok.kind == "COMMA":
                        self.advance()
                self.expect("RPAREN")
                return self.stamp(Call(callee=name, args=args), start)
            # struct init
            if self.tok.kind == "LBRACE" and not self.suppress_struct_init:
                self.expect("LBRACE")
                fields = []
                while self.tok.kind != "RBRACE":
                    fname = self.tok.value
                    self.expect("IDENT")
                    self.expect("EQ")
                    fexpr = self.parse_expr()
                    fields.append((fname, fexpr))
                    if self.tok.kind == "COMMA":
                        self.advance()
                self.expect("RBRACE")
                return self.stamp(
                    StructInit(struct_name=name, fields=fields), start
                )
            # plain variable
            node = self.stamp(Var(name=name), start)
            # field access chain
            while self.tok.kind == "DOT":
                self.expect("DOT")
                field = self.tok.value
                self.expect("IDENT")
                node = self.stamp(FieldAccess(target=node, field=field), start)
            return node
        if self.tok.kind == "LPAREN":
            self.expect("LPAREN")
            inner = self.parse_expr()
            self.expect("RPAREN")
            return inner
        raise self.fail(f"unexpected token in expression: {self.tok.kind}")
