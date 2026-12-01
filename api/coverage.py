"""Function coverage for `polyglot test --coverage`.

Line coverage would report lines of the generated Python, not of the Polyglot
source, so the unit here is the function: which declared functions ran while
the `#[test]` functions executed. That is a coarser number, and it is the one
the tool can state without mapping generated lines back to source positions
it never recorded.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

from api.callgraph import functions

SOURCE_FILE = "<polyglot>"


@dataclass
class Coverage:
    total: int
    called: list[str] = field(default_factory=list)
    never: list[str] = field(default_factory=list)
    tests: int = 0


def measure_entry(program, entry: str = "main") -> Coverage:
    """Run ``entry`` once and record which declared functions were called."""
    from backends.registry import get_backend

    declared = functions(program)
    namespace = get_backend("python", trusted=True).compile(program)
    hits: set[str] = set()

    def profiler(frame, event, _arg):
        if event == "call" and frame.f_code.co_filename == SOURCE_FILE:
            hits.add(frame.f_code.co_name)

    sys.setprofile(profiler)
    try:
        target = namespace.get(entry)
        if callable(target):
            target()
    finally:
        sys.setprofile(None)

    names = sorted({fn.name for fn in declared})
    called = [name for name in names if name in hits]
    return Coverage(
        total=len(names),
        called=called,
        never=[name for name in names if name not in hits],
        tests=0,
    )


def measure(program) -> Coverage:
    """Run every `#[test]` function and record which functions were called."""
    from backends.registry import get_backend

    declared = functions(program)
    test_functions = [
        fn for fn in declared if any(attr.name == "test" for attr in fn.attributes)
    ]
    namespace = get_backend("python", trusted=True).compile(program)
    hits: set[str] = set()

    def profiler(frame, event, _arg):
        if event == "call" and frame.f_code.co_filename == SOURCE_FILE:
            hits.add(frame.f_code.co_name)

    sys.setprofile(profiler)
    try:
        for fn in test_functions:
            namespace[fn.name]()
    finally:
        sys.setprofile(None)

    names = sorted({fn.name for fn in declared})
    called = [name for name in names if name in hits]
    never = [name for name in names if name not in hits]
    return Coverage(len(names), called, never, len(test_functions))


def render(report: Coverage, file_name: str, mode: str = "test") -> list[str]:
    if mode == "entry":
        header = (
            f"{file_name}: function coverage {len(report.called)}/{report.total} "
            "after one run of main()"
        )
    else:
        header = (
            f"{file_name}: function coverage {len(report.called)}/{report.total} "
            f"called by {report.tests} test function(s)"
        )
    lines = [
        header,
        "the unit is the function: generated Python lines are not mapped back to source",
        "",
    ]
    if mode != "entry" and report.tests == 0:
        lines.append(
            "no #[test] functions; nothing was executed, so nothing is covered"
        )
        return lines
    lines.append("called: " + (", ".join(report.called) if report.called else "(none)"))
    lines.append(
        "never called: " + (", ".join(report.never) if report.never else "(none)")
    )
    return lines
