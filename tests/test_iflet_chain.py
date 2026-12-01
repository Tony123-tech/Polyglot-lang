"""`if let A = x && let B = y`: a chain is a nesting, evaluated left to right."""

from __future__ import annotations

from pathlib import Path

from backends.rust.codegen import RustCodegen
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_f1_cli import _run_cli

FN = """fn maybe(x: i64) -> Option<i64> {
    if x > 0 {
        Some(x)
    } else {
        None
    }
}
"""


def _program(tmp_path: Path, body: str, prelude: str = "") -> Path:
    path = tmp_path / "main.poly"
    path.write_text(prelude + "fn main() -> i64 {\n" + body + "\n}\n", encoding="utf-8")
    return path


def test_both_bindings_match(tmp_path: Path) -> None:
    path = _program(
        tmp_path,
        "let o1 = Some(4);\nlet o2 = Some(5);\n"
        "if let Some(a) = o1 && let Some(b) = o2 {\nprintln!(a + b);\n} else {\nprintln!(0);\n}\n0",
    )
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert "9" in result.stdout.split()


def test_a_failing_second_binding_runs_the_else(tmp_path: Path) -> None:
    path = _program(
        tmp_path,
        "let o1 = Some(4);\n"
        "if let Some(a) = o1 && let Some(b) = no_value(a) {\nprintln!(1);\n} else {\nprintln!(2);\n}\n0",
        prelude="fn no_value(x: i64) -> Option<i64> {\n    None\n}\n",
    )
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[:1] == ["2"]


def test_the_second_value_sees_the_first_binding(tmp_path: Path) -> None:
    path = _program(
        tmp_path,
        "let o1 = Some(2);\n"
        "if let Some(a) = o1 && let Some(b) = maybe(a) {\nprintln!(b);\n} else {\nprintln!(99);\n}\n0",
        prelude=FN,
    )
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[:1] == ["2"]


def test_three_bindings_chain(tmp_path: Path) -> None:
    path = _program(
        tmp_path,
        "if let Some(a) = Some(1) && let Some(b) = Some(2) && let Some(c) = Some(3) {\n"
        "println!(a + b + c);\n} else {\nprintln!(0);\n}\n0",
    )
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert "6" in result.stdout.split()


def test_statement_form_without_else_still_runs(tmp_path: Path) -> None:
    path = _program(
        tmp_path,
        "if let Some(a) = Some(7) && let Some(b) = maybe(a) {\nprintln!(b);\n}\n0",
        prelude=FN,
    )
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[:1] == ["7"]


SOURCE = """fn main() -> i64 {
if let Some(a) = Some(1) && let Some(b) = Some(2) {
println!(a + b);
} else {
println!(0);
}
0
}
"""


def test_rust_nests_the_bindings() -> None:
    rust = RustCodegen().generate(parse(lex(SOURCE)))
    body = rust.rsplit("fn main()", 1)[1]
    # One `if let` per binding, nested, because Rust has no let chains.
    assert body.count("if let Some") == 2
    assert "else {" in body
