"""`lint --fix` applies only the two fixes it can prove, and re-checks the file."""

from __future__ import annotations

from pathlib import Path

from api.cli import main

UNUSED_LITERAL = """\
fn main() -> i64 {
    let unused: i64 = 42;
    let used: i64 = 7;
    used
}
"""

UNUSED_IMPURE = """\
fn produce() -> i64 {
    42
}

fn main() -> i64 {
    let unused: i64 = produce();
    0
}
"""

INLINE_HINT = """\
fn twice(x: i64) -> i64 {
    x + x
}

fn main() -> i64 {
    twice(1) + twice(2)
}
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "main.poly"
    path.write_text(text, encoding="utf-8")
    return path


def test_fix_removes_an_unused_literal_binding(tmp_path, capsys):
    path = _write(tmp_path, UNUSED_LITERAL)

    assert main(["lint", "--fix", str(path)]) == 0
    err = capsys.readouterr().err

    source = path.read_text(encoding="utf-8")
    assert "unused" not in source
    assert "let used: i64 = 7;" in source
    assert "removed an unused literal binding" in err
    assert main(["check", str(path)]) == 0


def test_fix_refuses_an_initialiser_that_calls(tmp_path, capsys):
    path = _write(tmp_path, UNUSED_IMPURE)
    original = path.read_text(encoding="utf-8")

    assert main(["lint", "--fix", str(path)]) == 0
    err = capsys.readouterr().err

    assert path.read_text(encoding="utf-8") == original
    assert "could change the program" in err
    assert "nothing was written" not in err or "nothing to fix" in err


def test_fix_adds_an_inline_attribute(tmp_path, capsys):
    path = _write(tmp_path, INLINE_HINT)

    assert main(["lint", "--fix", str(path)]) == 0
    err = capsys.readouterr().err

    source = path.read_text(encoding="utf-8")
    assert "#[inline]" in source
    assert source.index("#[inline]") < source.index("fn twice")
    assert "inserted" in err
    assert main(["check", str(path)]) == 0

    capsys.readouterr()
    assert main(["lint", str(path)]) == 0
    assert "inline-hint" not in capsys.readouterr().err


def test_fix_on_a_clean_file_says_nothing_to_fix(tmp_path, capsys):
    path = _write(tmp_path, "fn main() -> i64 { 0 }\n")

    assert main(["lint", "--fix", str(path)]) == 0
    assert "nothing to fix" in capsys.readouterr().err
