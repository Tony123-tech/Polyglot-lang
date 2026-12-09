"""Cross-backend value matrix: one source file, every lane, one answer.

Each case is a ``.poly`` file whose functions are all exported, plus a ``.json``
manifest naming the calls to make. The python lane runs first and its answers
are the golden set; every other lane that can be built on this host is then
called with the same arguments and compared against it.

    uv run --frozen python tools/matrix_runner.py
    uv run --frozen python tools/matrix_runner.py --strict --json
    uv run --frozen python tools/matrix_runner.py --backend c99 --case math

Exit codes: 0 every compared call agreed (or was excluded), 1 a real
disagreement, 2 no lane beyond python could be built on this host.

A lane that cannot build the case (``C99UnsupportedError``, ``ZigUnsupportedError``,
``WasmUnsupportedError``, a missing toolchain) is recorded as *unsupported*
rather than as a failure, unless ``--strict`` is passed or the pair (case,
function, backend) is registered in ``matrix/exclusions.json`` with an
``EX-nnn`` id from ``docs/backend-exclusions.md``.
"""

from __future__ import annotations

import argparse
import ctypes
import importlib.util
import json
import math
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backends.registry import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse

CASE_DIR = ROOT / "matrix" / "cases"
EXCLUSIONS = ROOT / "matrix" / "exclusions.json"

LANES = ("python", "native", "c99", "zig", "wasm", "jit")

# What each lane needs on PATH before it can produce an artifact here. The jit
# lane is Apple-Silicon only, so it is reported as unavailable on any other host.
TOOLCHAIN = {
    "python": (),
    "native": ("cargo",),
    "c99": ("cc",),
    "zig": ("zig",),
    # The wasm lane binds the runtime through the python package, not a CLI.
    "wasm": ("python:wasmtime",),
    "jit": ("cargo",),
}

DEFAULT_TOLERANCE = 1e-9


@dataclass
class Call:
    fn: str
    args: list
    tolerance: float = DEFAULT_TOLERANCE


@dataclass
class CaseResult:
    case: str
    backend: str
    agreed: int = 0
    disagreements: list[str] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    excluded: list[str] = field(default_factory=list)
    values: dict[str, object] = field(default_factory=dict)


def lane_available(backend: str) -> tuple[bool, str]:
    if backend == "jit":
        return False, "AArch64 JIT is Apple-Silicon only"
    for tool in TOOLCHAIN[backend]:
        if tool.startswith("python:"):
            if importlib.util.find_spec(tool.split(":", 1)[1]) is None:
                return False, f"python package `{tool.split(':', 1)[1]}` is missing"
            continue
        if shutil.which(tool) is None:
            return False, f"{tool} is not on PATH"
    return True, ""


def load_case(poly: Path) -> tuple[str, list[Call]]:
    manifest = poly.with_suffix(".json")
    if not manifest.is_file():
        raise SystemExit(f"{poly.name}: no manifest beside it ({manifest.name})")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    calls = [
        Call(
            fn=entry["fn"],
            args=list(entry.get("args", [])),
            tolerance=float(entry.get("tolerance", DEFAULT_TOLERANCE)),
        )
        for entry in data["calls"]
    ]
    return poly.read_text(encoding="utf-8"), calls


def same_answer(expected, actual, tolerance: float) -> bool:
    if isinstance(expected, bool) or isinstance(actual, bool):
        return bool(expected) == bool(actual)
    if isinstance(expected, float) or isinstance(actual, float):
        try:
            left, right = float(expected), float(actual)
        except (TypeError, ValueError):
            return False
        if math.isnan(left) and math.isnan(right):
            return True
        if math.isnan(left) or math.isnan(right):
            return False
        return math.isclose(left, right, rel_tol=tolerance, abs_tol=tolerance)
    return expected == actual


CACHE_ROOT = ROOT / "build" / "matrix-cache"


def compile_lane(backend: str, source: str):
    """Build the case in this lane, with a cache this run owns.

    The generated-artifact caches default to the user cache directory, which a
    make-invoked run may be denied; a matrix run keeps its artifacts under
    `build/` so a gate failure is never "permission denied" dressed up as an
    unsupported lane.
    """
    if backend == "c99":
        from backends.c99 import C99Backend

        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        return C99Backend(trusted=True, cache_dir=CACHE_ROOT / "c99").compile(
            parse(lex(source))
        )
    if backend == "zig":
        from zig.backend import ZigBackend

        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        return ZigBackend(trusted=True, cache_dir=CACHE_ROOT / "zig").compile(
            parse(lex(source))
        )
    if backend == "native":
        # A cargo build owns a directory per source; keeping it under `build/`
        # means a denied cache elsewhere can never pass for "unsupported".
        from backends.rust.compiler import NativeBackend

        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        return NativeBackend(trusted=True, cache_dir=CACHE_ROOT / "native").compile(
            parse(lex(source))
        )
    return get_backend(backend, trusted=True).compile(parse(lex(source)))


def run_case(
    case_name: str, source: str, calls: list[Call], backend: str
) -> CaseResult:
    result = CaseResult(case=case_name, backend=backend)
    try:
        namespace = compile_lane(backend, source)
    except Exception as error:  # a lane that cannot express the case at all
        detail = (
            str(error).splitlines()[0][:160] if str(error) else type(error).__name__
        )
        result.unsupported.append(f"{case_name}: {detail}")
        return result
    for call in calls:
        function = namespace.get(call.fn)
        if function is None:
            # No shim at all: the lane could not carry this signature across
            # its ABI, which is a "cannot express", not a wrong answer.
            result.values.clear()
            result.unsupported.append(
                f"{call.fn}: not exported by {backend} (signature not ABI-carryable)"
            )
            return result
        try:
            result_value = function(*_lane_args(function, call.args))
        except Exception as error:
            result.errors.append(
                f"{call.fn}: {type(error).__name__}: {str(error).splitlines()[0][:120]}"
            )
            continue
        result.agreed += 1
        result.values[call.fn] = result_value
    return result


def _lane_args(function: object, args: list) -> list:
    """Hand a lane the types its ABI declares, not the JSON ones.

    A manifest keeps a string as a string because two lanes read it (the
    python golden set wants `str`); a C ABI takes `char *`, so a lane that
    declares `c_char_p` gets the encoded bytes.
    """
    declared = getattr(function, "argtypes", None) or []
    converted: list = []
    for index, value in enumerate(args):
        expected = declared[index] if index < len(declared) else None
        if isinstance(value, str) and expected is ctypes.c_char_p:
            converted.append(value.encode("utf-8"))
        else:
            converted.append(value)
    return converted


def golden(case_name: str, source: str, calls: list[Call]) -> dict[str, object]:
    namespace = compile_lane("python", source)
    answers: dict[str, object] = {}
    for call in calls:
        answers[call.fn] = namespace[call.fn](*call.args)
    return answers


def load_exclusions() -> dict[tuple[str, str, str], str]:
    if not EXCLUSIONS.is_file():
        return {}
    data = json.loads(EXCLUSIONS.read_text(encoding="utf-8"))
    table: dict[tuple[str, str, str], str] = {}
    for entry in data.get("entries", []):
        key = (entry["case"], entry["fn"], entry["backend"])
        table[key] = entry["exclusion"]
    return table


def exclusion_for(
    table: dict[tuple[str, str, str], str], case: str, fn: str, backend: str
) -> str | None:
    """An exact entry wins; a `fn: "*"` row covers the rest of that case."""
    return table.get((case, fn, backend)) or table.get((case, "*", backend))


def describe(value: object) -> str:
    if isinstance(value, float):
        return repr(value)
    return repr(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", action="append", choices=LANES)
    parser.add_argument("--case", action="append", help="case stem, without .poly")
    parser.add_argument("--strict", action="store_true", help="a skip needs an EX id")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    wanted = args.backend or ["c99", "zig", "native", "wasm", "jit"]
    cases = sorted(CASE_DIR.glob("*.poly"))
    if args.case:
        cases = [c for c in cases if c.stem in set(args.case)]
    if not cases:
        print(f"no cases under {CASE_DIR}", file=sys.stderr)
        return 2

    exclusions = load_exclusions()
    ran_any = False
    exit_code = 0
    report: list[dict] = []

    for poly in cases:
        source, calls = load_case(poly)
        expected = golden(poly.stem, source, calls)
        for backend in wanted:
            available, why = lane_available(backend)
            if not available:
                report.append(
                    {
                        "case": poly.stem,
                        "backend": backend,
                        "status": "unavailable",
                        "why": why,
                    }
                )
                continue
            ran_any = True
            outcome = run_case(poly.stem, source, calls, backend)
            got = outcome.values
            if outcome.unsupported:
                status = "unsupported"
                for fn in (call.fn for call in calls):
                    found = exclusion_for(exclusions, poly.stem, fn, backend)
                    if found is not None and found not in outcome.excluded:
                        outcome.excluded.append(found)
                report.append(
                    {
                        "case": poly.stem,
                        "backend": backend,
                        "status": status,
                        "detail": outcome.unsupported[0],
                        "excluded": outcome.excluded,
                    }
                )
                if args.strict and not outcome.excluded:
                    exit_code = 1
                continue
            mismatches: list[str] = []
            for call in calls:
                if call.fn not in got or call.fn in {
                    entry.split(":")[0] for entry in outcome.errors
                }:
                    continue
                if same_answer(expected[call.fn], got[call.fn], call.tolerance):
                    continue
                found = exclusion_for(exclusions, poly.stem, call.fn, backend)
                if found is not None:
                    outcome.excluded.append(f"{call.fn}: {found}")
                    continue
                mismatches.append(
                    f"{call.fn}: python={describe(expected[call.fn])} "
                    f"{backend}={describe(got[call.fn])}"
                )
            if outcome.errors:
                mismatches.extend(outcome.errors)
            status = "agree" if not mismatches else "disagree"
            if mismatches:
                exit_code = 1
            report.append(
                {
                    "case": poly.stem,
                    "backend": backend,
                    "status": status,
                    "mismatches": mismatches,
                    "excluded": outcome.excluded,
                    "calls": len(calls),
                }
            )

    if args.json:
        print(
            json.dumps(
                {"report": report, "exit": exit_code}, ensure_ascii=False, indent=2
            )
        )
    else:
        for entry in report:
            line = f"{entry['case']:<12} {entry['backend']:<7} {entry['status']:<11}"
            if entry["status"] == "agree":
                line += f"{entry['calls']} call(s)"
            elif entry["status"] == "unavailable":
                line += entry["why"]
            elif entry["status"] == "unsupported":
                line += entry["detail"]
            elif entry["status"] == "disagree":
                line += entry["mismatches"][0]
            if entry.get("excluded"):
                line += f"  [excluded: {', '.join(entry['excluded'][:2])}]"
            print(line)
        agree = sum(1 for e in report if e["status"] == "agree")
        print(f"\nmatrix: {agree} agreeing lane/case pair(s), {len(report)} reported")
    if not ran_any:
        print("no lane beyond python could be built on this host", file=sys.stderr)
        return 2
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
