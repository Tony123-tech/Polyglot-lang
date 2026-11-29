"""Source frames for the text diagnostic format.

The five-line format says where an error is (`at: line 6, column 20`); a frame
shows it. This module is deliberately source-only: it takes the text the
compiler already read and character offsets, and returns a gutter, the source
lines and caret runs under the spans. It never guesses a position from a line
number alone, because a caret under the wrong characters is worse than no caret
at all.

Positions are character offsets into the decoded source, not bytes; the lexer
already works that way. A span that crosses a line ends its caret run at the
end of the first line and the frame says so. Tabs count as one character, the
same convention the rest of the diagnostics use.
"""

from __future__ import annotations

Annotation = tuple[int, int, "str | None"]


def _line_starts(source: str) -> list[int]:
    """Return the offset at which each line starts."""
    starts = [0]
    for index, char in enumerate(source):
        if char == "\n":
            starts.append(index + 1)
    return starts


def offset_to_line_col(source: str, offset: int) -> tuple[int, int]:
    """Map a character offset to a 1-based line and 0-based column."""
    starts = _line_starts(source)
    low, high = 0, len(starts) - 1
    while low < high:
        mid = (low + high + 1) // 2
        if starts[mid] <= offset:
            low = mid
        else:
            high = mid - 1
    return low + 1, offset - starts[low]


def _line_text(source: str, line: int) -> str:
    starts = _line_starts(source)
    if not 1 <= line <= len(starts):
        return ""
    start = starts[line - 1]
    end = starts[line] - 1 if line < len(starts) else len(source)
    return source[start:end].rstrip("\r")


def annotated_frame(
    source: str,
    annotations: list[Annotation],
    *,
    context: int = 1,
) -> str:
    """Render one frame covering every annotation, or "" when none is usable.

    ``context`` is how many lines to show either side of the annotated range.
    """
    if not source or not annotations:
        return ""

    usable: list[tuple[int, int, str | None]] = []
    for start, end, label in annotations:
        if not 0 <= start <= len(source):
            continue
        stop = max(start + 1, min(end, len(source)))
        usable.append((start, stop, label))
    if not usable:
        return ""

    total = len(source.splitlines()) or 1
    first = min(offset_to_line_col(source, item[0])[0] for item in usable)
    last = max(offset_to_line_col(source, item[1] - 1)[0] for item in usable)
    low = max(1, first - context)
    high = min(total, last + context)
    gutter = len(str(high))

    runs_by_line: dict[int, list[tuple[int, int, str | None]]] = {}
    continues_at: dict[int, int] = {}
    for start, stop, label in usable:
        line, column = offset_to_line_col(source, start)
        runs_by_line.setdefault(line, []).append((column, stop - start, label))
        end_line, _ = offset_to_line_col(source, stop - 1)
        if end_line != line:
            continues_at[line] = end_line

    parts: list[str] = [f"{' ' * gutter} |"]
    drew_caret = False
    for number in range(low, high + 1):
        text = _line_text(source, number)
        parts.append(f"{number:>{gutter}} | {text}")
        for column, length, label in runs_by_line.get(number, ()):
            if column >= len(text):
                continue
            width = max(1, min(length, len(text) - column))
            caret = f"{' ' * gutter} | {' ' * column}{'^' * width}"
            if label:
                caret += f" {label}"
            if number in continues_at:
                caret += f" (span continues to line {continues_at[number]})"
            parts.append(caret)
            drew_caret = True
    if not drew_caret:
        # A span that starts past the end of its line says nothing useful; a
        # gutter with no caret under it would be noise.
        return ""
    return "\n".join(parts)


def code_frame(
    source: str,
    start: int | None,
    end: int | None = None,
    *,
    label: str | None = None,
    context: int = 1,
) -> str:
    """Render a frame for ``start..end``, or an empty string when unusable."""
    if start is None:
        return ""
    stop = start + 1 if end is None else end
    if stop < start:
        return ""
    return annotated_frame(source, [(start, stop, label)], context=context)


def _move_label(error: object) -> str:
    return {"drop": "released here", "double-drop": "released here"}.get(
        getattr(error, "kind", ""), "moved here"
    )


def _use_label(error: object) -> str:
    return {
        "drop": "used after drop",
        "double-drop": "released again",
        "field": "partially moved value used here",
        "index": "moved out here",
    }.get(getattr(error, "kind", ""), "used after move")


def _annotations(error: object, source: str, name: str) -> list[Annotation]:
    """Return the offsets that really address ``name`` in this source.

    Both spans are checked by slicing: a span carried over from an included
    file indexes a different string, and drawing it here would underline
    unrelated characters. Requiring the slice to equal the binding name is the
    cheapest honest check.
    """
    found: list[Annotation] = []
    for attr, label in (
        ("move_span", _move_label(error)),
        ("span", _use_label(error)),
    ):
        span = getattr(error, attr, None)
        if not isinstance(span, (tuple, list)) or len(span) != 2:
            continue
        start, end = span
        if not isinstance(start, int) or not isinstance(end, int):
            continue
        if not 0 <= start <= end <= len(source):
            continue
        raw = source[start:end]
        if raw == name:
            found.append((start, end, label))
        elif raw.startswith("drop(") and raw[len("drop(") :] == name:
            # The double-drop error points at the call, which is the right
            # column for `at:` but the wrong thing to underline; move the caret
            # onto the binding inside the parentheses. The stored span may or
            # may not include the closing paren, so only the opening part is
            # relied on.
            inner = start + len("drop(")
            found.append((inner, inner + len(name), label))
    return found


def ownership_frames(
    error: object, source: str, *, name: str | None = None, context: int = 1
) -> str:
    """Frames for an ownership violation: the release site, then the use.

    When both sites fit in one window they share a frame, so the reader sees
    the path instead of two overlapping excerpts; otherwise they are printed
    separately with ``...`` between them, the way rustc does it.
    """
    binding = name or getattr(error, "name", "")
    if not binding or not source:
        return ""
    annotations = _annotations(error, source, binding)
    if not annotations:
        return ""

    lines = [offset_to_line_col(source, item[0])[0] for item in annotations]
    if len(annotations) > 1 and max(lines) - min(lines) <= 2 * context + 1:
        merged = annotated_frame(source, annotations, context=context)
        if merged:
            return merged
    blocks = [
        code_frame(source, start, end, label=label, context=context)
        for start, end, label in annotations
    ]
    return "\n...\n".join(block for block in blocks if block)
