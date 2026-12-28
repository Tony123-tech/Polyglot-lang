from __future__ import annotations

import threading
from dataclasses import fields, is_dataclass
from typing import Any

import backends.cfg as _cfg_mod
from backends.move_check import BORROWING_CALLS, BORROWING_MACROS, MoveError
from compiler.core.ast_nodes import (
    ArrayExpr,
    Assign,
    Block,
    Call,
    Closure,
    CompoundAssign,
    ExprStmt,
    Field,
    FnDecl,
    For,
    Ident,
    IfExpr,
    IfLet,
    ImplBlock,
    Index,
    LetStmt,
    LitStr,
    Loop,
    MacroCall,
    MatchExpr,
    MethodCall,
    Node,
    OptionSome,
    Paren,
    PatBinding,
    Path,
    PatIdent,
    PatRef,
    Program,
    RepeatArray,
    ResultErr,
    ResultOk,
    Return,
    StructDecl,
    StructLiteral,
    TupleExpr,
    TypeMask,
    TypeName,
    TypeRef,
    TypeTuple,
    TypeUnit,
    TypeVector,
    Unary,
    While,
    WhileLet,
)

# Methods that need `&mut self`. Calling one while a shared borrow of the same
# place is live is rustc's E0502, and the `for x in &v` case made it visible:
# the loop's borrow, not any binding, is what forbids the call.
_MUTATING_METHODS = frozenset(
    {
        "push",
        "pop",
        "insert",
        "remove",
        "clear",
        "sort",
        "sort_by",
        "extend",
        "truncate",
        "retain",
        "dedup",
        "resize",
        "append",
        "reverse",
        "swap",
        "fill",
        "drain",
    }
)

_COPY_TYPES = frozenset(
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
        "()",
    }
)


def _pattern_bindings(pat: Any) -> list[str]:
    names: list[str] = []
    stack = [pat]
    seen: set[int] = set()
    while stack:
        node = stack.pop()
        if not isinstance(node, Node) or id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, (PatIdent, PatBinding)):
            names.append(node.name)
        if is_dataclass(node):
            for f in fields(node):
                if f.name in {"line", "col", "span"}:
                    continue
                value = getattr(node, f.name)
                for item in value if isinstance(value, list) else [value]:
                    if isinstance(item, Node):
                        stack.append(item)
    return names


def _collect_idents(node: Any, out: set[str]) -> None:
    """Collect every ``Ident`` name anywhere under ``node``."""
    if isinstance(node, (list, tuple)):
        for item in node:
            _collect_idents(item, out)
        return
    if not isinstance(node, Node):
        return
    if isinstance(node, Ident):
        out.add(node.name)
        return
    from dataclasses import fields, is_dataclass

    if is_dataclass(node) and not isinstance(node, type):
        for f in fields(node):
            if f.name in {"line", "col", "span"}:
                continue
            _collect_idents(getattr(node, f.name), out)


def _collect_let_bindings(node: Any, out: set[str]) -> None:
    """Collect names bound by ``let`` anywhere under ``node``."""
    if isinstance(node, (list, tuple)):
        for item in node:
            _collect_let_bindings(item, out)
        return
    if not isinstance(node, Node):
        return
    if isinstance(node, LetStmt) and isinstance(node.pattern, (PatIdent, PatBinding)):
        out.add(node.pattern.name)
    from dataclasses import fields, is_dataclass

    if is_dataclass(node) and not isinstance(node, type):
        for f in fields(node):
            if f.name in {"line", "col", "span"}:
                continue
            _collect_let_bindings(getattr(node, f.name), out)


def _closure_captures(c: Closure) -> set[str]:
    """Names a closure reads from its enclosing scope."""
    used: set[str] = set()
    _collect_idents(c.body, used)
    bound: set[str] = set()
    for pat, _ty in c.params:
        bound |= set(_pattern_bindings(pat))
    _collect_let_bindings(c.body, bound)
    # Nested closures bind their own params; conservatively drop names that
    # are params of a nested closure by scanning for Closure nodes.
    stack: list[Any] = [c.body]
    seen: set[int] = set()
    while stack:
        node = stack.pop()
        if not isinstance(node, Node) or id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, Closure) and node is not c:
            for pat, _ty in node.params:
                bound |= set(_pattern_bindings(pat))
        if is_dataclass(node) and not isinstance(node, type):
            from dataclasses import fields

            for f in fields(node):
                if f.name in {"line", "col", "span"}:
                    continue
                val = getattr(node, f.name)
                for item in val if isinstance(val, list) else [val]:
                    if isinstance(item, Node):
                        stack.append(item)
    return used - bound


class BorrowError(MoveError):
    """A borrow/drop violation, reported through the shared ownership surface.

    Ownership is one language rule, so this reuses ``E009`` (SPEC 8.16) and
    carries the same fields as ``backends.move_check.MoveError``: ``name``,
    ``moved_at`` (the line that moved or dropped the value), ``line``/``col``
    of the use, and ``kind`` in {"drop", "double-drop", "moved", "borrow"}.

    ``headline`` is the one-line summary shown after the code. The reason
    repeats the detail (what happened, at which line); printing the reason in
    both slots made the first line and the second line say the same thing,
    which is neither compact nor useful.
    """

    code = "E009"

    def __init__(
        self,
        fn_name: str,
        reason: str,
        help_text: str,
        line: int,
        col: int,
        span: tuple[int, int] | None = None,
        *,
        kind: str = "borrow",
        name: str = "",
        moved_at: int = 0,
        headline: str | None = None,
        move_span: tuple[int, int] | None = None,
    ) -> None:
        self.fn_name, self.reason, self.help_text, self.line, self.col, self.span = (
            fn_name,
            reason,
            help_text,
            line,
            col,
            span,
        )
        self.headline = headline or reason
        self.kind = kind
        self.name = name
        self.moved_at = moved_at
        # Character span of the identifier that did the move/drop. It lets the
        # JSON `fix` payload insert `.clone()` at that spot, the same way
        # `MoveError.move_span` does for the move pass.
        self.move_span = move_span
        Exception.__init__(self, self.format())

    def format(self) -> str:
        at = f"at: line {self.line}, column {self.col}" + (
            f" (span {self.span[0]}..{self.span[1]})" if self.span else ""
        )
        note = "ownership rules enforced before lowering"
        return (
            f"error[{self.code}]: {self.headline}\n"
            f"  reason: {self.reason}\n"
            f"  help: {self.help_text}\n"
            f"  note: {note}\n"
            f"  {at}"
        )

    def __str__(self) -> str:
        return self.format()


# Structs whose declaration says `derive(Copy)`. `check_program_borrows`
# fills this in before it walks any function, because a copy struct behaves
# like a scalar everywhere it is used. It is thread-local: two concurrent
# checks (LSP, parallel tests) must not overwrite each other's set.
_COPY_STATE = threading.local()


def _extra_copy() -> frozenset[str]:
    return getattr(_COPY_STATE, "types", frozenset())


def _is_copy(ty: Any) -> bool:
    if ty is None or isinstance(ty, (TypeUnit, TypeRef)):
        return True
    if isinstance(ty, TypeTuple):
        return all(_is_copy(e) for e in ty.elems)
    if isinstance(ty, TypeMask):
        # N booleans: copying a mask copies bits.
        return True
    if isinstance(ty, TypeVector):
        # Lanes are copied, so the vector is copied when its element is.
        return _is_copy(ty.elem)
    return isinstance(ty, TypeName) and (
        ty.name in _COPY_TYPES or ty.name in _extra_copy() or ty.name == "PhantomData"
    )


def _is_owned(expr: Any, owned: set[str], ret_types: dict[str, Any]) -> bool:
    """Does this expression definitely produce a value that moves?

    `Copy` values (a `u64` from `_wadd`) never move, so calling them owned would
    report a move on every arithmetic helper -- the first full-suite run caught
    exactly that in `stdlib/random.poly`. A call is owned only when its callee's
    declared return type is known and non-`Copy`; an unknown callee is treated
    as non-owning, which loses a diagnostic rather than inventing one.
    """
    if isinstance(expr, Paren):
        return _is_owned(expr.inner, owned, ret_types)
    if isinstance(expr, Ident):
        return expr.name in owned
    if isinstance(expr, StructLiteral) and expr.path in _extra_copy():
        # A struct that derives `Copy` is duplicated on use, so building one
        # never puts a move obligation on the binding that holds it.
        return False
    if isinstance(
        expr,
        (
            LitStr,
            ArrayExpr,
            RepeatArray,
            StructLiteral,
            OptionSome,
            ResultOk,
            ResultErr,
        ),
    ):
        return True
    if isinstance(expr, TupleExpr):
        return any(_is_owned(e, owned, ret_types) for e in expr.elems)
    if isinstance(expr, Call):
        if isinstance(expr.func, Ident):
            if expr.func.name == "drop":
                return False
            if expr.func.name in ret_types:
                return not _is_copy(ret_types[expr.func.name])
        if isinstance(expr.func, Path):
            # `String::from`, `String::new`, `Vec::new` and friends build an
            # owned value; without this the pass did not track an unannotated
            # `let s = String::from("hi")` at all, so `drop(s)` followed by a
            # use of `s` was silently accepted here while the move pass
            # (which does know `String::from`) rejected the same program.
            segments = expr.func.segments
            if len(segments) == 2 and segments[0] in {"String", "Vec", "HashMap"}:
                return segments[1] in {"from", "new", "with_capacity"}
        return False
    return isinstance(expr, MethodCall) and expr.method in {
        "to_string",
        "to_vec",
        "clone",
        "new",
    }


def _max_line(node: Any) -> int:
    """The largest `line` anywhere under `node`, for a loop-body borrow span."""
    best = getattr(node, "line", 0) or 0
    if isinstance(node, (list, tuple)):
        for item in node:
            best = max(best, _max_line(item))
        return best
    if not is_dataclass(node) or isinstance(node, type):
        return best
    for field in fields(node):
        if field.name in {"line", "col", "span"}:
            continue
        best = max(best, _max_line(getattr(node, field.name)))
    return best


def _last_use_lines(node: Any, out: dict[str, int]) -> None:
    """Record the last line each name is read on, for bounded NLL.

    A borrow is dead once its holder is never read again, so a move or drop
    after that point is legal (rustc accepts it). Only the last use inside this
    function body is modelled; borrows that escape into a returned closure or a
    field are outside this pass (SPEC 8.16).
    """
    if isinstance(node, (list, tuple)):
        for item in node:
            _last_use_lines(item, out)
        return
    if not is_dataclass(node) or isinstance(node, type):
        return
    if isinstance(node, Ident):
        line = getattr(node, "line", 0) or 0
        out[node.name] = max(out.get(node.name, 0), line)
    for f in fields(node):
        if f.name in {"line", "col", "span"}:
            continue
        _last_use_lines(getattr(node, f.name), out)


def _return_nodes(root: Any) -> list[Any]:
    """Every `Return` under `root`, not descending into nested fns."""
    found: list[Any] = []
    stack: list[Any] = [root]
    seen: set[int] = set()
    while stack:
        node = stack.pop()
        if not isinstance(node, Node) or id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, Return):
            found.append(node)
        if isinstance(node, FnDecl):
            continue
        if is_dataclass(node):
            for f in fields(node):
                if f.name in {"line", "col", "span"}:
                    continue
                value = getattr(node, f.name)
                for item in value if isinstance(value, list) else [value]:
                    if isinstance(item, Node):
                        stack.append(item)
    return found


def _let_bound_names(block: Any) -> set[str]:
    """Names bound by `let` anywhere in the body, for the dangling-return rule."""
    bound: set[str] = set()
    stack: list[Any] = [block]
    seen: set[int] = set()
    while stack:
        node = stack.pop()
        if not isinstance(node, Node) or id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, LetStmt) and isinstance(
            node.pattern, (PatIdent, PatBinding)
        ):
            bound.add(node.pattern.name)
        if is_dataclass(node):
            for f in fields(node):
                if f.name in {"line", "col", "span"}:
                    continue
                value = getattr(node, f.name)
                for item in value if isinstance(value, list) else [value]:
                    if isinstance(item, Node):
                        stack.append(item)
    return bound


def check_function_borrows(
    fn: FnDecl,
    ret_types: dict[str, Any] | None = None,
    struct_fields: dict[str, dict[str, Any]] | None = None,
) -> None:
    if fn.body is None:
        return
    _cfg_mod.CURRENT_LIVE_AFTER.clear()
    try:
        _cfg_mod.CURRENT_LIVE_AFTER.update(_cfg_mod.compute_node_live_after(fn))
    except Exception as exc:
        _cfg_mod.CFG_LAST_ERROR = str(exc)
    ret_types = ret_types or {}
    struct_fields = struct_fields or {}
    states: dict[str, str] = {}
    state_at: dict[str, int] = {}
    state_span: dict[str, tuple[int, int]] = {}
    owned: set[str] = set()
    types: dict[str, Any] = {}
    moved_fields: dict[str, set[str]] = {}
    borrows: dict[str, list[str]] = {}
    holder_of: dict[str, str] = {}
    borrow_mut: dict[str, bool] = {}
    last_use: dict[str, int] = {}
    loop_reentry = False
    _last_use_lines(fn.body, last_use)
    for p in fn.params:
        if isinstance(p.pattern, PatRef):
            continue
        n = p.pattern.name if isinstance(p.pattern, (PatIdent, PatBinding)) else None
        if n and n != "self":
            states[n] = "alive"
            types[n] = p.ty
            # `own s: String` takes ownership even when the type itself is
            # Copy-shaped; the callee still destroys it at the end.
            if p.is_owned or (p.ty is not None and not _is_copy(p.ty)):
                owned.add(n)

    def fail(
        r: str,
        h: str,
        node: Node,
        *,
        kind: str = "borrow",
        name: str = "",
        moved_at: int = 0,
        headline: str | None = None,
        move_span: tuple[int, int] | None = None,
    ) -> None:
        if loop_reentry and kind == "moved" and moved_at and moved_at == node.line:
            # Second pass over a loop body, re-entering at the very statement
            # that did the move: the join at the loop header already carries
            # the move to whatever uses the value afterwards, and the move
            # pass reports that pair. Raising here would blame the loop body
            # instead and break the identical-five-lines parity contract.
            # A `drop` in a loop body is kept (see test_ownership_drop): there
            # the second release really is the illegal one.
            return
        raise BorrowError(
            fn.name,
            r,
            h,
            node.line,
            node.col,
            getattr(node, "span", None),
            kind=kind,
            name=name,
            moved_at=moved_at,
            headline=headline,
            move_span=move_span or getattr(node, "span", None),
        )

    def place_path(expr: Any) -> str | None:
        """Return the dotted place for an Ident or a field chain."""
        if isinstance(expr, Ident):
            return expr.name
        if isinstance(expr, Field):
            base = place_path(expr.receiver)
            return f"{base}.{expr.name}" if base else None
        if isinstance(expr, Index):
            # `v[i] = ...` mutates the container, so it conflicts with any
            # borrow of `v` (or of a field of `v`).
            return place_path(expr.receiver)
        if isinstance(expr, Unary) and expr.op == "*":
            # `*p = ...` writes through `p`, so it conflicts with borrows of `p`.
            return place_path(expr.operand)
        return None

    def path_conflicts(left: str, right: str) -> bool:
        """Whether two places overlap: equal or ancestor/descendant.

        Two distinct fields of one struct are disjoint places: `p.x` and
        `p.y` may be borrowed mutably at the same time. The prefix test
        therefore only treats a *field chain* as an ancestor when the
        shorter place is the receiver itself (`p` vs `p.x`); `p.x` is not an
        ancestor of `p.y`.
        """
        return (
            left == right
            or left.startswith(right + ".")
            or right.startswith(left + ".")
        )

    def live_borrows(n: str, node: Any) -> list[str]:
        result: list[str] = []
        live_set = _cfg_mod.CURRENT_LIVE_AFTER.get(id(node))
        for path, holders in borrows.items():
            if not path_conflicts(n, path):
                continue
            if live_set is not None:
                chosen = []
                for h in holders:
                    if h.startswith("__for_borrow_"):
                        if last_use.get(h, 0) > getattr(node, "line", 0):
                            chosen.append(h)
                    elif h in live_set:
                        chosen.append(h)
                result.extend(chosen)
            else:
                result.extend(
                    h for h in holders if last_use.get(h, 0) > getattr(node, "line", 0)
                )
        return result

    def check_target_borrow(place: str, node: Node) -> None:
        """Raise if `place` is borrowed while being mutated."""
        live = live_borrows(place, node)
        if not live:
            return
        holder = live[0]
        until = last_use.get(holder, 0)
        fail(
            f"`{place}` is borrowed by `{holder}`, which is still live here "
            f"(last use at line {until})",
            f"assign to `{place}` after line {until}, once `{holder}` is no "
            f"longer used",
            node,
            name=place,
            moved_at=getattr(node, "line", 0),
            headline=f"cannot assign to `{place}` while it is borrowed",
        )

    def mark_partial_move(base: str, field: str) -> None:
        if base not in owned or base not in types:
            return
        base_ty = types.get(base)
        if not isinstance(base_ty, TypeName) or base_ty.name not in struct_fields:
            return
        ft = struct_fields[base_ty.name].get(field)
        if ft is None or _is_copy(ft):
            return
        moved_fields.setdefault(base, set()).add(field)

    def release(h: str) -> None:
        borrow_mut.pop(h, None)
        t = holder_of.pop(h, None)
        if t and t in borrows:
            if h in borrows[t]:
                borrows[t].remove(h)
            if not borrows[t]:
                del borrows[t]

    def readable(
        n: str,
        node: Node,
        *,
        new_borrow: bool = False,
        check_borrows: bool = True,
    ) -> None:
        if moved_fields.get(n):
            fail(
                f"`{n}` was partially moved and is used as a whole value",
                f"use a field of `{n}` that was not moved, or clone before the move",
                node,
                kind="moved",
                name=n,
                moved_at=state_at.get(n, 0),
                headline=f"use of partially moved value: `{n}`",
            )
        state = states.get(n)
        moved_line = state_at.get(n, 0)
        if state == "dropped":
            fail(
                f"`{n}` was released by `drop({n})` at line {moved_line} and is "
                f"used again at line {node.line}",
                f"delete the use at line {node.line}, or move `drop({n})` after "
                f"the last line that still needs `{n}`",
                node,
                kind="drop",
                name=n,
                moved_at=moved_line,
                headline=f"use of dropped value: `{n}`",
                move_span=state_span.get(n),
            )
        if state == "moved":
            fail(
                f"`{n}` was moved at line {moved_line} and is used again at "
                f"line {node.line}",
                f"at line {moved_line} write `{n}.clone()` to keep the use at "
                f"line {node.line}, or lend the value instead (`&{n}`) if the "
                f"callee takes a reference",
                node,
                kind="moved",
                name=n,
                moved_at=moved_line,
                headline=f"use of moved value: `{n}`",
                move_span=state_span.get(n),
            )

        if not check_borrows:
            return

        # A place under a live `&mut` belongs to that borrow: reading it, let
        # alone borrowing it again, is the conflict rustc calls E0499/E0502.
        # `new_borrow` marks the creation site (`&mut v`), where the headline
        # has to say "cannot borrow twice" rather than "cannot use".
        for holder in live_borrows(n, node):
            if borrow_mut.get(holder, False) and holder != n:
                if holder.startswith("__for_borrow_"):
                    loop_line = holder.rsplit("_", 1)[-1]
                    fail(
                        f"the `for` loop at line {loop_line} borrows `{n}` "
                        f"mutably for its whole body, so nothing else may "
                        f"touch it inside the loop",
                        "end the loop before using the value again, or iterate "
                        "over an index instead of a borrow",
                        node,
                        name=n,
                        moved_at=node.line,
                        headline=f"cannot use `{n}` while the `for` loop "
                        f"borrows it mutably",
                    )
                if new_borrow:
                    fail(
                        f"`{n}` is already mutably borrowed by `{holder}`, "
                        f"which is still live here "
                        f"(last use at line {last_use.get(holder, 0)})",
                        f"end the borrow `{holder}` before borrowing `{n}` again",
                        node,
                        name=n,
                        moved_at=node.line,
                        headline=f"cannot borrow `{n}` twice",
                    )
                fail(
                    f"`{n}` is mutably borrowed by `{holder}`, which is still "
                    f"live here (last use at line {last_use.get(holder, 0)})",
                    f"move the use after line {last_use.get(holder, 0)}, or end "
                    f"the borrow `{holder}` first",
                    node,
                    name=n,
                    moved_at=node.line,
                    headline=f"cannot use `{n}` while it is mutably borrowed",
                )

    def consume(n: str, act: str, node: Node) -> None:
        if act == "drop" and states.get(n) == "dropped":
            released = state_at.get(n, 0)
            fail(
                f"`{n}` was already released by `drop({n})` at line {released}, "
                f"and line {node.line} drops it again",
                f"delete the second `drop({n})` at line {node.line}; one release "
                f"is enough",
                node,
                kind="double-drop",
                name=n,
                moved_at=released,
                headline=f"cannot drop `{n}` twice",
                move_span=state_span.get(n),
            )
        readable(n, node)
        live = live_borrows(n, node)
        if live:
            holder = live[0]
            until = last_use.get(holder, 0)
            fail(
                f"`{n}` is borrowed by `{holder}`, which is still live here "
                f"(last use at line {until})",
                f"move or drop `{n}` after line {until}, or stop using "
                f"`{holder}` before it",
                node,
                kind="borrow",
                name=n,
                moved_at=node.line,
                headline=f"cannot {act} `{n}` while it is borrowed by `{holder}`",
            )
        if n in owned:
            states[n] = "dropped" if act == "drop" else "moved"
            state_at[n] = node.line
            # Point at the identifier, not the whole `drop(x)` call: the frame
            # underlines the binding, and the fix hint inserts after it.
            span_node: Any = node
            if (
                act == "drop"
                and isinstance(node, Call)
                and len(node.args) == 1
                and isinstance(node.args[0], Ident)
            ):
                span_node = node.args[0]
            span = getattr(span_node, "span", None)
            state_span[n] = (int(span[0]), int(span[1])) if span else None

    def v_expr(e: Any) -> None:
        nonlocal loop_reentry, owned, borrows, holder_of, borrow_mut, states
        if not isinstance(e, Node):
            return
        if isinstance(e, Paren):
            return v_expr(e.inner)
        if isinstance(e, Field):
            base = place_path(e.receiver)
            if base is not None:
                if states.get(base) == "moved":
                    fail(
                        f"`{base}` was moved and is used again at line {e.line}",
                        f"clone `{base}` before the move, or reorder the use",
                        e,
                        kind="moved",
                        name=base,
                        moved_at=state_at.get(base, 0),
                        headline=f"use of moved value: `{base}`",
                    )
                if states.get(base) == "dropped":
                    fail(
                        f"`{base}` was dropped and is used again at line {e.line}",
                        f"delete the use or move `drop({base})` later",
                        e,
                        kind="drop",
                        name=base,
                        moved_at=state_at.get(base, 0),
                        headline=f"use of dropped value: `{base}`",
                    )
                if base in moved_fields and e.name in moved_fields[base]:
                    fail(
                        f"field `{e.name}` of `{base}` was moved",
                        "clone the field before the move, or reorder the use",
                        e,
                        kind="moved",
                        name=base,
                        moved_at=state_at.get(base, 0),
                        headline=f"use of moved value: `{base}.{e.name}`",
                    )
                # Borrows of the base conflict with reading a field.
                for holder in live_borrows(base, e):
                    if borrow_mut.get(holder, False):
                        fail(
                            f"`{base}` is mutably borrowed by `{holder}`",
                            f"end the borrow before reading `{base}.{e.name}`",
                            e,
                            name=base,
                            moved_at=e.line,
                            headline=f"cannot read `{base}.{e.name}` while "
                            f"mutably borrowed",
                        )
            if isinstance(e.receiver, Ident):
                # State already checked above; skip readable() to avoid
                # rejecting a partially moved base.
                pass
            else:
                v_expr(e.receiver)
            return
        if isinstance(e, Ident):
            return readable(e.name, e)
        if isinstance(e, Unary):
            if e.op in {"&", "&mut"} and isinstance(e.operand, Ident):
                return readable(e.operand.name, e, new_borrow=True)
            return v_expr(e.operand)
        if isinstance(e, Call):
            if isinstance(e.func, Path) and e.func.segments in (
                ["mem", "forget"],
                ["std", "mem", "forget"],
            ):
                # `mem::forget(x)` takes `x` by value like `drop(x)`: the
                # binding ends here, and using it afterwards is a move error.
                if len(e.args) != 1:
                    fail(
                        "`mem::forget` expects 1 argument",
                        "call `mem::forget(x)`",
                        e,
                    )
                a = e.args[0]
                if isinstance(a, Ident):
                    return consume(a.name, "move", e)
                return v_expr(a)
            if isinstance(e.func, Ident) and e.func.name == "drop":
                if len(e.args) != 1:
                    fail("`drop` expects 1 argument", "call `drop(x)`", e)
                a = e.args[0]
                if isinstance(a, Unary) and a.op in {"&", "&mut"}:
                    return v_expr(a)
                if isinstance(a, Ident):
                    return consume(a.name, "drop", e)
                return v_expr(a)
            if isinstance(e.func, Ident) and e.func.name in BORROWING_CALLS:
                v_expr(e.func)
                for a in e.args:
                    v_expr(a)
                return
            v_expr(e.func)
            for a in e.args:
                if isinstance(a, Unary) and a.op in {"&", "&mut"}:
                    v_expr(a)
                elif isinstance(a, Field):
                    v_expr(a)
                    base = place_path(a.receiver)
                    if base is not None:
                        mark_partial_move(base, a.name)
                elif isinstance(a, Ident) and a.name in owned:
                    consume(a.name, "move", a)
                else:
                    v_expr(a)
            return

        def argument(inner: Any) -> None:
            if isinstance(inner, Unary) and inner.op in {"&", "&mut"}:
                v_expr(inner)
            elif isinstance(inner, Ident) and inner.name in owned:
                consume(inner.name, "move", inner)
            else:
                v_expr(inner)

        if isinstance(e, (OptionSome, ResultOk, ResultErr)):
            # Building `Some(s)` / `Ok(s)` / `Err(s)` moves `s` into the
            # constructor; the old dataclass fall-through only read it.
            return argument(e.value)
        if isinstance(e, TupleExpr):
            for item in e.elems:
                argument(item)
            return
        if isinstance(e, ArrayExpr):
            for item in e.elems:
                argument(item)
            return
        if isinstance(e, StructLiteral):
            for _name, value in e.fields:
                argument(value)
            if e.rest is not None:
                argument(e.rest)
            return
        if isinstance(e, MacroCall):
            if isinstance(e.args, str):
                return
            borrow = e.path.split("::")[-1] in BORROWING_MACROS
            for a in e.args:
                if isinstance(a, Unary) and a.op in {"&", "&mut"}:
                    v_expr(a)
                elif isinstance(a, Field):
                    v_expr(a)
                    base = place_path(a.receiver)
                    if base is not None and not borrow:
                        mark_partial_move(base, a.name)
                elif isinstance(a, Ident) and a.name in owned and not borrow:
                    consume(a.name, "move", a)
                else:
                    v_expr(a)
            return
        if isinstance(e, MethodCall):
            if e.method in _MUTATING_METHODS:
                place = place_path(e.receiver)
                if place is not None:
                    shared = [
                        h
                        for h in live_borrows(place, e)
                        if not borrow_mut.get(h, False)
                    ]
                    if shared:
                        if shared[0].startswith("__for_borrow_"):
                            fail(
                                f"the `for` loop at line "
                                f"{shared[0].rsplit('_', 1)[-1]} borrows "
                                f"`{place}` for its whole body, and "
                                f"`{e.method}` needs it mutably",
                                "collect the changes and apply them after the "
                                "loop, or iterate over a copy",
                                e,
                                name=place,
                                moved_at=e.line,
                                headline=f"cannot borrow `{place}` as mutable "
                                f"while the `for` loop borrows it",
                            )
                        until = last_use.get(shared[0], 0)
                        fail(
                            f"`{place}` is borrowed by `{shared[0]}`, which is "
                            f"still live here (last use at line {until}), and "
                            f"`{e.method}` needs it mutably",
                            f"end the borrow before line {e.line}, or move the "
                            f"`{e.method}` after line {until}",
                            e,
                            name=place,
                            moved_at=e.line,
                            headline=f"cannot borrow `{place}` as mutable "
                            f"because it is also borrowed as immutable",
                        )
            readable(e.receiver.name, e.receiver) if isinstance(
                e.receiver, Ident
            ) else v_expr(e.receiver)
            for a in e.args:
                if isinstance(a, Unary) and a.op in {"&", "&mut"}:
                    v_expr(a)
                elif isinstance(a, Field):
                    v_expr(a)
                    base = place_path(a.receiver)
                    if base is not None:
                        mark_partial_move(base, a.name)
                elif isinstance(a, Ident) and a.name in owned:
                    consume(a.name, "move", a)
                else:
                    v_expr(a)
            return
        if isinstance(e, Index):
            readable(e.receiver.name, e.receiver) if isinstance(
                e.receiver, Ident
            ) else v_expr(e.receiver)
            return v_expr(e.index)
        if isinstance(e, CompoundAssign):
            v_expr(e.value)
            if isinstance(e.target, Ident):
                n = e.target.name
                check_target_borrow(n, e)
                # Compound assignment reads the old value, so an owned RHS
                # that is itself moved would already have been consumed above.
                if isinstance(e.value, Ident) and e.value.name in owned:
                    consume(e.value.name, "move", e.value)
                release(n)
                if n in states:
                    states[n] = "alive"
            else:
                place = place_path(e.target)
                if place is not None:
                    check_target_borrow(place, e)
                v_expr(e.target)
            return
        if isinstance(e, Assign):
            v_expr(e.value)
            if isinstance(e.value, Ident) and e.value.name in owned:
                consume(e.value.name, "move", e.value)
            if isinstance(e.value, Field):
                base = place_path(e.value.receiver)
                if base is not None:
                    mark_partial_move(base, e.value.name)
            if isinstance(e.target, Ident):
                n = e.target.name
                check_target_borrow(n, e)
                release(n)
                if n in states:
                    states[n] = "alive"
                    if _is_owned(e.value, owned, ret_types):
                        owned.add(n)
                    else:
                        owned.discard(n)
            else:
                place = place_path(e.target)
                if place is not None:
                    check_target_borrow(place, e)
                v_expr(e.target)
            return
        if isinstance(e, IfLet):
            v_expr(e.value)
            base = dict(states)
            base_owned = set(owned)
            base_borrows = {k: list(v) for k, v in borrows.items()}
            base_holder = dict(holder_of)
            base_mut = dict(borrow_mut)
            # then branch with pattern bindings
            states.clear()
            states.update(base)
            owned.clear()
            owned.update(base_owned)
            borrows.clear()
            borrows.update(base_borrows)
            holder_of.clear()
            holder_of.update(base_holder)
            borrow_mut.clear()
            borrow_mut.update(base_mut)
            bindings = _pattern_bindings(e.pattern)
            for name in bindings:
                release(name)
                states[name] = "alive"
                owned.discard(name)
            v_blk(e.then_block)
            for name in bindings:
                release(name)
                states.pop(name, None)
                owned.discard(name)
            ts = dict(states)
            ts_owned = set(owned)
            ts_borrows = {k: list(v) for k, v in borrows.items()}
            ts_holder = dict(holder_of)
            ts_mut = dict(borrow_mut)
            # else branch
            states.clear()
            states.update(base)
            owned.clear()
            owned.update(base_owned)
            borrows.clear()
            borrows.update(base_borrows)
            holder_of.clear()
            holder_of.update(base_holder)
            borrow_mut.clear()
            borrow_mut.update(base_mut)
            if isinstance(e.else_branch, Block):
                v_blk(e.else_branch)
            elif e.else_branch is not None:
                v_expr(e.else_branch)
            es = dict(states)
            es_owned = set(owned)
            es_borrows = {k: list(v) for k, v in borrows.items()}
            es_holder = dict(holder_of)
            es_mut = dict(borrow_mut)
            # join
            states.clear()
            states.update(base)
            for k in base:
                states[k] = (
                    "dropped"
                    if "dropped" in (ts.get(k), es.get(k))
                    else ("moved" if "moved" in (ts.get(k), es.get(k)) else "alive")
                )
            owned.clear()
            owned.update(base_owned & ts_owned & es_owned)
            borrows.clear()
            all_places = set(base_borrows) | set(ts_borrows) | set(es_borrows)
            for place in all_places:
                holders = []
                for src in (base_borrows, ts_borrows, es_borrows):
                    for h in src.get(place, []):
                        if h not in holders:
                            holders.append(h)
                if holders:
                    borrows[place] = holders
            merged_holder = {}
            merged_mut = {}
            for src in (base_holder, ts_holder, es_holder):
                for h, p in src.items():
                    merged_holder[h] = p
            for src in (base_mut, ts_mut, es_mut):
                for h, m in src.items():
                    merged_mut[h] = m
            holder_of.clear()
            borrow_mut.clear()
            for h, p in merged_holder.items():
                if p in borrows and h in borrows[p]:
                    holder_of[h] = p
                    if h in merged_mut:
                        borrow_mut[h] = merged_mut[h]
            return
        if isinstance(e, IfExpr):
            v_expr(e.cond)
            base = dict(states)
            base_owned = set(owned)
            base_borrows = {k: list(v) for k, v in borrows.items()}
            base_holder = dict(holder_of)
            base_mut = dict(borrow_mut)
            v_blk(e.then_block)
            ts = dict(states)
            ts_owned = set(owned)
            ts_borrows = {k: list(v) for k, v in borrows.items()}
            ts_holder = dict(holder_of)
            ts_mut = dict(borrow_mut)
            states.clear()
            states.update(base)
            owned.clear()
            owned.update(base_owned)
            borrows.clear()
            borrows.update(base_borrows)
            holder_of.clear()
            holder_of.update(base_holder)
            borrow_mut.clear()
            borrow_mut.update(base_mut)
            if isinstance(e.else_branch, Block):
                v_blk(e.else_branch)
            elif e.else_branch is not None:
                v_expr(e.else_branch)
            es = dict(states)
            es_owned = set(owned)
            es_borrows = {k: list(v) for k, v in borrows.items()}
            es_holder = dict(holder_of)
            es_mut = dict(borrow_mut)
            states.clear()
            states.update(base)
            for k in base:
                states[k] = (
                    "dropped"
                    if "dropped" in (ts.get(k), es.get(k))
                    else ("moved" if "moved" in (ts.get(k), es.get(k)) else "alive")
                )
            # Join ownership conservatively.
            owned.clear()
            owned.update(base_owned & ts_owned & es_owned)
            # Join borrows conservatively: a borrow live on any path
            # keeps the place borrowed after the if.
            borrows.clear()
            all_places = set(base_borrows) | set(ts_borrows) | set(es_borrows)
            for place in all_places:
                holders = []
                for src in (base_borrows, ts_borrows, es_borrows):
                    for h in src.get(place, []):
                        if h not in holders:
                            holders.append(h)
                if holders:
                    borrows[place] = holders
            merged_holder = {}
            merged_mut = {}
            for src in (base_holder, ts_holder, es_holder):
                for h, p in src.items():
                    merged_holder[h] = p
            for src in (base_mut, ts_mut, es_mut):
                for h, m in src.items():
                    merged_mut[h] = m
            holder_of.clear()
            borrow_mut.clear()
            for h, p in merged_holder.items():
                if p in borrows and h in borrows[p]:
                    holder_of[h] = p
                    if h in merged_mut:
                        borrow_mut[h] = merged_mut[h]
            return
        if isinstance(e, MatchExpr):
            v_expr(e.scrutinee)
            base = dict(states)
            base_owned = set(owned)
            base_borrows = {k: list(v) for k, v in borrows.items()}
            base_holder = dict(holder_of)
            base_mut = dict(borrow_mut)
            arm_states: list[dict[str, str]] = []
            arm_owned: list[set[str]] = []
            arm_borrows: list[dict[str, list[str]]] = []
            arm_holders: list[dict[str, str]] = []
            arm_muts: list[dict[str, bool]] = []
            for arm in e.arms:
                states.clear()
                states.update(base)
                owned.clear()
                owned.update(base_owned)
                borrows.clear()
                borrows.update(base_borrows)
                holder_of.clear()
                holder_of.update(base_holder)
                borrow_mut.clear()
                borrow_mut.update(base_mut)
                bindings = _pattern_bindings(arm.pattern)
                for name in bindings:
                    release(name)
                    states[name] = "alive"
                    owned.discard(name)
                if arm.guard is not None:
                    v_expr(arm.guard)
                if isinstance(arm.body, Block):
                    v_blk(arm.body)
                else:
                    v_expr(arm.body)
                for name in bindings:
                    release(name)
                    states.pop(name, None)
                    owned.discard(name)
                arm_states.append(dict(states))
                arm_owned.append(set(owned))
                arm_borrows.append({k: list(v) for k, v in borrows.items()})
                arm_holders.append(dict(holder_of))
                arm_muts.append(dict(borrow_mut))
            states.clear()
            states.update(base)
            owned.clear()
            owned.update(base_owned)
            borrows.clear()
            borrows.update(base_borrows)
            holder_of.clear()
            holder_of.update(base_holder)
            borrow_mut.clear()
            borrow_mut.update(base_mut)
            if arm_states:
                for k in base:
                    vals = [s.get(k, base[k]) for s in arm_states]
                    states[k] = (
                        "dropped"
                        if "dropped" in vals
                        else ("moved" if "moved" in vals else "alive")
                    )
                # Ownership: only if owned on every arm.
                for v in arm_owned:
                    owned &= v
                # Borrows: conservative union across arms.
                all_places = set(base_borrows)
                for ab in arm_borrows:
                    all_places |= set(ab)
                borrows.clear()
                for place in all_places:
                    holders = []
                    for src in [base_borrows] + arm_borrows:
                        for h in src.get(place, []):
                            if h not in holders:
                                holders.append(h)
                    if holders:
                        borrows[place] = holders
                # Rebuild holder_of/borrow_mut as a conservative union.
                merged_holder = {}
                merged_mut = {}
                for src in [base_holder] + arm_holders:
                    for h, pl in src.items():
                        merged_holder[h] = pl
                for src in [base_mut] + arm_muts:
                    for h, m in src.items():
                        merged_mut[h] = m
                holder_of.clear()
                borrow_mut.clear()
                for h, pl in merged_holder.items():
                    if pl in borrows and h in borrows[pl]:
                        holder_of[h] = pl
                        if h in merged_mut:
                            borrow_mut[h] = merged_mut[h]
            return
        if isinstance(e, Closure):
            # Save the enclosing scope: a closure body is checked in its own
            # scope and must not mutate the caller's borrow/ownership state.
            saved_states = dict(states)
            saved_state_at = dict(state_at)
            saved_state_span = dict(state_span)
            saved_owned = set(owned)
            saved_borrows = {k: list(v) for k, v in borrows.items()}
            saved_holder = dict(holder_of)
            saved_mut = dict(borrow_mut)
            saved_moved = {k: set(v) for k, v in moved_fields.items()}
            saved_types = dict(types)
            captures = _closure_captures(e)
            # Bind the closure's own parameters.
            states.clear()
            states.update(saved_states)
            state_at.clear()
            state_at.update(saved_state_at)
            state_span.clear()
            state_span.update(saved_state_span)
            owned.clear()
            owned.update(saved_owned)
            borrows.clear()
            borrows.update(saved_borrows)
            holder_of.clear()
            holder_of.update(saved_holder)
            borrow_mut.clear()
            borrow_mut.update(saved_mut)
            moved_fields.clear()
            moved_fields.update({k: set(v) for k, v in saved_moved.items()})
            types.clear()
            types.update(saved_types)
            for pat, ty in e.params:
                for name in _pattern_bindings(pat):
                    release(name)
                    states[name] = "alive"
                    if ty is not None and not _is_copy(ty):
                        owned.add(name)
                    else:
                        owned.discard(name)
            if isinstance(e.body, Block):
                v_blk(e.body)
            else:
                v_expr(e.body)
            # A closure that hands back a reference to one of its own
            # locals dangles once the closure is called later.
            if isinstance(e.body, Unary) and e.body.op in {"&", "&mut"}:
                place = place_path(e.body.operand)
                if place is not None:
                    root = place.split(".", 1)[0]
                    locals_: set[str] = set()
                    _collect_let_bindings(e.body, locals_)
                    if root in locals_:
                        fail(
                            f"`{e.body.op} {place}` returns a reference to "
                            f"`{root}`, which stops existing when the "
                            f"closure returns",
                            "return a value the caller owns, or a reference "
                            "that was passed in",
                            e.body,
                            name=root,
                            moved_at=e.body.line,
                            headline="cannot return a reference to a local",
                        )
            # Restore the caller's scope.
            states.clear()
            states.update(saved_states)
            state_at.clear()
            state_at.update(saved_state_at)
            state_span.clear()
            state_span.update(saved_state_span)
            owned.clear()
            owned.update(saved_owned)
            borrows.clear()
            borrows.update(saved_borrows)
            holder_of.clear()
            holder_of.update(saved_holder)
            borrow_mut.clear()
            borrow_mut.update(saved_mut)
            moved_fields.clear()
            moved_fields.update({k: set(v) for k, v in saved_moved.items()})
            types.clear()
            types.update(saved_types)
            # A `move` closure snapshots its captures at creation, so the
            # captured bindings become moved in the caller.
            if e.is_move:
                for name in captures:
                    if name in owned:
                        consume(name, "move", e)
            return
        if isinstance(e, (While, WhileLet, For, Loop)):
            if isinstance(e, While):
                v_expr(e.cond)
            elif isinstance(e, WhileLet):
                v_expr(e.value)
            elif isinstance(e, For):
                v_expr(e.iter)
            # A loop needs a header fixpoint, not a single pass: a body that
            # reassigns a value before moving it is fine, and only the second
            # iteration can tell. Run the body once from the entry state, join
            # the two states at the top of the loop, then run it again -- any
            # violation the second pass reports is real on every later
            # iteration.
            if isinstance(e, For):
                # The loop variable is bound by the pattern on every
                # iteration; without registering it a `drop(x)` inside the
                # body looked like an unknown name.
                for name in _pattern_bindings(e.pattern):
                    release(name)
                    states[name] = "alive"
                    owned.discard(name)
            if isinstance(e, WhileLet):
                for name in _pattern_bindings(e.pattern):
                    release(name)
                    states[name] = "alive"
                    owned.discard(name)
            for_holder: str | None = None
            if (
                isinstance(e, For)
                and isinstance(e.iter, Unary)
                and e.iter.op in {"&", "&mut"}
            ):
                place = place_path(e.iter.operand)
                if place is not None:
                    for_holder = f"__for_borrow_{e.line}"
                    release(for_holder)
                    borrows.setdefault(place, []).append(for_holder)
                    borrow_mut[for_holder] = e.iter.op == "&mut"
                    holder_of[for_holder] = place
                    # `live_borrows` asks `last_use > at`, so the last line of
                    # the body needs one extra to still count as live there.
                    last_use[for_holder] = (_max_line(e.body) or e.line) + 1
            pre = dict(states)
            pre_owned = set(owned)
            pre_borrows = {k: list(v) for k, v in borrows.items()}
            pre_holder = dict(holder_of)
            pre_mut = dict(borrow_mut)
            v_blk(e.body)
            tail = dict(states)
            header: dict[str, str] = {}
            for k, value in pre.items():
                a, b = value, tail.get(k, value)
                header[k] = (
                    "dropped"
                    if "dropped" in (a, b)
                    else ("moved" if "moved" in (a, b) else "alive")
                )
            states.clear()
            states.update(header)
            loop_reentry = True
            try:
                # The condition runs again on every iteration, so a value
                # released in the body is read here on the second pass.
                if isinstance(e, While):
                    v_expr(e.cond)
                elif isinstance(e, WhileLet):
                    v_expr(e.value)
                v_blk(e.body)
            finally:
                loop_reentry = False
                if for_holder is not None:
                    release(for_holder)
            # Restore borrow state: borrows/ownership created inside the loop
            # do not survive it; only ownership loss (moved) propagates.
            owned.clear()
            owned.update(pre_owned & owned)
            borrows.clear()
            borrows.update(pre_borrows)
            holder_of.clear()
            holder_of.update(pre_holder)
            borrow_mut.clear()
            borrow_mut.update(pre_mut)
            return
        if isinstance(e, Block):
            return v_blk(e)
        if is_dataclass(e):
            for f in fields(e):
                if f.name not in {"line", "col", "span"}:
                    val = getattr(e, f.name)
                    for item in val if isinstance(val, list) else [val]:
                        v_expr(item)

    def v_blk(blk: Block) -> None:
        before = set(states)
        outer_states = dict(states)
        outer_owned = set(owned)
        shadowed: dict[
            str,
            tuple[
                str,
                int,
                tuple[int, int] | None,
                bool,
                str | None,
                bool,
                Any,
                set[str] | None,
            ],
        ] = {}
        for s in blk.stmts:
            if isinstance(s, LetStmt):
                n = (
                    s.pattern.name
                    if isinstance(s.pattern, (PatIdent, PatBinding))
                    else None
                )
                v = s.value
                if n and n in outer_states and n not in shadowed:
                    # `let text = ...` inside a block shadows the outer
                    # `text`: remember the outer binding and put it back when
                    # the block ends.
                    shadowed[n] = (
                        outer_states[n],
                        state_at.get(n, 0),
                        state_span.get(n),
                        n in outer_owned,
                        holder_of.get(n),
                        borrow_mut.get(n, False),
                        types.get(n),
                        moved_fields.get(n),
                    )
                if (
                    n
                    and isinstance(v, Unary)
                    and v.op in {"&", "&mut"}
                    and (place := place_path(v.operand)) is not None
                ):
                    root = place.split(".", 1)[0]
                    # Check the root's move/drop state, but not the root's
                    # whole-value borrows: borrowing `p.x` does not conflict
                    # with a live borrow of the disjoint `p.y`.
                    readable(root, v, new_borrow=True, check_borrows=False)
                    held = [
                        h
                        for h in live_borrows(place, v)
                        if v.op == "&mut" or borrow_mut.get(h, False)
                    ]
                    if held:
                        fail(
                            f"`{place}` is already borrowed by `{held[0]}`",
                            f"end the borrow `{held[0]}` before borrowing "
                            f"`{place}` again",
                            v,
                            name=place,
                            moved_at=v.line,
                            headline=f"cannot borrow `{place}` twice",
                        )
                    release(n)
                    holder_of[n] = place
                    borrow_mut[n] = v.op == "&mut"
                    borrows.setdefault(place, []).append(n)
                    states[n] = "alive"
                    types[n] = s.ty
                    continue
                if isinstance(v, Ident) and v.name in owned:
                    consume(v.name, "move", v)
                    if n:
                        states[n] = "alive"
                        owned.add(n)
                        types[n] = types.get(v.name) if s.ty is None else s.ty
                    continue
                v_expr(v)
                if n:
                    release(n)
                    states[n] = "alive"
                    # `_is_copy(None)` is True, so the old
                    # `not _is_copy(s.ty) and (s.ty is not None or ...)` form was
                    # never true for an unannotated `let`, which left
                    # `let s = String::from("hi")` untracked: `drop(s)` was a
                    # no-op here and `println!("{}", s)` passed. An annotated
                    # binding is owned exactly when its type is not `Copy`; an
                    # unannotated one is owned exactly when its initialiser
                    # definitely produces an owned value.
                    if isinstance(v, Field):
                        base = place_path(v.receiver)
                        if base is not None and base in owned:
                            base_ty = types.get(base)
                            if (
                                isinstance(base_ty, TypeName)
                                and base_ty.name in struct_fields
                            ):
                                ft = struct_fields[base_ty.name].get(v.name)
                                is_owned = ft is not None and not _is_copy(ft)
                            else:
                                is_owned = False
                        else:
                            is_owned = False
                    elif s.ty is None:
                        is_owned = _is_owned(v, owned, ret_types)
                    else:
                        is_owned = not _is_copy(s.ty)
                    if is_owned:
                        owned.add(n)
                    else:
                        owned.discard(n)
                    if isinstance(v, Field) and is_owned:
                        base = place_path(v.receiver)
                        base_ty = types.get(base) if base else None
                        ft = None
                        if (
                            isinstance(base_ty, TypeName)
                            and base_ty.name in struct_fields
                        ):
                            ft = struct_fields[base_ty.name].get(v.name)
                        types[n] = ft if ft is not None else s.ty
                    else:
                        types[n] = s.ty
                    # Partial move: moving one field out of an owned struct
                    # leaves the whole value unusable.
                    if is_owned and isinstance(v, Field):
                        base = place_path(v.receiver)
                        if base is not None:
                            mark_partial_move(base, v.name)
            elif isinstance(s, ExprStmt):
                v_expr(s.expr)
        if blk.tail is not None:
            v_expr(blk.tail)
        for k in list(states):
            if k not in before:
                release(k)
                del states[k]
                state_at.pop(k, None)
                state_span.pop(k, None)
                owned.discard(k)
                types.pop(k, None)
                moved_fields.pop(k, None)
        for k, (
            state,
            at,
            span,
            was_owned,
            holder_place,
            was_mut,
            saved_type,
            saved_moved,
        ) in shadowed.items():
            states[k] = state
            if at:
                state_at[k] = at
            else:
                state_at.pop(k, None)
            if span is not None:
                state_span[k] = span
            else:
                state_span.pop(k, None)
            if was_owned:
                owned.add(k)
            else:
                owned.discard(k)
            if saved_type is not None:
                types[k] = saved_type
            else:
                types.pop(k, None)
            if saved_moved is not None:
                moved_fields[k] = set(saved_moved)
            else:
                moved_fields.pop(k, None)
            # Restore any borrow the outer binding held, which the inner
            # shadowing binding released when it was created.
            if holder_place is not None:
                holder_of[k] = holder_place
                borrow_mut[k] = was_mut
                borrows.setdefault(holder_place, [])
                if k not in borrows[holder_place]:
                    borrows[holder_place].append(k)
            else:
                holder_of.pop(k, None)
                borrow_mut.pop(k, None)

    # A returned reference has to outlive the call. Two shapes break that
    # rule and neither used to reach a diagnostic: `&local` hands back a
    # place that dies with the frame, and a parameter whose lifetime differs
    # from the one the return type promises hands back the wrong region.
    def check_returned_references() -> None:
        locals_ = _let_bound_names(fn.body)
        params = {
            p.pattern.name: p
            for p in fn.params
            if isinstance(p.pattern, PatIdent) and p.pattern.name != "self"
        }
        values: list[Any] = []
        for ret in _return_nodes(fn.body):
            if ret.value is not None:
                values.append(ret.value)
        if fn.body.tail is not None:
            values.append(fn.body.tail)
        for value in values:
            if isinstance(value, Unary) and value.op in {"&", "&mut"}:
                inner = value.operand
                # Only a direct reference to a local/param (or its field) is a
                # dangling-return risk. A slice or deref (`&x[i..]`, `&*x`)
                # is a reborrow whose lifetime is checked separately, so do
                # not treat it as a reference to the whole binding.
                if isinstance(inner, Ident):
                    place = inner.name
                elif isinstance(inner, Field):
                    base = (
                        inner.receiver.name
                        if isinstance(inner.receiver, Ident)
                        else None
                    )
                    place = f"{base}.{inner.name}" if base else None
                else:
                    place = None
                if place is None:
                    continue
                root = place.split(".", 1)[0]
                if root in locals_ or root in params:
                    fail(
                        f"`{value.op if value.op == '&' else '&mut '}{place}` returns a reference to "
                        f"`{root}`, which stops existing when the function "
                        f"returns",
                        "return a value the caller owns, or a reference that "
                        "was passed in as a parameter",
                        value,
                        name=root,
                        moved_at=value.line,
                        headline="cannot return a reference to a local",
                    )
                continue
            if not isinstance(value, Ident):
                continue
            param = params.get(value.name)
            if param is None or param.ty is None or fn.ret is None:
                continue
            if not isinstance(fn.ret, TypeRef) or not isinstance(param.ty, TypeRef):
                continue
            promised = fn.ret.lifetime
            actual = param.ty.lifetime
            if promised is None:
                # Elision has one rule: one input lifetime means the output
                # borrows from it. Two inputs and no annotation leave the
                # region unstated, and guessing it is how a dangling reference
                # gets a clean compile.
                inputs = [p for name, p in params.items() if isinstance(p.ty, TypeRef)]
                if len(inputs) > 1:
                    fail(
                        f"the return type has no lifetime, and there are "
                        f"{len(inputs)} input lifetimes to choose from",
                        f"write one lifetime on both the return type and "
                        f"`{value.name}`, for example `-> &'a T` and "
                        f"`{value.name}: &'a T`",
                        value,
                        name=value.name,
                        moved_at=value.line,
                        headline="cannot infer the lifetime of the returned reference",
                    )
                continue
            if promised and actual and promised != actual and promised != "'static":
                fail(
                    f"the return type promises `{promised}`, but "
                    f"`{value.name}` has lifetime `{actual}`",
                    f"return the parameter declared with `{promised}`, or "
                    f"change the return type to `{actual}`",
                    value,
                    name=value.name,
                    moved_at=value.line,
                    headline="lifetime mismatch in the return type",
                )

    check_returned_references()
    v_blk(fn.body)


def _derived_copy_types(program: Program) -> frozenset[str]:
    """Structs that derive `Copy` and whose fields are all Copy themselves."""

    fields_by_name: dict[str, list[Any]] = {}
    wanted: set[str] = set()
    for it in program.items:
        if not isinstance(it, StructDecl):
            continue
        fields_by_name[it.name] = [ty for _, ty, _ in it.fields]
        for attr in it.attributes:
            if attr.name != "derive":
                continue
            if "Copy" in {part.strip() for part in attr.args.split(",")}:
                wanted.add(it.name)
    resolved: frozenset[str] = frozenset()
    _COPY_STATE.types = resolved
    changed = True
    while changed:
        changed = False
        for name in sorted(wanted):
            if name in resolved:
                continue
            if all(_is_copy(ty) for ty in fields_by_name.get(name, [])):
                resolved = resolved | {name}
                _COPY_STATE.types = resolved
                changed = True
    return resolved


def check_program_borrows(program: Program) -> None:
    _derived_copy_types(program)
    ret_types: dict[str, Any] = {}
    struct_fields: dict[str, dict[str, Any]] = {}
    for it in program.items:
        if isinstance(it, StructDecl):
            struct_fields[it.name] = {name: ty for name, ty, _ in it.fields}
    for it in program.items:
        if isinstance(it, FnDecl):
            ret_types[it.name] = it.ret
        elif isinstance(it, ImplBlock):
            for m in it.items:
                if isinstance(m, FnDecl):
                    # A method and a free function may share a name; a plain
                    # name key would let whichever comes last win and give the
                    # other caller the wrong return type. Methods are looked
                    # up through `MethodCall`, never by bare name, so only
                    # fill a name the free functions did not claim.
                    ret_types.setdefault(m.name, m.ret)
    for it in program.items:
        if isinstance(it, FnDecl):
            check_function_borrows(it, ret_types, struct_fields)
        elif isinstance(it, ImplBlock):
            for m in it.items:
                if isinstance(m, FnDecl):
                    check_function_borrows(m, ret_types, struct_fields)
