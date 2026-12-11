"""Author the 200 single-construct syntax test cases.

Each case lives in its own file under tests/cases/ and tests exactly one
grammar construct, so a failure points at one rule and each file can be
diffed on its own.

The first line of every file carries the expectation:

    // expect: 42        the program must exit with status 42
    // expect: error     the compiler must reject the program

This script only writes the files. Run tests/run_suite.py to compile and check
them. Re-running this script rewrites the case files byte for byte.

Usage:
    python3 tests/build_cases.py
"""

from __future__ import annotations

import pathlib

CASES_DIR = pathlib.Path(__file__).parent / "cases"
CASES: list[tuple[str, object, str]] = []


def case(name: str, expect: object, src: str) -> None:
    CASES.append((f"{len(CASES) + 1:03d}_{name}", expect, src))


def main_only(body: str) -> str:
    """Wrap a statement list in the main function."""
    return "fn main(): i64 {\n" + body.strip("\n") + "\n}\n"


# ---------------------------------------------------------------- literals
case("return_zero", 0, main_only("    return 0;"))
case("return_one", 1, main_only("    return 1;"))
case("return_42", 42, main_only("    return 42;"))
case("return_200", 200, main_only("    return 200;"))
case("return_255", 255, main_only("    return 255;"))
case("let_single", 7, main_only("    let x: i64 = 7;\n    return x;"))
case(
    "let_two_first",
    7,
    main_only("    let x: i64 = 7;\n    let y: i64 = 5;\n    return x;"),
)
case(
    "let_two_second",
    5,
    main_only("    let x: i64 = 7;\n    let y: i64 = 5;\n    return y;"),
)
case("add_zeros", 0, main_only("    return 0 + 0;"))
case("add_ones", 2, main_only("    return 1 + 1;"))

# -------------------------------------------------------------- arithmetic
case("add", 42, main_only("    return 20 + 22;"))
case("sub", 42, main_only("    return 50 - 8;"))
case("mul", 42, main_only("    return 6 * 7;"))
case("div", 42, main_only("    return 84 / 2;"))
case("precedence_mul_first", 14, main_only("    return 2 + 3 * 4;"))
case("parens_override", 20, main_only("    return (2 + 3) * 4;"))
case("sub_left_assoc", 80, main_only("    return 100 - 10 - 10;"))
case("mul_chain", 24, main_only("    return 2 * 3 * 4;"))
case("div_chain", 10, main_only("    return 100 / 5 / 2;"))
case("precedence_sub_mul", 3, main_only("    return 9 - 2 * 3;"))
case("parens_sub_mul", 21, main_only("    return (9 - 2) * 3;"))
case("add_chain", 10, main_only("    return 1 + 2 + 3 + 4;"))
case("mul_then_sub", 42, main_only("    return 10 * 10 - 58;"))
case("square_minus", 42, main_only("    return 7 * 7 - 7;"))
case("sub_simple", 42, main_only("    return 100 - 58;"))
case("mul_zero", 0, main_only("    return 0 * 99;"))
case("div_same", 1, main_only("    return 5 / 5;"))
case("div_trunc_low", 1, main_only("    return 6 / 4;"))
case("div_trunc_mid", 3, main_only("    return 7 / 2;"))
case("div_powers", 100, main_only("    return 1000 / 10;"))
case("cube_literal", 27, main_only("    return 3 * 3 * 3;"))
case("parens_two_groups", 21, main_only("    return (1 + 2) * (3 + 4);"))
case("parens_nested", 46, main_only("    return 2 * (3 + (4 * 5));"))
case("sub_then_add", 42, main_only("    return 50 - 20 + 12;"))
case("square_minus_22", 42, main_only("    return 8 * 8 - 22;"))

# ------------------------------------------------------- let and assignment
case("let_then_add", 15, main_only("    let a: i64 = 10;\n    return a + 5;"))
case("assign_once", 2, main_only("    let a: i64 = 1;\n    a = 2;\n    return a;"))
case(
    "assign_twice",
    7,
    main_only("    let a: i64 = 1;\n    a = 2;\n    a = 7;\n    return a;"),
)
case(
    "assign_from_var",
    3,
    main_only("    let a: i64 = 3;\n    let b: i64 = a;\n    return b;"),
)
case(
    "let_chain_three",
    8,
    main_only(
        "    let a: i64 = 2;\n    let b: i64 = a + 2;\n    let c: i64 = b * 2;\n    return c;"
    ),
)
case(
    "assign_from_expr",
    10,
    main_only(
        "    let a: i64 = 5;\n    let b: i64 = 1;\n    b = a * 2;\n    return b;"
    ),
)
case(
    "assign_self_add",
    15,
    main_only("    let a: i64 = 10;\n    a = a + 5;\n    return a;"),
)
case(
    "assign_self_mul",
    9,
    main_only("    let a: i64 = 3;\n    a = a * a;\n    return a;"),
)
case(
    "assign_self_sub",
    15,
    main_only("    let a: i64 = 20;\n    a = a - 5;\n    return a;"),
)
case(
    "assign_self_div",
    5,
    main_only("    let a: i64 = 20;\n    a = a / 4;\n    return a;"),
)
case(
    "assign_five_times",
    5,
    main_only(
        "    let a: i64 = 0;\n    a = a + 1;\n    a = a + 1;\n    a = a + 1;\n    a = a + 1;\n    a = a + 1;\n    return a;"
    ),
)
case(
    "assign_cross_var",
    5,
    main_only(
        "    let a: i64 = 1;\n    let b: i64 = 2;\n    a = b;\n    b = 3;\n    return a + b;"
    ),
)
case(
    "return_let_sum",
    10,
    main_only("    let a: i64 = 4;\n    let b: i64 = 6;\n    return a + b;"),
)
case(
    "mul_two_lets",
    49,
    main_only("    let a: i64 = 7;\n    let b: i64 = 7;\n    return a * b;"),
)
case(
    "assign_to_zero", 0, main_only("    let a: i64 = 5;\n    a = a - 5;\n    return a;")
)
case("let_grouped_expr", 12, main_only("    let a: i64 = (2 + 2) * 3;\n    return a;"))
case(
    "let_three_sum_double",
    6,
    main_only(
        "    let x: i64 = 1;\n    let y: i64 = 2;\n    let z: i64 = x + y;\n    return z * 2;"
    ),
)
case(
    "assign_shift_chain",
    8,
    main_only(
        "    let a: i64 = 1;\n    let b: i64 = 2;\n    let c: i64 = 3;\n    a = b;\n    b = c;\n    return a + b + c;"
    ),
)
case(
    "assign_mid_let",
    10,
    main_only(
        "    let a: i64 = 1;\n    a = a + 9;\n    let b: i64 = a;\n    return b;"
    ),
)
case("let_big_sub", 42, main_only("    let a: i64 = 100;\n    return a - 58;"))

# ------------------------------------------------- comparisons as values
case("cmp_eq_true", 1, main_only("    return 1 == 1;"))
case("cmp_eq_false", 0, main_only("    return 1 == 2;"))
case("cmp_ne_true", 1, main_only("    return 1 != 2;"))
case("cmp_ne_false", 0, main_only("    return 1 != 1;"))
case("cmp_lt_true", 1, main_only("    return 1 < 2;"))
case("cmp_lt_false", 0, main_only("    return 2 < 1;"))
case("cmp_le_true", 1, main_only("    return 2 <= 2;"))
case("cmp_le_false", 0, main_only("    return 3 <= 2;"))
case("cmp_gt_true", 1, main_only("    return 3 > 2;"))
case("cmp_gt_false", 0, main_only("    return 2 > 3;"))
case("cmp_ge_true", 1, main_only("    return 3 >= 3;"))
case("cmp_ge_false", 0, main_only("    return 2 >= 3;"))

# ------------------------------------------------------------- if and else
case(
    "if_literal_true",
    42,
    main_only("    if 1 {\n        return 42;\n    }\n    return 0;"),
)
case(
    "if_literal_false",
    7,
    main_only("    if 0 {\n        return 42;\n    }\n    return 7;"),
)
case(
    "if_no_else_taken",
    5,
    main_only(
        "    let a: i64 = 1;\n    if a == 1 {\n        a = 5;\n    }\n    return a;"
    ),
)
case(
    "if_no_else_skipped",
    1,
    main_only(
        "    let a: i64 = 1;\n    if a == 2 {\n        a = 5;\n    }\n    return a;"
    ),
)
case(
    "if_else_then",
    10,
    main_only(
        "    if 1 < 2 {\n        return 10;\n    } else {\n        return 20;\n    }"
    ),
)
case(
    "if_else_else",
    20,
    main_only(
        "    if 2 < 1 {\n        return 10;\n    } else {\n        return 20;\n    }"
    ),
)
case(
    "if_var_cond_false",
    2,
    main_only(
        "    let c: i64 = 0;\n    if c {\n        return 1;\n    } else {\n        return 2;\n    }"
    ),
)
case(
    "if_nested",
    22,
    main_only(
        "    let a: i64 = 2;\n    if a == 1 {\n        return 1;\n"
        "    } else {\n        if a == 2 {\n            return 22;\n        } else {\n            return 3;\n        }\n    }"
    ),
)
case(
    "if_chain_third",
    33,
    main_only(
        "    let a: i64 = 3;\n    if a == 1 {\n        return 1;\n"
        "    } else {\n        if a == 2 {\n            return 2;\n"
        "        } else {\n            if a == 3 {\n                return 33;\n"
        "            } else {\n                return 4;\n            }\n        }\n    }"
    ),
)
case(
    "if_expr_cond",
    44,
    main_only("    if 2 + 2 == 4 {\n        return 44;\n    }\n    return 0;"),
)
case(
    "if_var_gt",
    55,
    main_only(
        "    let a: i64 = 10;\n    if a > 5 {\n        return 55;\n    }\n    return 0;"
    ),
)
case(
    "if_else_assign_then",
    1,
    main_only(
        "    let a: i64 = 0;\n    if 1 {\n        a = 1;\n    } else {\n        a = 2;\n    }\n    return a;"
    ),
)
case(
    "if_else_assign_else",
    2,
    main_only(
        "    let a: i64 = 0;\n    if 0 {\n        a = 1;\n    } else {\n        a = 2;\n    }\n    return a;"
    ),
)
case(
    "if_sequence_two",
    7,
    main_only(
        "    let a: i64 = 0;\n    if 1 {\n        a = a + 3;\n    }\n    if 1 {\n        a = a + 4;\n    }\n    return a;"
    ),
)
case(
    "if_skipped_then_return",
    12,
    main_only("    if 0 {\n        return 99;\n    }\n    return 12;"),
)
case(
    "if_let_inside",
    9,
    main_only(
        "    if 1 {\n        let t: i64 = 9;\n        return t;\n    }\n    return 0;"
    ),
)
case(
    "if_two_vars_eq",
    1,
    main_only(
        "    let a: i64 = 5;\n    let b: i64 = 5;\n    if a == b {\n        return 1;\n    } else {\n        return 0;\n    }"
    ),
)
case(
    "if_ge",
    70,
    main_only(
        "    let a: i64 = 7;\n    if a >= 7 {\n        return 70;\n    }\n    return 0;"
    ),
)
case(
    "if_le_false",
    2,
    main_only(
        "    let a: i64 = 3;\n    if a <= 2 {\n        return 1;\n    } else {\n        return 2;\n    }"
    ),
)
case(
    "if_ne",
    9,
    main_only(
        "    let a: i64 = 4;\n    if a != 4 {\n        return 1;\n    } else {\n        return 9;\n    }"
    ),
)
case(
    "if_else_nested_twice",
    2,
    main_only(
        "    let a: i64 = 2;\n    if a == 1 {\n        return 1;\n"
        "    } else {\n        if a == 2 {\n            return 2;\n        } else {\n            return 3;\n        }\n    }"
    ),
)
case(
    "if_call_cond",
    62,
    "fn two(): i64 {\n    return 2;\n}\n\n"
    + main_only("    if two() == 2 {\n        return 62;\n    }\n    return 0;"),
)
case(
    "if_with_while",
    6,
    main_only(
        "    let a: i64 = 0;\n    if 1 {\n        let i: i64 = 0;\n"
        "        while i < 3 {\n            a = a + 2;\n            i = i + 1;\n        }\n    }\n    return a;"
    ),
)
case(
    "if_return_zero",
    0,
    main_only("    if 1 {\n        return 0;\n    }\n    return 5;"),
)
case(
    "if_three_deep",
    23,
    main_only(
        "    let a: i64 = 1;\n    let b: i64 = 1;\n    if a == 1 {\n        if b == 1 {\n"
        "            if a + b == 2 {\n                return 23;\n            }\n        }\n    }\n    return 0;"
    ),
)

# ------------------------------------------------------------------ while
case(
    "while_count_five",
    5,
    main_only(
        "    let i: i64 = 0;\n    while i < 5 {\n        i = i + 1;\n    }\n    return i;"
    ),
)
case(
    "while_zero_iterations",
    5,
    main_only(
        "    let i: i64 = 5;\n    while i < 5 {\n        i = i + 1;\n    }\n    return i;"
    ),
)
case(
    "while_sum_five",
    10,
    main_only(
        "    let s: i64 = 0;\n    let i: i64 = 0;\n"
        "    while i < 5 {\n        s = s + i;\n        i = i + 1;\n    }\n    return s;"
    ),
)
case(
    "while_count_ten",
    10,
    main_only(
        "    let i: i64 = 0;\n    while i < 10 {\n        i = i + 1;\n    }\n    return i;"
    ),
)
case(
    "while_product_four",
    24,
    main_only(
        "    let p: i64 = 1;\n    let i: i64 = 1;\n"
        "    while i <= 4 {\n        p = p * i;\n        i = i + 1;\n    }\n    return p;"
    ),
)
case(
    "while_double_until",
    6,
    main_only(
        "    let v: i64 = 1;\n    let c: i64 = 0;\n"
        "    while v < 50 {\n        v = v * 2;\n        c = c + 1;\n    }\n    return c;"
    ),
)
case(
    "while_nested_two",
    6,
    main_only(
        "    let i: i64 = 0;\n    let t: i64 = 0;\n    while i < 3 {\n"
        "        let j: i64 = 0;\n        while j < 2 {\n            t = t + 1;\n            j = j + 1;\n        }\n"
        "        i = i + 1;\n    }\n    return t;"
    ),
)
case(
    "while_with_if",
    5,
    main_only(
        "    let s: i64 = 0;\n    let i: i64 = 0;\n    while i < 10 {\n"
        "        if i < 5 {\n            s = s + 1;\n        }\n        i = i + 1;\n    }\n    return s;"
    ),
)
case(
    "while_with_if_else",
    33,
    main_only(
        "    let s: i64 = 0;\n    let i: i64 = 0;\n    while i < 6 {\n"
        "        if i < 3 {\n            s = s + 1;\n        } else {\n            s = s + 10;\n        }\n"
        "        i = i + 1;\n    }\n    return s;"
    ),
)
case(
    "while_decrement",
    0,
    main_only(
        "    let i: i64 = 10;\n    while i > 0 {\n        i = i - 2;\n    }\n    return i;"
    ),
)
case(
    "while_quadratic_cond",
    8,
    main_only(
        "    let i: i64 = 0;\n    while i * i < 50 {\n        i = i + 1;\n    }\n    return i;"
    ),
)
case(
    "while_multiply_three",
    27,
    main_only(
        "    let p: i64 = 1;\n    let i: i64 = 1;\n"
        "    while i < 4 {\n        p = p * 3;\n        i = i + 1;\n    }\n    return p;"
    ),
)
case(
    "while_struct_field",
    3,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 0, y = 0 };\n"
        "    while p.x < 3 {\n        p.x = p.x + 1;\n    }\n    return p.x + p.y;"
    ),
)
case(
    "while_single_iteration",
    1,
    main_only(
        "    let i: i64 = 0;\n    while i < 1 {\n        i = i + 1;\n    }\n    return i;"
    ),
)
case(
    "while_call_body",
    3,
    "fn bump(a: i64): i64 {\n    return a + 1;\n}\n\n"
    + main_only(
        "    let a: i64 = 0;\n    let i: i64 = 0;\n"
        "    while i < 3 {\n        a = bump(a);\n        i = i + 1;\n    }\n    return a;"
    ),
)
case(
    "while_nested_product",
    8,
    main_only(
        "    let i: i64 = 0;\n    let t: i64 = 0;\n    while i < 4 {\n"
        "        let j: i64 = 0;\n        while j < 2 {\n            t = t + 1;\n            j = j + 1;\n        }\n"
        "        i = i + 1;\n    }\n    return t;"
    ),
)
case(
    "while_sum_odd",
    25,
    main_only(
        "    let s: i64 = 0;\n    let i: i64 = 0;\n    while i < 10 {\n"
        "        if i / 2 * 2 != i {\n            s = s + i;\n        }\n        i = i + 1;\n    }\n    return s;"
    ),
)
case(
    "while_early_return",
    3,
    main_only(
        "    let i: i64 = 0;\n    while i < 10 {\n        if i == 3 {\n            return i;\n        }\n"
        "        i = i + 1;\n    }\n    return 99;"
    ),
)
case(
    "while_two_counters",
    5,
    main_only(
        "    let a: i64 = 0;\n    let b: i64 = 0;\n"
        "    while a < 5 {\n        b = b + 1;\n        a = a + 1;\n    }\n    return b;"
    ),
)
case(
    "while_var_bound",
    5,
    main_only(
        "    let a: i64 = 0;\n    let b: i64 = 5;\n    while a < b {\n        a = a + 1;\n    }\n    return a;"
    ),
)

# -------------------------------------------------------------- functions
case(
    "fn_no_params",
    7,
    "fn seven(): i64 {\n    return 7;\n}\n\n" + main_only("    return seven();"),
)
case(
    "fn_identity",
    9,
    "fn id(a: i64): i64 {\n    return a;\n}\n\n" + main_only("    return id(9);"),
)
case(
    "fn_increment",
    10,
    "fn inc(a: i64): i64 {\n    return a + 1;\n}\n\n" + main_only("    return inc(9);"),
)
case(
    "fn_two_params",
    7,
    "fn add(a: i64, b: i64): i64 {\n    return a + b;\n}\n\n"
    + main_only("    return add(3, 4);"),
)
case(
    "fn_three_params",
    6,
    "fn add3(a: i64, b: i64, c: i64): i64 {\n    return a + b + c;\n}\n\n"
    + main_only("    return add3(1, 2, 3);"),
)
case(
    "fn_four_params",
    10,
    "fn add4(a: i64, b: i64, c: i64, d: i64): i64 {\n    return a + b + c + d;\n}\n\n"
    + main_only("    return add4(1, 2, 3, 4);"),
)
case(
    "fn_five_params",
    15,
    "fn add5(a: i64, b: i64, c: i64, d: i64, e: i64): i64 {\n"
    "    return a + b + c + d + e;\n}\n\n"
    + main_only("    return add5(1, 2, 3, 4, 5);"),
)
case(
    "fn_call_twice",
    3,
    "fn id(a: i64): i64 {\n    return a;\n}\n\n"
    + main_only("    return id(1) + id(2);"),
)
case(
    "fn_call_chain",
    6,
    "fn g(a: i64): i64 {\n    return a + 1;\n}\n\n"
    "fn f(a: i64): i64 {\n    return a * 2;\n}\n\n" + main_only("    return f(g(2));"),
)
case(
    "fn_recursion_countdown",
    5,
    "fn down(n: i64): i64 {\n    if n == 0 {\n        return 0;\n    }\n"
    "    return down(n - 1) + 1;\n}\n\n" + main_only("    return down(5);"),
)
case(
    "fn_factorial",
    120,
    "fn fact(n: i64): i64 {\n    if n == 0 {\n        return 1;\n    }\n"
    "    return n * fact(n - 1);\n}\n\n" + main_only("    return fact(5);"),
)
case(
    "fn_fibonacci",
    55,
    "fn fib(n: i64): i64 {\n    if n < 2 {\n        return n;\n    }\n"
    "    return fib(n - 1) + fib(n - 2);\n}\n\n" + main_only("    return fib(10);"),
)
case(
    "fn_mutual_recursion",
    10,
    "fn is_even(n: i64): i64 {\n    if n == 0 {\n        return 1;\n    }\n"
    "    return is_odd(n - 1);\n}\n\nfn is_odd(n: i64): i64 {\n    if n == 0 {\n        return 0;\n    }\n"
    "    return is_even(n - 1);\n}\n\n"
    + main_only("    return is_even(10) * 10 + is_odd(10);"),
)
case(
    "fn_constant",
    8,
    "fn eight(): i64 {\n    return 8;\n}\n\n" + main_only("    return eight();"),
)
case(
    "fn_let_body",
    6,
    "fn twice(): i64 {\n    let t: i64 = 3;\n    return t * 2;\n}\n\n"
    + main_only("    return twice();"),
)
case(
    "fn_while_body",
    10,
    "fn total(): i64 {\n    let s: i64 = 0;\n    let i: i64 = 0;\n"
    "    while i < 5 {\n        s = s + i;\n        i = i + 1;\n    }\n    return s;\n}\n\n"
    + main_only("    return total();"),
)
case(
    "fn_if_body",
    1,
    "fn sign(a: i64): i64 {\n    if a > 0 {\n        return 1;\n    } else {\n        return 0;\n    }\n}\n\n"
    + main_only("    return sign(3) + sign(0) * 4;"),
)
case(
    "fn_ignore_param",
    5,
    "fn const5(a: i64): i64 {\n    return 5;\n}\n\n"
    + main_only("    return const5(99);"),
)
case(
    "fn_helper_twice_expr",
    13,
    "fn sq(a: i64): i64 {\n    return a * a;\n}\n\n"
    + main_only("    return sq(2) + sq(3);"),
)
case(
    "fn_three_deep",
    9,
    "fn c(a: i64): i64 {\n    return a + 1;\n}\n\nfn b(a: i64): i64 {\n    return c(a) + 1;\n}\n\n"
    "fn a(a: i64): i64 {\n    return b(a) + 1;\n}\n\n" + main_only("    return a(6);"),
)
case(
    "fn_struct_param",
    9,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    "fn getx(p: Point): i64 {\n    return p.x;\n}\n\n"
    + main_only("    let q: Point = Point { x = 9, y = 0 };\n    return getx(q);"),
)
case(
    "fn_struct_param_sum",
    7,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    "fn sum(p: Point): i64 {\n    return p.x + p.y;\n}\n\n"
    + main_only("    let q: Point = Point { x = 3, y = 4 };\n    return sum(q);"),
)
case(
    "fn_struct_by_value",
    1,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    "fn clobber(p: Point): i64 {\n    p.x = 100;\n    return p.x;\n}\n\n"
    + main_only(
        "    let q: Point = Point { x = 1, y = 2 };\n    let t: i64 = clobber(q);\n    return q.x;"
    ),
)
case(
    "fn_multi_chain",
    4,
    "fn f1(a: i64): i64 {\n    return a + 1;\n}\n\nfn f2(a: i64): i64 {\n    return f1(a) + 1;\n}\n\n"
    "fn f3(a: i64): i64 {\n    return f2(a) + 1;\n}\n\n"
    + main_only("    return f3(1);"),
)
case(
    "fn_two_params_mixed",
    9,
    "fn mix(a: i64, b: i64): i64 {\n    return a * 2 + b;\n}\n\n"
    + main_only("    return mix(3, 3);"),
)
case(
    "fn_recursive_sum",
    55,
    "fn sum_to(n: i64): i64 {\n    if n == 0 {\n        return 0;\n    }\n"
    "    return n + sum_to(n - 1);\n}\n\n" + main_only("    return sum_to(10);"),
)
case(
    "fn_power_two",
    32,
    "fn pow2(n: i64): i64 {\n    if n == 0 {\n        return 1;\n    }\n"
    "    return 2 * pow2(n - 1);\n}\n\n" + main_only("    return pow2(5);"),
)
case(
    "fn_double_recursion",
    8,
    "fn tree(n: i64): i64 {\n    if n == 0 {\n        return 1;\n    }\n"
    "    return tree(n - 1) + tree(n - 1);\n}\n\n" + main_only("    return tree(3);"),
)
case(
    "fn_param_reassigned",
    10,
    "fn inc2(a: i64): i64 {\n    a = a + 1;\n    return a;\n}\n\n"
    + main_only("    return inc2(9);"),
)
case(
    "fn_param_unused_local",
    4,
    "fn four(a: i64): i64 {\n    let b: i64 = 4;\n    return b;\n}\n\n"
    + main_only("    return four(1);"),
)
case(
    "fn_returns_comparison",
    1,
    "fn less(a: i64, b: i64): i64 {\n    return a < b;\n}\n\n"
    + main_only("    return less(1, 2);"),
)
case(
    "fn_nested_if_return",
    3,
    "fn pick(a: i64): i64 {\n    if a == 1 {\n        return 1;\n    } else {\n"
    "        if a == 2 {\n            return 2;\n        } else {\n            return 3;\n        }\n    }\n}\n\n"
    + main_only("    return pick(3);"),
)
case(
    "fn_while_return",
    4,
    "fn first_over(n: i64): i64 {\n    let i: i64 = 0;\n    while i < 10 {\n"
    "        if i > n {\n            return i;\n        }\n        i = i + 1;\n    }\n    return 0;\n}\n\n"
    + main_only("    return first_over(3);"),
)
case(
    "fn_call_in_while",
    3,
    "fn bump(a: i64): i64 {\n    return a + 1;\n}\n\n"
    + main_only(
        "    let a: i64 = 0;\n    let i: i64 = 0;\n"
        "    while i < 3 {\n        a = bump(a);\n        i = i + 1;\n    }\n    return a;"
    ),
)
case(
    "fn_return_param_expr",
    12,
    "fn scale(a: i64): i64 {\n    return a * 3 + a;\n}\n\n"
    + main_only("    return scale(3);"),
)

# ------------------------------------------------------------------ structs
case(
    "struct_init_read",
    3,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only("    let p: Point = Point { x = 3, y = 4 };\n    return p.x;"),
)
case(
    "struct_two_fields_sum",
    7,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only("    let p: Point = Point { x = 3, y = 4 };\n    return p.x + p.y;"),
)
case(
    "struct_field_write",
    9,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 1, y = 2 };\n    p.x = 9;\n    return p.x;"
    ),
)
case(
    "struct_write_then_read",
    10,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 1, y = 2 };\n    p.x = 8;\n    return p.x + p.y;"
    ),
)
case(
    "struct_field_arithmetic",
    8,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 2, y = 3 };\n    return p.x + p.y * 2;"
    ),
)
case(
    "struct_three_fields",
    6,
    "struct Triple {\n    a: i64,\n    b: i64,\n    c: i64\n}\n\n"
    + main_only(
        "    let t: Triple = Triple { a = 1, b = 2, c = 3 };\n    return t.a + t.b + t.c;"
    ),
)
case(
    "struct_four_fields",
    10,
    "struct Quad {\n    a: i64,\n    b: i64,\n    c: i64,\n    d: i64\n}\n\n"
    + main_only(
        "    let q: Quad = Quad { a = 1, b = 2, c = 3, d = 4 };\n    return q.a + q.b + q.c + q.d;"
    ),
)
case(
    "struct_five_fields",
    15,
    "struct Five {\n    a: i64,\n    b: i64,\n    c: i64,\n    d: i64,\n    e: i64\n}\n\n"
    + main_only(
        "    let f: Five = Five { a = 1, b = 2, c = 3, d = 4, e = 5 };\n    return f.a + f.b + f.c + f.d + f.e;"
    ),
)
case(
    "struct_as_param",
    9,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    "fn take(p: Point): i64 {\n    return p.x;\n}\n\n"
    + main_only("    let q: Point = Point { x = 9, y = 0 };\n    return take(q);"),
)
case(
    "struct_param_both_fields",
    7,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    "fn take(p: Point): i64 {\n    return p.x + p.y;\n}\n\n"
    + main_only("    let q: Point = Point { x = 3, y = 4 };\n    return take(q);"),
)
case(
    "struct_two_types",
    3,
    "struct A {\n    x: i64\n}\n\nstruct B {\n    y: i64\n}\n\n"
    + main_only(
        "    let a: A = A { x = 1 };\n    let b: B = B { y = 2 };\n    return a.x + b.y;"
    ),
)
case(
    "struct_field_as_cond",
    5,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 5, y = 0 };\n    if p.x == 5 {\n        return 5;\n    }\n    return 0;"
    ),
)
case(
    "struct_field_increment_loop",
    6,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 0, y = 0 };\n    let i: i64 = 0;\n"
        "    while i < 4 {\n        p.y = p.y + i;\n        i = i + 1;\n    }\n    return p.y;"
    ),
)
case(
    "struct_reassign",
    10,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 1, y = 1 };\n    p = Point { x = 5, y = 5 };\n    return p.x + p.y;"
    ),
)
case(
    "struct_field_assign_expr",
    8,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 2, y = 0 };\n    p.y = p.x * 3;\n    return p.x + p.y;"
    ),
)
case(
    "struct_field_compare",
    1,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 4, y = 0 };\n    if p.x == 4 {\n        return 1;\n    } else {\n        return 0;\n    }"
    ),
)
case(
    "struct_inside_if",
    5,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 0, y = 0 };\n    if 1 {\n        p.x = 5;\n    }\n    return p.x;"
    ),
)
case(
    "struct_field_as_call_arg",
    5,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    "fn inc(a: i64): i64 {\n    return a + 1;\n}\n\n"
    + main_only("    let p: Point = Point { x = 4, y = 0 };\n    return inc(p.x);"),
)
case(
    "struct_init_from_call",
    6,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    "fn five(): i64 {\n    return 5;\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = five(), y = 1 };\n    return p.x + p.y;"
    ),
)
case(
    "struct_init_from_vars",
    7,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let a: i64 = 3;\n    let b: i64 = 4;\n"
        "    let p: Point = Point { x = a, y = b };\n    return p.x + p.y;"
    ),
)
case(
    "struct_init_expressions",
    11,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 3 + 1, y = 4 + 3 };\n    return p.x + p.y;"
    ),
)
case(
    "struct_two_independent",
    21,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 1, y = 2 };\n    let q: Point = Point { x = 10, y = 20 };\n"
        "    return p.x + q.y;"
    ),
)
case(
    "struct_loop_sum_field",
    6,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 0, y = 0 };\n    let i: i64 = 0;\n"
        "    while i < 4 {\n        p.x = p.x + i;\n        i = i + 1;\n    }\n    return p.x;"
    ),
)
case(
    "struct_passthrough",
    7,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    "fn pass(p: Point): i64 {\n    return p.y;\n}\n\n"
    + main_only("    let q: Point = Point { x = 1, y = 7 };\n    return pass(q);"),
)
case(
    "struct_read_twice",
    8,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only("    let p: Point = Point { x = 4, y = 0 };\n    return p.x + p.x;"),
)
case(
    "struct_init_reversed_order",
    7,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only("    let p: Point = Point { y = 4, x = 3 };\n    return p.x + p.y;"),
)
case(
    "struct_same_field_names",
    5,
    "struct A {\n    x: i64\n}\n\nstruct B {\n    x: i64\n}\n\n"
    + main_only(
        "    let a: A = A { x = 2 };\n    let b: B = B { x = 3 };\n    return a.x + b.x;"
    ),
)
case(
    "struct_compare_two",
    1,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 3, y = 0 };\n    let q: Point = Point { x = 3, y = 9 };\n"
        "    if p.x == q.x {\n        return 1;\n    } else {\n        return 0;\n    }"
    ),
)

# -------------------------------------------------------------- integration
case(
    "fib_iterative",
    55,
    main_only(
        "    let a: i64 = 0;\n    let b: i64 = 1;\n    let i: i64 = 0;\n    while i < 10 {\n"
        "        let t: i64 = a + b;\n        a = b;\n        b = t;\n        i = i + 1;\n    }\n    return a;"
    ),
)
case(
    "gcd_subtraction",
    6,
    main_only(
        "    let a: i64 = 48;\n    let b: i64 = 18;\n    while a != b {\n"
        "        if a > b {\n            a = a - b;\n        } else {\n            b = b - a;\n        }\n    }\n    return a;"
    ),
)
case(
    "sum_of_squares",
    30,
    main_only(
        "    let s: i64 = 0;\n    let i: i64 = 1;\n    while i <= 4 {\n        s = s + i * i;\n        i = i + 1;\n    }\n    return s;"
    ),
)
case(
    "max_of_two",
    9,
    main_only(
        "    let a: i64 = 4;\n    let b: i64 = 9;\n    if a > b {\n        return a;\n    } else {\n        return b;\n    }"
    ),
)
case(
    "abs_of_negative",
    7,
    main_only(
        "    let d: i64 = 3 - 10;\n    if d < 0 {\n        return 0 - d;\n    }\n    return d;"
    ),
)
case(
    "min_of_three",
    2,
    main_only(
        "    let a: i64 = 7;\n    let b: i64 = 2;\n    let c: i64 = 5;\n    let m: i64 = a;\n"
        "    if b < m {\n        m = b;\n    }\n    if c < m {\n        m = c;\n    }\n    return m;"
    ),
)
case(
    "count_digits",
    5,
    main_only(
        "    let n: i64 = 12345;\n    let c: i64 = 0;\n    while n > 0 {\n        n = n / 10;\n"
        "        c = c + 1;\n    }\n    return c;"
    ),
)
case(
    "power_loop",
    32,
    main_only(
        "    let r: i64 = 1;\n    let i: i64 = 0;\n    while i < 5 {\n        r = r * 2;\n        i = i + 1;\n    }\n    return r;"
    ),
)
case(
    "triangle_nested",
    15,
    main_only(
        "    let t: i64 = 0;\n    let i: i64 = 0;\n    while i < 5 {\n        let j: i64 = 0;\n"
        "        while j <= i {\n            t = t + 1;\n            j = j + 1;\n        }\n        i = i + 1;\n    }\n    return t;"
    ),
)
case(
    "sum_digits",
    10,
    main_only(
        "    let n: i64 = 1234;\n    let s: i64 = 0;\n    while n > 0 {\n"
        "        s = s + (n - n / 10 * 10);\n        n = n / 10;\n    }\n    return s;"
    ),
)
case(
    "struct_loop_fn",
    9,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    "fn sum(p: Point): i64 {\n    return p.x + p.y;\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 0, y = 0 };\n    let i: i64 = 0;\n"
        "    while i < 3 {\n        p.x = p.x + 1;\n        p.y = p.y + 2;\n        i = i + 1;\n    }\n    return sum(p);"
    ),
)
case(
    "recursion_and_arith",
    20,
    "fn r(n: i64): i64 {\n    if n == 0 {\n        return 0;\n    }\n"
    "    return n * 2 + r(n - 1);\n}\n\n" + main_only("    return r(4);"),
)
case(
    "while_fn_struct",
    3,
    "struct Point {\n    x: i64,\n    y: i64\n}\n\n"
    "fn bump(a: i64): i64 {\n    return a + 1;\n}\n\n"
    + main_only(
        "    let p: Point = Point { x = 0, y = 0 };\n    let i: i64 = 0;\n"
        "    while i < 3 {\n        p.x = bump(p.x);\n        i = i + 1;\n    }\n    return p.x;"
    ),
)
case(
    "nested_call_args",
    6,
    "fn add(a: i64, b: i64): i64 {\n    return a + b;\n}\n\n"
    + main_only("    return add(add(1, 2), 3);"),
)
case(
    "let_from_call",
    9,
    "fn nine(): i64 {\n    return 9;\n}\n\n"
    + main_only("    let a: i64 = nine();\n    return a;"),
)

# ----------------------------------------------------------- block scoping
case(
    "scope_shadow_if",
    1,
    main_only(
        "    let x: i64 = 1;\n    if 1 {\n        let x: i64 = 9;\n    }\n    return x;"
    ),
)
case(
    "scope_shadow_while",
    1,
    main_only(
        "    let x: i64 = 1;\n    let i: i64 = 0;\n"
        "    while i < 3 {\n        let x: i64 = 9;\n        i = i + 1;\n    }\n    return x;"
    ),
)
case(
    "scope_nested_shadow",
    1,
    main_only(
        "    let x: i64 = 1;\n    if 1 {\n        let x: i64 = 2;\n"
        "        if 1 {\n            let x: i64 = 3;\n        }\n    }\n    return x;"
    ),
)
case(
    "scope_inner_visible",
    5,
    main_only(
        "    if 1 {\n        let y: i64 = 5;\n        if 1 {\n            return y;\n        }\n    }\n    return 0;"
    ),
)
case(
    "scope_loop_local",
    6,
    main_only(
        "    let s: i64 = 0;\n    let i: i64 = 0;\n"
        "    while i < 3 {\n        let t: i64 = i * 2;\n        s = s + t;\n        i = i + 1;\n    }\n    return s;"
    ),
)

# ------------------------------------------------------- rejection cases
case(
    "err_scope_leak",
    "error",
    main_only("    if 1 {\n        let y: i64 = 5;\n    }\n    return y;"),
)
case("err_missing_semicolon", "error", main_only("    return 42"))
case("err_unknown_character", "error", main_only("    return 42 @ 1;"))
case("err_missing_close_brace", "error", "fn main(): i64 {\n    return 0;\n")
case(
    "err_missing_return_type",
    "error",
    "fn f() {\n    return 0;\n}\n\n" + main_only("    return 0;"),
)
case("err_let_without_type", "error", main_only("    let x = 1;\n    return x;"))
case("err_if_without_brace", "error", main_only("    if 1 return 1;\n    return 0;"))
case(
    "err_struct_field_without_colon",
    "error",
    "struct S {\n    x i64\n}\n\n" + main_only("    return 0;"),
)
case("err_unbalanced_paren", "error", main_only("    return (1 + 2;"))
case("err_assign_to_literal", "error", main_only("    1 = 2;"))
case("err_unterminated_struct", "error", "struct S {\n    x: i64\n")

# ------------------------------------------------------ type-checking cases
case(
    "err_let_type_mismatch",
    "error",
    "struct P {\n    x: i64\n}\n\n"
    + main_only("    let p: P = P { x = 3 };\n    let n: i64 = p;\n    return n;"),
)
case(
    "err_assign_type_mismatch",
    "error",
    "struct P {\n    x: i64\n}\n\n"
    + main_only(
        "    let p: P = P { x = 3 };\n    let a: i64 = 1;\n    a = p;\n    return a;"
    ),
)
case("err_unknown_type_name", "error", main_only("    let x: Foo = 1;\n    return x;"))
case(
    "err_return_type_mismatch",
    "error",
    "struct P {\n    x: i64\n}\n\n"
    "fn f(p: P): i64 {\n    return p;\n}\n\n"
    + main_only("    let q: P = P { x = 1 };\n    return f(q);"),
)
case(
    "err_cond_struct",
    "error",
    "struct P {\n    x: i64\n}\n\n"
    + main_only(
        "    let p: P = P { x = 1 };\n    if p {\n        return 1;\n    }\n    return 0;"
    ),
)
case(
    "err_call_arg_type",
    "error",
    "struct P {\n    x: i64\n}\n\n"
    "fn f(a: i64): i64 {\n    return a;\n}\n\n"
    + main_only("    let p: P = P { x = 1 };\n    return f(p);"),
)
case(
    "err_struct_missing_field",
    "error",
    "struct P {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only("    let p: P = P { x = 1 };\n    return p.x;"),
)
case(
    "err_struct_unknown_field",
    "error",
    "struct P {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only("    let p: P = P { x = 1, y = 2, z = 3 };\n    return p.x;"),
)
case(
    "err_struct_dup_field",
    "error",
    "struct P {\n    x: i64,\n    y: i64\n}\n\n"
    + main_only("    let p: P = P { x = 1, x = 2, y = 3 };\n    return p.x;"),
)
case(
    "err_struct_return_unsupported",
    "error",
    "struct P {\n    x: i64\n}\n\n"
    "fn f(): P {\n    let p: P = P { x = 1 };\n    return p;\n}\n\n"
    + main_only("    return 0;"),
)
case(
    "err_binop_struct_operand",
    "error",
    "struct P {\n    x: i64\n}\n\n"
    + main_only("    let p: P = P { x = 1 };\n    return p + 1;"),
)
case("err_div_by_zero_literal", "error", main_only("    return 7 / 0;"))
case("err_undefined_function", "error", main_only("    return missing(1);"))
case(
    "err_param_count",
    "error",
    "fn f(a: i64): i64 {\n    return a;\n}\n\n" + main_only("    return f(1, 2);"),
)
case("err_no_main", "error", "fn helper(): i64 {\n    return 1;\n}\n")

# ------------------------------------------------------------- nested structs
case(
    "nested_struct_init",
    7,
    "struct A {\n    x: i64\n}\n\nstruct B {\n    a: A,\n    n: i64\n}\n\n"
    + main_only(
        "    let b: B = B { a = A { x = 3 }, n = 4 };\n    return b.a.x + b.n;"
    ),
)
case(
    "nested_struct_field_assign",
    13,
    "struct A {\n    x: i64\n}\n\nstruct B {\n    a: A,\n    n: i64\n}\n\n"
    + main_only(
        "    let b: B = B { a = A { x = 3 }, n = 4 };\n    b.a = A { x = 9 };\n    return b.a.x + b.n;"
    ),
)


def main() -> None:
    if len(CASES) != 223:
        raise SystemExit(f"expected 223 cases, got {len(CASES)}")
    CASES_DIR.mkdir(parents=True, exist_ok=True)
    for old in CASES_DIR.glob("*.poly"):
        old.unlink()
    for name, expect, src in CASES:
        head = f"// expect: {expect}\n"
        (CASES_DIR / f"{name}.poly").write_text(head + src, encoding="utf-8")
    print(f"wrote {len(CASES)} cases to {CASES_DIR}")


if __name__ == "__main__":
    main()
