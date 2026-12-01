"""Guards on `while let`: the loop ends when the guard turns false."""

from __future__ import annotations

from pathlib import Path

from backends.rust.codegen import RustCodegen
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_f1_cli import _run_cli


def _program(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "main.poly"
    path.write_text("fn main() -> i64 {\n" + body + "\n}\n", encoding="utf-8")
    return path


def test_guard_ends_the_loop_at_the_first_false(tmp_path: Path) -> None:
    path = _program(
        tmp_path,
        "let mut v = vec![1, 2, 3];\n"
        "while let Some(x) = v.pop() if x > 1 {\n"
        "println!(x);\n"
        "}\n"
        "0",
    )
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[:2] == ["3", "2"]


def test_guard_reads_the_bound_names(tmp_path: Path) -> None:
    path = _program(
        tmp_path,
        "let mut v = vec![5, 6];\n"
        "while let Some(x) = v.pop() if x == 6 {\n"
        "println!(x);\n"
        "}\n"
        "0",
    )
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert "6" in result.stdout.split()


def test_guard_false_on_the_first_value_runs_no_body(tmp_path: Path) -> None:
    path = _program(
        tmp_path,
        "let mut v = vec![1];\n"
        "while let Some(x) = v.pop() if x > 100 {\n"
        "println!(x);\n"
        "}\n"
        "42",
    )
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert "42" in result.stdout.split()
    assert "1" not in result.stdout.split()


def test_unguarded_while_let_is_unchanged(tmp_path: Path) -> None:
    path = _program(
        tmp_path,
        "let mut v = vec![1, 2];\nwhile let Some(x) = v.pop() {\nprintln!(x);\n}\n0",
    )
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[:2] == ["2", "1"]


SOURCE = """fn main() -> i64 {
let mut v = vec![1, 2, 3];
while let Some(x) = v.pop() if x > 1 {
println!(x);
}
0
}
"""


def test_rust_spells_the_loop_out() -> None:
    rust = RustCodegen().generate(parse(lex(SOURCE)))
    assert "if let Some" in rust
    assert "break;" in rust
    assert "while let Some" not in rust
