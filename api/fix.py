"""Apply the edits the compiler already produced.

`polyglot fix` is not a formatter and not an inference engine: every byte it
writes comes from a `FixHint.edit`, which is an LSP `TextEdit` built from an
offset the compiler computed while reporting the error. This module turns those
positions back into character offsets, refuses anything that does not address
this source, and applies the edits in one pass so an insertion cannot shift the
target of a later one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from api.visualizer import lsp_position_to_offset


class FixRefused(Exception):
    """An edit could not be applied safely; the file must not be rewritten."""


@dataclass(frozen=True)
class ResolvedEdit:
    start: int
    end: int
    new_text: str

    def describe(self, source: str) -> str:
        """A one-line, human-readable form for ``--check``."""
        line = source.count("\n", 0, self.start) + 1
        last_newline = source.rfind("\n", 0, self.start)
        column = self.start - last_newline
        removed = source[self.start : self.end]
        if not removed:
            return f'line {line}, column {column}: insert "{self.new_text}"'
        if not self.new_text:
            return f'line {line}, column {column}: delete "{removed}"'
        return (
            f'line {line}, column {column}: replace "{removed}" with "{self.new_text}"'
        )


def resolve_edits(source: str, edits: list[dict[str, Any]]) -> list[ResolvedEdit]:
    """Turn LSP text edits into ordered, non-overlapping character slices."""
    resolved: list[ResolvedEdit] = []
    for edit in edits:
        text_range = edit.get("range") if isinstance(edit, dict) else None
        if not isinstance(text_range, dict):
            raise FixRefused("an edit has no range")
        start = lsp_position_to_offset(source, text_range.get("start", {}))
        end = lsp_position_to_offset(source, text_range.get("end", {}))
        if not 0 <= start <= end <= len(source):
            raise FixRefused(
                f"an edit addresses offsets {start}..{end}, outside this source"
            )
        new_text = edit.get("newText")
        if not isinstance(new_text, str):
            raise FixRefused("an edit has no text")
        resolved.append(ResolvedEdit(start, end, new_text))
    return resolved


def apply_edits(source: str, edits: list[dict[str, Any]]) -> str:
    """Apply every edit in one pass, or raise `FixRefused`.

    Overlapping edits are refused rather than reordered: the compiler produced
    them independently, so an overlap means one of them is wrong and the tool
    has no way to choose.
    """
    resolved = resolve_edits(source, edits)
    if not resolved:
        return source
    resolved.sort(key=lambda item: (item.start, item.end))
    previous_end = -1
    for item in resolved:
        if item.start < previous_end:
            raise FixRefused("two edits overlap; refusing to guess an order")
        previous_end = item.end
    parts: list[str] = []
    cursor = 0
    for item in resolved:
        parts.append(source[cursor : item.start])
        parts.append(item.new_text)
        cursor = item.end
    parts.append(source[cursor:])
    return "".join(parts)
