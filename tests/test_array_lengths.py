"""An array type declares a length, and the initialiser has to match it."""

from __future__ import annotations

from pathlib import Path

from tests.test_f1_cli import _run_cli


def _program(tmp_path: Path, body: str, prelude: str = "") -> Path:
    path = tmp_path / "main.poly"
    path.write_text(prelude + "fn main() -> i64 {\n" + body + "\n}\n", encoding="utf-8")
    return path


def test_matching_literal_length_is_accepted(tmp_path: Path) -> None:
    path = _program(tmp_path, "let a: [i64; 4] = [1, 2, 3, 4];\nprintln!(a[0]);\n0")
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert "1" in result.stdout.split()


def test_too_few_elements_is_rejected(tmp_path: Path) -> None:
    path = _program(tmp_path, "let a: [i64; 4] = [1, 2, 3];\n0")
    result = _run_cli("check", str(path))
    assert result.returncode != 0
    output = result.stdout + result.stderr
    assert "array length is 4" in output
    assert "3 element(s)" in output


def test_the_repeat_form_is_checked_too(tmp_path: Path) -> None:
    path = _program(tmp_path, "let a: [i64; 2] = [0; 5];\n0")
    result = _run_cli("check", str(path))
    assert result.returncode != 0
    assert "5 element(s)" in result.stdout + result.stderr


def test_a_const_length_is_resolved_before_checking(tmp_path: Path) -> None:
    path = _program(
        tmp_path,
        "let a: [i64; N] = [1, 2, 3];\n0",
        prelude="const N: i64 = 4;\n",
    )
    result = _run_cli("check", str(path))
    assert result.returncode != 0
    assert "array length is 4" in result.stdout + result.stderr


def test_the_repeat_form_with_a_const_length_runs(tmp_path: Path) -> None:
    path = _program(
        tmp_path,
        "let a: [i64; N] = [7; N];\nprintln!(a[0]);\n0",
        prelude="const N: i64 = 3;\n",
    )
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert "7" in result.stdout.split()


def test_a_non_literal_initialiser_is_left_alone(tmp_path: Path) -> None:
    # A call has no length known while compiling, so nothing is guessed.
    path = _program(
        tmp_path,
        "let a: [i64; 2] = make();\nprintln!(a[0]);\n0",
        prelude="fn make() -> [i64; 2] {\n    [1, 2]\n}\n",
    )
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
