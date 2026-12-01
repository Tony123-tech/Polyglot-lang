"""Batch 8: match ergonomics and profile --hotspots, plus the verify-only CLI flags."""

from __future__ import annotations

from api.lsp import ServerState, handle_request
from api.profile import Entry, ProfileRun, render
from tests.test_f1_cli import _run_cli

ERGONOMIC = """\
fn peek(o: &Option<i64>) -> i64 {
    match o { Some(x) => x, None => 0 }
}
fn main() -> i64 { peek(&Some(5)) }
"""

WORK = """\
fn work(n: i64) -> i64 { if n <= 0 { 0 } else { n + work(n - 1) } }
fn main() -> i64 { work(10) }
"""


def test_matching_a_reference_does_not_need_a_deref(tmp_path) -> None:
    path = tmp_path / "ergonomic.poly"
    path.write_text(ERGONOMIC, encoding="utf-8")
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert result.stdout.strip() == "5"


def test_hotspots_omits_the_runtime_helpers() -> None:
    run = ProfileRun(
        entries=[
            Entry("work", 10, 1.0, 2.0, True),
            Entry("main", 1, 0.1, 2.0, True),
            Entry("_print", 3, 0.5, 0.5, False),
        ],
        elapsed=3.0,
        total_calls=14,
        result=45,
    )
    lines = render(run, limit=5, hotspots=True)
    assert lines[1] == "hotspots: program functions only, ordered by self time"
    joined = "\n".join(lines)
    assert "work" in joined
    assert "_print" not in joined


def test_verify_only_flags_are_in_the_help_text() -> None:
    for command, flag in (
        ("explain", "--wiki"),
        ("fix", "--cross-backend"),
        ("parity", "--report"),
    ):
        assert flag in _run_cli(command, "--help").stdout
    assert "--break" in _run_cli("debug", "--help").stdout
    assert "--hotspots" in _run_cli("profile", "--help").stdout


def test_profile_hotspots_runs_end_to_end(tmp_path) -> None:
    path = tmp_path / "work.poly"
    path.write_text(WORK, encoding="utf-8")
    result = _run_cli("profile", str(path), "--hotspots", "--limit", "2")
    assert result.returncode == 0
    assert "hotspots: program functions only" in result.stdout
    assert "work" in result.stdout


def test_document_symbols_are_still_served() -> None:
    state = ServerState()
    state.documents["file:///t.poly"] = ERGONOMIC
    result = handle_request(
        state,
        "textDocument/documentSymbol",
        {"textDocument": {"uri": "file:///t.poly"}},
    )
    assert [symbol["name"] for symbol in result] == ["peek", "main"]
