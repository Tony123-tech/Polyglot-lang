"""Assert that diagnostics say the right thing at the right line:col.

`run_suite.py` only checks that a program is rejected; it does not care which
message comes out or where it points. This table pins both, so a wording or
position regression fails loudly.
"""

from __future__ import annotations

import pathlib
import sys
import textwrap

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from compiler import compile_source  # noqa: E402


def src(text: str) -> str:
    """Dedent a case body, which is written as a normal source file."""
    return textwrap.dedent(text).lstrip("\n")


# (name, source, expected message including the position suffix)
CASES: list[tuple[str, str, str]] = [
    (
        "let_type_mismatch",
        src("""
            struct P {
                x: i64
            }

            fn main(): i64 {
                let p: P = P { x = 1 };
                let n: i64 = p;
                return n;
            }
        """),
        "let 'n': declared 'i64' but initialised with 'P' (line 7, col 5)",
    ),
    (
        "div_by_literal_zero",
        src("""
            fn main(): i64 {
                return 7 / 0;
            }
        """),
        "division by a literal zero (line 2, col 12)",
    ),
    (
        "undeclared_variable",
        src("""
            fn main(): i64 {
                return y;
            }
        """),
        "undeclared variable 'y' (line 2, col 12)",
    ),
    (
        "wrong_type_annotation",
        src("""
            fn main(): i64 {
                let x: Foo = 1;
                return x;
            }
        """),
        "unknown type 'Foo' in let 'x' (line 2, col 5)",
    ),
    (
        "missing_field",
        src("""
            struct P {
                x: i64,
                y: i64
            }

            fn main(): i64 {
                let p: P = P { x = 1 };
                return p.x;
            }
        """),
        "'P' is missing field(s): y (line 7, col 16)",
    ),
    (
        "call_argument_type",
        src("""
            struct P {
                x: i64
            }

            fn f(a: i64): i64 {
                return a;
            }

            fn main(): i64 {
                let p: P = P { x = 1 };
                return f(p);
            }
        """),
        "argument 1 of 'f': expected 'i64', got 'P' (line 11, col 12)",
    ),
    (
        "struct_condition",
        src("""
            struct P {
                x: i64
            }

            fn main(): i64 {
                let p: P = P { x = 1 };
                if p {
                    return 1;
                }
                return 0;
            }
        """),
        "if condition: expected 'i64', got 'P' (line 7, col 8)",
    ),
    (
        "missing_semicolon",
        src("""
            fn main(): i64 {
                let x: i64 = 1
                return x;
            }
        """),
        "expected SEMI, got RETURN (line 3, col 5)",
    ),
    (
        "no_main",
        src("""
            fn helper(): i64 {
                return 1;
            }
        """),
        "no 'main' function; the program has no entry",
    ),
]


def message_for(source: str) -> str:
    """Compile and return the diagnostic text, or a marker if it compiled."""
    try:
        compile_source(source)
    except Exception as exc:  # noqa: BLE001 - every rejection is a diagnostic
        return str(exc)
    return "<compiled successfully>"


def main() -> int:
    failures = 0
    for name, source, want in CASES:
        got = message_for(source)
        if got == want:
            print(f"ok   {name}")
            continue
        failures += 1
        print(f"FAIL {name}")
        print(f"     want: {want}")
        print(f"     got : {got}")
    print(f"\n{len(CASES) - failures}/{len(CASES)} diagnostics match")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
