"""Regressions from the fifth bugs.md audit sweep (BUG-23/40-42/44-50)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from backends.jit.errors import JITCompileError
from backends.jit.ir import Trap, lower_program
from compiler.core.lexer import lex
from compiler.core.parser import parse
from compiler.frontend import framework, lexing, spans
from compiler.frontend.lexeme import char_literal_end, raw_string_prefix
from tests.test_f1_cli import _run_cli

DESTRUCTURE_ASSIGN = """
fn main() -> i64 {
    let (a, b) = (1, 2);
    a = 3;
    b
}
"""

DESTRUCTURE_MUT = """
fn main() -> i64 {
    let (mut a, b) = (1, 2);
    a = 3;
    a + b
}
"""


def _run(tmp_path: Path, source: str, backend: str):
    path = tmp_path / "audit.poly"
    path.write_text(source, encoding="utf-8")
    previous = os.environ.get("POLYGLOT_CLI_SUBPROCESS")
    if backend == "native":
        os.environ["POLYGLOT_CLI_SUBPROCESS"] = "1"
    try:
        return _run_cli("run", str(path), "--backend", backend)
    finally:
        if backend == "native":
            if previous is None:
                os.environ.pop("POLYGLOT_CLI_SUBPROCESS", None)
            else:
                os.environ["POLYGLOT_CLI_SUBPROCESS"] = previous


@pytest.mark.parametrize("backend", ["python", "native"])
def test_destructured_bindings_stay_immutable(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, DESTRUCTURE_ASSIGN, backend)
    assert result.returncode != 0
    assert "immutable" in result.stderr


@pytest.mark.parametrize("backend", ["python", "native"])
def test_destructured_mut_binding_is_writable(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, DESTRUCTURE_MUT, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "5"


def _lower(source: str):
    return lower_program(parse(lex(source)))


def test_loop_break_values_are_coerced_and_mismatch_rejected() -> None:
    lowered = _lower(
        """
fn main() -> i64 {
    let mut i = 0;
    let r = loop {
        if i > 0 { break 1u8; }
        break 2u8;
    };
    r as i64
}
"""
    )
    main = lowered.functions["main"]
    phis = [
        inst
        for block in main.blocks
        for inst in block.insts
        if type(inst).__name__ == "Phi"
    ]
    assert phis, "loop with break values should produce a phi"
    with pytest.raises(JITCompileError):
        _lower(
            """
fn main() -> i64 {
    let mut i = 0;
    let r = loop {
        if i > 0 { break 1.5; }
        break 2;
    };
    0
}
"""
        )


def test_for_range_uses_typed_end_bound() -> None:
    lowered = _lower(
        """
fn main() -> i64 {
    let n: usize = 3;
    let mut sum = 0;
    for i in 0..n { sum = sum + i as i64; }
    sum
}
"""
    )
    main = lowered.functions["main"]
    slots = [slot for slot in main.slots if slot.name == "for_var"]
    assert slots and slots[0].ty.name == "u64"


def test_non_exhaustive_match_traps_instead_of_returning_zero() -> None:
    lowered = _lower(
        """
fn main() -> i64 {
    match 3 { 1 => 10, 2 => 20 }
}
"""
    )
    main = lowered.functions["main"]
    traps = [
        block.terminator for block in main.blocks if isinstance(block.terminator, Trap)
    ]
    assert traps, "the match fallback block must end in a trap"


def test_brace_matching_ignores_braces_in_literals_and_comments() -> None:
    source = "fn main() { let s = \"}\"; let c = '}'; /* } */ let x = 1; }"
    assert framework._matching_brace_end(source, 0) == len(source)


def test_interpolation_accepts_lifetime_annotations() -> None:
    result = framework.lex_raw_and_interpolated_strings('"val: {foo::<&\'a str>()}"')
    assert result["diagnostics"] == []
    segments = result["tokens"][0]["segments"]
    assert segments[1]["value"] == "foo::<&'a str>()"


def test_generic_const_param_requires_identifier() -> None:
    with pytest.raises(ValueError):
        framework.parse_generic_type_params("fn f<const>() {}")


def test_raw_prefix_requires_a_token_boundary() -> None:
    assert raw_string_prefix('foo_r"bar"', 5) is None
    assert raw_string_prefix('r"bar"', 0) == (1, 0)


def test_char_scanner_rejects_lifetimes() -> None:
    assert char_literal_end("'static", 0) == (0, False)
    assert char_literal_end("'a'", 0) == (3, True)
    assert char_literal_end("'\\u{1F600}'", 0) == (11, True)


def test_token_distance_ignores_literals_with_keyword_text() -> None:
    assert lexing.lex_token_distance('let s = "fn"; fn', "fn", "fn") is None
    assert lexing.lex_token_distance("let fn = 0; fn", "fn", "fn") == 4


def test_token_window_on_empty_source_does_not_raise() -> None:
    records = lexing.lex_token_window("", 0)
    assert records and records[0]["type"] == "EOF"


def test_span_validation_accepts_multibyte_character_offsets() -> None:
    assert spans.span_utf8_validate("中文", (0, 2))["valid"] is True
    assert spans.span_validate("中文", (1, 2)) is True


def test_icache_invalidation_warns_when_unavailable() -> None:
    import warnings

    from backends.jit import memory

    if memory._sys_icache_invalidate is not None:
        pytest.skip("host provides sys_icache_invalidate")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        memory.invalidate_icache(0x1000, 8)
    assert caught and issubclass(caught[0].category, RuntimeWarning)
