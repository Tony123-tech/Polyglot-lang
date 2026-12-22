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

    def mark(self) -> int:
        """A position a caller can measure its own output against."""
        return len(self._lines)

    def since(self, mark: int) -> int:
        """How many lines were written after ``mark``."""
        return len(self._lines) - mark

    def rollback(self, mark: int) -> None:
        """Drop everything written after ``mark``.

        A caller that has to know whether an expression stayed an expression
        emits it first and looks at ``since``; if the answer is no and the
        emitted lines landed somewhere they cannot stay, this puts the buffer
        back where it was so the caller can emit the same value a different
        way. Temp names already handed out stay handed out: a hole in the
        numbering is harmless, a reused name would not be.
        """
        del self._lines[mark:]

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


def split_format_fields(fmt: str) -> tuple[list[str], list[str]]:
    """Split a `println!` format into its text pieces and its field specs.

    ``"{} and {:>3}"`` becomes ``(["", " and ", ""], ["", ">3"])``.  `{{`/`}}`
    are literal braces, as in Rust's formatting macros.  A field is any
    ``{...}``, not only a bare ``{}``: a spec is part of the field, and counting
    only the bare form made a spec'd hole look like literal text.
    """
    pieces: list[str] = [""]
    specs: list[str] = []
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
        if char == "{":
            close = fmt.find("}", index)
            if close < 0:
                pieces[-1] += fmt[index:]
                break
            field = fmt[index + 1 : close]
            # `{name:spec}` and `{:spec}` both carry the spec after a colon;
            # a field with no colon (a bare `{}`, or an index) has no spec.
            specs.append(field.split(":", 1)[1] if ":" in field else "")
            pieces.append("")
            index = close + 1
            continue
        pieces[-1] += char
        index += 1
    return pieces, specs


def split_format(fmt: str) -> tuple[str, int]:
    """Split a `println!` format into its text pieces and placeholder count.

    ``"{} and {}"`` becomes ``(["", " and ", ""], 2)``.  Kept for callers that
    only need the count; a field with a spec counts like a bare one.
    """
    pieces, specs = split_format_fields(fmt)
    return pieces, len(specs)


class Lane:
    """Base class: a target that emits text from the shared IR."""

    name: str = ""
    #: One line per feature the lane can emit, keyed by a stable name.  The
    #: driver prints this table so a reader knows the boundary before running.
    capabilities: ClassVar[dict[str, str]] = {}

    def emit(self, module: object, *, source_name: str = "main.poly") -> str:
        raise NotImplementedError

    def unit_of(self, expr: object) -> str | None:
        """The unit a value expression is written in, when the IR still knows it."""
        unit = getattr(expr, "unit", None)
        if unit:
            return unit
        ty = getattr(expr, "ty", None)
        return getattr(ty, "unit", None) if ty is not None else None

    def refuse(self, node: object, detail: str = "") -> NotLowered:
        return NotLowered(
            self.name, type(node).__name__, detail, getattr(node, "loc", None)
        )


# ---------------------------------------------------------------------------
# Units of measure: the one thing a cast still needs after erasure
# ---------------------------------------------------------------------------


def _literal_number(node: object) -> float | None:
    """The numeric value of a literal node, or None when it is not one."""
    value = getattr(node, "value", None)
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if type(node).__name__ == "EUnary" and getattr(node, "op", "") == "-":
        inner = _literal_number(getattr(node, "expr", None))
        return None if inner is None else -inner
    return None


def unit_scales(items: object) -> dict[str, float]:
    """Every declared unit's scale against its dimension's base unit.

    `unit km = 1000 m;` gives ``km -> 1000.0`` and ``m -> 1.0``.  A unit whose
    scale the front end already rejected is simply absent, and a cast that
    needs it then stays unscaled instead of guessing.
    """
    decls = {}
    for item in items or ():
        if type(item).__name__ != "IUnit":
            continue
        name = getattr(item, "name", "")
        if name:
            decls[name] = item
    scales: dict[str, float] = {}

    def resolve(name: str, seen: frozenset[str]) -> float | None:
        if name in scales:
            return scales[name]
        if name in seen:
            return None
        decl = decls.get(name)
        if decl is None:
            return None
        base = getattr(decl, "base", None)
        factor = _literal_number(getattr(decl, "scale", None))
        if base is None:
            scales[name] = 1.0
            return 1.0
        parent = resolve(base, seen | {name})
        if parent is None or factor is None:
            return None
        scales[name] = parent * factor
        return scales[name]

    for name in decls:
        resolve(name, frozenset())
    return scales


def unit_scale(table: dict[str, float], text: str | None) -> float | None:
    """The scale of a unit expression such as ``km`` or ``m/s``."""
    if not text:
        return None
    scale = 1.0
    sign = 1
    for piece in text.replace("/", " / ").replace("*", " * ").split():
        if piece in {"*", "/"}:
            sign = 1 if piece == "*" else -1
            continue
        factor = table.get(piece)
        if factor is None:
            return None
        scale *= factor**sign
    return scale


def cast_factor(
    table: dict[str, float], source: str | None, target: str | None
) -> float:
    """The multiplier that rewrites a *source*-unit value in *target* units.

    Returns ``1.0`` whenever either side is unitless or unknown, which keeps a
    plain `as` cast a plain cast.
    """
    if not source or not target or source == target:
        return 1.0
    left = unit_scale(table, source)
    right = unit_scale(table, target)
    if left is None or right is None or right == 0.0:
        return 1.0
    return left / right
