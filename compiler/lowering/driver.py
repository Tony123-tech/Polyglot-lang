"""The shared lowering pipeline: parse -> lower -> type -> emit.

`lower_source` is the only entry point a caller needs; `emit` picks a lane by
name.  The module also answers the two questions a reviewer asks first:
which nodes the tree does not model yet (:func:`gaps`) and what each lane can
emit (:func:`capabilities`).
"""

from __future__ import annotations

from compiler.analysis.interpolation import expand_inline_args
from compiler.core.lexer import Lexer
from compiler.core.parser import Parser
from compiler.lowering import ir as irl
from compiler.lowering.codegen.base import Lane, NotLowered
from compiler.lowering.codegen.c99_lane import C99Lane
from compiler.lowering.codegen.python_lane import PythonLane
from compiler.lowering.codegen.zig_lane import ZigLane
from compiler.lowering.lower import lower_program
from compiler.lowering.types import annotate

__all__ = [
    "LANE_CLASSES",
    "capabilities",
    "emit",
    "gaps",
    "lane",
    "lower_source",
    "lower_text",
]

LANE_CLASSES: dict[str, type[Lane]] = {
    "python": PythonLane,
    "c99": C99Lane,
    "zig": ZigLane,
}


def lower_text(source: str) -> irl.Module:
    """Parse *source* and return the typed shared IR."""
    program = Parser(Lexer(source).lex()).parse_program()
    # `polyglot run` expands `{name}` holes into positional arguments before it
    # reaches a backend, so the lowering must start from the same tree or the
    # lane prints the braces the reference fills in.
    program = expand_inline_args(program)
    module = lower_program(program)
    annotate(module)
    return module


lower_source = lower_text


def lane(name: str) -> Lane:
    """Instantiate a lane by name."""
    if name not in LANE_CLASSES:
        raise KeyError(
            f"unknown lane {name!r}; known lanes: {', '.join(sorted(LANE_CLASSES))}"
        )
    return LANE_CLASSES[name]()


def emit(module: irl.Module, name: str, *, source_name: str = "main.poly") -> str:
    """Emit *module* for the lane called *name*."""
    return lane(name).emit(module, source_name=source_name)


def gaps(module: irl.Module) -> dict[str, int]:
    """Nodes the lowering does not model yet, with the AST class that produced them."""
    counts: dict[str, int] = {}
    for node in irl.walk(module.items):  # type: ignore[arg-type]
        if isinstance(node, (irl.EUnsupported, irl.SUnsupported, irl.IUnsupported)):
            counts[node.node] = counts.get(node.node, 0) + 1
    return dict(sorted(counts.items()))


def capabilities(name: str) -> dict[str, str]:
    """The lane's feature table, as printed by `polyglot lowering lanes`."""
    return dict(lane(name).capabilities)


def try_emit(
    module: irl.Module, name: str, *, source_name: str = "main.poly"
) -> tuple[str | None, str | None]:
    """Emit, answering ``(text, error)`` instead of raising."""
    try:
        return emit(module, name, source_name=source_name), None
    except NotLowered as error:
        return None, str(error)
