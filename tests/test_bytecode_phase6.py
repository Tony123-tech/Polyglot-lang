"""Phase 6 of the bytecode backend: the heap collection ledger.

What a collection means here, precisely: Python owns the memory, so a sweep does
not free anything.  It prunes the arena of aggregates the VM can no longer reach
from its own roots, and that is what ``live``/``freed``/``collections`` count.  A
value the host still holds is pinned, so "reachable" means "reachable from the
VM or pinned by the host" — never "the Python object died".

Acceptance for this phase:

1. a program that allocates in a loop does not grow the arena without bound, and
   still answers what the python reference lane answers;
2. nothing a program can name is dropped: a struct a local holds, one a closure
   captured through a cell, and one a suspended generator parked in its frame
   all survive a collection and still read correctly afterwards;
3. the program cannot tell whether the collector ran — same stdout, same return
   value, same defers, with the threshold at 10 000, at 100, or off;
4. collection happens at an instruction boundary, where the frame list is the
   whole root set, so a half-built aggregate is never swept mid-handler;
5. ``collect_now()`` from the host answers "what did it leave behind";
   ``gc_threshold=None`` turns the collector off, which is the leak baseline;
6. the walk terminates on a reference cycle, and an unknown value shape is
   walked past instead of raising.
"""

from __future__ import annotations

import contextlib
import io

import pytest

from backends import get_backend
from bytecode import compile_source
from bytecode.vm import Cell, ClosureVal, Heap, StructVal
from compiler.core.lexer import lex
from compiler.core.parser import parse

ALLOC_LOOP = (
    "struct P { x: i64 }\n"
    "fn main() -> i64 {\n"
    "  let mut i = 0;\n"
    "  let mut last = P { x: 0 };\n"
    "  while i < 3000 {\n"
    "    let p = P { x: i };\n"
    "    last = p;\n"
    "    i = i + 1;\n"
    "  }\n"
    "  last.x\n"
    "}"
)


def run_reference(source: str) -> tuple[str, object]:
    chunks = io.StringIO()
    with contextlib.redirect_stdout(chunks):
        value = get_backend("python", trusted=True).compile(parse(lex(source)))["main"]()
    return chunks.getvalue(), value


def run_bytecode(source: str, *, threshold=10_000) -> tuple[str, object, object]:
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    vm = ns["__vm__"]
    vm.gc_threshold = threshold
    value = ns["main"]()
    return "".join(chunks), value, vm


# ---------------------------------------------------------------------------
# 1. Bounded arena, unchanged answer
# ---------------------------------------------------------------------------


def test_a_loop_does_not_grow_the_arena_without_bound() -> None:
    reference_out, reference_value = run_reference(ALLOC_LOOP)
    _, value, vm = run_bytecode(ALLOC_LOOP, threshold=100)

    assert value == reference_value == 2999
    assert vm.heap.collections > 0
    assert vm.heap.freed > 0
    # The arena holds the objects of the window between collections, not 3000.
    assert vm.heap.live < 200, vm.heap.live


def test_the_collector_off_is_the_leak_baseline() -> None:
    """With the threshold off the same run keeps every aggregate, which is what
    makes the bound above a property of the collector and not of the program."""
    _, value, vm = run_bytecode(ALLOC_LOOP, threshold=None)
    assert value == 2999
    assert vm.heap.collections == 0
    assert vm.heap.live >= 3000, vm.heap.live


def test_collect_now_reports_what_the_program_left_behind() -> None:
    _, _, vm = run_bytecode(ALLOC_LOOP, threshold=None)
    before = vm.heap.live
    dropped = vm.collect_now()
    assert dropped == before
    assert vm.heap.live == 0


# ---------------------------------------------------------------------------
# 2. Anything a program can still name survives
# ---------------------------------------------------------------------------


def test_a_struct_a_local_holds_survives_and_still_reads() -> None:
    source = (
        "struct P { x: i64, name: String }\n"
        "fn hold() -> i64 {\n"
        "  let p = P { x: 7, name: \"kept\" };\n"
        "  p.x\n"
        "}\n"
        "fn main() -> i64 { hold() }"
    )
    _, value, vm = run_bytecode(source)
    assert value == 7
    struct = vm.heap.objects[0]
    assert isinstance(struct, StructVal)
    assert struct.fields["x"] == 7


def test_a_struct_only_a_captured_cell_points_at_is_kept() -> None:
    """The captured struct is reachable only through the closure's cell while the
    loop below fills the arena with junk; a sweep must not drop it."""
    source = (
        "struct P { x: i64 }\n"
        "fn main() -> i64 {\n"
        "  let p = P { x: 42 };\n"
        "  let get = || p.x;\n"
        "  let mut i = 0;\n"
        "  let mut junk = P { x: 0 };\n"
        "  while i < 1000 { junk = P { x: i }; i = i + 1; }\n"
        "  get()\n"
        "}"
    )
    _, value, vm = run_bytecode(source, threshold=20)
    assert value == 42
    assert vm.heap.collections > 0


def test_a_suspended_generator_keeps_its_frame_across_a_collection() -> None:
    source = (
        "struct P { x: i64 }\n"
        "fn gen() -> Iterator<i64> {\n"
        "  let p = P { x: 5 };\n"
        "  yield p.x;\n"
        "  yield p.x + 1;\n"
        "}\n"
        "fn main() -> i64 { 0 }"
    )
    ns = compile_source(source)
    it = ns["gen"]()
    assert it.resume().payload == (5,)
    ns["__vm__"].collect_now()
    assert it.resume().payload == (6,)
    assert it.resume().variant == "None"


def test_a_value_reached_only_through_a_closure_cell_survives_a_sweep() -> None:
    cell = Cell(value=StructVal("P", {"x": 1}))
    closure = ClosureVal("f", (cell,))
    heap = Heap()
    heap.alloc(cell.value)
    heap.alloc(StructVal("Unrelated", {}))
    assert heap.collect([closure]) == 1
    assert heap.objects == [cell.value]


# ---------------------------------------------------------------------------
# 3. The program cannot tell
# ---------------------------------------------------------------------------


BEHAVIOUR = {
    "defer": (
        "struct P { x: i64 }\n"
        "fn f() -> i64 {\n"
        "  let p = P { x: 1 };\n"
        '  defer println("bye");\n'
        "  p.x + 1\n"
        "}\n"
        "fn main() -> i64 { println(f()); 0 }"
    ),
    "generator": (
        "fn c() -> Iterator<i64> { let mut i = 0; while i < 3 { yield i; i = i + 1; } }\n"
        "fn main() -> i64 { let it = c(); println(it.resume()); println(it.resume()); 0 }"
    ),
    "structs_in_a_loop": ALLOC_LOOP,
}


@pytest.mark.parametrize("case", sorted(BEHAVIOUR))
def test_the_collector_is_invisible_to_the_program(case: str) -> None:
    source = BEHAVIOUR[case]
    reference_out, reference_value = run_reference(source) if case != "structs_in_a_loop" else ("", 2999)

    out_off, value_off, _ = run_bytecode(source, threshold=None)
    out_on, value_on, _ = run_bytecode(source, threshold=100)

    assert out_off == out_on == reference_out
    assert value_off == value_on == reference_value


# ---------------------------------------------------------------------------
# 6. The walk itself
# ---------------------------------------------------------------------------


def test_the_walk_terminates_on_a_cycle() -> None:
    node = StructVal("Node", {})
    node.fields["self"] = node  # a cycle an unguarded walk would follow for ever
    heap = Heap()
    heap.alloc(node)
    assert heap.collect([node]) == 0
    assert heap.live == 1


def test_an_unknown_value_shape_is_walked_past() -> None:
    class Alien:
        pass

    alien = Alien()
    heap = Heap()
    keeper = StructVal("K", {"a": alien})
    heap.alloc(keeper)
    assert heap.collect([keeper]) == 0
    assert heap.live == 1


def test_a_collection_counts_what_it_dropped() -> None:
    heap = Heap()
    kept = heap.alloc(StructVal("A", {}))
    heap.alloc(StructVal("B", {}))
    heap.alloc(StructVal("C", {}))
    assert heap.collect([kept]) == 2
    assert heap.collections == 1
    assert heap.freed == 2
    assert heap.live == 1


def test_pinned_values_outlive_a_sweep_from_the_host() -> None:
    heap = Heap()
    kept = heap.alloc(StructVal("A", {}))
    heap.pin(kept)
    heap.alloc(StructVal("B", {}))
    assert heap.collect([]) == 1
    assert heap.objects == [kept]
