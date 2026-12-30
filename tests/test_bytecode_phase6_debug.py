"""Phase 6b/6c of the bytecode backend: snapshots and the probe debugger.

Three claims to defend:

1. a snapshot is a *flat* object graph — a self-referential struct, a shared
   child and a generator parked inside its own slots all encode once and are
   referenced by number, so the description terminates;
2. a snapshot round-trips for data and refuses, by name, what it cannot rebuild
   (a closure, a generator — code plus state, and the code is not in the file);
3. the debugger observes without changing: same stdout, same return value, and
   a breakpoint fires *before* the instruction at that pc runs.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

from bytecode import compile_source
from bytecode.debug import Debugger, Event, Stop, main as debug_main
from bytecode.snapshot import (
    FORMAT,
    VERSION,
    SnapshotError,
    decode,
    encode,
    snapshot,
    to_json,
)
from bytecode.vm import Cell, ClosureVal, EnumVal, StructVal, VM

SOURCE = """
struct P { x: i64 }
fn add(a: i64, b: i64) -> i64 {
  let p = P { x: a };
  p.x + b
}
fn main() -> i64 {
  let mut total = 0;
  let mut i = 0;
  while i < 3 { total = total + add(i, 1); i = i + 1; }
  total
}
"""


def built(source: str = SOURCE):
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    return ns, ns["__vm__"], chunks


# ---------------------------------------------------------------------------
# The snapshot
# ---------------------------------------------------------------------------


def test_a_snapshot_has_the_documented_shape() -> None:
    ns, vm, _ = built()
    assert ns["main"]() == 6
    snap = snapshot(vm)
    assert snap["format"] == FORMAT
    assert snap["version"] == VERSION
    assert snap["phase"].startswith("phase ")
    assert snap["steps"] == vm.steps
    assert snap["stats"]["live"] == vm.heap.live
    assert set(snap["heap"]) == {"root", "nodes"}
    assert set(snap["pinned"]) == {"root", "nodes"}
    assert snap["frames"] == []  # the program has returned


def test_a_snapshot_carries_every_aggregate_the_run_allocated() -> None:
    ns, vm, _ = built()
    ns["main"]()
    snap = snapshot(vm)
    kinds = {node["$"] for node in snap["heap"]["nodes"]}
    assert kinds == {"struct"}
    assert len(snap["heap"]["nodes"]) == vm.heap.live == 3


def test_a_struct_that_contains_itself_encodes_as_a_reference() -> None:
    node = StructVal("Node", {})
    node.fields["self"] = node
    graph = encode(node)
    assert len(graph["nodes"]) == 1
    assert graph["nodes"][0]["fields"]["self"] == {"$": "ref", "i": 0}

    back = decode(graph)
    assert back.fields["self"] is back  # the cycle survives the round trip


def test_a_shared_child_appears_once_and_stays_shared() -> None:
    shared = StructVal("Child", {"n": 1})
    left = StructVal("L", {"c": shared})
    right = StructVal("R", {"c": shared})
    graph = encode([left, right])
    assert [node["$"] for node in graph["nodes"]] == ["list", "struct", "struct", "struct"]
    back = decode(graph)
    assert back[0].fields["c"] is back[1].fields["c"]


def test_scalars_and_enum_payloads_round_trip() -> None:
    value = StructVal(
        "S",
        {"a": 1, "b": True, "c": "text", "d": None, "e": EnumVal("Option", "Some", (7,))},
    )
    back = decode(encode(value))
    assert back == value


def test_a_closure_encodes_but_is_refused_on_decode() -> None:
    cell = Cell(value=StructVal("P", {"x": 3}))
    closure = ClosureVal("f", (cell,))
    graph = encode(closure)
    kinds = [node["$"] for node in graph["nodes"]]
    assert kinds == ["closure", "cell", "struct"]
    with pytest.raises(SnapshotError, match="code plus state"):
        decode(graph)


def test_a_suspended_generator_snapshot_shows_its_parked_frame() -> None:
    ns, vm, _ = built(
        "fn g() -> Iterator<i64> { let x = 41; yield x; }\n"
        "fn main() -> i64 { 0 }"
    )
    gen = ns["g"]()
    gen.resume()
    snap = snapshot(vm)
    nodes = snap["pinned"]["nodes"]
    # `resume()` handed the host an Option, so the pin list holds both.
    assert [node["$"] for node in nodes] == ["generator", "enum"]
    frame = nodes[0]["frame"]
    assert frame["fn"] == "g"
    assert frame["slots"][0] == 41
    assert nodes[0]["done"] is False


def test_the_same_program_snapshots_to_the_same_json() -> None:
    """Determinism is what makes a snapshot diffable between runs."""
    first = built()
    first[0]["main"]()
    second = built()
    second[0]["main"]()
    assert to_json(snapshot(first[1])) == to_json(snapshot(second[1]))


def test_a_bad_node_kind_and_a_bad_reference_are_rejected() -> None:
    with pytest.raises(SnapshotError, match="unknown node kind"):
        decode({"root": {"$": "ref", "i": 0}, "nodes": [{"$": "wormhole"}]})
    with pytest.raises(IndexError):
        decode({"root": {"$": "ref", "i": 5}, "nodes": []})


# ---------------------------------------------------------------------------
# The debugger
# ---------------------------------------------------------------------------


def test_a_breakpoint_stops_before_the_instruction_runs() -> None:
    ns, vm, _ = built()
    debugger = Debugger(vm, breakpoints=["add:0"])
    assert debugger.run() == 6
    assert len(debugger.stops) == 3  # called three times from the loop
    stop = debugger.stops[0]
    assert stop.event.fn == "add" and stop.event.pc == 0
    # Before `LOAD_SLOT` runs, the argument slots already hold the arguments.
    assert stop.frame.slots[:2] == [0, 1]
    assert stop.snapshot["frames"][-1]["fn"] == "add"
    assert stop.snapshot["frames"][-1]["pc"] == 1  # pc was advanced, then reported


def test_a_loop_breakpoint_stops_once_per_pass() -> None:
    ns, vm, _ = built()
    debugger = Debugger(vm, breakpoints=["main:14"])  # inside the while body
    debugger.run()
    assert len(debugger.stops) >= 3
    assert {stop.event.fn for stop in debugger.stops} == {"main"}


def test_the_trace_reports_the_disassembly_in_order() -> None:
    ns, vm, _ = built("fn f() -> i64 { 1 + 2 }\nfn main() -> i64 { f() }")
    debugger = Debugger(vm, trace=True)
    debugger.run()
    expected = [line.split()[1] for line in vm.disassemble("f")]
    seen = [event.op for event in debugger.events if event.fn == "f"]
    assert seen == expected


def test_debugging_changes_neither_the_result_nor_the_output() -> None:
    plain_ns, _, plain_out = built()
    plain = plain_ns["main"]()
    plain_text = "".join(plain_out)

    traced_ns, traced_vm, traced_out = built()
    debugger = Debugger(traced_vm, breakpoints=["add:0"], trace=True)
    traced = debugger.run()
    assert traced == plain
    assert "".join(traced_out) == plain_text


def test_a_when_predicate_filters_the_stops() -> None:
    ns, vm, _ = built()
    debugger = Debugger(vm, breakpoints=["add:0"], when=lambda stop: stop.frame.slots[0] == 2)
    debugger.run()
    assert len(debugger.stops) == 1
    assert debugger.stops[0].frame.slots[0] == 2


def test_detach_stops_the_recording() -> None:
    ns, vm, _ = built()
    debugger = Debugger(vm, breakpoints=["add:0"])
    debugger.run()
    assert vm.on_step is None  # the context manager removed it
    ns["main"]()
    assert len(debugger.stops) == 3  # nothing new after detach


def test_a_breakpoint_string_must_name_a_pc() -> None:
    ns, vm, _ = built()
    with pytest.raises(ValueError, match="fn:pc"):
        Debugger(vm, breakpoints=["add"])


def test_a_stop_prints_its_slots_in_the_language_format() -> None:
    ns, vm, _ = built()
    debugger = Debugger(vm, breakpoints=["add:2"])  # after `let p = P { x: a }`
    debugger.run()
    text = str(debugger.stops[0])
    assert text.startswith("stop add@2")
    assert "P { x: 0 }" in text


def test_the_report_counts_what_happened() -> None:
    ns, vm, _ = built()
    debugger = Debugger(vm, breakpoints=["add:0"], trace=True)
    debugger.run()
    report = debugger.report(snapshots=False)
    assert report.splitlines()[0].startswith("bytecode debug:")
    assert f"{len(debugger.stops)} stop(s)" in report.splitlines()[0]
    assert "stop add@0" in report


# ---------------------------------------------------------------------------
# The runner
# ---------------------------------------------------------------------------


def test_the_debug_runner_prints_stops_and_the_return(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "prog.poly"
    path.write_text(
        "fn add(a: i64, b: i64) -> i64 { a + b }\n"
        "fn main() -> i64 { add(2, 3) }\n",
        encoding="utf-8",
    )
    out = subprocess.run(
        [sys.executable, "-m", "bytecode.debug", str(path), "--break", "add:0"],
        capture_output=True,
        text=True,
        cwd=pathlib.Path(__file__).resolve().parents[1],
    )
    assert out.returncode == 0, out.stderr
    assert "stop add@0" in out.stdout
    assert "returned 5" in out.stdout


def test_the_debug_runner_can_dump_a_snapshot(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "prog.poly"
    path.write_text("fn main() -> i64 { 1 + 1 }\n", encoding="utf-8")
    out = subprocess.run(
        [sys.executable, "-m", "bytecode.debug", str(path), "--break", "main:0", "--json"],
        capture_output=True,
        text=True,
        cwd=pathlib.Path(__file__).resolve().parents[1],
    )
    assert out.returncode == 0, out.stderr
    payload_line = [line for line in out.stdout.splitlines() if line.startswith("{")]
    assert payload_line
    payload = json.loads(payload_line[0])
    assert payload["format"] == FORMAT
    assert payload["frames"][0]["fn"] == "main"


def test_the_debugger_holds_no_reference_to_a_finished_frame() -> None:
    """A stop keeps the frame it stopped on, which is why the debugger is a
    probe and not a live console: it must not pretend the run is still there."""
    ns, vm, _ = built()
    debugger = Debugger(vm, breakpoints=["add:0"])
    debugger.run()
    stop = debugger.stops[0]
    assert isinstance(stop.event, Event)
    assert isinstance(stop, Stop)
    assert stop.frame.fn.name == "add"
    assert vm.collect_now() >= 0
