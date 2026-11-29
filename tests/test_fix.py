"""DX batch 1: `polyglot fix` applies only compiler-produced edits."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from api.fix import FixRefused, apply_edits, resolve_edits

ROOT = Path(__file__).resolve().parent.parent


def _insert(offset: int, text: str) -> dict:
    return {
        "range": {
            "start": {"line": 0, "character": offset},
            "end": {"line": 0, "character": offset},
        },
        "newText": text,
    }


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    pythonpath = str(ROOT)
    if env.get("PYTHONPATH"):
        pythonpath = pythonpath + os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = pythonpath
    return subprocess.run(
        [sys.executable, "-m", "api.cli", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


TYPE_ERROR = "fn main() -> i64 {\n    let x: i64 = 1 as usize;\n    x\n}\n"
MOVE_THEN_USE = """fn take(s: String) -> i64 { s.len() as i64 }
fn main() -> i64 {
    let text = String::from("hi");
    take(text);
    println!("{}", text);
    0
}
"""
NON_TERMINATING = "#[terminates]\nfn f(n: i64) -> i64 { f(n) }\n"
SYNTAX_ERROR = "fn main() -> i64 {\n    0\n"


def test_apply_edits_inserts_at_a_position():
    assert apply_edits("ab", [_insert(1, "X")]) == "aXb"


def test_apply_edits_orders_edits_and_keeps_offsets_stable():
    edits = [_insert(2, "Y"), _insert(1, "X")]
    assert apply_edits("ab", edits) == "aXbY"


def test_apply_edits_replaces_a_range():
    edit = {
        "range": {
            "start": {"line": 0, "character": 0},
            "end": {"line": 0, "character": 2},
        },
        "newText": "ZZ",
    }
    assert apply_edits("abcd", [edit]) == "ZZcd"


def test_apply_edits_refuses_overlapping_edits():
    edits = [
        {
            "range": {
                "start": {"line": 0, "character": 0},
                "end": {"line": 0, "character": 2},
            },
            "newText": "A",
        },
        {
            "range": {
                "start": {"line": 0, "character": 1},
                "end": {"line": 0, "character": 3},
            },
            "newText": "B",
        },
    ]
    with pytest.raises(FixRefused, match="overlap"):
        apply_edits("abcd", edits)


def test_resolve_edits_rejects_an_edit_without_a_range():
    with pytest.raises(FixRefused, match="no range"):
        resolve_edits("ab", [{"newText": "X"}])


def test_resolve_edits_rejects_an_edit_without_text():
    edit = {
        "range": {
            "start": {"line": 0, "character": 0},
            "end": {"line": 0, "character": 1},
        }
    }
    with pytest.raises(FixRefused, match="no text"):
        resolve_edits("ab", [edit])


def test_describe_names_the_action_and_the_line():
    edit = resolve_edits(
        "ab\ncd\n",
        [
            {
                "range": {
                    "start": {"line": 1, "character": 1},
                    "end": {"line": 1, "character": 1},
                },
                "newText": "X",
            }
        ],
    )[0]
    assert edit.describe("ab\ncd\n") == 'line 2, column 2: insert "X"'


def test_fix_applies_the_e001_cast_and_leaves_a_clean_file(tmp_path: Path):
    path = tmp_path / "bad.poly"
    path.write_text(TYPE_ERROR, encoding="utf-8")
    result = _run("fix", str(path))
    assert result.returncode == 0
    assert "fixed" in result.stdout
    text = path.read_text(encoding="utf-8")
    assert "as usize as i64" in text
    assert _run("check", str(path)).returncode == 0


def test_fix_check_reports_without_writing(tmp_path: Path):
    path = tmp_path / "bad.poly"
    path.write_text(TYPE_ERROR, encoding="utf-8")
    result = _run("fix", str(path), "--check")
    assert result.returncode == 1
    assert "would" in result.stdout
    assert path.read_text(encoding="utf-8") == TYPE_ERROR


def test_fix_is_a_no_op_on_a_clean_file(tmp_path: Path):
    path = tmp_path / "good.poly"
    path.write_text("fn main() -> i64 {\n    0\n}\n", encoding="utf-8")
    result = _run("fix", str(path))
    assert result.returncode == 0
    assert "nothing to fix" in result.stdout


def test_fix_leaves_a_file_alone_when_the_hint_has_no_edit(tmp_path: Path):
    path = tmp_path / "loop.poly"
    path.write_text(NON_TERMINATING, encoding="utf-8")
    result = _run("fix", str(path))
    assert result.returncode == 1
    assert "no safe edit" in result.stderr
    assert path.read_text(encoding="utf-8") == NON_TERMINATING


def test_fix_leaves_a_file_that_does_not_parse_alone(tmp_path: Path):
    path = tmp_path / "broken.poly"
    path.write_text(SYNTAX_ERROR, encoding="utf-8")
    result = _run("fix", str(path))
    assert result.returncode == 1
    assert path.read_text(encoding="utf-8") == SYNTAX_ERROR


def test_fix_inserts_the_clone_for_a_use_after_move(tmp_path: Path):
    path = tmp_path / "move.poly"
    path.write_text(MOVE_THEN_USE, encoding="utf-8")
    result = _run("fix", str(path))
    assert result.returncode == 0
    assert "take(text.clone());" in path.read_text(encoding="utf-8")
    assert _run("check", str(path)).returncode == 0
