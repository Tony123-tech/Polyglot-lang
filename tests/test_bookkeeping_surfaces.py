"""Batch 30: surfaces that were already there — telemetry, check flags, themes."""

from __future__ import annotations

import threading
import urllib.request
from pathlib import Path

from api.visualizer_server import make_server
from tests.test_f1_cli import _run_cli

BAD = "fn main( -> i64 { 1 }\n"


def test_telemetry_hotpatch_section_reports_its_state() -> None:
    result = _run_cli("telemetry", "--section", "hotpatch")
    assert result.returncode == 0, result.stderr
    assert "polyglot-telemetry/v1" in result.stdout
    assert "hotpatch" in result.stdout.lower()
    assert "no telemetry recorded in this session" in result.stdout


def test_check_flags_combine_with_all_errors(tmp_path: Path) -> None:
    path = tmp_path / "bad.poly"
    path.write_text(BAD, encoding="utf-8")
    for flags in (["--json"], ["--quiet"], ["--error-format", "json"], ["--fix"]):
        result = _run_cli("check", str(path), "--all-errors", *flags)
        assert result.returncode == 1, (flags, result.stderr)
        assert "expected pattern" in result.stderr, flags


def _page(theme: str) -> bytes:
    server = make_server("127.0.0.1", 0, theme=theme)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/", timeout=10) as response:
            return response.read()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_visualizer_dark_theme_is_the_default_page() -> None:
    assert b"--bg: #f8fafc" not in _page("dark")


def test_visualizer_light_theme_overrides_the_palette() -> None:
    body = _page("light")
    assert b"--bg: #f8fafc" in body


def test_visualizer_auto_theme_follows_the_system() -> None:
    body = _page("auto")
    assert b"prefers-color-scheme: light" in body
    assert b"--bg: #f8fafc" in body
