"""Where clauses attach the same bounds the generic list already carries."""

from __future__ import annotations

from pathlib import Path

from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_f1_cli import _run_cli


def test_function_where_clause_merges_bounds() -> None:
    program = parse(lex("fn id<T>(x: T) -> T where T: Clone { x }\n"))
    param = program.items[0].generics[0]
    assert param.name == "T"
    assert [bound.name for bound in param.bounds] == ["Clone"]


def test_multiple_bounds_and_commas() -> None:
    program = parse(
        lex("fn f<T, U>(x: T) -> i64 where T: Clone + PartialEq, U: Clone { 0 }\n")
    )
    assert [b.name for b in program.items[0].generics[0].bounds] == [
        "Clone",
        "PartialEq",
    ]
    assert [b.name for b in program.items[0].generics[1].bounds] == ["Clone"]


def test_struct_and_impl_where_clauses_parse() -> None:
    program = parse(
        lex(
            "struct P<T> where T: Clone { x: T }\n"
            "impl<T> P<T> where T: Clone { fn get(&self) -> i64 { 1 } }\n"
        )
    )
    assert program.items[0].generics[0].bounds[0].name == "Clone"
    assert program.items[1].generics[0].bounds[0].name == "Clone"


def test_where_clause_program_runs(tmp_path: Path) -> None:
    path = tmp_path / "where.poly"
    path.write_text(
        "fn id<T>(x: T) -> T where T: Clone { x }\nfn main() -> i64 { id(4) }\n",
        encoding="utf-8",
    )
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert result.stdout.strip() == "4"
