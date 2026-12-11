"""Generate a poly source file with N functions and benchmark the pipeline.

Usage:
    python3 bench_fns.py [N]        # default N = 200

Workflow:
    source text -> Lexer -> Parser -> IRGen -> .ll -> lli

Each generated function adds 1 to its argument and returns it, so the program
result equals N. Every step is timed and the produced IR is verified with
llvm-as before lli actually runs it.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import time

from compiler import compile_source

BUILD_DIR = pathlib.Path(__file__).parent / "build"


def find_llvm_tool(name: str) -> str:
    """Locate an LLVM tool, preferring Homebrew's keg over PATH."""
    for prefix in ("/opt/homebrew/opt/llvm/bin", "/usr/local/opt/llvm/bin"):
        candidate = pathlib.Path(prefix) / name
        if candidate.exists():
            return str(candidate)
    found = shutil.which(name)
    if found:
        return found
    raise FileNotFoundError(f"LLVM tool not found: {name}")


def make_source(n: int) -> str:
    """Build a program with N unary functions plus a chaining main."""
    chunks: list[str] = []
    for i in range(n):
        chunks.append(f"fn f{i}(a: i64): i64 {{\n    return a + 1;\n}}\n")

    body = ["fn main(): i64 {", "    let acc: i64 = 0;"]
    for i in range(n):
        body.append(f"    acc = f{i}(acc);")
    body.append("    return acc;")
    body.append("}")
    chunks.append("\n".join(body) + "\n")
    return "\n".join(chunks)


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    BUILD_DIR.mkdir(exist_ok=True)

    source = make_source(n)
    src_path = BUILD_DIR / f"gen_{n}.poly"
    ir_path = BUILD_DIR / f"gen_{n}.ll"
    bc_path = BUILD_DIR / f"gen_{n}.bc"
    src_path.write_text(source, encoding="utf-8")

    t0 = time.perf_counter()
    ir = compile_source(source)
    t_compile = time.perf_counter() - t0
    ir_path.write_text(ir, encoding="utf-8")

    llvm_as = find_llvm_tool("llvm-as")
    lli = find_llvm_tool("lli")

    t0 = time.perf_counter()
    verify = subprocess.run(
        [llvm_as, str(ir_path), "-o", str(bc_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    t_assemble = time.perf_counter() - t0
    if verify.returncode != 0:
        print(verify.stderr, file=sys.stderr)
        return 1

    t0 = time.perf_counter()
    run = subprocess.run(
        [lli, str(ir_path)], capture_output=True, text=True, check=False
    )
    t_run = time.perf_counter() - t0

    lines = ir.splitlines()
    fn_count = sum(1 for line in lines if line.startswith("define "))
    ok = run.returncode == n % 256

    print(f"functions declared : {fn_count}")
    print(f"source bytes       : {len(source):,}")
    print(f"IR lines           : {len(lines):,}")
    print(f"IR bytes           : {len(ir):,}")
    print(f"front end (py)     : {t_compile * 1000:8.2f} ms")
    print(f"llvm-as verify     : {t_assemble * 1000:8.2f} ms")
    print(f"lli execute        : {t_run * 1000:8.2f} ms")
    print(
        f"program result     : {run.returncode} (expected {n % 256}) -> "
        f"{'OK' if ok else 'MISMATCH'}"
    )
    print(f"artifacts          : {ir_path.name}", end="")
    print(f", {src_path.name}" if src_path.exists() else "")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
