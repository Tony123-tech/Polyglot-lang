"""Suspend-frame planning for generators and async functions.

A suspended frame is the shared primitive behind `yield`, `await`, `send`,
`resume` and `yield from`.  The native lanes have no call-stack suspension, so
a function that can suspend is compiled into a heap-pinned frame plus a
`switch (pc)` state machine.  This module computes the two facts that state
machine lowering needs before it can emit anything:

* where every suspend point is, and which live values must survive it;
* the concrete frame layout: a `u32` program counter, a tag, a per-function
  locals struct, and input/output slots.

The analysis is instruction-precise.  Block-level liveness would capture a
local that is defined *after* the last suspend point in the same block; walking
the block backwards from `live_out` avoids that over-approximation.

Only values that are live *after* a suspend point are stored.  A value read
solely to compute the yielded expression has already been consumed when the
frame suspends, so it stays on the ordinary stack.

The frame is owned as `Pin<Box<SuspendFrame<Out, In>>>`: a frame may contain
references to its own locals and may outlive the caller's stack frame, so it
cannot be moved after construction and cannot live on the stack.

Diagnostics use `E003` for API misuse and `E006` for a missing function.
"""

from __future__ import annotations

from typing import Any

from compiler.frontend.errors import PolyglotError
from compiler.ir.framework import (
    UNIT_TYPE,
    Cfg,
    HirType,
    MirFunction,
    MirInstr,
    MirModule,
)

__all__ = [
    "FRAME_TAGS",
    "MAX_SUSPEND_POINTS",
    "PC_TYPE",
    "suspend_frame_layout",
    "suspend_frame_plan",
    "suspend_liveness",
    "suspend_points",
]

PC_TYPE = "u32"
# pc 0 is the function entry; every suspend point gets 1..MAX.
MAX_SUSPEND_POINTS = (1 << 32) - 2
FRAME_TAGS = ("Ready", "Suspended", "Completed", "Panicked")
_LOCALS_PREFIX = "PolyglotFrameLocals_"
_HANDLE_PREFIX = "Pin<Box<SuspendFrame<"


def _fail(code: str, message: str, **context: Any) -> None:
    """Raise a structured IR diagnostic with optional context keys."""
    details = ", ".join(f"{key}={value!r}" for key, value in sorted(context.items()))
    raise PolyglotError(
        code,
        f"{message} ({details})" if details else message,
        phase="ir",
    )


def _require_function(value: object) -> MirFunction:
    """Return a MIR function or raise E003."""
    if not isinstance(value, MirFunction):
        _fail("E003", "expected a MirFunction", value=type(value).__name__)
    return value


def _require_type(value: object, label: str) -> HirType:
    """Return a HIR type or raise E003."""
    if not isinstance(value, HirType):
        _fail("E003", f"{label} must be a HirType", value=type(value).__name__)
    return value


def _is_suspend(instr: MirInstr) -> tuple[bool, str | None]:
    """Return whether an instruction suspends, and which kind it is.

    `yield from` is a third kind, not a synonym for `yield`: the frame hands an
    element upward but keeps a *child* frame handle across the suspension, so
    the plan has to spill one more thing and the lowering has to know the
    element arrives from somewhere else.
    """
    if instr.op == "yield":
        return True, "yield"
    if instr.op == "yield_from":
        return True, "yield_from"
    if instr.op == "await":
        return True, "await"
    node = instr.meta.get("node")
    if node == "Yield":
        return True, "yield"
    if node == "YieldFrom":
        return True, "yield_from"
    if node == "Await":
        return True, "await"
    return False, None


def _reads(instr: MirInstr) -> set[str]:
    """Variables read by one instruction, including a compound store target."""
    result = {str(arg.value) for arg in instr.args if arg.kind == "var"}
    target = instr.meta.get("target")
    if (
        instr.op == "store"
        and isinstance(target, str)
        and instr.meta.get("compound", False)
    ):
        result.add(target)
    return result


def _defs(instr: MirInstr) -> set[str]:
    """Variables written by one instruction."""
    result = set()
    if instr.dest:
        result.add(instr.dest)
    target = instr.meta.get("target")
    if instr.op == "store" and isinstance(target, str):
        result.add(target)
    return result


def _type_map(function: MirFunction) -> dict[str, HirType]:
    """Collect the declared type of every name that appears in the function."""
    types = {param.name: param.ty for param in function.params}
    for block in function.cfg.blocks.values():
        for instr in block.instructions:
            declared = instr.meta.get("ty")
            if isinstance(declared, HirType) and instr.dest:
                types.setdefault(instr.dest, declared)
            for arg in instr.args:
                if arg.kind == "var" and isinstance(arg.ty, HirType):
                    types.setdefault(str(arg.value), arg.ty)
            if instr.dest and instr.args and isinstance(instr.args[0].ty, HirType):
                types.setdefault(instr.dest, instr.args[0].ty)
    return types


_DELEGABLE = frozenset({"Iterator", "Generator", "AsyncIterator", "Vec", "Array"})
_UNKNOWN_NAMES = frozenset({"unknown", "?"})


def _is_known(ty: HirType) -> bool:
    """Whether a type carries information beyond "no idea"."""
    return ty.name not in _UNKNOWN_NAMES


def _delegated_element(instr: MirInstr) -> HirType:
    """The element type a `yield from` operand produces.

    A delegated operand is a value of an iterable type, so its element is the
    first type argument. An operand whose type is not known here keeps the
    frame output `unknown` rather than silently claiming the enclosing
    function's element type: the two agree only when the delegating function
    forwards elements unchanged.
    """
    if instr.args and isinstance(instr.args[0].ty, HirType):
        operand = instr.args[0].ty
        if operand.name in _DELEGABLE and operand.args:
            return operand.args[0]
    return HirType("unknown")


def _point_output(
    instr: MirInstr,
    kind: str,
    *,
    element: HirType | None = None,
) -> HirType:
    """Return the value a suspend point hands to its caller.

    `element` is the enclosing function's declared element type. It is the last
    resort for a delegation whose operand type the lowering could not recover
    (`yield from inner()` produces a call result typed `unknown`); a delegating
    function forwards those elements unchanged, so its own declaration is the
    best answer available.
    """
    if kind == "yield":
        if instr.args and isinstance(instr.args[0].ty, HirType):
            return instr.args[0].ty
        declared = instr.meta.get("element_type")
        if isinstance(declared, HirType):
            return declared
        return UNIT_TYPE
    if kind == "yield_from":
        declared = instr.meta.get("element_type")
        if isinstance(declared, HirType) and _is_known(declared):
            return declared
        operand = _delegated_element(instr)
        if _is_known(operand):
            return operand
        if element is not None and _is_known(element):
            return element
        return operand
    declared = instr.meta.get("ty")
    return declared if isinstance(declared, HirType) else HirType("unknown")


def _function_output(function: MirFunction) -> HirType:
    """Derive the yield element type from an `Iterator<T>` return surface."""
    ret = function.ret
    if ret.name in {"Iterator", "Generator"} and ret.args:
        return ret.args[0]
    return HirType("unknown")


def suspend_points(target: MirFunction) -> dict[str, Any]:
    """List suspend instructions without computing liveness.

    The result is deterministic: points follow block label order and then
    instruction order.  This helper is useful to callers that only need the
    state-machine skeleton.
    """
    function = _require_function(target)
    element = _function_output(function)
    points: list[dict[str, Any]] = []
    for label in sorted(function.cfg.blocks):
        block = function.cfg.blocks[label]
        for index, instr in enumerate(block.instructions):
            marker, kind = _is_suspend(instr)
            if not marker:
                continue
            points.append(
                {
                    "index": len(points),
                    "pc": len(points) + 1,
                    "kind": kind,
                    "delegate": kind == "yield_from",
                    "block": label,
                    "instruction": index,
                    "output_type": _point_output(
                        instr, kind or "yield", element=element
                    ).text,
                }
            )
    return {
        "function": function.name,
        "points": tuple(points),
        "count": len(points),
        "pc_type": PC_TYPE,
        "entry_pc": 0,
    }


def _upward_uses(block: Any) -> tuple[set[str], set[str]]:
    """Return the uses visible at block entry and all names the block defines."""
    defined: set[str] = set()
    uses: set[str] = set()
    for instr in block.instructions:
        for name in _reads(instr):
            if name not in defined:
                uses.add(name)
        defined |= _defs(instr)
    for operand in (block.terminator.cond, block.terminator.value):
        if operand is not None and operand.kind == "var":
            name = str(operand.value)
            if name not in defined:
                uses.add(name)
    return uses, defined


def _exact_liveness(cfg: Cfg) -> dict[str, Any]:
    """Block liveness with upward-exposed uses, not aggregate reads.

    `mir_liveness` adds every read to the block's use set, so a temporary
    defined earlier in the same block still looks live-in.  That would spill
    the loop condition temporary into the frame.  This version only counts a
    read when no earlier instruction in the block defined the name.
    """
    uses: dict[str, set[str]] = {}
    defs: dict[str, set[str]] = {}
    for label, block in cfg.blocks.items():
        uses[label], defs[label] = _upward_uses(block)
    live_in = {label: set[str]() for label in cfg.blocks}
    live_out = {label: set[str]() for label in cfg.blocks}
    changed = True
    iterations = 0
    while changed:
        changed = False
        iterations += 1
        for label in sorted(cfg.blocks):
            block = cfg.blocks[label]
            out: set[str] = set()
            for target in block.terminator.targets:
                out |= live_in.get(target, set())
            new_in = uses[label] | (out - defs[label])
            if new_in != live_in[label] or out != live_out[label]:
                live_in[label] = new_in
                live_out[label] = out
                changed = True
    return {
        "live_in": {label: tuple(sorted(live_in[label])) for label in sorted(live_in)},
        "live_out": {
            label: tuple(sorted(live_out[label])) for label in sorted(live_out)
        },
        "iterations": iterations,
    }


def _live_at_points(
    function: MirFunction,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Compute the live set immediately after every suspend instruction."""
    live = _exact_liveness(function.cfg)
    live_out = {label: set(values) for label, values in live["live_out"].items()}
    points: list[dict[str, Any]] = []
    for label in sorted(function.cfg.blocks):
        block = function.cfg.blocks[label]
        live_now = set(live_out.get(label, set()))
        for index in range(len(block.instructions) - 1, -1, -1):
            instr = block.instructions[index]
            marker, kind = _is_suspend(instr)
            if marker:
                # A delegation point keeps its child frame handle alive even if
                # nothing reads it again: the next resume of the outer frame
                # advances the child, so the handle is live across the
                # suspension by construction, not by a later use.
                spilled = set(live_now)
                if kind == "yield_from":
                    spilled |= {
                        str(arg.value) for arg in instr.args if arg.kind == "var"
                    }
                points.append(
                    {
                        "index": len(points),
                        "pc": len(points) + 1,
                        "kind": kind,
                        "delegate": kind == "yield_from",
                        "block": label,
                        "instruction": index,
                        "live": tuple(sorted(spilled)),
                        "output_type": _point_output(
                            instr, kind or "yield", element=_function_output(function)
                        ),
                    }
                )
            live_now = (live_now - _defs(instr)) | _reads(instr)
    points.sort(key=lambda item: (item["block"], item["instruction"]))
    for index, point in enumerate(points):
        point["index"] = index
        point["pc"] = index + 1
    return points, live


def suspend_liveness(target: MirFunction) -> dict[str, Any]:
    """Compute instruction-precise liveness at every suspend point.

    For each `yield`, `yield from` or `await`, the result names the values that
    are read after the suspension and therefore must live in the frame.  Values
    defined after the point are not captured even when they are live at block
    exit.

    A `yield from` point additionally keeps its child frame handle, and marks
    the point `delegate`: the frame hands the child's elements upward and has to
    advance the child on the next resume, so the handle is live by construction
    even when no later use reads it.
    """
    function = _require_function(target)
    points, live = _live_at_points(function)
    types = _type_map(function)
    captured: list[str] = []
    for point in points:
        for name in point["live"]:
            if name not in captured:
                captured.append(name)
    captured.sort()
    return {
        "function": function.name,
        "points": tuple(
            {
                "index": point["index"],
                "pc": point["pc"],
                "kind": point["kind"],
                "delegate": point["delegate"],
                "block": point["block"],
                "instruction": point["instruction"],
                "live": point["live"],
                "output_type": point["output_type"].text,
            }
            for point in points
        ),
        "captured": tuple(captured),
        "captured_types": tuple(
            {"name": name, "type": types.get(name, HirType("unknown")).text}
            for name in captured
        ),
        "count": len(points),
        "iterations": live["iterations"],
    }


def suspend_frame_layout(
    function: MirFunction,
    *,
    input_type: HirType | None = None,
    output_type: HirType | None = None,
) -> dict[str, Any]:
    """Compute the concrete `SuspendFrame` layout for one function.

    `input_type` is the type of the value `send()` hands to the frame; it
    defaults to unit.  `output_type` is the type of the yielded value and
    defaults to the element of an `Iterator<T>` return surface.
    """
    root = _require_function(function)
    analysis = suspend_liveness(root)
    points = analysis["points"]
    if len(points) > MAX_SUSPEND_POINTS:
        _fail(
            "E003",
            "too many suspend points for a u32 program counter",
            function=root.name,
            count=len(points),
            maximum=MAX_SUSPEND_POINTS,
        )
    out_ty = (
        _require_type(output_type, "output_type")
        if output_type is not None
        else _function_output(root)
    )
    in_ty = (
        _require_type(input_type, "input_type") if input_type is not None else UNIT_TYPE
    )
    types = _type_map(root)
    fields = tuple(
        {
            "name": name,
            "type": types.get(name, HirType("unknown")).text,
        }
        for name in analysis["captured"]
    )
    locals_name = f"{_LOCALS_PREFIX}{root.name}"
    return {
        "function": root.name,
        "pc_type": PC_TYPE,
        "entry_pc": 0,
        "tag_type": "PolyglotFrameTag",
        "tag_values": FRAME_TAGS,
        "locals": {
            "name": locals_name,
            "fields": fields,
        },
        "points": tuple(
            {
                "index": point["index"],
                "pc": point["pc"],
                "kind": point["kind"],
                "delegate": point["delegate"],
                "block": point["block"],
                "instruction": point["instruction"],
                "live": point["live"],
            }
            for point in points
        ),
        "delegates": tuple(
            point["pc"] for point in points if point["kind"] == "yield_from"
        ),
        "input_type": in_ty.text,
        "output_type": out_ty.text,
        "handle": f"{_HANDLE_PREFIX}{out_ty.text}, {in_ty.text}>>>",
        "pinned": True,
        "count": len(points),
    }


def suspend_frame_plan(
    module: MirModule,
    *,
    input_type: HirType | None = None,
    output_type: HirType | None = None,
) -> dict[str, Any]:
    """Plan every suspended function in a MIR module."""
    if not isinstance(module, MirModule):
        _fail("E003", "expected a MirModule", value=type(module).__name__)
    layouts: dict[str, Any] = {}
    for name in sorted(module.functions):
        function = module.functions[name]
        marker = any(
            _is_suspend(instr)[0]
            for block in function.cfg.blocks.values()
            for instr in block.instructions
        )
        if not marker:
            continue
        layouts[name] = suspend_frame_layout(
            function, input_type=input_type, output_type=output_type
        )
    return {
        "pc_type": PC_TYPE,
        "entry_pc": 0,
        "max_suspend_points": MAX_SUSPEND_POINTS,
        "functions": layouts,
        "count": len(layouts),
    }
