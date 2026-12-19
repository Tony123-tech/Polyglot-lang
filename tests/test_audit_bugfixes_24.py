"""Regression tests for the 24 findings in the 2026-12-19 audit report.

Each test pins one root cause: the diagnostic the inferrer/analysis layer
must produce, or the runtime shape a direct backend compile must expose.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from api import cli
from compiler.analysis import ffi_surface
from compiler.analysis.definite_assignment import check_definite_assignment
from compiler.core.lexer import lex
from compiler.core.parser import parse
from compiler.types.framework import typecheck_infer_expressions
from runtime.diagnostics import CellBorrowError


def diags(source: str) -> list[tuple[str, str]]:
    result = typecheck_infer_expressions(parse(lex(source)))
    return [(item.code, item.message) for item in result.diagnostics]


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "case.poly"
    path.write_text(source, encoding="utf-8")
    return path


YIELD_FROM_OK = """
fn inner(n: i64) -> Iterator<i64> {
    let mut i: i64 = 0;
    while i < n {
        yield i;
        i = i + 1;
    }
}
fn outer() -> Iterator<i64> {
    yield 100;
    yield from inner(2);
}
fn main() -> i64 { 0 }
"""


def test_bug_01_direct_backend_raises_the_e009_shape() -> None:
    source = """
fn main() {
    let c = RefCell::new(1);
    let a = c.borrow_mut();
    let b = c.borrow_mut();
    print(a.get());
}
"""
    from backends.python.translator import PythonBackend

    namespace = PythonBackend(trusted=True).compile(parse(lex(source)))
    with pytest.raises(RuntimeError) as caught:
        namespace["main"]()
    assert isinstance(caught.value, CellBorrowError)
    assert caught.value.code == "E009"
    assert str(caught.value).startswith("error[E009]: ")


def test_bug_02_option_string_is_outside_the_v1_table() -> None:
    source = "pub fn maybe(v: Option<String>) -> Option<String> { v }"
    assert [f.code for f in ffi_surface.check_source(source)] == [
        "FFI003",
        "FFI003",
    ]


def test_bug_03_nested_result_is_refused() -> None:
    source = "pub fn nested(v: Result<Result<i64, i64>, i64>) -> i64 { 0 }"
    assert [f.code for f in ffi_surface.check_source(source)] == ["FFI003"]


def test_bug_04_yield_from_uses_the_iterator_element() -> None:
    assert diags(YIELD_FROM_OK) == []
    bad = "fn g() -> Iterator<i64> { yield from 5; }\nfn main() -> i64 { 0 }"
    assert diags(bad)[0][0] == "E001"


def test_bug_05_bare_yield_is_the_unit_type() -> None:
    bad = "fn one() -> Iterator<i64> { yield; }\nfn main() -> i64 { 0 }"
    assert [code for code, _ in diags(bad)] == ["E001"]
    ok = "fn one() -> Iterator<()> { yield; }\nfn main() -> i64 { 0 }"
    assert diags(ok) == []


@pytest.mark.parametrize(
    "expression",
    ['1 < "s"', '1 == "s"', "1 && true", "!1", '-"s"'],
)
def test_bug_06_operands_are_unified(expression: str) -> None:
    source = f"fn main() -> i64 {{ let x = {expression}; 0 }}"
    assert [code for code, _ in diags(source)] == ["E001"]


def test_bug_07_check_and_run_share_the_type_error(tmp_path, capsys) -> None:
    path = _write(tmp_path, 'fn main() -> i64 { let x = 1; let y = x + "s"; y }')
    assert cli.main(["check", str(path)]) == 1
    assert "E003" in capsys.readouterr().err
    assert cli.main(["run", str(path)]) == 1
    stderr = capsys.readouterr().err
    assert "E003" in stderr
    assert "unsupported operand type" not in stderr


def test_bug_08_return_mismatch_names_expected_first() -> None:
    source = 'fn f() -> i64 { "s" }\nfn main() -> i64 { 0 }'
    assert diags(source)[0][1] == "type mismatch: expected i64, found String"


def test_bug_09_one_diagnostic_per_bad_argument() -> None:
    source = 'fn f(x: i64) -> i64 { x }\nfn main() -> i64 { f("s") }'
    assert len(diags(source)) == 1


def test_bug_10_parenthesized_closure_is_generalized() -> None:
    source = 'fn main() -> i64 { let id = (|x| x); let a = id(1); let b = id("s"); a }'
    assert diags(source) == []


def test_bug_11_method_arguments_are_checked() -> None:
    source = (
        "struct S { }\nimpl S { fn m(&self, x: i64) -> i64 { x } }\n"
        'fn main() -> i64 { let s = S {}; s.m("s") }'
    )
    assert [code for code, _ in diags(source)] == ["E001"]


def test_bug_12_diverging_match_arm_does_not_poison_the_join() -> None:
    source = """
fn main() -> i64 {
    let mut x: i64;
    let y = match 1 {
        1 => { return 5; }
        _ => { x = 1; 0 }
    };
    x + y
}
"""
    check_definite_assignment(parse(lex(source)))


def test_bug_13_async_exports_are_refused(tmp_path) -> None:
    source = "pub async fn fetch(x: i64) -> i64 { x }"
    assert [f.code for f in ffi_surface.check_source(source)] == ["FFI003"]
    path = _write(tmp_path, source)
    out = tmp_path / "out"
    assert cli.main(["export", str(path), "--out-dir", str(out)]) == 2
    assert not out.exists() or not list(out.iterdir())


def test_bug_14_while_condition_is_inferred() -> None:
    missing = "fn main() -> i64 { while missing_name { break; } 0 }"
    assert [code for code, _ in diags(missing)] == ["E001"]
    text = 'fn main() -> i64 { while "x" { break; } 0 }'
    assert [code for code, _ in diags(text)] == ["E001"]


def test_bug_15_explicit_return_is_checked() -> None:
    source = 'fn f() -> i64 { return "s"; }\nfn main() -> i64 { 0 }'
    assert diags(source)[0][1] == "type mismatch: expected i64, found String"


def test_bug_16_invalid_cast_is_a_compile_error(tmp_path, capsys) -> None:
    source = 'fn main() -> i64 { "s" as i64 }'
    assert [code for code, _ in diags(source)] == ["E001"]
    path = _write(tmp_path, source)
    assert cli.main(["check", str(path)]) == 1
    assert "E003" in capsys.readouterr().err


def test_bug_17_non_indexable_receiver_is_refused(tmp_path, capsys) -> None:
    source = "fn main() -> i64 { let x = 5[0]; x }"
    assert [code for code, _ in diags(source)] == ["E001"]
    path = _write(tmp_path, source)
    assert cli.main(["check", str(path)]) == 1
    assert "E003" in capsys.readouterr().err


def test_bug_18_annotations_supply_option_and_result_arguments() -> None:
    ok = "fn main() -> i64 { let r: Result<i64, String> = Ok(1); 0 }"
    none = "fn main() -> i64 { let x: Option<i64> = None; 0 }"
    assert diags(ok) == []
    assert diags(none) == []


def test_bug_19_closure_return_annotation_is_checked() -> None:
    source = 'fn main() -> i64 { let f = |x: i64| -> i64 { "s" }; f(1) }'
    assert [code for code, _ in diags(source)] == ["E001"]


def test_bug_20_macro_arguments_are_inferred() -> None:
    source = 'fn main() -> i64 { println!("{}", 1 + "s"); 0 }'
    assert [code for code, _ in diags(source)] == ["E001"]


def test_bug_21_break_before_assignment_is_reported() -> None:
    source = (
        "fn main() -> i64 { let c = true; let mut x: i64; "
        "loop { if c { break; } x = 1; } x }"
    )
    with pytest.raises(Exception) as caught:
        check_definite_assignment(parse(lex(source)))
    assert getattr(caught.value, "code", None) == "E019"


def test_bug_22_enum_payload_bindings_are_typed() -> None:
    if_let = "fn main() -> i64 { if let Some(v) = Some(1) { let s: String = v; } 0 }"
    match = (
        "enum E { A(i64), B } fn main() -> i64 { match E::A(1) { "
        "E::A(v) => { let s: String = v; 0 }, E::B => 0 } }"
    )
    assert diags(if_let)[0][1] == "type mismatch: expected String, found i64"
    assert diags(match)[0][1] == "type mismatch: expected String, found i64"


def test_bug_23_unknown_struct_field_is_an_e003(tmp_path, capsys) -> None:
    source = "struct S { a: i64 }\nfn main() -> i64 { let s = S { a: 1, b: 2 }; 0 }"
    findings = diags(source)
    assert findings[0][0] == "E003"
    assert "unknown field `b`" in findings[0][1]
    path = _write(tmp_path, source)
    assert cli.main(["check", str(path)]) == 1
    assert "E003" in capsys.readouterr().err


def test_bug_24_vec_push_checks_the_element_type(tmp_path, capsys) -> None:
    source = 'fn main() -> i64 { let mut v: Vec<i64> = vec![1]; v.push("s"); 0 }'
    assert [code for code, _ in diags(source)] == ["E001"]
    path = _write(tmp_path, source)
    assert cli.main(["run", str(path)]) == 1
    assert "E003" in capsys.readouterr().err
