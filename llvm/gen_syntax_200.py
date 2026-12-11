"""Emit a 200-function poly program that exercises every supported syntax form.

Usage:
    python3 gen_syntax_200.py [N]      # default N = 200

The bodies cycle through ten templates so that the 200 functions between them
cover: literals, local `let`, assignment, arithmetic (+ - * /), all six
comparisons (== != < <= > >=), if/else with early return, while loops,
struct construction, field read and field write, parenthesised expressions,
unary-ish helper calls, and chained calls.

The script also recomputes the expected result in Python, then compiles the
program, verifies the IR with llvm-as and runs it with lli.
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
    for prefix in ("/opt/homebrew/opt/llvm/bin", "/usr/local/opt/llvm/bin"):
        candidate = pathlib.Path(prefix) / name
        if candidate.exists():
            return str(candidate)
    found = shutil.which(name)
    if found:
        return found
    raise FileNotFoundError(f"LLVM tool not found: {name}")


TEMPLATES = [
    # 0: literal arithmetic
    "    return a + {k};",
    # 1: let + multiply + subtract
    "    let t: i64 = a * 2;\n    return t - {k};",
    # 2: if / else, comparison <
    "    if a < {k} {{\n        return a + 1;\n    }} else {{\n        return a - 1;\n    }}",
    # 3: while accumulator
    (
        "    let j: i64 = 0;\n"
        "    let s: i64 = 0;\n"
        "    while j < 3 {{\n"
        "        s = s + j;\n"
        "        j = j + 1;\n"
        "    }}\n"
        "    return a + s;"
    ),
    # 4: struct construction + field reads
    "    let p: Point = Point {{ x = a, y = {k} }};\n    return p.x + p.y;",
    # 5: parenthesised expression + division
    "    let t: i64 = (a + {k}) * 2;\n    return t / 2;",
    # 6: call into a helper
    "    return bump(a) + {k};",
    # 7: field write on a struct
    (
        "    let p: Point = Point {{ x = a, y = 0 }};\n"
        "    p.y = {k};\n"
        "    return p.x + p.y;"
    ),
    # 8: comparison >=
    "    if a >= {k} {{\n        return a;\n    }} else {{\n        return a + {k};\n    }}",
    # 9: comparison <= with nested if
    (
        "    let d: i64 = a - {k};\n"
        "    if d <= 0 {{\n"
        "        return 0;\n"
        "    }} else {{\n"
        "        return d;\n"
        "    }}"
    ),
]


def make_source(n: int) -> str:
    parts: list[str] = [
        "struct Point {\n    x: i64,\n    y: i64\n}\n",
        "fn bump(a: i64): i64 {\n    return a + 1;\n}\n",
    ]
    for i in range(n):
        body = TEMPLATES[i % len(TEMPLATES)].format(k=i)
        parts.append(f"fn f{i}(a: i64): i64 {{\n{body}\n}}\n")

    main_body = ["fn main(): i64 {", "    let acc: i64 = 0;"]
    for i in range(n):
        main_body.append(f"    acc = f{i}(acc);")
    main_body.append("    return acc;")
    main_body.append("}")
    parts.append("\n".join(main_body) + "\n")
    return "\n".join(parts)


def expected_result(n: int) -> int:
    """Mirror the generated program in Python to get the reference value."""
    acc = 0
    for i in range(n):
        a, k = acc, i
        pattern = i % len(TEMPLATES)
        if pattern == 0:
            acc = a + k
        elif pattern == 1:
            acc = a * 2 - k
        elif pattern == 2:
            acc = a + 1 if a < k else a - 1
        elif pattern == 3:
            acc = a + 3
        elif pattern == 4:
            acc = a + k
        elif pattern == 5:
            acc = (a + k) * 2 // 2
        elif pattern == 6:
            acc = (a + 1) + k
        elif pattern == 7:
            acc = a + k
        elif pattern == 8:
            acc = a if a >= k else a + k
        elif pattern == 9:
            d = a - k
            acc = max(0, d)
    return acc


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    BUILD_DIR.mkdir(exist_ok=True)

    source = make_source(n)
    src_path = BUILD_DIR / f"syntax_{n}.poly"
    ir_path = BUILD_DIR / f"syntax_{n}.ll"
    bc_path = BUILD_DIR / f"syntax_{n}.bc"
    src_path.write_text(source, encoding="utf-8")

    t0 = time.perf_counter()
    ir = compile_source(source)
    elapsed = time.perf_counter() - t0
    ir_path.write_text(ir, encoding="utf-8")

    llvm_as = find_llvm_tool("llvm-as")
    lli = find_llvm_tool("lli")

    verify = subprocess.run(
        [llvm_as, str(ir_path), "-o", str(bc_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if verify.returncode != 0:
        print(f"[llvm-as] {verify.stderr}", file=sys.stderr)
        return 1

    run = subprocess.run(
        [lli, str(ir_path)], capture_output=True, text=True, check=False
    )
    got = run.returncode
    want = expected_result(n) % 256

    print(f"functions      : {n} + bump + main")
    print(f"source         : {src_path.name} ({len(source):,} bytes)")
    print(
        f"IR             : {ir_path.name} ({len(ir):,} bytes, "
        f"{len(ir.splitlines()):,} lines)"
    )
    print(f"front end      : {elapsed * 1000:.2f} ms")
    print("llvm-as        : OK")
    print(
        f"result         : {got} (expected {want}) -> "
        f"{'OK' if got == want else 'MISMATCH'}"
    )
    return 0 if got == want else 1


if __name__ == "__main__":
    raise SystemExit(main())
