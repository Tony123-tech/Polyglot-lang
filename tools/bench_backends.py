"""Runtime comparison of the Python and C99 backends on scalar workloads.

Diagnostic only: it prints per-backend time per call and a ratio, and asserts
nothing, so shared CI hardware cannot make it flake. The workloads stay inside
the slice both backends emit: integer recursion and a bounded accumulation
loop. A missing C compiler skips the C99 row rather than pretending to pass.
"""

from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backends.c99 import C99Backend
from backends.python.translator import PythonBackend
from compiler.core.lexer import lex
from compiler.core.parser import parse

CASES = [
    (
        "fib(20)",
        "fn fib(n: i64) -> i64 { if n < 2 { n } else { fib(n - 1) + fib(n - 2) } }",
        "fib",
        (20,),
        200,
    ),
    (
        "sum_to(2000)",
        """
fn sum_to(n: i64) -> i64 {
    let mut s: i64 = 0;
    let mut i: i64 = 0;
    while i < n { s += i; i += 1; }
    s
}
""",
        "sum_to",
        (2000,),
        500,
    ),
]


def _compile(backend: str, source: str) -> dict:
    program = parse(lex(source))
    if backend == "python":
        return PythonBackend(trusted=True).compile(program)
    return C99Backend().compile(program)


def _time_call(fn, args: tuple, iterations: int) -> tuple[float, object]:
    fn(*args)  # warmup
    start = time.perf_counter()
    result = None
    for _ in range(iterations):
        result = fn(*args)
    elapsed = time.perf_counter() - start
    return elapsed / iterations * 1000.0, result


def main() -> int:
    backends = ["python"]
    if shutil.which("cc") or shutil.which("gcc") or shutil.which("clang"):
        backends.append("c99")

    for label, source, fn_name, args, iterations in CASES:
        print(f"== {label} ({iterations} iterations) ==")
        results: dict[str, float] = {}
        for backend in backends:
            namespace = _compile(backend, source)
            ms, result = _time_call(namespace[fn_name], args, iterations)
            results[backend] = ms
            print(f"  {backend:7s} {ms:8.3f} ms/call  (result {result})")
        if "python" in results and "c99" in results and results["python"] > 0:
            print(f"  c99/python: {results['python'] / results['c99']:.2f}x")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
