"""DX batch 1: source frames under the five-line diagnostic format."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from api.frames import annotated_frame, code_frame, offset_to_line_col, ownership_frames
from backends.borrow_checker import check_program_borrows
from backends.move_check import MoveError
from compiler.core.lexer import lex
from compiler.core.parser import parse

ROOT = Path(__file__).resolve().parent.parent


def _run_source_cli(
    source: str, cmd: str = "check", *args: str
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    pythonpath = str(ROOT)
    if env.get("PYTHONPATH"):
        pythonpath = pythonpath + os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = pythonpath
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "t.poly"
        path.write_text(source, encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-m", "api.cli", cmd, *args, str(path)],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )


def test_offset_to_line_col_is_one_based_line_and_zero_based_column():
    source = "ab\ncd\n"
    assert offset_to_line_col(source, 0) == (1, 0)
    assert offset_to_line_col(source, 3) == (2, 0)
    assert offset_to_line_col(source, 4) == (2, 1)


def test_code_frame_places_caret_under_the_span():
    source = "fn main() -> i64 {\n    let x = 1;\n    x\n}\n"
    frame = code_frame(source, 32, 33, label="here")
    lines = frame.splitlines()
    assert lines[0].strip() == "|"
    assert any(line.startswith("2 |") for line in lines)
    assert "^" in frame
    # The caret sits under the column the span starts at, not at column zero.
    caret = next(line for line in lines if "^" in line)
    gutter = len(next(line for line in lines if line.startswith("1 |")).split(" ")[0])
    assert caret.index("^") == gutter + 3 + offset_to_line_col(source, 32)[1]


def test_code_frame_refuses_an_offset_past_the_end_of_the_line():
    source = "x\n"
    assert code_frame(source, 1) == ""


def test_code_frame_marks_a_span_that_continues_below():
    source = "let x = foo(\n    1,\n);\n"
    frame = code_frame(source, 4, 14)
    assert "span continues to line 2" in frame


def test_annotated_frame_keeps_annotations_on_separate_lines_apart():
    source = "a\nb\nc\nd\n"
    frame = annotated_frame(source, [(0, 1, "first"), (6, 7, "second")], context=0)
    assert "first" in frame and "second" in frame
    assert frame.index("first") < frame.index("second")


def _e009(source: str) -> Exception:
    program = parse(lex(source))
    with_error: Exception | None = None
    try:
        check_program_borrows(program)
    except MoveError as error:
        with_error = error
    assert with_error is not None, "expected E009"
    return with_error


MOVE_THEN_USE = """fn take(s: String) -> i64 { s.len() as i64 }
fn main() -> i64 {
    let text = String::from("hi");
    take(text);
    println!("{}", text);
    0
}
"""

DROP_THEN_USE = """fn main() -> i64 {
    let s = String::from("hi");
    drop(s);
    println!("{}", s);
    0
}
"""

DOUBLE_DROP = """fn main() -> i64 {
    let s = String::from("hi");
    drop(s);
    drop(s);
    0
}
"""


def test_ownership_frames_show_both_sites_for_a_move():
    frame = ownership_frames(_e009(MOVE_THEN_USE), MOVE_THEN_USE, name="text")
    assert "moved here" in frame
    assert "used after move" in frame
    assert "..." not in frame  # adjacent lines share one excerpt


def test_ownership_frames_show_release_and_use_for_a_drop():
    frame = ownership_frames(_e009(DROP_THEN_USE), DROP_THEN_USE, name="s")
    assert "released here" in frame
    assert "used after drop" in frame
    # The caret is under the binding, not under `drop`.
    caret_text = next(line for line in frame.splitlines() if "released here" in line)
    assert caret_text.rstrip().endswith("^ released here")


def test_ownership_frames_show_release_and_release_again_for_a_double_drop():
    frame = ownership_frames(_e009(DOUBLE_DROP), DOUBLE_DROP, name="s")
    assert "released here" in frame
    assert "released again" in frame


def test_ownership_frames_decline_a_span_from_another_source():
    error = _e009(MOVE_THEN_USE)
    other = MOVE_THEN_USE.replace("text", "teXt")
    assert ownership_frames(error, other, name="text") == ""


def test_ownership_frames_print_separate_excerpts_when_the_sites_are_far_apart():
    source = MOVE_THEN_USE.replace(
        "    take(text);",
        "\n".join(["    take(text);"] + ["    let pad = 1;" for _ in range(8)]),
    )
    error = _e009(source)
    frame = ownership_frames(error, source, name="text")
    assert "..." in frame


def test_cli_text_output_keeps_five_lines_then_a_frame():
    result = _run_source_cli(MOVE_THEN_USE)
    assert result.returncode == 1
    lines = result.stderr.splitlines()
    assert lines[0].startswith("error[E009]")
    assert any(line.strip().startswith("at: line ") for line in lines)
    assert any("moved here" in line for line in lines)
    assert any("used after move" in line for line in lines)
    assert result.stdout == ""


def test_cli_json_output_carries_no_frame():
    result = _run_source_cli(MOVE_THEN_USE, "check", "--error-format", "json")
    assert result.returncode == 1
    assert "moved here" not in result.stderr
    assert result.stderr.lstrip().startswith("{")


@pytest.fixture(autouse=True)
def _english_diagnostics(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the English diagnostic block these tests assert (SPEC 8.23)."""
    monkeypatch.setenv("POLYGLOT_LANG", "en")
