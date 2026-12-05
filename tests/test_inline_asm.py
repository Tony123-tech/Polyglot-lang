"""`asm!`: one template, three host assemblers (SPEC 8.23.18, #95).

The contract lives in `compiler/core/asm_spec.py`: AT&T syntax, `{k}`
placeholders numbered outputs-first, outputs read-write, and only `cc` and
`memory` as clobbers. The tests check that the three backends which keep a
host CPU honour the same sentence, and that the two which do not refuse it
by name rather than lowering it into something else.
"""

from __future__ import annotations

import shutil

import pytest

from backends.c99 import compile_c99, emit
from backends.python.translator import TranslateError, compile_rust
from compiler.core.asm_spec import AsmError, parse_asm
from compiler.core.lexer import lex
from compiler.core.parser import parse

ASM = """\
fn moved() -> i64 {
    let mut x: i64 = 0;
    let y: i64 = 5;
    asm!("mov {1}, {0}", [x], [y], []);
    x
}

fn added() -> i64 {
    let mut z: i64 = 1;
    let w: i64 = 2;
    asm!("add {1}, {0}", [z], [w], ["cc"]);
    z
}

fn main() -> i64 {
    moved()
}
"""


def _asm_expr(template: str, outs: str = "[]", ins: str = "[y]", clobbers: str = "[]"):
    """The `asm!` call inside a function whose only other statement is `0`."""
    source = (
        f'fn f(y: i64) -> i64 {{ asm!("{template}", {outs}, {ins}, {clobbers}); 0 }}'
    )
    return parse(lex(source)).items[0].body.stmts[0].expr


# ---- the shared contract ---------------------------------------------------


def test_a_named_register_is_not_a_legal_clobber() -> None:
    """A named register would break the choice the compiler made for its operands."""
    with pytest.raises(AsmError) as excinfo:
        parse_asm(_asm_expr("nop", clobbers='["rax"]'))
    assert "cc" in str(excinfo.value) and "memory" in str(excinfo.value)


def test_an_operand_index_past_the_list_is_refused() -> None:
    with pytest.raises(AsmError) as excinfo:
        parse_asm(_asm_expr("mov {2}, {0}", outs="[y]", ins="[y]"))
    assert "{2}" in str(excinfo.value)


def test_all_four_parts_are_required() -> None:
    source = 'fn f(y: i64) -> i64 { asm!("nop", [], [y]); 0 }'
    with pytest.raises(AsmError) as excinfo:
        parse_asm(parse(lex(source)).items[0].body.stmts[0].expr)
    assert "four parts" in str(excinfo.value)


def test_an_output_must_be_a_name() -> None:
    with pytest.raises(AsmError) as excinfo:
        parse_asm(_asm_expr("nop", outs="[1 + 2]", ins="[]"))
    assert "bound variable" in str(excinfo.value)


def test_more_than_eight_operands_is_refused() -> None:
    nine = "[y, y, y, y, y, y, y, y, y]"
    with pytest.raises(AsmError) as excinfo:
        parse_asm(_asm_expr("nop", ins=nine))
    assert "at most 8" in str(excinfo.value)


# ---- the three backends that run the template ------------------------------


def test_c99_speaks_gcc_asm() -> None:
    """gcc numbers operands with `%`, and keeps clobbers in a third section."""
    source = emit(parse(lex(ASM)))
    assert '__asm__ volatile ("mov %1, %0" : "+r"(v1_x) : "r"(v2_y));' in source
    assert '__asm__ volatile ("add %1, %0" : "+r"(v1_z) : "r"(v2_w) : "cc");' in source


def test_c99_runs_the_template() -> None:
    namespace = compile_c99(parse(lex(ASM)))
    assert namespace["moved"]() == 5
    assert namespace["added"]() == 3


def test_native_runs_the_template(native_backend) -> None:
    namespace = native_backend.compile(parse(lex(ASM)))
    assert namespace["moved"]() == 5
    assert namespace["added"]() == 3


def test_zig_speaks_its_own_asm_syntax() -> None:
    """Zig names operands and spells clobbers as a struct of flags."""
    from zig.backend import ZigCodegen

    source = ZigCodegen("t").generate(parse(lex(ASM)))
    assert 'asm volatile ("mov %[i1], %[o0]" : [o0] "+r" (x) : [i1] "r" (y));' in source
    assert ": .{ .cc = true }" in source


def test_zig_runs_the_template() -> None:
    zig = pytest.importorskip("zig")
    if shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    namespace = zig.compile_zig(parse(lex(ASM)))
    assert namespace["moved"]() == 5
    assert namespace["added"]() == 3


# ---- the two backends that refuse it ---------------------------------------


def test_python_says_why_it_cannot_run_a_template() -> None:
    with pytest.raises(TranslateError) as excinfo:
        compile_rust(parse(lex(ASM)))
    message = str(excinfo.value)
    assert "needs a register file" in message
    assert "E003" in message


def test_wasm_says_why_it_cannot_run_a_template() -> None:
    from backends import get_backend

    with pytest.raises(Exception) as excinfo:
        get_backend("wasm", trusted=True).compile(parse(lex(ASM)))
    assert "needs a host CPU" in str(excinfo.value)
