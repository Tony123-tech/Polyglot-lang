"""Phase 6b of the bytecode backend: a snapshot of a running VM.

A snapshot is a flat object graph, not a tree: aggregates are numbered in
first-visit order and every later reference points at that number, so a struct
that contains itself, a closure whose cell holds the closure, and a generator
parked in its own frame all describe themselves in one page instead of
recursing for ever.

What it is *for*: the heap ledger of phase 6 answers "how many aggregates are
live"; a snapshot answers "which ones, holding what, and which frame is holding
them at `fn@pc`".  Crash reports, bug repros and the debugger's stops all want
the second answer, and all three want it in text a human can read.

What it is *not*: a way to resume a VM.  ``decode`` rebuilds **data** — scalars,
structs, enums, cells — and refuses a closure or a generator with
:class:`SnapshotError`, because those two are code plus state, and the code is
not in the snapshot.
"""

from __future__ import annotations

import json
from typing import Any

from .vm import (
    PHASE,
    VecVal,
    DequeVal,
    MapVal,
    Cell,
    ClosureVal,
    EnumVal,
    Frame,
    GeneratorVal,
    Heap,
    HostFn,
    StructVal,
    VM,
)

#: Bumped when the shape changes; readers key off this, not off the phase word.
VERSION = 1
FORMAT = "polyglot-bytecode-snapshot"

#: Values that need no reference number: they are JSON scalars already.
LEAVES = (bool, int, str, type(None))


class SnapshotError(ValueError):
    """A snapshot could not be decoded (a closure, a generator, a bad ref)."""


def _leaf(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, HostFn):
        return {"$": "hostfn", "name": value.name}
    raise AssertionError(f"not a leaf: {type(value).__name__}")


class _Encoder:
    """One pass over a value graph, numbering aggregates in visit order."""

    def __init__(self) -> None:
        self.nodes: list[dict[str, Any]] = []
        self._seen: dict[int, int] = {}
        #: Node indices waiting for a second pass, with the value they came from.
        self._pending: list[tuple[int, Any]] = []

    def ref(self, value: Any) -> Any:
        if isinstance(value, LEAVES) or isinstance(value, HostFn):
            return _leaf(value)
        key = id(value)
        if key in self._seen:
            return {"$": "ref", "i": self._seen[key]}
        index = len(self.nodes)
        self._seen[key] = index
        self.nodes.append(None)  # placeholder; filled by the second pass
        self._pending.append((index, value))
        return {"$": "ref", "i": index}

    def fill(self) -> None:
        """Fill in each node's children, which may append more nodes."""
        while self._pending:
            index, value = self._pending.pop(0)
            self.nodes[index] = self._node(value)
            # A child may be an aggregate seen for the first time, so keep going.

    def _node(self, value: Any) -> dict[str, Any]:
        if isinstance(value, StructVal):
            return {
                "$": "struct",
                "ty": value.ty,
                "fields": {key: self.ref(item) for key, item in value.fields.items()},
            }
        if isinstance(value, EnumVal):
            return {
                "$": "enum",
                "ty": value.ty,
                "variant": value.variant,
                "payload": [self.ref(item) for item in value.payload],
            }
        if isinstance(value, VecVal):
            return {
                "$": "vec",
                "elem": value.elem,
                "items": [self.ref(item) for item in value.items],
            }
        if isinstance(value, DequeVal):
            return {
                "$": "deque",
                "elem": value.elem,
                "items": [self.ref(item) for item in value.items],
            }
        if isinstance(value, MapVal):
            return {
                "$": "map",
                "key": value.key,
                "value": value.value,
                "pairs": [
                    [self.ref(key), self.ref(item)] for key, item in value.pairs
                ],
            }
        if isinstance(value, Cell):
            return {"$": "cell", "value": self.ref(value.value)}
        if isinstance(value, ClosureVal):
            return {
                "$": "closure",
                "fn": value.fn,
                "upvalues": [self.ref(item) for item in value.upvalues],
            }
        if isinstance(value, GeneratorVal):
            return {
                "$": "generator",
                "fn": value.fn,
                "done": value.done,
                "frame": self.frame(value.frame),
            }
        if isinstance(value, Frame):
            # Only reachable through a generator, and described as data.
            return {"$": "frame", **self.frame(value)}
        if isinstance(value, list):
            return {"$": "list", "items": [self.ref(item) for item in value]}
        raise AssertionError(f"not an aggregate: {type(value).__name__}")

    def frame_list(self, frames: list[Frame]) -> list[dict[str, Any]]:
        return [self.frame(frame) for frame in frames]

    def frame(self, frame: Frame) -> dict[str, Any]:
        return {
            "fn": frame.fn.name,
            "pc": frame.pc,
            "slots": [self.ref(item) for item in frame.slots],
            "stack": [self.ref(item) for item in frame.stack],
            "upvalues": [self.ref(item) for item in frame.upvalues],
            "pending": [list(entry) for entry in frame.pending],
            "error_exit": frame.error_exit,
        }


def encode(value: Any) -> dict[str, Any]:
    """``{"root": <ref-or-leaf>, "nodes": [...]}`` for one value graph."""
    encoder = _Encoder()
    root = encoder.ref(value)
    encoder.fill()
    return {"root": root, "nodes": encoder.nodes}


def encode_all(values: list[Any]) -> dict[str, Any]:
    """The same shape, rooted at a list: one graph for a set of values."""
    encoder = _Encoder()
    root = {"$": "list", "items": [encoder.ref(item) for item in values]}
    encoder.fill()
    return {"root": root, "nodes": encoder.nodes}


def _resolve(encoded: Any, built: list[Any]) -> Any:
    if not isinstance(encoded, dict):
        return encoded
    if encoded["$"] == "ref":
        return built[encoded["i"]]
    if encoded["$"] == "hostfn":
        return HostFn(encoded["name"])
    raise SnapshotError(f"unexpected inline node {encoded['$']!r}")


def decode(graph: dict[str, Any]) -> Any:
    """Rebuild the data a graph holds.

    Two passes, because a cycle means a node may be referenced before it is
    filled: create every shell first, then fill fields and payloads.
    """
    nodes = graph["nodes"]
    built: list[Any] = [None] * len(nodes)
    for index, node in enumerate(nodes):
        kind = node["$"]
        if kind == "struct":
            built[index] = StructVal(node["ty"], {})
        elif kind == "enum":
            built[index] = EnumVal(node["ty"], node["variant"], ())
        elif kind == "vec":
            built[index] = VecVal(items=[None] * len(node["items"]), elem=node["elem"])
        elif kind == "deque":
            built[index] = DequeVal(
                items=[None] * len(node["items"]), elem=node["elem"]
            )
        elif kind == "map":
            built[index] = MapVal(
                pairs=[(None, None)] * len(node["pairs"]),
                key=node["key"],
                value=node["value"],
            )
        elif kind == "cell":
            built[index] = Cell(None)
        elif kind == "list":
            built[index] = [None] * len(node["items"])
        elif kind in {"closure", "generator", "frame"}:
            raise SnapshotError(
                f"a {kind} is code plus state, not a data value; "
                "a snapshot describes it but cannot rebuild it"
            )
        else:
            raise SnapshotError(f"unknown node kind {kind!r}")

    for index, node in enumerate(nodes):
        target = built[index]
        kind = node["$"]
        if kind == "struct":
            for key, item in node["fields"].items():
                target.fields[key] = _resolve(item, built)
        elif kind == "enum":
            target.payload = tuple(_resolve(item, built) for item in node["payload"])
        elif kind == "vec":
            target.items[:] = [_resolve(item, built) for item in node["items"]]
        elif kind == "deque":
            target.items[:] = [_resolve(item, built) for item in node["items"]]
        elif kind == "map":
            target.pairs[:] = [
                (_resolve(key, built), _resolve(item, built))
                for key, item in node["pairs"]
            ]
        elif kind == "cell":
            target.value = _resolve(node["value"], built)
        elif kind == "list":
            target[:] = [_resolve(item, built) for item in node["items"]]
    return _resolve(graph["root"], built)


# ---------------------------------------------------------------------------
# The VM snapshot
# ---------------------------------------------------------------------------


def snapshot(
    vm: VM,
    frames: list[Frame] | None = None,
    *,
    generator: GeneratorVal | None = None,
) -> dict[str, Any]:
    """Everything worth knowing about ``vm`` right now, as plain data.

    ``frames`` is the live frame list when the caller has one (the debugger's
    stop does); from the host after a run there is none, and the snapshot is the
    arena, the ledger and the step count.
    """
    frames = list(frames or ())
    graph = encode_all(list(vm.heap.objects))
    # A generator handed to the host is pinned rather than allocated, so it is
    # not in the arena; describe the pin list alongside it.
    pinned = encode_all(list(vm.heap.pinned))
    return {
        "format": FORMAT,
        "version": VERSION,
        "phase": PHASE,
        "steps": vm.steps,
        "stats": {
            "live": vm.heap.live,
            "pinned": len(vm.heap.pinned),
            "freed": vm.heap.freed,
            "collections": vm.heap.collections,
            "gc_threshold": vm.gc_threshold,
        },
        "heap": {"root": graph["root"], "nodes": graph["nodes"]},
        "pinned": {"root": pinned["root"], "nodes": pinned["nodes"]},
        "frames": _Encoder().frame_list(frames),
        "generator": None
        if generator is None
        else {
            "fn": generator.fn,
            "done": generator.done,
            "frame": _Encoder().frame(generator.frame),
        },
    }


def to_json(data: Any) -> str:
    """Deterministic JSON: sorted keys, no spaces, so two equal runs compare
    equal as text (the tests rely on that for "same program, same snapshot")."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def describe(value: Any) -> str:
    """One line for a stop: ``P { x: 7 }`` or ``Some(1)``, cycle-safe."""
    from .vm import _render  # shared with print, so a stop reads like the program

    try:
        return _render(value)
    except RecursionError:  # a self-referential struct
        return f"{type(value).__name__}(...)"
