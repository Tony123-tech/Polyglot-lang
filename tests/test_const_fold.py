"""Integer arithmetic over literals is folded, and cannot wrap."""

from __future__ import annotations

from pathlib import Path

from tests.test_f1_cli import _run_cli


def _program(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "main.poly"
    path.write_text("fn main() -> i64 {\n" + body + "\n}\n", encoding="utf-8")
    return path


def test_folded_literals_keep_their_value(tmp_path: Path) -> None:
    path = _program(tmp_path, "println!(1 + 2 * 3);\n7")
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert "7" in result.stdout.split()


def test_addition_past_i64_max_is_rejected(tmp_path: Path) -> None:
    path = _program(tmp_path, "let n = 9223372036854775807 + 1;\nn")
    result = _run_cli("check", str(path))
    assert result.returncode != 0
    output = result.stdout + result.stderr
    assert "overflows i64" in output
    assert "while compiling" in output


def test_multiplication_past_i64_max_is_rejected(tmp_path: Path) -> None:
    path = _program(tmp_path, "let n = 4000000000 * 4000000000;\nn")
    result = _run_cli("check", str(path))
    assert result.returncode != 0
    assert "overflows i64" in result.stdout + result.stderr


def test_every_backend_rejects_the_same_constant(tmp_path: Path) -> None:
    path = _program(tmp_path, "0")
    path.write_text(
        "fn main() -> i64 {\nprintln!(9223372036854775807 + 1);\n0\n}\n",
        encoding="utf-8",
    )
    for backend in ("python", "wasm", "zig"):
        result = _run_cli("build", str(path), "--backend", backend)
        assert result.returncode != 0, backend
        assert "overflows i64" in result.stdout + result.stderr


def test_runtime_arithmetic_is_left_alone(tmp_path: Path) -> None:
    path = _program(tmp_path, "let a = 9223372036854775807;\nprintln!(a + 1);\n0")
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr


def test_nested_constant_inside_a_cast_is_folded(tmp_path: Path) -> None:
    path = _program(tmp_path, "let n = (2 + 3) * 4;\nprintln!(n);\n0")
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert "20" in result.stdout.split()
