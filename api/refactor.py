"""Rename an identifier everywhere it appears in a project.

The lexer already knows where identifiers are: comments and string contents
are not tokens, so text replacement driven by token offsets cannot corrupt a
comment or a message. That is the whole safety argument, and it is why this
walks `lex()` rather than doing `text.replace`.

Two refusals keep it predictable: the old name may not be a keyword, and the
new name may not already exist anywhere in the project unless `--force` is
given. It renames text in files; it does not rename a `String` value or a
macro's token payload, because neither is an identifier token.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from compiler.core.lexer import TokenType, lex


class RenameRefused(Exception):
    """The rename would be ambiguous, destructive, or meaningless."""


@dataclass
class RenameResult:
    files: dict[str, int]

    @property
    def total(self) -> int:
        return sum(self.files.values())


def _tokens(text: str) -> list:
    return lex(text)


def rename_text(
    text: str, old: str, new: str, *, force: bool = False
) -> tuple[str, int]:
    tokens = _tokens(text)
    hits = [token for token in tokens if token.value == old]
    if not hits:
        return text, 0
    if any(token.type is not TokenType.IDENT for token in hits):
        raise RenameRefused(f"`{old}` is a keyword here, not an identifier")
    if not new.isidentifier():
        raise RenameRefused(f"`{new}` is not a valid identifier")
    if not force and any(
        token.type is TokenType.IDENT and token.value == new for token in tokens
    ):
        raise RenameRefused(
            f"`{new}` already appears in {text.count(new)} place(s); pass --force to merge them"
        )
    pieces: list[str] = []
    cursor = 0
    for token in hits:
        pieces.append(text[cursor : token.pos])
        pieces.append(new)
        cursor = token.pos + len(token.value)
    pieces.append(text[cursor:])
    return "".join(pieces), len(hits)


def rename_project(
    root: Path, old: str, new: str, *, force: bool = False, dry_run: bool = False
) -> RenameResult:
    files: dict[str, int] = {}
    for path in sorted(root.rglob("*.poly")):
        text = path.read_text(encoding="utf-8")
        rewritten, count = rename_text(text, old, new, force=force)
        if count:
            files[str(path.relative_to(root))] = count
            if not dry_run:
                path.write_text(rewritten, encoding="utf-8")
    if not files:
        raise RenameRefused(f"`{old}` does not appear in any .poly file under {root}")
    return RenameResult(files)
