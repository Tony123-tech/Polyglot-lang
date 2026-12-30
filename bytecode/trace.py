"""TRACE_LABEL: which constructs a run actually reached, for coverage.

The fuzz suite measures a lane by the branches its lowering takes
(``tools/fuzz_cache.py``: one label per IR class and one per ``*_lane.py``
method).  That works for a code generator, whose work is finished when the
program is lowered.  It says nothing about a VM, where the interesting paths are
the ones a *run* takes: a ``defer`` that fires on an error exit, a generator
that is resumed rather than started, a host call that actually happens.

So this module gives the bytecode lane the same kind of ledger, with labels read
off the instructions the VM executed:

* one label per construct (``bc:defer:run:error``, ``bc:call:host`` ...), not one
  per opcode number, so a label means something a reviewer can grep for;
* a label chosen *at execution time* where the same opcode can mean two things
  (``YIELD`` on the first visit is a yield, on the second a resume; ``RUN_DEFERS``
  is normal or error depending on the exit that reached it);
* an ``bc:op:<NAME>`` catch-all for any opcode without a mapping, so a new
  instruction shows up as an uncovered label instead of vanishing.

Why labels rather than a ``TRACE_LABEL`` instruction in the lowered program:
an extra instruction per site would shift every ``pc`` in every disassembly and
make the parity tests compare a different instruction stream than the one that
runs.  The VM already dispatches each instruction, so it can name what it ran
from the instruction itself — same information, no cost to the program, and
nothing to keep in sync between the lowerer and the label table.

The cache file has the shape ``tools/fuzz_cache.py`` already uses
(``targets``/``hits``/``coverage``) so it reads with the same eyes, but it is a
*separate* ledger: the shared one covers python/c99/zig lowering branches, and
mixing a VM's runtime labels into it would make "coverage" mean two things at
once.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator

__all__ = [
    "DEFAULT_CACHE",
    "OP_LABELS",
    "TARGETS",
    "Ledger",
    "Trace",
    "corpus",
    "label_for_op",
    "run_source",
]

#: Instruction name -> the construct label it reports.  Deliberately coarse:
#: two opcodes that mean the same thing in a program (`CALL` and `CALL_VALUE` do
#: not) get one label each, and bookkeeping (`DUP`, `POP`, `STORE_SLOT`) gets
#: none, because reaching it says nothing about which construct a case covers.
OP_LABELS: dict[str, str | None] = {
    "LOAD_CONST": "bc:value:literal",
    "LOAD_CHAR": "bc:value:char",
    "TO_CHAR": "bc:value:char",
    "WRAP": "bc:value:wrap",
    "NARROW_F32": "bc:value:float",
    "TO_F64": "bc:value:float",
    "INT_TO_FLOAT": "bc:value:float",
    "TO_INT": "bc:value:cast",
    "TO_BOOL": "bc:value:cast",
    "CAST_OVERFLOW": "bc:value:cast",
    "ALLOC_STRUCT": "bc:value:struct",
    "ALLOC_ENUM": "bc:value:enum",
    "GET_FIELD": "bc:value:field",
    "BIN": "bc:arith",
    "NEG": "bc:arith:unary",
    "NOT": "bc:arith:not",
    "JUMP": "bc:branch:jump",
    "JUMP_IF_FALSE": "bc:branch:conditional",
    "JUMP_IF_TRUE": "bc:branch:conditional",
    "CALL": "bc:call:function",
    "CALL_VALUE": "bc:call:closure",
    "CALL_HOST": "bc:call:host",
    "MAKE_CLOSURE": "bc:closure:make",
    "MAKE_CELL": "bc:closure:capture",
    "LOAD_UPVALUE": "bc:closure:capture",
    "DEREF": "bc:closure:capture",
    "LOAD_HOST": "bc:host:value",
    "PUSH_DEFER": "bc:defer:push",
    "SUB_RET": "bc:defer:resume",
    "MARK_EXIT": "bc:exit:marked",
    "RETURN": "bc:return",
    "YIELD_FROM": "bc:gen:yield_from",
    "GEN_RESUME": "bc:gen:resume",
    "GEN_SEND": "bc:gen:send",
    "RESULT_SPLIT": "bc:question:split",
    "OPT_SPLIT": "bc:option:split",
    "TEST_VARIANT": "bc:match:test",
    "TEST_STRUCT": "bc:match:test",
    "GET_PAYLOAD": "bc:match:bind",
    "ALLOC_VEC": "bc:vec:new",
    "VEC_PUSH": "bc:vec:method",
    "VEC_POP": "bc:vec:method",
    "VEC_FIRST": "bc:vec:method",
    "VEC_LAST": "bc:vec:method",
    "VEC_LEN": "bc:vec:method",
    "VEC_GET": "bc:vec:method",
    "VEC_CONTAINS": "bc:vec:method",
    "VEC_CLONE": "bc:vec:method",
    "VEC_INDEX": "bc:vec:index",
    "CONCAT": "bc:format:build",
    "FMT_DEBUG": "bc:format:debug",
    "ALLOC_DEQUE": "bc:deque:new",
    "DQ_PUSH_BACK": "bc:deque:method",
    "DQ_PUSH_FRONT": "bc:deque:method",
    "DQ_POP_FRONT": "bc:deque:method",
    "DQ_POP_BACK": "bc:deque:method",
    "DQ_FRONT": "bc:deque:method",
    "DQ_BACK": "bc:deque:method",
    "DQ_LEN": "bc:deque:method",
    "DQ_GET": "bc:deque:method",
    "DQ_CONTAINS": "bc:deque:method",
    "DQ_CLONE": "bc:deque:method",
    "ALLOC_MAP": "bc:map:new",
    "HASH_INSERT": "bc:map:method",
    "HASH_GET": "bc:map:method",
    "HASH_REMOVE": "bc:map:method",
    "HASH_LEN": "bc:map:method",
    "HASH_CONTAINS": "bc:map:method",
    "HASH_KEYS": "bc:map:method",
    "HASH_VALUES": "bc:map:method",
    "HASH_CLONE": "bc:map:method",
    "OPT_IS_SOME": "bc:option:predicate",
    "OPT_IS_NONE": "bc:option:predicate",
    "OPT_UNWRAP": "bc:option:unwrap",
    "OPT_UNWRAP_OR": "bc:option:unwrap",
    "OPT_MAP": "bc:option:map",
    "OPT_OK_OR": "bc:option:ok_or",
    "RES_IS_OK": "bc:result:predicate",
    "RES_IS_ERR": "bc:result:predicate",
    "RES_UNWRAP": "bc:result:unwrap",
    "RES_UNWRAP_OR": "bc:result:unwrap",
    "RES_MAP": "bc:result:map",
    "RES_EXPECT": "bc:result:expect",
    "RES_OK": "bc:result:convert",
    "RES_ERR": "bc:result:convert",
    # Bookkeeping: reaching it says nothing about which construct a case
    # covered, so it is recorded as *known and not a construct* (``None``) rather
    # than left out.  Leaving it out would make the ``bc:op:`` catch-all fire on
    # every program and destroy its only useful signal — a genuinely unmapped
    # instruction.
    "LOAD_SLOT": None,
    "STORE_SLOT": None,
    "STORE_SLOT_BOXED": None,
    "STORE_UPVALUE": None,
    "DUP": None,
    "POP": None,
    "YIELD": None,  # reported as bc:gen:yield / bc:gen:resume by the VM
    "RUN_DEFERS": None,  # reported as bc:defer:run:* by the VM
}

#: Labels chosen from the frame's state rather than the instruction name; the
#: VM decides between them per execution (see ``VM.label``).
_DYNAMIC = {
    "bc:defer:run:normal",
    "bc:defer:run:error",
    "bc:gen:yield",
    "bc:gen:resume",
}

#: Every label a run can report.  ``bc:op:`` catch-alls are not listed: they
#: only appear when an opcode has no entry at all in the table above, which is
#: the signal that the table is behind the VM.
TARGETS: tuple[str, ...] = tuple(
    sorted({label for label in OP_LABELS.values() if label} | _DYNAMIC)
)

DEFAULT_CACHE = Path("build") / "fuzz" / "coverage-bytecode.json"


def label_for_op(op: str) -> str | None:
    """The label an instruction reports: ``None`` for bookkeeping.

    An opcode with no entry in the table is not bookkeeping — it is one the
    table has not seen — so it reports a ``bc:op:`` catch-all, and a run that
    shows one is telling us to extend the table.
    """
    if op in OP_LABELS:
        return OP_LABELS[op]
    return f"bc:op:{op}"


class Trace:
    """A callable the VM reports labels to."""

    def __init__(self) -> None:
        self.hits: set[str] = set()

    def __call__(self, label: str) -> None:
        self.hits.add(label)

    # -- reporting ---------------------------------------------------------

    def outside_targets(self) -> list[str]:
        """Hits that are not in :data:`TARGETS` (a catch-all, or a stale cache)."""
        return sorted(self.hits - set(TARGETS))

    def coverage(self) -> float:
        if not TARGETS:
            return 0.0
        return len(self.hits & set(TARGETS)) / len(TARGETS)

    def missing(self) -> list[str]:
        return [label for label in TARGETS if label not in self.hits]

    def summary(self) -> str:
        return (
            f"coverage: {len(self.hits & set(TARGETS))}/{len(TARGETS)} labels "
            f"({self.coverage():.0%})"
        )


@dataclass
class Ledger:
    """The saved hit list, in the shape the fuzz cache uses."""

    path: Path = DEFAULT_CACHE
    #: Merge with what the file already holds instead of starting from the
    #: file's contents: a corpus run normally accumulates.
    hits: set[str] = field(default_factory=set)

    def load(self) -> "Ledger":
        if self.path.exists():
            try:
                body = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                body = {}
            stored = body.get("hits", []) if isinstance(body, dict) else body
            if isinstance(stored, list):
                self.hits |= {str(item) for item in stored}
        return self

    def merge(self, trace: Trace) -> "Ledger":
        self.hits |= trace.hits
        return self

    def absorb(self, hits: Iterable[str]) -> "Ledger":
        """Merge a plain hit list.

        A fuzz worker cannot hand a :class:`Trace` to its parent -- only the
        labels it saw travel over IPC -- so the parent needs one entry point
        that takes the list the worker sent.
        """
        self.hits |= {str(item) for item in hits}
        return self

    def as_dict(self) -> dict[str, Any]:
        covered = len(self.hits & set(TARGETS))
        return {
            "targets": list(TARGETS),
            "hits": sorted(self.hits),
            "coverage": round(covered / len(TARGETS), 4) if TARGETS else 0.0,
            "missing": [label for label in TARGETS if label not in self.hits],
        }

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.as_dict(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return self.path


def run_source(source: str, entry: str = "main", *args: Any) -> tuple[Trace, Any]:
    """Run ``source`` with tracing on and return ``(trace, result)``."""
    from .backend import compile_source

    trace = Trace()
    ns = compile_source(source, trace=trace, stdout=lambda _text: None)
    result = ns[entry](*args)
    return trace, result


def corpus(paths: Iterable[Path], *, get: str = "main") -> Trace:
    """Trace every program in ``paths``; a refusal or a crash is just no labels.

    A fuzz corpus is full of programs this phase does not model: they lower to a
    refusal, or raise at run time.  Coverage is about what *ran*, so both ends
    quietly contribute nothing instead of ending the sweep.
    """
    trace = Trace()
    for path in paths:
        try:
            source = Path(path).read_text(encoding="utf-8")
        except OSError:
            continue
        try:
            from .backend import compile_source

            ns = compile_source(source, trace=trace, stdout=lambda _text: None)
            if get in ns:
                ns[get]()
        except Exception:  # noqa: BLE001 - a corpus sweeps programs, it does not judge them
            continue
    return trace


def _iter_poly(paths: Iterable[str]) -> Iterator[Path]:
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            yield from sorted(path.rglob("*.poly"))
        else:
            yield path


def main(argv: list[str] | None = None) -> int:
    """``python -m bytecode.trace FILE|DIR ... [--cache PATH] [--json]``."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m bytecode.trace",
        description="Report which bytecode constructs a program (or a directory "
        "of programs) reached.",
    )
    parser.add_argument("paths", nargs="+", help="a .poly file or a directory")
    parser.add_argument(
        "--cache",
        type=Path,
        default=DEFAULT_CACHE,
        help=f"ledger to merge into (default: {DEFAULT_CACHE})",
    )
    parser.add_argument(
        "--no-cache", action="store_true", help="do not read or write the ledger"
    )
    parser.add_argument("--json", action="store_true", help="print the ledger body")
    args = parser.parse_args(argv)

    trace = corpus(_iter_poly(args.paths))
    print(trace.summary(), file=sys.stderr)
    missing = trace.missing()
    if missing:
        print(f"missing labels: {len(missing)}", file=sys.stderr)
        for label in missing:
            print(f"  {label}", file=sys.stderr)
    outside = trace.outside_targets()
    if outside:
        print(f"labels outside the table ({len(outside)}):", file=sys.stderr)
        for label in outside:
            print(f"  {label}", file=sys.stderr)

    if args.no_cache:
        body = {"targets": list(TARGETS), "hits": sorted(trace.hits)}
        if args.json:
            print(json.dumps(body, indent=2, sort_keys=True))
        return 0

    ledger = Ledger(path=args.cache).load().merge(trace)
    path = ledger.save()
    print(f"ledger: {path} ({len(ledger.hits)} hits)", file=sys.stderr)
    if args.json:
        print(json.dumps(ledger.as_dict(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main()
    raise SystemExit(main())
