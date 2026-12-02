from __future__ import annotations

from backends.c99.codegen import C99UnsupportedError, _c_string_literal
from backends.c99.codegen import emit as emit_c99
from backends.wasm.aggregates import lower_wasm_aggregates
from backends.wasm.codegen import WasmCodegen, WasmUnsupportedError
from backends.wasm.framework import (
    AbiField,
    AbiSpec,
    wasm_layout_linear_memory_and_stack,
    wasm_marshal_adt_and_result_abi,
    wasm_unmarshal_adt_and_result_abi,
)
from compiler.core.ast_nodes import (
    Assign,
    Binary,
    Block,
    Call,
    ExprStmt,
    Field,
    FnDecl,
    FnParam,
    Ident,
    IfExpr,
    LetStmt,
    LitInt,
    LitStr,
    Paren,
    PatIdent,
    Program,
    Return,
    StructDecl,
    StructLiteral,
    TypeName,
)


def test_bug_63_c99_owned_string_reassign_leak() -> None:
    let_s = LetStmt(
        pattern=PatIdent(name="s", mutable=True, line=2, col=9),
        ty=TypeName(name="String", line=2, col=16),
        value=Binary(
            op="+",
            left=Ident(name="a", line=2, col=25),
            right=Ident(name="b", line=2, col=29),
            line=2,
            col=25,
        ),
        mutable=True,
        line=2,
        col=5,
    )
    assign_s = ExprStmt(
        expr=Assign(
            target=Ident(name="s", line=3, col=5),
            value=LitStr(value="lit", line=3, col=9),
            line=3,
            col=5,
        ),
        line=3,
        col=5,
    )
    fn = FnDecl(
        name="leak_str",
        params=[
            FnParam(
                pattern=PatIdent(name="a", line=1, col=13),
                ty=TypeName(name="String", line=1, col=16),
                line=1,
                col=13,
            ),
            FnParam(
                pattern=PatIdent(name="b", line=1, col=24),
                ty=TypeName(name="String", line=1, col=27),
                line=1,
                col=24,
            ),
        ],
        ret=None,
        body=Block(stmts=[let_s, assign_s], tail=None, line=1, col=35),
        line=1,
        col=1,
    )
    try:
        c_src = emit_c99(Program(line=1, col=1, items=[fn]))
        if 'v1_s = "lit";' in c_src:
            print(
                '[BUG CONFIRMED] BUG-63 (C99 owned string reassign): Emitted `v1_s = "lit";` without dropping old buffer!'
            )
        else:
            print("[CAUGHT / OK] BUG-63")
    except C99UnsupportedError as e:
        print(f"[CAUGHT / OK] BUG-63 refused: {e}")


def test_bug_64_c99_paren_return_use_after_free() -> None:
    let_s = LetStmt(
        pattern=PatIdent(name="s", line=2, col=9),
        ty=TypeName(name="String", line=2, col=12),
        value=Binary(
            op="+",
            left=Ident(name="a", line=2, col=21),
            right=Ident(name="b", line=2, col=25),
            line=2,
            col=21,
        ),
        line=2,
        col=5,
    )
    ret_stmt = ExprStmt(
        expr=Return(
            value=Paren(inner=Ident(name="s", line=3, col=13), line=3, col=12),
            line=3,
            col=5,
        ),
        line=3,
        col=5,
    )
    fn = FnDecl(
        name="ret_paren",
        params=[
            FnParam(
                pattern=PatIdent(name="a", line=1, col=14),
                ty=TypeName(name="String", line=1, col=17),
                line=1,
                col=14,
            ),
            FnParam(
                pattern=PatIdent(name="b", line=1, col=25),
                ty=TypeName(name="String", line=1, col=28),
                line=1,
                col=25,
            ),
        ],
        ret=TypeName(name="String", line=1, col=39),
        body=Block(stmts=[let_s, ret_stmt], tail=None, line=1, col=46),
        line=1,
        col=1,
    )
    c_src = emit_c99(Program(line=1, col=1, items=[fn]))
    if "__poly_drop_owned_String(&v1_s);" in c_src:
        print(
            "[BUG CONFIRMED] BUG-64 (C99 paren return UAF): Freed `v1_s` right before returning `v2_ret`!"
        )
    else:
        print("[CAUGHT / OK] BUG-64")


def test_bug_65_c99_nested_return_concat_signature() -> None:
    if_stmt = ExprStmt(
        expr=IfExpr(
            cond=Ident(name="flag", line=2, col=8),
            then_block=Block(
                stmts=[
                    ExprStmt(
                        expr=Return(
                            value=Binary(
                                op="+",
                                left=Ident(name="a", line=2, col=22),
                                right=Ident(name="b", line=2, col=26),
                                line=2,
                                col=22,
                            ),
                            line=2,
                            col=15,
                        ),
                        line=2,
                        col=15,
                    )
                ],
                tail=None,
                line=2,
                col=13,
            ),
            else_branch=None,
            line=2,
            col=5,
        ),
        line=2,
        col=5,
    )
    fn = FnDecl(
        name="nested_concat",
        params=[
            FnParam(
                pattern=PatIdent(name="flag", line=1, col=18),
                ty=TypeName(name="bool", line=1, col=24),
                line=1,
                col=18,
            ),
            FnParam(
                pattern=PatIdent(name="a", line=1, col=30),
                ty=TypeName(name="String", line=1, col=33),
                line=1,
                col=30,
            ),
            FnParam(
                pattern=PatIdent(name="b", line=1, col=41),
                ty=TypeName(name="String", line=1, col=44),
                line=1,
                col=41,
            ),
        ],
        ret=TypeName(name="String", line=1, col=55),
        body=Block(
            stmts=[if_stmt],
            tail=LitStr(value="fallback", line=3, col=5),
            line=1,
            col=62,
        ),
        line=1,
        col=1,
    )
    try:
        c_src = emit_c99(Program(line=1, col=1, items=[fn]))
        if "const char * pg_nested_concat" in c_src:
            print(
                "[BUG CONFIRMED] BUG-65 (C99 nested return concat): Emitted `const char *` instead of `char *`!"
            )
        else:
            print("[CAUGHT / OK] BUG-65")
    except C99UnsupportedError as e:
        print(
            f"[BUG CONFIRMED] BUG-65 (C99 nested return concat): Falsely refused valid concat return ({e})!"
        )


def test_bug_66_c99_trigraph_not_escaped() -> None:
    lit = _c_string_literal("what??!")
    if "??!" in lit:
        print(
            f"[BUG CONFIRMED] BUG-66 (C99 trigraph): Unescaped trigraph sequence in {lit}!"
        )
    else:
        print(f"[CAUGHT / OK] BUG-66: {lit}")


def test_bug_69_wasm_disjoint_block_locals() -> None:
    if_expr = IfExpr(
        cond=Ident(name="cond", line=2, col=8),
        then_block=Block(
            stmts=[
                LetStmt(
                    pattern=PatIdent(name="x", line=2, col=19),
                    ty=None,
                    value=LitInt(value=1, raw="1", line=2, col=23),
                    line=2,
                    col=15,
                )
            ],
            tail=None,
            line=2,
            col=13,
        ),
        else_branch=Block(
            stmts=[
                LetStmt(
                    pattern=PatIdent(name="x", line=2, col=38),
                    ty=None,
                    value=LitInt(value=2, raw="2", line=2, col=42),
                    line=2,
                    col=34,
                )
            ],
            tail=None,
            line=2,
            col=32,
        ),
        line=2,
        col=5,
    )
    fn = FnDecl(
        name="branch_locals",
        params=[
            FnParam(
                pattern=PatIdent(name="cond", line=1, col=18),
                ty=TypeName(name="bool", line=1, col=24),
                line=1,
                col=18,
            )
        ],
        ret=None,
        body=Block(
            stmts=[ExprStmt(expr=if_expr, line=2, col=5)], tail=None, line=1, col=30
        ),
        line=1,
        col=1,
    )
    try:
        WasmCodegen().generate(Program(line=1, col=1, items=[fn]))
        print("[CAUGHT / OK] BUG-69")
    except WasmUnsupportedError as e:
        print(
            f"[BUG CONFIRMED] BUG-69 (WASM disjoint block locals): Rejected same-named local in disjoint branches ({e})!"
        )


def test_bug_70_wasm_skips_move_check() -> None:
    fn = FnDecl(
        name="uam_wasm",
        params=[],
        ret=None,
        body=Block(
            stmts=[
                LetStmt(
                    pattern=PatIdent(name="s", line=2, col=9),
                    ty=None,
                    value=LitStr(value="hi", line=2, col=13),
                    line=2,
                    col=5,
                ),
                LetStmt(
                    pattern=PatIdent(name="s2", line=3, col=9),
                    ty=None,
                    value=Ident(name="s", line=3, col=14),
                    line=3,
                    col=5,
                ),
                ExprStmt(
                    expr=Call(
                        func=Ident(name="println", line=4, col=5),
                        args=[Ident(name="s", line=4, col=13)],
                        line=4,
                        col=5,
                    ),
                    line=4,
                    col=5,
                ),
            ],
            tail=None,
            line=1,
            col=15,
        ),
        line=1,
        col=1,
    )
    try:
        WasmCodegen().generate(Program(line=1, col=1, items=[fn]))
        print(
            "[BUG CONFIRMED] BUG-70 (WASM skips check_moves): Falsely generated WAT for use-after-move program!"
        )
    except Exception as e:
        print(f"[CAUGHT / OK] BUG-70: {e}")


def test_bug_71_wasm_aggregates_flat_env_shadowing() -> None:
    s_decl = StructDecl(
        name="Pair",
        fields=[("a", TypeName(name="i64", line=1, col=15), True)],
        line=1,
        col=1,
    )
    let_outer = LetStmt(
        pattern=PatIdent(name="p", line=2, col=9),
        ty=None,
        value=StructLiteral(
            path="Pair",
            fields=[("a", LitInt(value=10, raw="10", line=2, col=23))],
            line=2,
            col=13,
        ),
        line=2,
        col=5,
    )
    let_inner = LetStmt(
        pattern=PatIdent(name="p", line=3, col=19),
        ty=None,
        value=StructLiteral(
            path="Pair",
            fields=[("a", LitInt(value=99, raw="99", line=3, col=33))],
            line=3,
            col=23,
        ),
        line=3,
        col=15,
    )
    if_expr = IfExpr(
        cond=Ident(name="cond", line=3, col=8),
        then_block=Block(stmts=[let_inner], tail=None, line=3, col=13),
        else_branch=None,
        line=3,
        col=5,
    )
    fn = FnDecl(
        name="shadow_struct",
        params=[
            FnParam(
                pattern=PatIdent(name="cond", line=1, col=18),
                ty=TypeName(name="bool", line=1, col=24),
                line=1,
                col=18,
            )
        ],
        ret=TypeName(name="i64", line=1, col=33),
        body=Block(
            stmts=[let_outer, ExprStmt(expr=if_expr, line=3, col=5)],
            tail=Field(
                receiver=Ident(name="p", line=4, col=5), name="a", line=4, col=5
            ),
            line=1,
            col=37,
        ),
        line=1,
        col=1,
    )
    lowered = lower_wasm_aggregates(Program(line=1, col=1, items=[s_decl, fn]))
    lowered_fn = lowered.items[0]
    assert isinstance(lowered_fn, FnDecl) and lowered_fn.body is not None
    tail_node = lowered_fn.body.tail
    if isinstance(tail_node, LitInt) and tail_node.value == 99:
        print(
            "[BUG CONFIRMED] BUG-71 (WASM aggregates flat env): Inner `let p` overwrote outer `p.a` (got 99, expected 10)!"
        )
    else:
        print(f"[CAUGHT / OK] BUG-71: tail={tail_node}")


def test_bug_75_wasm_abi_struct_decode_after_str() -> None:
    fields = (AbiField("label", "str"), AbiField("count", "i64"))
    spec = AbiSpec(kind="struct", fields=fields, name="Record")
    layout = wasm_layout_linear_memory_and_stack(fields)
    blob = wasm_marshal_adt_and_result_abi(
        {"label": "hello world!", "count": 999}, spec=spec, layout=layout
    )
    try:
        decoded = wasm_unmarshal_adt_and_result_abi(blob, spec=spec, layout=layout)
        if decoded["count"] != 999:
            print(
                f"[BUG CONFIRMED] BUG-75 (WASM ABI struct decode): Field `count` after `str` corrupted (got {decoded['count']}, expected 999)!"
            )
        else:
            print("[CAUGHT / OK] BUG-75")
    except Exception as e:
        print(
            f"[BUG CONFIRMED] BUG-75 (WASM ABI struct decode): Crashed decoding `count` after `str` ({e})!"
        )


if __name__ == "__main__":
    print("=== Auditing backends/c99/ & backends/wasm/ (BUG-63 to BUG-75) ===")
    test_bug_63_c99_owned_string_reassign_leak()
    test_bug_64_c99_paren_return_use_after_free()
    test_bug_65_c99_nested_return_concat_signature()
    test_bug_66_c99_trigraph_not_escaped()
    test_bug_69_wasm_disjoint_block_locals()
    test_bug_70_wasm_skips_move_check()
    test_bug_71_wasm_aggregates_flat_env_shadowing()
    test_bug_75_wasm_abi_struct_decode_after_str()
