"""Group B batch 1: cross-backend fix, snippets, stubs, call graph, why --file."""

from __future__ import annotations

from pathlib import Path

import pytest

from api.callgraph import build, render_svg, render_text
from api.crossbackend import classify, probe, render
from api.snippets import receivers, snippets
from api.stubs import collect
from api.stubs import render as render_stubs
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests.test_f1_cli import _run_cli


def _program(source: str):
    return parse(lex(source))


def test_run_cli_is_imported():
    result = _run_cli("--help")
    assert result.returncode == 0


# -- item 21: cross-backend fix ------------------------------------------


def test_pattern_rejection_maps_to_an_if_let_rewrite():
    suggestion = classify("E007", "pattern macro m! is not supported")
    assert "if let" in suggestion.advice


def test_lowering_bug_is_not_presented_as_a_source_rewrite():
    suggestion = classify("E004", "rust compile error: mismatched types")
    assert "lowering bug" in suggestion.advice


def test_unknown_native_diagnostic_says_there_is_no_verified_rewrite():
    suggestion = classify("E004", "something new")
    assert "No verified rewrite" in suggestion.advice


def test_probe_reports_a_difference_with_the_native_code():
    class NativeFailure(Exception):
        code = "E007"

    runner = _raise(NativeFailure("pattern"))
    result = probe(_program("fn main() -> i64 { 0 }"), lambda p: None, runner)
    assert result.differs
    assert result.suggestion.code == "E007"
    assert any("if let" in line for line in render(result))


class _raise:
    def __init__(self, error):
        self.error = error

    def __call__(self, _program):
        raise self.error


def test_probe_reports_agreement_when_both_backends_accept():
    result = probe(_program("fn main() -> i64 { 0 }"), lambda p: None, lambda p: None)
    assert not result.differs
    assert "no cross-backend difference" in "\n".join(render(result))


def test_missing_toolchain_is_unavailable_not_a_mismatch():
    def native(_program):
        raise FileNotFoundError("cargo")

    result = probe(_program("fn main() -> i64 { 0 }"), lambda p: None, native)
    assert result.unavailable
    assert "unavailable" in "\n".join(render(result))


def test_python_failure_stops_the_probe():
    def python(_program):
        raise RuntimeError("E002")

    result = probe(_program("fn main() -> i64 { 0 }"), python, lambda p: None)
    assert not result.python_ok
    assert result.suggestion is None


@pytest.mark.slow
def test_cross_backend_cli_on_a_file_both_backends_accept(tmp_path: Path):
    file = tmp_path / "ok.poly"
    file.write_text("fn main() -> i64 { 1 + 2 }\n", encoding="utf-8")
    result = _run_cli("fix", str(file), "--cross-backend")
    assert result.returncode == 0
    assert "both backends accept" in result.stdout


# -- item 22: semantic snippets -----------------------------------------


SNIPPET_SOURCE = """\
fn main() -> i64 {
    let v: Vec<i64> = vec![1, 2];
    let name: String = "x";
    vpush
}
"""


def test_receivers_are_typed_lets_and_vec_literals():
    table = receivers(_program(SNIPPET_SOURCE))
    assert table["v"] == "Vec<i64>"
    assert table["name"] == "String"


def test_vpush_expands_to_push_with_a_placeholder():
    items = snippets(_program(SNIPPET_SOURCE), "vpush")
    assert len(items) == 1
    assert items[0].insert_text == "v.push($1)"
    assert items[0].as_lsp()["insertTextFormat"] == 2


def test_unknown_receiver_produces_no_snippet():
    assert snippets(_program(SNIPPET_SOURCE), "wpush") == []


def test_string_receiver_has_no_push_snippet():
    assert snippets(_program(SNIPPET_SOURCE), "name push") == []


def test_lsp_completion_appends_the_snippet_after_symbols():
    from api.lsp import ServerState, handle_request

    text = "fn main() -> i64 { let v: Vec<i64> = vec![1]; vpush }\n"
    state = ServerState()
    handle_request(
        state,
        "textDocument/didOpen",
        {"textDocument": {"uri": "file:///a.poly", "text": text}},
    )
    position = text.index("vpush") + len("vpush")
    result = handle_request(
        state,
        "textDocument/completion",
        {
            "textDocument": {"uri": "file:///a.poly"},
            "position": {"line": 0, "character": position},
        },
    )
    labels = {item["label"] for item in result}
    assert "v.push(...)" in labels


# -- item 24: test stubs -------------------------------------------------

STUB_SOURCE = """\
fn add(a: i64, b: i64) -> i64 { a + b }
fn flag() -> bool { true }
#[test]
fn test_add() -> i64 { 0 }
fn main() -> i64 { 0 }
"""


def test_one_stub_per_modelled_signature():
    stubs, _skipped = collect(_program(STUB_SOURCE))
    assert [stub.name for stub in stubs] == ["test_add", "test_flag"]


def test_stub_body_matches_the_return_type():
    stubs, _skipped = collect(_program(STUB_SOURCE))
    assert stubs[0].body == "0"
    assert stubs[1].body == "false"


def test_main_and_existing_tests_are_not_stubbed():
    lines = "\n".join(render_stubs(_program(STUB_SOURCE)))
    assert "fn test_main" not in lines
    assert lines.count("#[test]") == 2


def test_stub_cli_writes_the_file(tmp_path: Path):
    file = tmp_path / "lib.poly"
    file.write_text("fn add(a: i64, b: i64) -> i64 { a + b }\n", encoding="utf-8")
    out = tmp_path / "tests.poly"
    result = _run_cli("test", str(file), "--stub", "--out", str(out))
    assert result.returncode == 0 and "wrote" in result.stdout
    assert "#[test]" in out.read_text(encoding="utf-8")


# -- item 25: call graph -------------------------------------------------

GRAPH_SOURCE = """\
fn add(a: i64, b: i64) -> i64 { a + b }
fn twice(x: i64) -> i64 { add(x, x) }
fn main() -> i64 { twice(add(1, 2)) }
"""


def test_edges_carry_multiple_calls_as_one_count():
    graph = build(_program(GRAPH_SOURCE))
    pairs = {(edge.caller, edge.callee): edge.count for edge in graph.edges}
    assert pairs[("main", "add")] == 1
    assert pairs[("twice", "add")] == 1
    assert graph.calls == 3


def test_svg_has_a_node_and_an_edge_per_declaration():
    graph = build(_program(GRAPH_SOURCE))
    svg = render_svg(graph)
    for name in ("add", "twice", "main"):
        assert f">{name}</text>" in svg
    assert svg.count('<line class="edge"') == len(graph.edges)
    assert svg.startswith("<svg")


def test_recursive_calls_do_not_loop_the_layout():
    graph = build(_program("fn f(x: i64) -> i64 { f(x) }\n"))
    svg = render_svg(graph)
    assert ">f</text>" in svg


def test_graph_cli_writes_svg(tmp_path: Path):
    file = tmp_path / "main.poly"
    file.write_text(GRAPH_SOURCE, encoding="utf-8")
    out = tmp_path / "deps.svg"
    result = _run_cli("graph", str(file), "--out", str(out))
    assert result.returncode == 0 and "wrote" in result.stdout
    assert out.read_text(encoding="utf-8").startswith("<svg")


def test_graph_text_mode_lists_edges():
    text = "\n".join(render_text(build(_program(GRAPH_SOURCE))))
    assert "twice -> add" in text


# -- item 27: why --file ------------------------------------------------


def test_inference_mode_marks_a_real_conflict(tmp_path: Path):
    file = tmp_path / "bad.poly"
    file.write_text(
        "fn main() -> i64 { let v: Vec<i64> = vec![1]; let n: i64 = v.len(); n }\n",
        encoding="utf-8",
    )
    result = _run_cli("why", "--file", str(file))
    assert result.returncode == 1
    assert "`n` declared i64, expression gives usize (conflict)" in result.stdout
    assert "rebuilt from the AST" in result.stdout


def test_inference_mode_does_not_call_a_literal_a_conflict(tmp_path: Path):
    file = tmp_path / "lit.poly"
    file.write_text("fn main() -> i64 { let x: f64 = 1; x as i64 }\n", encoding="utf-8")
    result = _run_cli("why", "--file", str(file))
    assert result.returncode == 0
    assert "literal adapts" in result.stdout


def test_existing_why_signature_is_unchanged(tmp_path: Path):
    file = tmp_path / "clean.poly"
    file.write_text("fn main() -> i64 { 0 }\n", encoding="utf-8")
    result = _run_cli("why", str(file))
    assert result.returncode == 0
    assert "no diagnostic" in result.stdout


def test_why_without_a_target_is_usage_error():
    result = _run_cli("why")
    assert result.returncode == 2


def test_why_with_an_error_code_explains_the_code():
    result = _run_cli("why", "E017")
    assert result.returncode == 0, result.stderr
    assert "units of measure do not match" in result.stdout
    assert "Convert with `as`" in result.stdout
