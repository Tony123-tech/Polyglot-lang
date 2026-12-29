from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from compiler.core.ast_nodes import (
    Block,
    ExprStmt,
    FnDecl,
    For,
    IfExpr,
    IfLet,
    LetStmt,
    Loop,
    MatchExpr,
    Node,
    While,
    WhileLet,
)


@dataclass
class BasicBlock:
    id: int
    statements: list[Any] = field(default_factory=list)
    successors: list[int] = field(default_factory=list)
    predecessors: list[int] = field(default_factory=list)
    use: set[str] = field(default_factory=set)
    defn: set[str] = field(default_factory=set)
    live_in: set[str] = field(default_factory=set)
    live_out: set[str] = field(default_factory=set)


@dataclass
class FunctionCFG:
    blocks: dict[int, BasicBlock] = field(default_factory=dict)
    entry: int = 0
    exits: list[int] = field(default_factory=list)


class CFGBuilder:
    def __init__(self) -> None:
        self._next = 0
        self.blocks: dict[int, BasicBlock] = {}

    def new_block(self) -> int:
        bid = self._next
        self._next += 1
        self.blocks[bid] = BasicBlock(id=bid)
        return bid

    def build(self, fn: FnDecl) -> FunctionCFG:
        cfg = FunctionCFG()
        if fn.body is None:
            entry = self.new_block()
            cfg.entry = entry
            cfg.exits = [entry]
            cfg.blocks = self.blocks
            return cfg
        entry, exits = self.build_block(fn.body)
        cfg.entry = entry
        cfg.exits = exits
        cfg.blocks = self.blocks
        return cfg

    def build_block(self, block: Block) -> tuple[int, list[int]]:
        # Create an entry block for the sequence.
        entry = self.new_block()
        cur = entry
        exits: list[int] = [cur]
        for stmt in block.stmts:
            cur, exits = self.build_stmt(stmt, cur, exits)
        if block.tail is not None:
            if isinstance(
                block.tail, (IfExpr, IfLet, MatchExpr, While, WhileLet, For, Loop)
            ):
                cur, exits = self.build_stmt(block.tail, cur, exits)
            else:
                self.blocks[cur].statements.append(block.tail)
                self._collect_uses(block.tail, self.blocks[cur].use)
        return entry, exits

    def build_stmt(
        self, stmt: Any, cur: int, exits: list[int]
    ) -> tuple[int, list[int]]:
        if isinstance(stmt, LetStmt):
            self.blocks[cur].statements.append(stmt)
            if isinstance(stmt.pattern, object) and hasattr(stmt.pattern, "name"):
                self.blocks[cur].defn.add(stmt.pattern.name)
            # use in value
            self._collect_uses(stmt.value, self.blocks[cur].use)
            return cur, exits
        if isinstance(stmt, ExprStmt) and isinstance(
            stmt.expr, (IfExpr, IfLet, MatchExpr, While, WhileLet, For, Loop)
        ):
            return self.build_stmt(stmt.expr, cur, exits)
        if isinstance(stmt, ExprStmt):
            self.blocks[cur].statements.append(stmt)
            self._collect_uses(stmt.expr, self.blocks[cur].use)
            return cur, exits
        if isinstance(stmt, IfExpr):
            self.blocks[cur].statements.append(stmt.cond)
            self._collect_uses(stmt.cond, self.blocks[cur].use)
            # then branch
            then_entry, then_exits = self.build_expr_block(stmt.then_block)
            # else branch
            if isinstance(stmt.else_branch, Block):
                else_entry, else_exits = self.build_expr_block(stmt.else_branch)
            elif stmt.else_branch is None:
                else_entry, else_exits = None, []
            else:
                # treat as single statement block
                b = self.new_block()
                self.blocks[b].statements.append(stmt.else_branch)
                self._collect_uses(stmt.else_branch, self.blocks[b].use)
                else_entry, else_exits = b, [b]
            # wire
            self.blocks[cur].successors.append(then_entry)
            if else_entry is not None:
                self.blocks[cur].successors.append(else_entry)
            merge = self.new_block()
            for e in then_exits:
                self.blocks[e].successors.append(merge)
            if else_entry is not None:
                for e in else_exits:
                    self.blocks[e].successors.append(merge)
            else:
                self.blocks[cur].successors.append(merge)
            return merge, [merge]
        if isinstance(stmt, While):
            loop_head = self.new_block()
            self.blocks[cur].successors.append(loop_head)
            self.blocks[loop_head].statements.append(stmt.cond)
            self._collect_uses(stmt.cond, self.blocks[loop_head].use)
            body_entry, body_exits = (
                self.build_block(stmt.body)
                if isinstance(stmt.body, Block)
                else (self.new_block(), [])
            )
            self.blocks[loop_head].successors.append(body_entry)
            for e in body_exits:
                self.blocks[e].successors.append(loop_head)
            # exit edge: loop_head -> after loop (new block)
            after = self.new_block()
            self.blocks[loop_head].successors.append(after)
            return after, [after]
        if isinstance(stmt, IfLet):
            self.blocks[cur].statements.append(stmt.value)
            self._collect_uses(stmt.value, self.blocks[cur].use)
            then_entry, then_exits = self.build_block(stmt.then_block)
            if stmt.else_branch is None:
                else_entry, else_exits = None, []
            elif isinstance(stmt.else_branch, Block):
                else_entry, else_exits = self.build_expr_block(stmt.else_branch)
            else:
                b = self.new_block()
                self.blocks[b].statements.append(stmt.else_branch)
                self._collect_uses(stmt.else_branch, self.blocks[b].use)
                else_entry, else_exits = b, [b]
            self.blocks[cur].successors.append(then_entry)
            if else_entry is not None:
                self.blocks[cur].successors.append(else_entry)
            merge = self.new_block()
            for e in then_exits:
                self.blocks[e].successors.append(merge)
            if else_entry is not None:
                for e in else_exits:
                    self.blocks[e].successors.append(merge)
            else:
                self.blocks[cur].successors.append(merge)
            return merge, [merge]
        if isinstance(stmt, MatchExpr):
            self.blocks[cur].statements.append(stmt.scrutinee)
            self._collect_uses(stmt.scrutinee, self.blocks[cur].use)
            merge = self.new_block()
            for arm in stmt.arms:
                arm_entry, arm_exits = self.build_expr_block(arm.body)
                if arm.guard is not None:
                    self.blocks[arm_entry].statements.insert(0, arm.guard)
                    self._collect_uses(arm.guard, self.blocks[arm_entry].use)
                self.blocks[cur].successors.append(arm_entry)
                for e in arm_exits:
                    self.blocks[e].successors.append(merge)
            return merge, [merge]
        if isinstance(stmt, WhileLet):
            loop_head = self.new_block()
            self.blocks[cur].successors.append(loop_head)
            self.blocks[loop_head].statements.append(stmt.value)
            self._collect_uses(stmt.value, self.blocks[loop_head].use)
            body_entry, body_exits = (
                self.build_block(stmt.body)
                if isinstance(stmt.body, Block)
                else (self.new_block(), [])
            )
            self.blocks[loop_head].successors.append(body_entry)
            for e in body_exits:
                self.blocks[e].successors.append(loop_head)
            after = self.new_block()
            self.blocks[loop_head].successors.append(after)
            return after, [after]
        if isinstance(stmt, For):
            loop_head = self.new_block()
            self.blocks[cur].successors.append(loop_head)
            self.blocks[loop_head].statements.append(stmt.iter)
            self._collect_uses(stmt.iter, self.blocks[loop_head].use)
            body_entry, body_exits = (
                self.build_block(stmt.body)
                if isinstance(stmt.body, Block)
                else (self.new_block(), [])
            )
            self.blocks[loop_head].successors.append(body_entry)
            for e in body_exits:
                self.blocks[e].successors.append(loop_head)
            after = self.new_block()
            self.blocks[loop_head].successors.append(after)
            return after, [after]
        if isinstance(stmt, Loop):
            loop_head = self.new_block()
            self.blocks[cur].successors.append(loop_head)
            body_entry, body_exits = self.build_block(stmt.body)
            for e in body_exits:
                self.blocks[e].successors.append(loop_head)
            # Loop never exits normally; create an unreachable after block.
            after = self.new_block()
            return after, [after]
        # default: append
        self.blocks[cur].statements.append(stmt)
        return cur, exits

    def build_expr_block(self, expr_or_block: Any) -> tuple[int, list[int]]:
        if isinstance(expr_or_block, Block):
            return self.build_block(expr_or_block)
        b = self.new_block()
        self.blocks[b].statements.append(expr_or_block)
        self._collect_uses(expr_or_block, self.blocks[b].use)
        return b, [b]

    def _collect_uses(self, node: Any, out: set[str]) -> None:
        if not isinstance(node, Node):
            return
        from compiler.core.ast_nodes import Assign, LetStmt

        if isinstance(node, LetStmt):
            self._collect_uses(node.value, out)
            return
        if isinstance(node, Assign):
            self._collect_uses(node.value, out)
            if not (
                hasattr(node.target, "name")
                and type(node.target).__name__.endswith("Ident")
            ):
                self._collect_uses(node.target, out)
            return
        if (
            isinstance(node, object)
            and hasattr(node, "name")
            and type(node).__name__.endswith("Ident")
        ):
            out.add(node.name)
            return
        from dataclasses import fields, is_dataclass

        if is_dataclass(node) and not isinstance(node, type):
            for f in fields(node):
                if f.name in {"line", "col", "span"}:
                    continue
                val = getattr(node, f.name)
                for item in val if isinstance(val, list) else [val]:
                    self._collect_uses(item, out)


def compute_liveness(cfg: FunctionCFG) -> None:
    # Compute use/def per block already partially; ensure def for LetStmt.
    for b in cfg.blocks.values():
        b.use = set(b.use)
        b.defn = set(b.defn)
    # Iterate to fixed point.
    changed = True
    while changed:
        changed = False
        for b in cfg.blocks.values():
            new_out: set[str] = set()
            for succ in b.successors:
                if succ in cfg.blocks:
                    new_out |= cfg.blocks[succ].live_in
            if new_out != b.live_out:
                b.live_out = new_out
                changed = True
            new_in = b.use | (b.live_out - b.defn)
            if new_in != b.live_in:
                b.live_in = new_in
                changed = True


CURRENT_LIVE_AFTER: dict[int, set[str]] = {}
CFG_LAST_ERROR: str | None = None


def _uses(node: Any) -> set[str]:
    out: set[str] = set()
    if not isinstance(node, Node):
        return out
    from dataclasses import fields, is_dataclass

    from compiler.core.ast_nodes import Assign, CompoundAssign, LetStmt

    # Def sites are not uses: a `let x = ...` or `x = ...` defines `x`,
    # so counting the target as a use would keep `x` (and any borrow held
    # by `x`) live past the assignment and defeat NLL.
    if isinstance(node, LetStmt):
        out |= _uses(node.value)
        return out
    if isinstance(node, Assign):
        out |= _uses(node.value)
        # The target may be a complex place (e.g. `p.x = ...`); collect
        # reads inside it, but the defined root name is handled by _defs.
        if not (
            hasattr(node.target, "name")
            and type(node.target).__name__.endswith("Ident")
        ):
            out |= _uses(node.target)
        return out
    # CompoundAssign reads the old value of its target, so the target is a
    # use as well as a def.
    if isinstance(node, CompoundAssign):
        out |= _uses(node.target)
        out |= _uses(node.value)
        return out
    if is_dataclass(node) and not isinstance(node, type):
        for f in fields(node):
            if f.name in {"line", "col", "span"}:
                continue
            val = getattr(node, f.name)
            for item in val if isinstance(val, list) else [val]:
                out |= _uses(item)
    # Ident-like detection by attribute.
    if hasattr(node, "name") and type(node).__name__.endswith("Ident"):
        out.add(node.name)
    return out


def _defs(node: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(node, LetStmt) and hasattr(node.pattern, "name"):
        out.add(node.pattern.name)
    # Assign / CompoundAssign with Ident target
    from compiler.core.ast_nodes import Assign, CompoundAssign

    if (
        isinstance(node, (Assign, CompoundAssign))
        and isinstance(node.target, object)
        and hasattr(node.target, "name")
        and type(node.target).__name__.endswith("Ident")
    ):
        out.add(node.target.name)
    return out


def compute_node_live_after(fn: FnDecl) -> dict[int, set[str]]:
    cfg = build_cfg(fn) if False else None
    builder = CFGBuilder()
    cfg = builder.build(fn)
    compute_liveness(cfg)
    result: dict[int, set[str]] = {}
    for b in cfg.blocks.values():
        live = set(b.live_out)
        for stmt in reversed(b.statements):
            result[id(stmt)] = set(live)
            # Annotate descendant nodes too, so inner expressions (e.g. a
            # MethodCall inside an ExprStmt) can look up their live set.
            from dataclasses import fields, is_dataclass

            stack = [stmt]
            seen: set[int] = set()
            while stack:
                node = stack.pop()
                if not isinstance(node, Node) or id(node) in seen:
                    continue
                seen.add(id(node))
                result[id(node)] = set(live)
                if is_dataclass(node) and not isinstance(node, type):
                    for f in fields(node):
                        if f.name in {"line", "col", "span"}:
                            continue
                        val = getattr(node, f.name)
                        for item in val if isinstance(val, list) else [val]:
                            if isinstance(item, Node):
                                stack.append(item)
            uses = _uses(stmt)
            defs = _defs(stmt)
            live = uses | (live - defs)
    return result


def build_cfg(fn: FnDecl) -> FunctionCFG:
    builder = CFGBuilder()
    cfg = builder.build(fn)
    compute_liveness(cfg)
    return cfg
