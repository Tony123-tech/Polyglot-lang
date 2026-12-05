"""`asm!`: one template, three host assemblers (SPEC 8.23.18, #95).

The contract lives in `compiler/core/asm_spec.py`: AT&T syntax, `{k}`
placeholders numbered outputs-first, outputs read-write, and only `cc` and
`memory` as clobbers. The tests check that the three backends which keep a
host CPU honour the same sentence, and that the two which do not refuse it
by name rather than lowering it into something else.
"""

from __future__ import annotations

import platform
import shutil

import pytest

from backends.c99 import C99UnsupportedError, compile_c99, emit
from backends.python.translator import TranslateError, compile_rust
from compiler.core import asm_spec
from compiler.core.asm_spec import AsmError, parse_asm
from compiler.core.lexer import lex
from compiler.core.parser import parse

#: The template below is x86-64 AT&T, so only an x86-64 host can assemble it.
AT_AND_T = platform.machine().lower() in asm_spec.X86_64_MACHINES


@pytest.fixture
def x86_64_host(monkeypatch):
    """Pin the host for tests that only read the text a backend emits.

    Code generation is a pure function of the program and the target, so naming
    the target makes these tests say the same thing on a laptop and on a runner.
    """
    monkeypatch.setattr(asm_spec.platform, "machine", lambda: "x86_64")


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


def test_c99_speaks_gcc_asm(x86_64_host) -> None:
    """gcc numbers operands with `%`, and keeps clobbers in a third section."""
    source = emit(parse(lex(ASM)))
    assert '__asm__ volatile ("mov %1, %0" : "+r"(v1_x) : "r"(v2_y));' in source
    assert '__asm__ volatile ("add %1, %0" : "+r"(v1_z) : "r"(v2_w) : "cc");' in source


def test_c99_runs_the_template() -> None:
    """Where the host can assemble AT&T the template runs; elsewhere it says so."""
    if not AT_AND_T:
        with pytest.raises(C99UnsupportedError, match="x86-64 AT&T syntax"):
            compile_c99(parse(lex(ASM)))
        return
    namespace = compile_c99(parse(lex(ASM)))
    assert namespace["moved"]() == 5
    assert namespace["added"]() == 3


def test_native_runs_the_template(native_backend) -> None:
    if not AT_AND_T:
        with pytest.raises(TranslateError, match="x86-64 AT&T syntax"):
            native_backend.compile(parse(lex(ASM)))
        return
    namespace = native_backend.compile(parse(lex(ASM)))
    assert namespace["moved"]() == 5
    assert namespace["added"]() == 3


def test_zig_speaks_its_own_asm_syntax(x86_64_host) -> None:
    """Zig names operands and spells clobbers as a struct of flags."""
    from zig.backend import ZigCodegen

    source = ZigCodegen("t").generate(parse(lex(ASM)))
    assert 'asm volatile ("mov %[i1], %[o0]" : [o0] "+r" (x) : [i1] "r" (y));' in source
    assert ": .{ .cc = true }" in source


def test_zig_runs_the_template() -> None:
    zig = pytest.importorskip("zig")
    if shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    if not AT_AND_T:
        with pytest.raises(Exception, match="x86-64 AT&T syntax"):
            zig.compile_zig(parse(lex(ASM)))
        return
    namespace = zig.compile_zig(parse(lex(ASM)))
    assert namespace["moved"]() == 5
    assert namespace["added"]() == 3


def test_a_host_without_at_and_t_refuses_the_template(monkeypatch) -> None:
    """One sentence, three backends: an arm64 host cannot assemble the text.

    The template is the caller's, so there is nothing to translate into the
    host dialect. Refusing by name beats handing the assembler `%rax` on a
    machine whose registers are `x0`, which is what the macOS runner used to
    get: three red backends and a message about an unmet constraint.
    """
    from backends.c99 import C99UnsupportedError, emit
    from backends.python.translator import TranslateError
    from backends.rust.codegen import RustCodegen
    from zig.backend import ZigCodegen

    monkeypatch.setattr(asm_spec.platform, "machine", lambda: "arm64")
    program = parse(lex(ASM))

    with pytest.raises(C99UnsupportedError, match="x86-64 AT&T syntax"):
        emit(program)
    with pytest.raises(TranslateError, match="x86-64 AT&T syntax"):
        RustCodegen("t").generate(program)
    with pytest.raises(Exception, match="x86-64 AT&T syntax"):
        ZigCodegen("t").generate(program)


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
