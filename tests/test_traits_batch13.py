"""Batch 13: user trait impls (From, Clone, PartialEq, Hash) and graph/parity output."""

from __future__ import annotations

import json
import shutil

import pytest

from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_f1_cli import _run_cli
from zig import compile_zig

TRAITS = """struct P { x: i64 }

impl Clone for P {
    fn clone(&self) -> P { P { x: self.x } }
}

impl PartialEq for P {
    fn eq(&self, other: &P) -> bool { self.x == other.x }
}

impl From<i64> for P {
    fn from(x: i64) -> P { P { x: x } }
}

impl Hash for P {
    fn hash(&self) -> u64 { self.x as u64 }
}

fn main() -> i64 {
    let a = P { x: 3 };
    let b = a.clone();
    let c = P::from(3);
    if b == c { a.hash() as i64 } else { 0 }
}
"""

needs_zig = pytest.mark.skipif(
    shutil.which("zig") is None, reason="zig toolchain not installed"
)


def test_trait_impls_run_on_the_python_backend(tmp_path) -> None:
    path = tmp_path / "main.poly"
    path.write_text(TRAITS)
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert result.stdout.strip() == "3"


@needs_zig
def test_trait_impls_run_on_the_zig_backend() -> None:
    namespace = compile_zig(parse(lex(TRAITS)))
    assert namespace["main"]() == 3


@needs_zig
def test_zig_borrowed_receiver_accepts_an_immutable_binding() -> None:
    source = (
        "struct P { x: i64 }\n"
        "impl Clone for P { fn clone(&self) -> P { P { x: self.x } } }\n"
        "fn main() -> i64 { let a = P { x: 4 }; a.clone().x }\n"
    )
    namespace = compile_zig(parse(lex(source)))
    assert namespace["main"]() == 4


def test_parity_json_reports_both_sides(tmp_path) -> None:
    path = tmp_path / "main.poly"
    path.write_text("fn main() -> i64 { 1 }\n")
    result = _run_cli("parity", str(path), "--json")
    payload = json.loads(result.stdout)
    assert set(payload) == {"ok", "comparable", "python", "native", "mismatches"}
    assert payload["python"]["exit_status"] == 0
    assert result.returncode in {0, 1, 2}


def _graph_file(tmp_path) -> str:
    path = tmp_path / "main.poly"
    path.write_text(
        "fn a() -> i64 { b() }\nfn b() -> i64 { 2 }\nfn main() -> i64 { a() }\n"
    )
    return str(path)


def test_graph_dot_has_digraph_and_edges(tmp_path) -> None:
    result = _run_cli("graph", _graph_file(tmp_path), "--format", "dot")
    assert result.returncode == 0
    assert result.stdout.startswith('digraph "main" {')
    assert '"main" -> "a";' in result.stdout


def test_graph_json_lists_nodes(tmp_path) -> None:
    result = _run_cli("graph", _graph_file(tmp_path), "--format", "json")
    payload = json.loads(result.stdout)
    assert payload["nodes"] == ["a", "b", "main"]
    assert payload["calls"] == 2


def test_graph_dot_writes_to_out(tmp_path) -> None:
    out = tmp_path / "graph.dot"
    result = _run_cli(
        "graph", _graph_file(tmp_path), "--format", "dot", "--out", str(out)
    )
    assert result.returncode == 0
    assert out.read_text().startswith("digraph")
