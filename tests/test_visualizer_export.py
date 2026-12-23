"""Static visualizer exports: SVG, diff page and explain page.

The live page draws DOM in a browser, so these tests hold the exported files to
what a file can promise: valid XML for the SVG, both program names in the diff
page, and one explainer section per diagnostic with the nodes on its line.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from api.cli import main
from api.visualizer_export import render_explain, render_svg

SIMPLE = """\
fn add(a: i64, b: i64) -> i64 {
    a + b
}

fn main() -> i64 {
    add(1, 2)
}
"""

MISMATCH = """\
fn main() -> i64 {
    let xs: Vec<i64> = vec![1];
    xs.len()
}
"""


def test_svg_is_valid_xml_and_names_the_program(tmp_path):
    path = tmp_path / "ast.svg"
    assert (
        main(
            [
                "visualizer",
                "--export",
                "svg",
                _write(tmp_path, SIMPLE),
                "--out",
                str(path),
            ]
        )
        == 0
    )

    root = ET.parse(path).getroot()
    labels = [node.text for node in root.iter() if node.tag.endswith("text")]

    assert root.tag.endswith("svg")
    assert any("add" in label for label in labels if label)
    assert any("Static export" in label for label in labels if label)


def test_svg_is_deterministic():
    assert render_svg(SIMPLE) == render_svg(SIMPLE)


def test_svg_refuses_a_parse_error_by_name(tmp_path):
    broken = tmp_path / "broken.poly"
    broken.write_text("fn main( {", encoding="utf-8")
    out = tmp_path / "ast.svg"

    assert main(["visualizer", "--export", "svg", str(broken), "--out", str(out)]) == 1
    assert not out.exists()


def test_diff_page_holds_both_programs(tmp_path):
    before = _write(tmp_path, SIMPLE, "before.poly")
    after = _write(tmp_path, SIMPLE.replace("a + b", "a - b"), "after.poly")
    out = tmp_path / "diff.html"

    assert main(["visualizer", "--diff", before, after, "--out", str(out)]) == 0

    page = out.read_text(encoding="utf-8")
    assert "before.poly" in page
    assert "after.poly" in page
    assert "fn add" in page


def test_explain_page_pairs_a_diagnostic_with_its_nodes():
    page = render_explain(MISMATCH, "mismatch.poly")

    assert "E001" in page
    assert "type mismatch" in page
    assert "Nodes on line 3" in page
    assert "MethodCall" in page or "xs.len()" in page
    assert "not run" in page


def test_explain_page_says_when_there_is_no_diagnostic():
    page = render_explain(SIMPLE, "clean.poly")

    assert "No diagnostic" in page
    assert "no diagnostic-to-node pair" in page


def test_explain_cli_writes_the_page(tmp_path):
    source = _write(tmp_path, MISMATCH)
    out = tmp_path / "explain.html"

    assert main(["visualizer", "--explain", source, "--out", str(out)]) == 0
    assert "E001" in out.read_text(encoding="utf-8")


def _write(directory: Path, text: str, name: str = "main.poly") -> str:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return str(path)
