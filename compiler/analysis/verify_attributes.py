"""`#[verify]` — require a bounded symbolic proof for a function at compile time.

Frame H (:mod:`compiler.formal.framework`) could symbolically execute a
function over bounded paths, but nothing consumed the attribute that asks for
it, so marking a function `#[verify]` was a comment.  This pass makes the
attribute a gate: the function must lie inside Frame H's supported scalar
subset, and its bounded exploration must come back complete and proved.
"""

from __future__ import annotations

from compiler.core.ast_nodes import FnDecl, Program, TypeName
from runtime.diagnostics import PillarError

_BOUND_KEYS = {"max_steps", "max_unroll", "max_paths"}
_ATTRIBUTE = "verify"
_SCALARS = frozenset(
    {"i8", "i16", "i32", "i64", "isize", "u8", "u16", "u32", "u64", "usize", "bool"}
)


def _parse_bounds(args: str, fn: FnDecl) -> dict[str, int]:
    """Parse `max_steps = 8, max_paths = 16` into keyword bounds."""
    bounds: dict[str, int] = {}
    if not args.strip():
        return bounds
    for piece in args.split(","):
        if "=" not in piece:
            raise PillarError(
                "E003",
                "`#[verify]` takes `key = value` bounds",
                reason=f"cannot read `{piece.strip()}` as a bound",
                help_text="write e.g. `#[verify(max_steps = 32)]`",
                note="VerifyAttributeSyntax",
                line=fn.line,
                col=fn.col,
                span=fn.span,
            )
        key, _, value = piece.partition("=")
        key = key.strip()
        if key not in _BOUND_KEYS:
            raise PillarError(
                "E003",
                f"`#[verify]` has no bound named `{key}`",
                reason=f"known bounds are {', '.join(sorted(_BOUND_KEYS))}",
                note="VerifyAttributeSyntax",
                line=fn.line,
                col=fn.col,
                span=fn.span,
            )
        try:
            number = int(value.strip())
        except ValueError:
            raise PillarError(
                "E003",
                f"`#[verify]` bound `{key}` is not an integer",
                reason=f"`{value.strip()}` is not an integer literal",
                note="VerifyAttributeSyntax",
                line=fn.line,
                col=fn.col,
                span=fn.span,
            ) from None
        if number <= 0:
            raise PillarError(
                "E003",
                f"`#[verify]` bound `{key}` must be positive",
                reason=f"got {number}",
                note="VerifyAttributeSyntax",
                line=fn.line,
                col=fn.col,
                span=fn.span,
            )
        bounds[key] = number
    return bounds


def _outside_scalar_signature(fn: FnDecl) -> str | None:
    """Name the first parameter or return type Frame H does not model."""
    for param in fn.params:
        ty = param.ty
        if not isinstance(ty, TypeName) or ty.name not in _SCALARS:
            label = ty.name if isinstance(ty, TypeName) else "inferred"
            return f"parameter type `{label}` is not a bounded scalar"
    if fn.ret is not None and (
        not isinstance(fn.ret, TypeName) or fn.ret.name not in _SCALARS | {"()"}
    ):
        label = fn.ret.name if isinstance(fn.ret, TypeName) else "inferred"
        return f"return type `{label}` is not a bounded scalar"
    return None


def check_verify_attributes(program: Program) -> None:
    """Reject a `#[verify]` function whose bounded proof is not established."""
    for item in program.items:
        if not isinstance(item, FnDecl):
            continue
        attribute = next(
            (attr for attr in item.attributes if attr.name == _ATTRIBUTE), None
        )
        if attribute is None:
            continue
        outside = _outside_scalar_signature(item)
        if outside is not None:
            raise PillarError(
                "E003",
                f"`#[verify]` function `{item.name}` is outside the bounded subset",
                reason=outside,
                help_text=(
                    "Frame H analyses scalar i64/bool control flow; remove the "
                    "attribute or reduce the function to that subset"
                ),
                note="VerifyUnsupported",
                line=item.line,
                col=item.col,
                span=item.span,
            )
        from compiler.formal.framework import formal_sym_exec_bounded_paths

        bounds = _parse_bounds(attribute.args or "", item)
        try:
            report = formal_sym_exec_bounded_paths(
                item,
                function=item.name,
                strict=False,
                span=item.span,
                **bounds,
            )
        except PillarError as error:
            diagnostic = error.diagnostic
            raise PillarError(
                "E003",
                f"`#[verify]` function `{item.name}` is outside the bounded subset",
                reason=diagnostic.reason,
                help_text=(
                    "Frame H analyses scalar i64/bool control flow; remove the "
                    "attribute or reduce the function to that subset"
                ),
                note="VerifyUnsupported",
                line=item.line,
                col=item.col,
                span=item.span,
            ) from error
        if report.proved:
            continue
        if not report.complete:
            raise PillarError(
                "E002",
                f"`#[verify]` bound reached in `{item.name}`",
                reason=(
                    f"bounds {report.bounds} explored {report.explored} path(s); "
                    "the bounded proof is incomplete"
                ),
                help_text="raise max_steps/max_unroll/max_paths or shrink the guards",
                note="VerifyIncomplete",
                line=item.line,
                col=item.col,
                span=item.span,
            )
        raise PillarError(
            "E002",
            f"`#[verify]` cannot prove `{item.name}`",
            reason=(
                f"{len(report.paths)} path(s) explored, "
                "at least one is infeasible-unknown or truncated"
            ),
            help_text="narrow the parameter domain so every path is decidable",
            note="VerifyUnknown",
            line=item.line,
            col=item.col,
            span=item.span,
        )


__all__ = ["check_verify_attributes"]
