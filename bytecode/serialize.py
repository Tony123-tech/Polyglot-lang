"""Phase 9 of the bytecode backend: a run you can put down and pick up.

:mod:`bytecode.snapshot` describes a run and refuses to rebuild code, because a
snapshot is an observation.  This module is the other half: it writes the whole
machine — every frame's ``pc``, slots, operand stack, upvalues, pending defers,
trampoline continuations, the parked ``yield`` pc, the generator that owns a
frame — plus the source text that machine came from, and can rebuild a *runnable*
copy of it in a fresh VM.  ``Run.resume()`` then continues exactly where the
saved run stopped.

Two things make the resume honest rather than approximate:

* the document carries a digest of the lowered code, so loading it against a
  different program is refused instead of running something that looks similar;
* a pause rewinds the top frame's ``pc`` to the instruction that was about to
  run, so the instruction that was interrupted runs once, not zero times and not
  twice.

What it is *not*: a migration format.  Values still live in Python objects; the
document is the state, the code has to come with it (``source``), and the digest
is what ties the two together.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from .vm import (
    PHASE,
    Cell,
    ClosureVal,
    EnumVal,
    Frame,
    Function,
    GeneratorVal,
    HostFn,
    Program,
    StructVal,
    VecVal,
    DequeVal,
    MapVal,
    VM,
)

#: Bumped when the document shape changes; readers key off this, not the phase.
VERSION = 1
FORMAT = "polyglot-bytecode-run"


class SerializeError(ValueError):
    """A run document could not be rebuilt (wrong program, missing source)."""


# ---------------------------------------------------------------------------
# Program identity
# ---------------------------------------------------------------------------


def program_digest(program: Program) -> str:
    """A short, stable digest of the *code*, so a document is tied to it.

    Everything a resume depends on is in the digest: the instruction stream per
    function, the slot count, the upvalue specs, the defer entry points.  Two
    programs that differ only in a comment still get the same digest (comments
    never reach the IR); two that differ in one instruction never collide in
    practice.
    """
    parts: list[str] = []
    for name in sorted(program.functions):
        fn: Function = program.functions[name]
        parts.append(
            "|".join(
                [
                    name,
                    ",".join(fn.params),
                    str(fn.slot_count),
                    "gen" if fn.is_generator else "",
                    ";".join(
                        f"{spec.from_upvalue}{spec.index}{spec.by_ref}{spec.name}"
                        for spec in fn.upvalues
                    ),
                    ";".join(
                        f"{block}:{pc}" for block, pc in sorted(fn.defer_entries.items())
                    ),
                    ";".join(
                        # No line numbers: a comment or a blank line moves
                        # them, and neither changes the code being resumed.
                        f"{instr.op}:{instr.arg!r}" for instr in fn.code
                    ),
                ]
            )
        )
    payload = "\n".join(parts).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Encoding
# ---------------------------------------------------------------------------


class _Encoder:
    """Value graph plus frames, in one numbering space."""

    def __init__(self, vm: VM) -> None:
        self.vm = vm
        self.nodes: list[Any] = []
        self._seen: dict[int, int] = {}
        self._pending: list[tuple[int, Any]] = []

    def ref(self, value: Any) -> Any:
        if value is None or isinstance(value, (bool, int, str)):
            return value
        if isinstance(value, HostFn):
            return {"$": "hostfn", "name": value.name}
        key = id(value)
        if key in self._seen:
            return {"$": "ref", "i": self._seen[key]}
        index = len(self.nodes)
        self._seen[key] = index
        self.nodes.append(None)
        self._pending.append((index, value))
        return {"$": "ref", "i": index}

    def fill(self) -> None:
        while self._pending:
            index, value = self._pending.pop(0)
            self.nodes[index] = self._node(value)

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
                "started": value.started,
                "done": value.done,
                "frame": self.ref(value.frame),
            }
        if isinstance(value, Frame):
            return self._frame(value)
        if isinstance(value, list):
            return {"$": "list", "items": [self.ref(item) for item in value]}
        raise SerializeError(f"cannot write a {type(value).__name__} value")

    def _frame(self, frame: Frame) -> dict[str, Any]:
        return {
            "$": "frame",
            "fn": frame.fn.name,
            "pc": frame.pc,
            "slots": [self.ref(item) for item in frame.slots],
            "stack": [self.ref(item) for item in frame.stack],
            "upvalues": [self.ref(item) for item in frame.upvalues],
            "pending": [list(entry) for entry in frame.pending],
            "continuations": [
                [resume_pc, list(queue)] for resume_pc, queue in frame.continuations
            ],
            "delegate": self.ref(frame.delegate),
            "sent": self.ref(frame.sent),
            "yield_pc": frame.yield_pc,
            "error_exit": frame.error_exit,
        }


def save_run(
    vm: VM,
    frames: list[Frame],
    *,
    generator: GeneratorVal | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    """The machine as plain data: frames, heap graph, steps, and the code digest.

    Pass ``source`` to make the document self-contained (``load_run`` can then
    rebuild without being handed a VM).  Without it, loading needs both a
    ``source`` and an equivalent ``vm``; the digest is checked either way.
    """
    encoder = _Encoder(vm)
    frame_refs = [encoder.ref(frame) for frame in frames]
    generator_ref = encoder.ref(generator) if generator is not None else None
    encoder.fill()
    document: dict[str, Any] = {
        "format": FORMAT,
        "version": VERSION,
        "phase": PHASE,
        "program": program_digest(vm.program),
        "frames": frame_refs,
        "generator": generator_ref,
        "steps": vm.steps,
        "nodes": encoder.nodes,
    }
    if source is not None:
        document["source"] = source
    return document


def to_json(document: dict[str, Any]) -> str:
    """Deterministic JSON: same run, same text, so a save can be diffed."""
    return json.dumps(document, indent=1, sort_keys=True, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Decoding
# ---------------------------------------------------------------------------


@dataclass
class Run:
    """A rebuilt machine: frames restored, ready to continue."""

    vm: VM
    frames: list[Frame]
    generator: GeneratorVal | None = None
    #: The step counter the saved run had reached; a resumed run keeps counting.
    steps: int = 0
    #: What the run returned once it finished (``None`` while paused).
    result: Any = None
    finished: bool = field(default=False)

    def resume(self, *, source: str | None = None) -> Any:
        """Continue until the run finishes, or until a hook pauses it again."""
        if self.finished:
            return self.result
        self.vm.steps = self.steps
        from .vm import _DONE

        outcome = self.vm._run(self.frames, generator=self.generator)
        self.steps = self.vm.steps
        if self.generator is not None:
            self.finished = outcome is _DONE
            self.result = None if outcome is _DONE else outcome
            return outcome
        self.finished = True
        self.result = outcome
        return outcome

    def save(self, *, source: str | None = None) -> dict[str, Any]:
        """Re-save the current position (after a resume paused again)."""
        return save_run(
            self.vm,
            self.frames,
            generator=self.generator,
            source=source,
        )


def load_run(
    document: dict[str, Any],
    *,
    source: str | None = None,
    vm: VM | None = None,
    stdout: Any = None,
    host: dict[str, Any] | None = None,
) -> Run:
    """Rebuild a :class:`Run` from a document.

    An explicit ``source`` overrides the copy inside the document (that is how a
    caller loads a run against a program that has since changed, and gets the
    digest refusal instead of a silent mismatch).  ``vm`` is optional: without
    one, the source is lowered again through
    :func:`bytecode.backend.compile_source`.
    """
    if document.get("format") != FORMAT:
        raise SerializeError(
            f"not a run document (format {document.get('format')!r}, expected {FORMAT!r})"
        )
    if document.get("version") != VERSION:
        raise SerializeError(
            f"run document version {document.get('version')!r}, "
            f"this build writes {VERSION}"
        )
    text = source if source is not None else document.get("source")
    if vm is None:
        if text is None:
            raise SerializeError(
                "this document has no source and no VM was supplied, so the "
                "machine cannot be rebuilt: save with `source=` or load with `vm=`"
            )
        from .backend import compile_source

        vm = compile_source(text, stdout=stdout, host=host)["__vm__"]
    expected = document["program"]
    actual = program_digest(vm.program)
    if expected != actual:
        raise SerializeError(
            f"this run belongs to a different program (document {expected}, "
            f"machine {actual})"
        )

    nodes: list[Any] = document["nodes"]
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
            built[index] = Cell()
        elif kind == "list":
            built[index] = [None] * len(node["items"])
        elif kind == "closure":
            built[index] = ClosureVal(node["fn"], (), vm)
        elif kind == "generator":
            built[index] = GeneratorVal(node["fn"], None, vm, node["started"], node["done"])  # type: ignore[arg-type]
        elif kind == "frame":
            fn = vm.program.functions.get(node["fn"])
            if fn is None:
                raise SerializeError(f"no function {node['fn']!r} in this program")
            built[index] = Frame(fn=fn, slots=[None] * fn.slot_count)
        elif kind == "hostfn":
            built[index] = HostFn(node["name"], vm)
        else:
            raise SerializeError(f"unknown node kind {kind!r}")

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
        elif kind == "closure":
            target.upvalues = tuple(_resolve(item, built) for item in node["upvalues"])
        elif kind == "generator":
            target.frame = _resolve(node["frame"], built)
        elif kind == "frame":
            target.pc = node["pc"]
            target.slots[:] = [_resolve(item, built) for item in node["slots"]]
            target.stack[:] = [_resolve(item, built) for item in node["stack"]]
            target.upvalues = tuple(
                _resolve(item, built) for item in node["upvalues"]
            )
            target.pending = [tuple(entry) for entry in node["pending"]]
            target.continuations = [
                (resume_pc, list(queue)) for resume_pc, queue in node["continuations"]
            ]
            target.delegate = _resolve(node["delegate"], built)
            target.sent = _resolve(node["sent"], built)
            target.yield_pc = node["yield_pc"]
            target.error_exit = node["error_exit"]

    frames = [_resolve(item, built) for item in document["frames"]]
    generator = _resolve(document["generator"], built) if document["generator"] else None
    return Run(vm=vm, frames=frames, generator=generator, steps=document["steps"])


def _resolve(encoded: Any, built: list[Any]) -> Any:
    if not isinstance(encoded, dict):
        return encoded
    if encoded["$"] == "ref":
        return built[encoded["i"]]
    raise SerializeError(f"unexpected inline node {encoded['$']!r}")
