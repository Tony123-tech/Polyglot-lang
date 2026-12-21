"""Suspend-frame planning: yield markers, precise liveness and frame layout.

The tests use the real parser and IR pipeline.  They pin the representation
the native state-machine lowering will consume, and the instruction-precise
liveness rule that keeps a value defined after a suspension out of the frame.
"""

from __future__ import annotations

import pytest

from compiler.frontend.errors import PolyglotError
from compiler.ir.framework import (
    HirType,
    ir_lower_ast_to_hir,
    ir_lower_hir_to_mir,
)
from compiler.ir.suspend import (
    FRAME_TAGS,
    MAX_SUSPEND_POINTS,
    PC_TYPE,
    suspend_frame_layout,
    suspend_frame_plan,
    suspend_liveness,
    suspend_points,
)

COUNTER = """
fn counter(limit: i64) -> Iterator<i64> {
    let mut a = 0;
    let mut b = 1;
    while a < limit {
        yield a;
        let next = a + b;
        a = b;
        b = next;
    }
}
"""

VALUES_AFTER_SUSPENSION = """
fn values() -> Iterator<i64> {
    let only_for_yield = 1;
    yield only_for_yield;
    let defined_after = 2;
    defined_after + 3
}
"""

THREE_MARKS = """
fn marks() -> Iterator<i64> {
    yield 1;
    yield 2;
    yield 3;
    0
}
"""

ASYNC_AWAIT = """
async fn wait_once() -> i64 {
    let input = 1;
    let result = await polyglot_sleep_ms(input);
    result + 1
}
"""


def _function(source: str, name: str):
    """Parse, lower, and return one MIR function."""
    module = ir_lower_hir_to_mir(ir_lower_ast_to_hir(source))
    return module, module.functions[name]


def _hir_nodes(expr):
    """Walk a HIR tree in source order."""
    nodes = [expr]
    for arg in expr.args:
        nodes.extend(_hir_nodes(arg))
    for branch in expr.branches:
        if branch.condition is not None:
            nodes.extend(_hir_nodes(branch.condition))
        nodes.extend(_hir_nodes(branch.body))
    for stmt in expr.meta.get("stmts", ()):
        if getattr(stmt, "value", None) is not None:
            nodes.extend(_hir_nodes(stmt.value))
    return nodes


def test_yield_is_first_class_in_hir_and_mir() -> None:
    """`yield` is a HIR/MIR node, not an opaque `op` placeholder."""
    module, function = _function(COUNTER, "counter")
    del module
    hir = ir_lower_ast_to_hir(COUNTER)
    kinds = [node.kind for node in _hir_nodes(hir.functions["counter"].body)]
    assert "yield" in kinds
    ops = [
        instr.op
        for block in function.cfg.blocks.values()
        for instr in block.instructions
    ]
    assert ops.count("yield") == 1


def test_liveness_captures_values_read_after_suspension() -> None:
    """Mutable state and the parameter survive the suspension; `next` does not."""
    _, function = _function(COUNTER, "counter")
    analysis = suspend_liveness(function)
    assert analysis["count"] == 1
    assert analysis["points"][0]["live"] == ("a", "b", "limit")
    assert analysis["captured"] == ("a", "b", "limit")
    assert {item["name"] for item in analysis["captured_types"]} == {
        "a",
        "b",
        "limit",
    }


def test_values_defined_after_suspension_stay_on_the_stack() -> None:
    """A value only read to compute the yield, or defined later, is not spilled."""
    _, function = _function(VALUES_AFTER_SUSPENSION, "values")
    analysis = suspend_liveness(function)
    assert analysis["count"] == 1
    assert analysis["points"][0]["live"] == ()
    assert analysis["captured"] == ()


def test_each_suspend_point_gets_a_consecutive_program_counter() -> None:
    """`pc` starts at 1; 0 belongs to the entry state."""
    _, function = _function(THREE_MARKS, "marks")
    analysis = suspend_liveness(function)
    assert analysis["count"] == 3
    assert [point["pc"] for point in analysis["points"]] == [1, 2, 3]
    assert [point["kind"] for point in analysis["points"]] == [
        "yield",
        "yield",
        "yield",
    ]


def test_await_is_the_same_kind_of_suspend_point() -> None:
    """An `await` is a suspend point with the same frame contract as `yield`."""
    _, function = _function(ASYNC_AWAIT, "wait_once")
    analysis = suspend_liveness(function)
    assert analysis["count"] == 1
    assert analysis["points"][0]["kind"] == "await"
    # The awaited result temporary is read by the following `let`, so it must
    # survive the suspension even though the source-level binding does not.
    assert analysis["points"][0]["live"] == ("t2",)
    assert analysis["captured"] == ("t2",)


def test_frame_layout_is_u32_pinned_and_per_function() -> None:
    """The layout names the local struct, the tags and the pinned handle."""
    _, function = _function(COUNTER, "counter")
    layout = suspend_frame_layout(function)
    assert layout["pc_type"] == PC_TYPE
    assert layout["entry_pc"] == 0
    assert layout["tag_values"] == FRAME_TAGS
    assert layout["locals"]["name"] == "PolyglotFrameLocals_counter"
    assert layout["locals"]["fields"] == (
        {"name": "a", "type": "i64"},
        {"name": "b", "type": "i64"},
        {"name": "limit", "type": "i64"},
    )
    assert layout["output_type"] == "i64"
    assert layout["input_type"] == "()"
    assert layout["handle"] == "Pin<Box<SuspendFrame<i64, ()>>>"
    assert layout["pinned"] is True
    assert MAX_SUSPEND_POINTS == (1 << 32) - 2


def test_frame_layout_accepts_send_and_async_output_types() -> None:
    """The caller can pin the `send()` input and the yielded output explicitly."""
    _, function = _function(COUNTER, "counter")
    layout = suspend_frame_layout(
        function,
        input_type=HirType("i64"),
        output_type=HirType("String"),
    )
    assert layout["handle"] == "Pin<Box<SuspendFrame<String, i64>>>"


def test_frame_plan_lists_only_suspended_functions() -> None:
    """A module gets one layout per generator/async function and no others."""
    module, _ = _function(
        COUNTER + "\nfn plain(x: i64) -> i64 { x + 1 }\n",
        "counter",
    )
    plan = suspend_frame_plan(module)
    assert plan["pc_type"] == PC_TYPE
    assert plan["count"] == 1
    assert set(plan["functions"]) == {"counter"}


def test_suspend_points_helper_agrees_with_liveness_order() -> None:
    """Discovery and analysis produce the same point order and counters."""
    _, function = _function(THREE_MARKS, "marks")
    discovered = suspend_points(function)
    analysed = suspend_liveness(function)
    assert discovered["count"] == analysed["count"] == 3
    assert [
        (point["pc"], point["block"], point["instruction"])
        for point in discovered["points"]
    ] == [
        (point["pc"], point["block"], point["instruction"])
        for point in analysed["points"]
    ]


def test_non_function_input_is_rejected() -> None:
    """The planning API refuses a value that is not a MIR function."""
    with pytest.raises(PolyglotError, match="E003"):
        suspend_liveness(object())  # type: ignore[arg-type]


DELEGATION = """
fn inner() -> Iterator<i64> {
    yield 1;
    yield 2;
}

fn outer() -> Iterator<i64> {
    yield 0;
    yield from inner();
    yield 3;
}
"""


def test_yield_from_is_its_own_suspend_kind() -> None:
    """Delegation is not spelled as a `yield`: the frame has to know the child.

    Flattened into `yield`, a `yield from` would look like any other suspension
    and the frame would have nothing to advance on the next resume.
    """
    _, function = _function(DELEGATION, "outer")
    analysis = suspend_liveness(function)
    assert analysis["count"] == 3
    assert [point["kind"] for point in analysis["points"]] == [
        "yield",
        "yield_from",
        "yield",
    ]
    assert [point["delegate"] for point in analysis["points"]] == [False, True, False]


def test_delegation_spills_the_child_frame_handle() -> None:
    """The delegate is live across the point even though nothing reads it after."""
    _, function = _function(DELEGATION, "outer")
    analysis = suspend_liveness(function)
    point = analysis["points"][1]
    assert point["live"] == ("t2",)
    assert analysis["captured"] == ("t2",)
    assert analysis["captured_types"] == (
        {"name": "t2", "type": "Iterator<i64>"},
    )


def test_delegation_point_hands_the_child_element_upward() -> None:
    """The point's output type is the child element, not the outer frame's tail."""
    _, function = _function(DELEGATION, "outer")
    analysis = suspend_liveness(function)
    assert [point["output_type"] for point in analysis["points"]] == ["i64"] * 3


def test_frame_layout_names_the_delegation_points() -> None:
    """The layout lists the `pc` values a resume has to route into a child."""
    _, function = _function(DELEGATION, "outer")
    layout = suspend_frame_layout(function)
    assert layout["delegates"] == (2,)
    assert layout["locals"]["fields"] == (
        {"name": "t2", "type": "Iterator<i64>"},
    )


def test_delegation_lowers_to_one_mir_instruction() -> None:
    """One instruction, not a driver loop: the step loop lives in the frame."""
    _, function = _function(DELEGATION, "outer")
    ops = [
        instr.op for block in function.cfg.blocks.values() for instr in block.instructions
    ]
    assert ops.count("yield_from") == 1
    assert ops.count("yield") == 2


def test_entry_skeleton_and_liveness_agree_on_delegation() -> None:
    """`suspend_points` reports the same kind and flag as the full analysis."""
    _, function = _function(DELEGATION, "outer")
    skeleton = suspend_points(function)
    analysis = suspend_liveness(function)
    assert [point["kind"] for point in skeleton["points"]] == [
        point["kind"] for point in analysis["points"]
    ]
    assert [point["delegate"] for point in skeleton["points"]] == [
        point["delegate"] for point in analysis["points"]
    ]
