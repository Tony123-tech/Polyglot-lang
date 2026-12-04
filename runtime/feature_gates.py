"""Shared validation for explicitly requested but unavailable language features."""

from __future__ import annotations

from collections.abc import Iterator, Mapping

from compiler.analysis.flow_diagnostics import warn_unreachable_after_return
from compiler.analysis.question_marks import check_question_marks
from compiler.analysis.verify_attributes import check_verify_attributes
from compiler.core.ast_nodes import (
    FnDecl,
    Node,
    Program,
    TraitDecl,
    TypeDynTrait,
)
from runtime.diagnostics import PillarError

# Pure source metadata: it never contains child nodes, and `source_lines` can
# be large enough that walking it would be wasteful.
_SKIP_FIELDS = frozenset({"line", "col", "span", "source_lines"})


def _walk(value: object, seen: set[int] | None = None) -> Iterator[Node]:
    """Yield every :class:`Node` reachable from ``value`` exactly once.

    ``Node`` dataclasses are unhashable and callers may hand us a DAG (shared
    subtrees) or even a cyclic graph, so identity tracking is explicit.  Only
    dataclass fields and container values are traversed; scalar metadata and
    ``None`` are ignored.
    """
    if seen is None:
        seen = set()
    if isinstance(value, Node):
        if id(value) in seen:
            return
        seen.add(id(value))
        yield value
        for field_name in getattr(value, "__dataclass_fields__", {}):
            if field_name in _SKIP_FIELDS:
                continue
            yield from _walk(getattr(value, field_name), seen)
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _walk(item, seen)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk(item, seen)


def check_dyn_bound_ambiguity(program: Program) -> None:
    """A method shared by two bounds cannot be called without an upcast."""
    traits = {node.name: node for node in program.items if isinstance(node, TraitDecl)}
    for node in _walk(program):
        if not isinstance(node, TypeDynTrait) or len(node.bounds) < 2:
            continue
        providers: dict[str, str] = {}
        for bound in node.bounds:
            declaration = traits.get(bound.name)
            if declaration is None:
                continue
            for item in declaration.items:
                if item.fn is None:
                    continue
                previous = providers.get(item.fn.name)
                if previous is not None:
                    raise PillarError(
                        "E003",
                        f"method `{item.fn.name}` is provided by both "
                        f"`{previous}` and `{bound.name}`",
                        reason="a `dyn A + B` value has no upcast to pick one",
                        help_text="disambiguate the call or use a single trait object",
                        note="AmbiguousTraitObjectMethod",
                        line=item.fn.line,
                        col=item.fn.col,
                        span=item.fn.span,
                    )
                providers[item.fn.name] = bound.name


def validate_program_features(program: Program) -> None:
    """Reject unavailable feature annotations and flag dead control flow."""
    warn_unreachable_after_return(program)
    check_dyn_bound_ambiguity(program)
    check_question_marks(program)
    check_verify_attributes(program)
    for node in _walk(program):
        if not isinstance(node, FnDecl):
            continue
        exports_c = node.abi is not None or any(
            attr.name == "no_mangle" for attr in node.attributes
        )
        if exports_c and node.generics:
            raise PillarError(
                "E003",
                f"function `{node.name}` is exported with a C symbol, so it "
                "cannot be generic",
                reason=(
                    "one C symbol has one machine-level signature, but a "
                    "generic function has one instantiation per type argument"
                ),
                help_text=(
                    "drop the type parameters, or remove `#[no_mangle]` / "
                    '`extern "C"` and call the generic from a concrete wrapper'
                ),
                note="GenericCFunction",
                line=node.line,
                col=node.col,
                span=node.span,
            )
        for attr in node.attributes:
            if attr.name not in {"gpu", "npu"}:
                continue
            raise PillarError(
                "E007",
                f"the `#[{attr.name}]` accelerator feature is not supported",
                reason="GPU/NPU kernel offloading is not implemented",
                help_text=(
                    "remove the accelerator attribute or use the supported "
                    "Python/native CPU backend"
                ),
                note="UnsupportedAcceleratorFeature",
                line=attr.line,
                col=attr.col,
                span=attr.span,
            )


__all__ = ["check_dyn_bound_ambiguity", "validate_program_features"]
