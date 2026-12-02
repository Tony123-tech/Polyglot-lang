"""Batch 31: `docs --export`, `docs --watch`, and `docs --serve --open`."""

from __future__ import annotations

from pathlib import Path

from api.docs_server import export_static, watch_listing
from tests.test_f1_cli import _run_cli


def test_export_writes_one_page_per_document_and_an_index(tmp_path: Path) -> None:
    root = tmp_path / "docs"
    root.mkdir()
    (root / "one.md").write_text("# First page\n\nbody\n", encoding="utf-8")
    (root / "two.md").write_text("no heading here\n", encoding="utf-8")
    out = tmp_path / "bundle"
    written = export_static(root, out)
    names = {path.name for path in written}
    assert names == {"one.html", "two.html", "index.html"}
    index = (out / "index.html").read_text(encoding="utf-8")
    assert "First page" in index
    assert "two.html" in index
    assert "Static export of 2 markdown file(s)" in index
    assert "<pre>" in (out / "one.html").read_text(encoding="utf-8")


def test_export_escapes_directory_name_in_title(tmp_path: Path) -> None:
    root = tmp_path / "<b>docs"
    root.mkdir(parents=True, exist_ok=True)
    (root / "a.md").write_text("# A\n", encoding="utf-8")
    out = tmp_path / "bundle"
    export_static(root, out)
    index = (out / "index.html").read_text(encoding="utf-8")
    assert "<b>docs" not in index
    assert "&lt;b&gt;docs" in index


def test_export_escapes_markup(tmp_path: Path) -> None:
    root = tmp_path / "docs"
    root.mkdir()
    (root / "x.md").write_text("# <script>\n", encoding="utf-8")
    out = tmp_path / "bundle"
    export_static(root, out)
    body = (out / "x.html").read_text(encoding="utf-8")
    assert "<script>" not in body
    assert "&lt;script&gt;" in body


def test_export_cli_reports_what_it_wrote(tmp_path: Path) -> None:
    result = _run_cli("docs", "--export", str(tmp_path / "bundle"))
    assert result.returncode == 0, result.stderr
    assert "wrote" in result.stdout
    assert "file(s) to" in result.stdout
    assert (tmp_path / "bundle" / "index.html").exists()


def test_open_without_serve_is_a_usage_error() -> None:
    result = _run_cli("docs", "--open")
    assert result.returncode == 2
    assert "--open goes with --serve" in result.stderr


def test_watch_reprints_when_a_file_appears(tmp_path: Path) -> None:
    root = tmp_path / "docs"
    root.mkdir()
    (root / "a.md").write_text("# A\n", encoding="utf-8")

    def add_b(_seconds: float) -> None:
        (root / "b.md").write_text("# B\n", encoding="utf-8")

    lines = watch_listing(root, interval=0, max_polls=2, sleep=add_b)
    assert "watching" in lines[0]
    assert "a.md" in "\n".join(lines)
    joined = "\n".join(lines)
    assert joined.count("docs/ (") == 2
    assert "b.md" in joined
