"""Definite assignment for `let` bindings without an initialiser.

The language allows `let mut x: i64;` and an assignment later, which the
Python lane would otherwise lower to `None` and the C lane to `0`; reading the
binding before a path assigns it is then a wrong answer instead of an error.
This pass is path-sensitive at the statement level: an `if` without an `else`,
a `while` that may run zero times, and a branch that returns or breaks are all
handled conservatively. It is deliberately small, like the bounded move pass:
it tracks name bindings, not fields or tuple elements.

SPEC 3.1-3.4 define mutability; this pass enforces the initialisation half of
that contract and reports `E019`.
"""

from __future__ import annotations

from dataclasses import fields, is_dataclass

from compiler.core.ast_nodes import (
    Assign,
    Block,
    Break,
    Call,
    CatchBlock,
    Closure,
    CompoundAssign,
    Continue,
    ErrDeferStmt,
    ExprStmt,
    FnDecl,
    For,
    Ident,
    IfExpr,
    IfLet,
    ImplBlock,
    ItemStmt,
    LetStmt,
    Loop,
    MatchExpr,
    Node,
    PatIdent,
    PatStruct,
    PatTuple,
    Program,
    Raise,
    Return,
    Stmt,
    TraitItem,
    TryBlock,
    While,
    WhileLet,
)


class UninitializedReadError(Exception):
    """E019: a binding was read before every path assigned it a value."""

    code = "E019"

    def __init__(
        self,
        name: str,
        line: int,
        col: int,
        span: tuple[int, int] | None = None,
    ) -> None:
        self.name = name
        self.line = line
        self.col = col
        self.span = span
        self.source_path: str | None = None
        super().__init__(self.format())

    def format(self) -> str:
        loc = f"at: line {self.line}, column {self.col}"
        if self.span is not None:
            loc += f" (span {self.span[0]}..{self.span[1]})"
        return (
            f"error[{self.code}]: read of uninitialized binding `{self.name}`\n"
            "  reason: the binding was declared without a value and this path "
            "does not assign one\n"
            f"  help: initialize `{self.name}` at its declaration or assign it "
            "on every path before this read\n"
            "  note: definite assignment is path-sensitive; assigning it in "
            "only one branch leaves the other branch uninitialized\n"
            f"  {loc}"
        )

    def __str__(self) -> str:
        return self.format()


_TERMINATORS = (Return, Break, Continue, Raise)


def _join(states: list[dict[str, bool]]) -> dict[str, bool]:
    """A name is initialized only when every continuing path initialized it."""
    if not states:
        return {}
    names: set[str] = set()
    for state in states:
        names.update(state)
    return {name: all(state.get(name, False) for state in states) for name in names}


class _Checker:
    def __init__(self) -> None:
        self.errors: list[UninitializedReadError] = []
        #: States captured at each `break`, one list per enclosing loop.
        self._break_stack: list[list[dict[str, bool]]] = []

    def fail(
        self, name: str, line: int, col: int, span: tuple[int, int] | None
    ) -> None:
        self.errors.append(UninitializedReadError(name, line, col, span))

    # ---- expressions -------------------------------------------------------

    def expr(self, node: object | None, state: dict[str, bool]) -> bool:
        """Walk one expression; return True when it never returns normally."""
        if node is None:
            return False
        # The parser wraps `return`/`break`/`continue` in an `ExprStmt`, so the
        # expression walker must recognise the same terminators as `stmt`.
        if isinstance(node, Return):
            self.expr(node.value, state)
            return True
        if isinstance(node, Break):
            self.expr(node.value, state)
            if self._break_stack:
                self._break_stack[-1].append(dict(state))
            return True
        if isinstance(node, Continue):
            return True
        if isinstance(node, Raise):
            self.expr(node.value, state)
            return True
        if isinstance(node, Ident):
            if state.get(node.name) is False:
                self.fail(node.name, node.line, node.col, getattr(node, "span", None))
            return False
        if isinstance(node, Assign):
            self.expr(node.value, state)
            if isinstance(node.target, Ident):
                state[node.target.name] = True
            else:
                self.expr(node.target, state)
            return False
        if isinstance(node, CompoundAssign):
            self.expr(node.target, state)
            self.expr(node.value, state)
            return False
        if isinstance(node, IfExpr):
            self.expr(node.cond, state)
            then_state = dict(state)
            then_done = self.block(node.then_block, then_state)
            else_state = dict(state)
            else_done = self.else_branch(node.else_branch, else_state)
            continuing = []
            if not then_done:
                continuing.append(then_state)
            if not else_done:
                continuing.append(else_state)
            joined = _join(continuing) if continuing else dict(state)
            state.clear()
            state.update(joined)
            return then_done and else_done
        if isinstance(node, MatchExpr):
            self.expr(node.scrutinee, state)
            arms: list[dict[str, bool]] = []
            all_done = bool(node.arms)
            for arm in node.arms:
                arm_state = dict(state)
                self.pattern(arm.pattern, arm_state)
                guard_done = self.expr(arm.guard, arm_state)
                body_done = guard_done or self.expr(arm.body, arm_state)
                if not body_done:
                    all_done = False
                    arms.append(arm_state)
                # A diverging arm never reaches the join; keeping it would
                # report every binding it did not assign as possibly unset.
            joined = _join(arms) if arms else dict(state)
            state.clear()
            state.update(joined)
            return all_done
        if isinstance(node, IfLet):
            return self.if_let(node, state)
        if isinstance(node, While):
            self.expr(node.cond, state)
            body = dict(state)
            self._break_stack.append([])
            self.block(node.body, body)
            breaks = self._break_stack.pop()
            joined = _join([state, body, *breaks])
            state.clear()
            state.update(joined)
            return False
        if isinstance(node, Loop):
            body = dict(state)
            self._break_stack.append([])
            self.block(node.body, body)
            breaks = self._break_stack.pop()
            continuing = breaks if breaks else [state]
            state.clear()
            state.update(_join(continuing))
            return False
        if isinstance(node, WhileLet):
            self.expr(node.value, state)
            body = dict(state)
            self.pattern(node.pattern, body)
            self._break_stack.append([])
            self.block(node.body, body)
            breaks = self._break_stack.pop()
            joined = _join([state, body, *breaks])
            state.clear()
            state.update(joined)
            return False
        if isinstance(node, For):
            self.expr(node.iter, state)
            body = dict(state)
            self.pattern(node.pattern, body)
            self._break_stack.append([])
            self.block(node.body, body)
            breaks = self._break_stack.pop()
            joined = _join([state, body, *breaks])
            state.clear()
            state.update(joined)
            return False
        if isinstance(node, Closure):
            closure_state = dict(state)
            for pattern, _ty in node.params:
                self.pattern(pattern, closure_state)
            self.expr(node.body, closure_state)
            return False
        if isinstance(node, Call):
            if isinstance(node.func, Ident) and node.func.name == "panic":
                for arg in node.args:
                    self.expr(arg, state)
                return True
            for arg in node.args:
                self.expr(arg, state)
            self.expr(node.func, state)
            return False
        if isinstance(node, Block):
            return self.block(node, state)
        if isinstance(node, TryBlock):
            return self.block(node.block, state)
        if isinstance(node, CatchBlock):
            body = dict(state)
            done = self.block(node.body, body)
            handler = dict(state)
            handler[node.name] = True
            handled = self.block(node.handler, handler)
            joined = _join([s for s, d in ((body, done), (handler, handled)) if not d])
            state.clear()
            state.update(joined)
            return done and handled
        # Generic fallback: read nested expressions without changing flow.
        for name in self._child_names(node):
            value = getattr(node, name)
            self._walk_value(value, state)
        return False

    def _walk_value(self, value: object, state: dict[str, bool]) -> None:
        if isinstance(value, Node):
            self.expr(value, state)
        elif isinstance(value, (list, tuple)):
            for item in value:
                self._walk_value(item, state)

    @staticmethod
    def _child_names(node: object) -> list[str]:
        if not is_dataclass(node):
            return []
        names = []
        for field in fields(node):
            if field.name in {"line", "col", "span", "source_lines"}:
                continue
            names.append(field.name)
        return names

    def else_branch(self, node: object | None, state: dict[str, bool]) -> bool:
        if node is None:
            return False
        if isinstance(node, Block):
            return self.block(node, state)
        if isinstance(node, IfExpr):
            return self.expr(node, state)
        if isinstance(node, IfLet):
            return self.if_let(node, state)
        return self.expr(node, state)

    # ---- statements --------------------------------------------------------

    def pattern(self, pattern: object, state: dict[str, bool]) -> None:
        if pattern is None:
            return
        if isinstance(pattern, PatIdent):
            state[pattern.name] = True
        elif isinstance(pattern, PatTuple):
            for sub in pattern.elems:
                self.pattern(sub, state)
        elif isinstance(pattern, PatStruct):
            for _name, sub in pattern.fields:
                self.pattern(sub, state)
        elif is_dataclass(pattern):
            for field in fields(pattern):
                if field.name in {"line", "col", "span", "source_lines"}:
                    continue
                value = getattr(pattern, field.name)
                if isinstance(value, Node) and not isinstance(value, Ident):
                    self.pattern(value, state)
                elif isinstance(value, list):
                    for item in value:
                        self.pattern(item, state)

    def block(self, block: Block, state: dict[str, bool]) -> bool:
        saved: dict[str, bool | None] = {}
        declared: list[str] = []
        done = False
        for stmt in block.stmts:
            if done:
                break
            if isinstance(stmt, LetStmt):
                for name in self._names(stmt.pattern):
                    if name not in saved:
                        saved[name] = state.get(name)
                        declared.append(name)
            done = self.stmt(stmt, state)
        if not done and block.tail is not None:
            done = self.expr(block.tail, state)
        for name in declared:
            previous = saved[name]
            if previous is None:
                state.pop(name, None)
            else:
                state[name] = previous
        return done

    @staticmethod
    def _names(pattern: object) -> list[str]:
        if isinstance(pattern, PatIdent):
            return [pattern.name]
        if is_dataclass(pattern):
            names: list[str] = []
            for field in fields(pattern):
                value = getattr(pattern, field.name)
                if isinstance(value, Node):
                    names.extend(_Checker._names(value))
                elif isinstance(value, (list, tuple)):
                    for item in value:
                        names.extend(_Checker._names(item))
            return names
        return []

    def if_let(self, node: IfLet, state: dict[str, bool]) -> bool:
        self.expr(node.value, state)
        then_state = dict(state)
        self.pattern(node.pattern, then_state)
        then_done = self.block(node.then_block, then_state)
        else_state = dict(state)
        else_done = self.else_branch(node.else_branch, else_state)
        joined = _join(
            [s for s, d in ((then_state, then_done), (else_state, else_done)) if not d]
        )
        state.clear()
        state.update(joined)
        return then_done and else_done

    def stmt(self, stmt: Stmt, state: dict[str, bool]) -> bool:
        if isinstance(stmt, LetStmt):
            if stmt.value is not None:
                self.expr(stmt.value, state)
                self.pattern(stmt.pattern, state)
                if stmt.else_branch is not None:
                    self.block(stmt.else_branch, dict(state))
            else:
                for name in self._names(stmt.pattern):
                    state[name] = False
            return False
        if isinstance(stmt, ExprStmt):
            return self.expr(stmt.expr, state)
        if isinstance(stmt, Return):
            self.expr(stmt.value, state)
            return True
        if isinstance(stmt, Break):
            self.expr(stmt.value, state)
            if self._break_stack:
                self._break_stack[-1].append(dict(state))
            return True
        if isinstance(stmt, Continue):
            return True
        if isinstance(stmt, Raise):
            self.expr(stmt.value, state)
            return True
        if isinstance(stmt, While):
            self.expr(stmt.cond, state)
            body = dict(state)
            self._break_stack.append([])
            self.block(stmt.body, body)
            breaks = self._break_stack.pop()
            joined = _join([state, body, *breaks])
            state.clear()
            state.update(joined)
            return False
        if isinstance(stmt, Loop):
            body = dict(state)
            self._break_stack.append([])
            self.block(stmt.body, body)
            breaks = self._break_stack.pop()
            continuing = breaks if breaks else [state]
            state.clear()
            state.update(_join(continuing))
            return False
        if isinstance(stmt, WhileLet):
            self.expr(stmt.value, state)
            body = dict(state)
            self.pattern(stmt.pattern, body)
            self._break_stack.append([])
            self.block(stmt.body, body)
            breaks = self._break_stack.pop()
            joined = _join([state, body, *breaks])
            state.clear()
            state.update(joined)
            return False
        if isinstance(stmt, For):
            self.expr(stmt.iter, state)
            body = dict(state)
            self.pattern(stmt.pattern, body)
            self._break_stack.append([])
            self.block(stmt.body, body)
            breaks = self._break_stack.pop()
            joined = _join([state, body, *breaks])
            state.clear()
            state.update(joined)
            return False
        if isinstance(stmt, TryBlock):
            return self.expr(stmt, state)
        if isinstance(stmt, CatchBlock):
            return self.expr(stmt, state)
        if isinstance(stmt, (ErrDeferStmt, ItemStmt)):
            return False
        # Unknown statement: walk nested expressions for reads.
        for name in self._child_names(stmt):
            self._walk_value(getattr(stmt, name), state)
        return False


def _check_fn(checker: _Checker, fn: FnDecl) -> None:
    if not isinstance(fn.body, Block):
        return
    state: dict[str, bool] = {}
    for param in fn.params:
        checker.pattern(param.pattern, state)
    checker.block(fn.body, state)


def check_definite_assignment(program: Program, *, source: str | None = None) -> None:
    """Raise the first `E019` in *program*, or return quietly."""
    checker = _Checker()
    for item in program.items:
        if isinstance(item, FnDecl):
            _check_fn(checker, item)
        elif isinstance(item, ImplBlock):
            for member in item.items:
                if isinstance(member, FnDecl):
                    _check_fn(checker, member)
                elif isinstance(member, TraitItem) and member.fn is not None:
                    _check_fn(checker, member.fn)
    if checker.errors:
        error = checker.errors[0]
        if source is not None:
            error.source_path = source
        raise error


#: Backwards-compatible alias used by early probes.
check_program = check_definite_assignment

__all__ = ["UninitializedReadError", "check_definite_assignment", "check_program"]
