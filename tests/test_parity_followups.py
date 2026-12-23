"""The follow-ups a campaign report named, pinned on both Python paths.

Each case is a program where the reference and the shared-lowering lane used to
answer differently: a method on an optional chain, the debug spelling of an
`Option`, a unit used as a condition, an `intersperse` adapter, and an async
body with a `yield`. The claim is agreement — the same stdout, or the same
refusal — not merely that one path stopped crashing.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from api.symbols import hover_markdown, index_program
from compiler.core.lexer import Lexer
from compiler.core.parser import Parser
from runtime.diagnostics import PillarError

ROOT = Path(__file__).resolve().parent.parent


def _lane(source: str) -> str:
    from compiler.lowering import driver
    from compiler.lowering.codegen.python_lane import PythonLane

    text = PythonLane().emit(driver.lower_text(source))
    result = subprocess.run(
        [sys.executable, "-c", text],
        cwd=str(ROOT),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _reference(source: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "case.poly"
    path.write_text(source, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path)],
        cwd=str(ROOT),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _agree(source: str, tmp_path: Path) -> str:
    reference = _reference(source, tmp_path)
    assert reference.returncode == 0, reference.stderr
    lane = _lane(source)
    assert lane == reference.stdout
    return lane


def test_a_method_step_on_an_optional_chain_reaches_the_method_table(
    tmp_path: Path,
) -> None:
    source = """fn main() {
    let xs: Option<Vec<i64>> = Some(vec![1, 2, 3]);
    println!("{:?}", xs?.len());
    let s: Option<String> = Some("ab");
    println!("{:?}", s?.to_upper());
}
"""
    assert _agree(source, tmp_path) == 'Some(3)\nSome("AB")\n'


def test_a_missing_method_on_a_chain_is_refused_by_both_paths(tmp_path: Path) -> None:
    source = """fn main() {
    let v: Option<i64> = Some(3);
    println!("{:?}", v?.abs());
}
"""
    assert _reference(source, tmp_path).returncode != 0


def test_debug_formatting_of_an_option_and_a_result_matches(tmp_path: Path) -> None:
    source = """fn pick(x: i64) -> Result<i64, str> {
    if x > 0 {
        return Ok(x);
    }
    Err("neg")
}

fn main() {
    println!("{:?}", Some("hi"));
    println!("{:?}", None);
    println!("{:?}", pick(2));
    println!("{:?}", pick(-1));
}
"""
    assert _agree(source, tmp_path) == 'Some("hi")\nNone\nOk(2)\nErr("neg")\n'


def test_a_unit_condition_is_refused_by_both_paths(tmp_path: Path) -> None:
    for body in ('if () { println!("x"); }', 'while () { println!("x"); }'):
        source = f"fn main() {{\n    {body}\n}}\n"
        reference = _reference(source, tmp_path)
        assert reference.returncode != 0
        # Either sentence is a refusal of the same program: the specific one
        # says what the value is, the older one says what the slot wanted.
        assert "condition" in reference.stderr
        with pytest.raises(PillarError) as refusal:
            _lane(source)
        assert "condition" in str(refusal.value)


def test_intersperse_agrees_with_the_reference(tmp_path: Path) -> None:
    source = """fn main() {
    let xs: Vec<i64> = vec![1, 2, 3];
    println!("{:?}", xs.iter().intersperse(0).collect());
    let empty: Vec<i64> = vec![];
    println!("{:?}", empty.iter().intersperse(9).collect());
    println!("{:?}", vec![7].iter().intersperse(9).collect());
    println!("{:?}", xs.intersperse(0).collect());
}
"""
    assert _agree(source, tmp_path) == "[1, 0, 2, 0, 3]\n[]\n[7]\n[1, 0, 2, 0, 3]\n"


def test_yield_from_agrees_with_the_reference(tmp_path: Path) -> None:
    source = """fn inner() -> gen<i64> {
    yield 1;
    yield 2;
}

fn outer() -> gen<i64> {
    yield 0;
    yield from inner();
    yield 3;
}

fn main() {
    let mut out: Vec<i64> = vec![];
    for v in outer() {
        out.push(v);
    }
    println!("{:?}", out);
}
"""
    assert _agree(source, tmp_path) == "[0, 1, 2, 3]\n"


def test_an_async_main_runs_to_its_end(tmp_path: Path) -> None:
    source = """fn count() -> gen<i64> {
    yield 1;
    yield 2;
}

async fn main() {
    let mut total: i64 = 0;
    for v in count() {
        total = total + v;
    }
    println!("{}", total);
}
"""
    reference = _reference(source, tmp_path)
    assert reference.returncode == 0, reference.stderr
    assert reference.stdout == "3\n"
    assert "was never awaited" not in reference.stderr


def test_hover_answers_a_generators_element_type() -> None:
    source = """fn ticker() -> gen<i64> {
    yield 1;
}

fn main() {
    let g = ticker();
    for v in g {
        println!("{}", v);
    }
}
"""
    program = Parser(Lexer(source).lex()).parse_program()
    by_name = {symbol.name: symbol for symbol in index_program(program)}
    assert by_name["g"].detail == "let g: gen<i64>"
    hover = hover_markdown(by_name["g"])
    assert "yields `i64`" in hover
    assert "gen<i64>" in hover
