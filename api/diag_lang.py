"""Traditional-Chinese rendering of the CLI's diagnostic blocks.

The compiler assembles each diagnostic at the raise site from live values
(types, spans, path names), so the sentence itself cannot come from a catalog.
Two things can: the code's hand-written title/meaning/tip, which already live in
``i18n/*.yaml``, and the envelope around the block — the word "error", the
labels, and the way a position is spelled.

This module therefore renders the Chinese explanation and keeps the raise-site
block verbatim underneath a ``原文`` label. That is the honest split: nothing is
machine-translated, no half-English, half-Chinese sentence is produced, and the
original wording stays available when the exact phrasing matters (a test, a
bug report, a stack-trace search).

``--lang en`` (or ``POLYGLOT_LANG=en``) bypasses this module entirely and prints
the block exactly as the compiler built it.
"""

from __future__ import annotations

import re

from api import i18n

#: The envelope vocabulary. A language gets a localised block only when it is
#: listed here; anything else keeps the compiler's English block untouched,
#: which is what every language but Traditional Chinese had before this module
#: existed.
ENVELOPES: dict[str, dict[str, str]] = {
    "zh-Hant": {
        "error": "錯誤",
        "meaning": "意思",
        "tip": "提示",
        "at": "位置",
        "original": "原文",
        "unknown": "不明",
        "line": "第 {line} 行，第 {col} 列",
    },
    "zh-Hans": {
        "error": "错误",
        "meaning": "意思",
        "tip": "提示",
        "at": "位置",
        "original": "原文",
        "unknown": "不明",
        "line": "第 {line} 行，第 {col} 列",
    },
}

_HEAD = re.compile(r"^error(?:\[(?P<code>E\d+)\])?:\s*(?P<rest>.*)$")
_POSITION = re.compile(r"line\s+(?P<line>\d+),\s*column\s+(?P<col>\d+)")


def _code_of(first_line: str) -> str | None:
    match = _HEAD.match(first_line)
    return match.group("code") if match else None


def _position(text: str) -> tuple[int, int] | None:
    match = _POSITION.search(text)
    if match is None:
        return None
    return int(match.group("line")), int(match.group("col"))


def envelope(lang: str | None) -> dict[str, str]:
    """The label set for ``lang``, falling back to English words."""
    return ENVELOPES.get(lang or "", {})


def render(block: str, lang: str | None) -> str | None:
    """Return the localised block, or ``None`` when this language has none.

    ``block`` is exactly what the compiler produced: ``error[E001]: ...`` plus
    the indented ``label: value`` lines. Everything is preserved; only the
    framing is replaced.
    """
    if i18n.is_english(lang):
        return None
    labels = envelope(lang)
    if not labels:
        return None

    lines = block.rstrip("\n").splitlines()
    if not lines:
        return None
    first = lines[0]
    if not first.startswith(("error:", "error[")):
        # A block this module did not produce (traceback text, tool output).
        return None

    code = _code_of(first)
    if code is None:
        # An uncoded diagnostic has no catalog entry to stand in for its
        # message, and a bare ``錯誤`` would throw the message away. Leave the
        # English block alone instead of printing a frame that says nothing.
        return None
    title = i18n.message(lang, f"code.{code}.title", "")
    meaning = i18n.message(lang, f"code.{code}.meaning", "")
    tip = i18n.message(lang, f"code.{code}.tip", "")

    if title:
        head = f"{labels['error']}[{code}]：{title}"
    else:
        head = f"{labels['error']}[{code}]"

    out = [head]
    if meaning:
        out.append(f"  {labels['meaning']}：{meaning}")
    if tip:
        out.append(f"  {labels['tip']}：{tip}")

    position = _position(block)
    if position is None:
        out.append(f"  {labels['at']}：{labels['unknown']}")
    else:
        out.append(
            f"  {labels['at']}："
            + labels["line"].format(line=position[0], col=position[1])
        )

    match = _HEAD.match(first)
    detail = (match.group("rest") if match else first).strip()
    out.append(f"  {labels['original']}：")
    if detail:
        out.append(f"    {detail}")
    out.extend(f"    {line}" for line in lines[1:])
    return "\n".join(out)
