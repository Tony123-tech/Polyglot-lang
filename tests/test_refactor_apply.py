"""`refactor --apply` rewrites only what it can prove still checks.

Two properties matter more than the rewrite itself: a refused candidate leaves
the file byte-identical, and an accepted candidate leaves a file that compiles
and runs to the same output as before.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from api.cli import main
from backends import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse

DUPLICATE = """\
fn main() -> i64 {
    if true {
        print("same");
        print("same");
    }
    if true {
        print("same");
        print("same");
    }
    0
}
"""

FREE_NAME = """\
fn main() -> i64 {
    let a: i64 = 1;
    if true {
        print("{}", a);
        print("{}", a);
    }
    if true {
        print("{}", a);
        print("{}", a);
    }
    0
}
"""


def _write(tmp_path: Path, text: str, name: str = "main.poly") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _run(path: Path, capsys) -> list[str]:
    get_backend("python", trusted=True).compile(
        parse(lex(path.read_text(encoding="utf-8")))
    )["main"]()
    return capsys.readouterr().out.splitlines()


def test_apply_extracts_a_self_contained_block(tmp_path, capsys):
    path = _write(tmp_path, DUPLICATE)
    before = _run(path, capsys)

    assert main(["refactor", "--apply", str(path)]) == 0
    capsys.readouterr()  # the apply report is not program output

    source = path.read_text(encoding="utf-8")
    assert "fn extracted()" in source
    assert source.count("extracted();") == 2
    assert _run(path, capsys) == before


def test_apply_refuses_a_block_with_a_free_name_and_leaves_the_file(tmp_path, capsys):
    path = _write(tmp_path, FREE_NAME)
    original = path.read_text(encoding="utf-8")

    assert main(["refactor", "--apply", str(path)]) == 0
    out = capsys.readouterr().out

    assert path.read_text(encoding="utf-8") == original
    assert "free-variable" in out
    assert "skipped" in out


def test_apply_says_when_there_is_nothing_to_do(tmp_path, capsys):
    path = _write(tmp_path, "fn main() -> i64 { 0 }\n")

    assert main(["refactor", "--apply", str(path)]) == 0
    assert "nothing to apply" in capsys.readouterr().out


def test_apply_does_not_offer_to_extract_its_own_calls(tmp_path):
    """Two identical `extracted();` calls must not become a new candidate."""

    path = _write(tmp_path, DUPLICATE)

    assert main(["refactor", "--apply", str(path)]) == 0
    # A second pass finds no extraction, so it writes nothing.
    before = path.read_text(encoding="utf-8")
    assert main(["refactor", "--apply", str(path)]) == 0
    assert path.read_text(encoding="utf-8") == before


def test_applied_file_runs_through_the_cli(tmp_path):
    path = _write(tmp_path, DUPLICATE)
    assert main(["refactor", "--apply", str(path)]) == 0

    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path)],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parent.parent,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["same", "same", "same", "same", "0"]
