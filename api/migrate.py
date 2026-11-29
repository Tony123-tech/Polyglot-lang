"""`polyglot migrate`: versioned AST rewrite rules (item 30).

The framework is the deliverable. A rule declares a source and target version,
an id, and a rewrite that runs over a parsed program; `plan()` selects the rules
whose range falls inside the requested versions, and `migrate()` applies them
in id order, verifying after each rule that the result still parses and still
passes the translator. An edit that breaks the program is dropped rather than
written, because a migration tool that leaves a file broken is worse than one
that reports a rule it could not apply.

There is exactly one rule in the 0.4 -> 0.5 range today because it is the only
difference between the two versions this repository can prove: `mut` on a
binding that is never assigned. Inventing syntax changes that v0.5 has not
made would be a guess, and a guessed rewrite is a bug with a version number.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from api.ast_walk import iter_nodes
from compiler.core.ast_nodes import (
    Assign,
    CompoundAssign,
    Field,
    FnDecl,
    Ident,
    Index,
    LetStmt,
    PatIdent,
)
from compiler.core.lexer import TokenType, lex
from compiler.core.parser import parse

VERSIONS = ("0.4", "0.5")


@dataclass(frozen=True)
class Rule:
    id: str
    from_version: str
    to_version: str
    summary: str
    apply: Callable[[str, object], tuple[str, int, list[str]]]


@dataclass
class Migration:
    source_version: str
    target_version: str
    rules: list[str]
    changed_source: str | None
    counts: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def _version_tuple(text: str) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in text.split("."))
    except ValueError:
        raise ValueError(f"not a version: {text!r}") from None


def in_range(rule: Rule, from_version: str, to_version: str) -> bool:
    low = _version_tuple(from_version)
    high = _version_tuple(to_version)
    return (
        _version_tuple(rule.from_version) >= low
        and _version_tuple(rule.to_version) <= high
    )


def _base_name(expr) -> str | None:
    while isinstance(expr, (Field, Index)):
        expr = expr.receiver if isinstance(expr, Field) else expr.expr
    return expr.name if isinstance(expr, Ident) else None


def _assigned_names(fn: FnDecl) -> set[str]:
    names: set[str] = set()
    if fn.body is None:
        return names
    for node in iter_nodes(fn.body):
        if isinstance(node, (Assign, CompoundAssign)):
            base = _base_name(node.target)
            if base is not None:
                names.add(base)
    return names


def _drop_unnecessary_mut(source: str, program) -> tuple[str, int, list[str]]:
    """Rewrite `let mut x` to `let x` when `x` is never assigned."""
    candidates: list[int] = []  # char offsets of the `mut` keyword
    for item in program.items:
        if not isinstance(item, FnDecl):
            continue
        assigned = _assigned_names(item)
        for node in iter_nodes(item):
            if not isinstance(node, LetStmt) or not node.mutable:
                continue
            if not isinstance(node.pattern, PatIdent):
                continue
            if node.pattern.name.startswith("_") or node.pattern.name in assigned:
                continue
            candidates.append(node.line)

    if not candidates:
        return source, 0, []

    lines = set(candidates)
    offsets: list[int] = []
    previous: object = None
    for token in lex(source):
        is_let_mut = (
            token.type is TokenType.MUT
            and token.line in lines
            and getattr(previous, "type", None) is TokenType.LET
            and getattr(previous, "line", 0) == token.line
        )
        if is_let_mut:
            offsets.append(token.pos)
        previous = token

    if not offsets:
        return source, 0, []

    pieces: list[str] = []
    cursor = 0
    for offset in sorted(offsets):
        pieces.append(source[cursor:offset])
        # drop the keyword and the single space after it
        cursor = offset + 3
        if source.startswith(" ", cursor):
            cursor += 1
    pieces.append(source[cursor:])
    rewritten = "".join(pieces)
    return rewritten, len(offsets), []


def _verify(source: str) -> str | None:
    """Return a reason the source no longer compiles, or None."""
    from backends.python.translator import Translator

    try:
        program = parse(lex(source))
        Translator().translate_program(program)
    except Exception as error:
        return f"{type(error).__name__}: {error}"
    return None


RULES: list[Rule] = [
    Rule(
        id="unnecessary-mut",
        from_version="0.4",
        to_version="0.5",
        summary="remove `mut` from a binding the function never assigns",
        apply=_drop_unnecessary_mut,
    ),
]


def plan(
    from_version: str = "0.4", to_version: str = "0.5", only: str | None = None
) -> list[Rule]:
    if _version_tuple(from_version) >= _version_tuple(to_version):
        raise ValueError(f"target version {to_version} is not after {from_version}")
    selected = [rule for rule in RULES if in_range(rule, from_version, to_version)]
    if only is not None:
        selected = [rule for rule in selected if rule.id == only]
        if not selected:
            raise ValueError(
                f"no rule {only!r} in the {from_version} -> {to_version} range"
            )
    return selected


def migrate(
    source: str,
    from_version: str = "0.4",
    to_version: str = "0.5",
    only: str | None = None,
) -> Migration:
    rules = plan(from_version, to_version, only)
    program = parse(lex(source))
    current = source
    counts: dict[str, int] = {}
    notes: list[str] = []
    changed = False

    for rule in rules:
        rewritten, count, rule_notes = rule.apply(current, program)
        if count == 0:
            counts[rule.id] = 0
            continue
        reason = _verify(rewritten)
        if reason is not None:
            counts[rule.id] = 0
            notes.append(
                f"rule `{rule.id}` skipped: the rewrite did not compile ({reason})"
            )
            continue
        current = rewritten
        counts[rule.id] = count
        notes.extend(rule_notes)
        changed = True
        program = parse(lex(current))

    return Migration(
        source_version=from_version,
        target_version=to_version,
        rules=[rule.id for rule in rules],
        changed_source=current if changed else None,
        counts=counts,
        notes=notes,
    )


def render(migration: Migration, path: str = "file", wrote: bool = False) -> list[str]:
    lines = [
        f"migrate {path}: {migration.source_version} -> {migration.target_version}"
    ]
    if not migration.rules:
        lines.append("  no rules in this range")
        return lines
    for rule_id in migration.rules:
        count = migration.counts.get(rule_id, 0)
        lines.append(f"  rule `{rule_id}`: {count} declaration(s)")
    for note in migration.notes:
        lines.append(f"  note: {note}")
    if migration.total == 0:
        lines.append("  nothing to change")
    else:
        lines.append(
            f"  {migration.total} change(s){' written' if wrote else ' pending'}"
        )
    return lines


def render_rules() -> list[str]:
    lines = ["versioned rules:"]
    for rule in RULES:
        lines.append(
            f"  {rule.id:<20}{rule.from_version} -> {rule.to_version}  {rule.summary}"
        )
    lines += [
        "",
        "the set is deliberately small: a rule is added when a release changes syntax, not",
        "to make the list look longer. `_drop_unnecessary_mut` re-checks the rewrite with the",
        "translator and drops the edit if it does not compile.",
    ]
    return lines
