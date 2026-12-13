"""Code generation from the shared IR, one lane per target.

A lane reads :mod:`compiler.lowering.ir` and nothing else: no lane may
re-parse source, re-infer a type or desugar a surface feature on its own.  That
is the whole point of the shared lowering layer — the `?.`, the `guard`, the
`with` and the erased unit are settled once, above the lanes.

Capability is explicit.  A lane that cannot emit a node raises
:class:`NotLowered`, which the driver reports as E002 ("valid Polyglot, no
lowering for this backend").  A lane never falls back to a wrong spelling: a
refusal is a sentence in a report, a guess is a bug nobody sees.
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import contextmanager
from typing import ClassVar

LANES: tuple[str, ...] = ("python", "c99", "zig")


class NotLowered(Exception):
    """A lane refused a node: valid surface, no lowering on this target."""

    def __init__(self, lane: str, node: str, detail: str = "", loc: object = None):
        self.lane = lane
        self.node = node
        self.detail = detail
        at = f" at {loc}" if loc else ""
        message = f"the {lane} lane has no lowering for {node}{at}"
        if detail:
            message += f": {detail}"
        super().__init__(message)


class Emitter:
    """A tiny line buffer with indentation."""

    def __init__(self, width: int = 4, unit: str = "    "):
        self._lines: list[str] = []
        self._depth = 0
        self._unit = unit
        self._width = width

    def line(self, text: str = "") -> None:
        self._lines.append(self._unit * self._depth + text if text else "")

    def lines(self, texts: Iterable[str]) -> None:
        for text in texts:
            self.line(text)

    def blank(self) -> None:
        if self._lines and self._lines[-1] != "":
            self._lines.append("")

    @contextmanager
    def indent(self, opening: str | None = None, closing: str | None = None):
        if opening is not None:
            self.line(opening)
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1
            if closing is not None:
                self.line(closing)

    def text(self) -> str:
        body = "\n".join(self._lines).rstrip("\n")
        return body + "\n"


def statement_name(prefix: str, index: int) -> str:
    """A deterministic temp name, so two runs produce the same output."""
    return f"_{prefix}{index}"


def c_string(value: str) -> str:
    """A C string literal for *value*."""
    out = ['"']
    for char in value:
        if char == "\\":
            out.append("\\\\")
        elif char == '"':
            out.append('\\"')
        elif char == "\n":
            out.append("\\n")
        elif char == "\t":
            out.append("\\t")
        elif ord(char) < 32:
            out.append(f"\\x{ord(char):02x}")
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


def py_string(value: str) -> str:
    """A Python string literal for *value* (never an f-string)."""
    out = ['"']
    for char in value:
        if char == "\\":
            out.append("\\\\")
        elif char == '"':
            out.append('\\"')
        elif char == "\n":
            out.append("\\n")
        elif char == "\t":
            out.append("\\t")
        elif ord(char) < 32:
            out.append(f"\\x{ord(char):02x}")
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


def split_format(fmt: str) -> tuple[str, int]:
    """Split a `println!` format into its text pieces and placeholder count.

    ``"{} and {}"`` becomes ``(["", " and ", ""], 2)``.  `{{`/`}}` are literal
    braces, as in Rust's formatting macros.
    """
    pieces: list[str] = [""]
    count = 0
    index = 0
    while index < len(fmt):
        char = fmt[index]
        if char == "{" and fmt[index : index + 2] == "{{":
            pieces[-1] += "{"
            index += 2
            continue
        if char == "}" and fmt[index : index + 2] == "}}":
            pieces[-1] += "}"
            index += 2
            continue
        if char == "{" and fmt[index : index + 2] == "{}":
            count += 1
            pieces.append("")
            index += 2
            continue
        pieces[-1] += char
        index += 1
    return pieces, count


class Lane:
    """Base class: a target that emits text from the shared IR."""

    name: str = ""
    #: One line per feature the lane can emit, keyed by a stable name.  The
    #: driver prints this table so a reader knows the boundary before running.
    capabilities: ClassVar[dict[str, str]] = {}

    def emit(self, module: object, *, source_name: str = "main.poly") -> str:
        raise NotImplementedError

    def refuse(self, node: object, detail: str = "") -> NotLowered:
        return NotLowered(
            self.name, type(node).__name__, detail, getattr(node, "loc", None)
        )
