"""A conservative source formatter for the editor integration.

The formatter changes whitespace only: leading indentation is normalised to
four spaces per open brace, and trailing whitespace is removed. Nothing else is
rewritten — line breaks, comments, string contents and expression layout are
preserved — because reformatting content the parser cannot round-trip would be
a silent edit the user did not ask for.

Depth is tracked by scanning braces outside string and character literals and
outside line and block comments. A line whose first token is `}` is indented to
the depth *before* that brace, which is the usual convention. Unbalanced input
still formats: the depth never goes below zero.
"""

from __future__ import annotations

INDENT = "    "


def _brace_deltas(line: str) -> tuple[int, int]:
    """Return (line starts with a closing brace, net brace delta) for one line."""
    depth = 0
    index = 0
    in_string = False
    in_block_comment = False
    while index < len(line):
        char = line[index]
        pair = line[index : index + 2]
        if in_block_comment:
            if pair == "*/":
                in_block_comment = False
                index += 2
                continue
            index += 1
            continue
        if in_string:
            if char == "\\":
                index += 2
                continue
            if char == '"':
                in_string = False
            index += 1
            continue
        if pair == "//":
            break
        if pair == "/*":
            in_block_comment = True
            index += 2
            continue
        if char == '"':
            in_string = True
            index += 1
            continue
        if char == "'" and _is_char_literal(line, index):
            index = _skip_char_literal(line, index)
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        index += 1
    starts_with_close = 1 if line.strip().startswith("}") else 0
    return starts_with_close, depth


def _is_char_literal(line: str, index: int) -> bool:
    """True for `'a'` and `'\\n'`, false for a lifetime such as `'a`."""
    end = index + 1
    if end >= len(line):
        return False
    if line[end] == "\\":
        return line[end + 2 : end + 3] == "'"
    return line[end + 1 : end + 2] == "'"


def _skip_char_literal(line: str, index: int) -> int:
    end = index + 1
    if end < len(line) and line[end] == "\\":
        end += 2
    return min(len(line), end + 2)


def format_lines(text: str, first: int, last: int, unit: str = INDENT) -> str:
    """Reformat lines ``first``..``last`` (0-based, inclusive) of ``text``."""
    lines = text.split("\n")
    first = max(0, first)
    last = min(len(lines) - 1, last)
    if first > last:
        return text

    depth = 0
    for line in lines[:first]:
        depth = max(0, depth + _brace_deltas(line)[1])

    for index in range(first, last + 1):
        line = lines[index]
        closes, delta = _brace_deltas(line)
        body = line.strip()
        if not body:
            lines[index] = ""
            continue
        level = max(0, depth - closes)
        lines[index] = unit * level + body
        depth = max(0, depth + delta)
    return "\n".join(lines)


def format_document(text: str, unit: str = INDENT) -> list[dict[str, object]]:
    """Whole-document edits: the same whitespace rules as ``format_range``."""
    return format_range(text, 0, max(0, len(text.splitlines()) - 1), unit)


def format_range(
    text: str, start_line: int, end_line: int, unit: str = INDENT
) -> list[dict[str, object]]:
    """Return LSP edits replacing the requested lines, or [] if unchanged."""
    lines = text.split("\n")
    start_line = max(0, start_line)
    end_line = min(len(lines) - 1, end_line)
    formatted = format_lines(text, start_line, end_line, unit).split("\n")
    edits: list[dict[str, object]] = []
    for index in range(start_line, end_line + 1):
        if formatted[index] == lines[index]:
            continue
        edits.append(
            {
                "range": {
                    "start": {"line": index, "character": 0},
                    "end": {"line": index, "character": len(lines[index])},
                },
                "newText": formatted[index],
            }
        )
    return edits


def format_on_type(text: str, line: int, character: str) -> list[dict[str, object]]:
    """Format the current line when `}` or a newline was just typed."""
    if character not in {"}", "\n"}:
        return []
    return format_range(text, line, line)
