"""static_assert! checks a constant condition while compiling."""

from __future__ import annotations

import json
from pathlib import Path

from tests.test_f1_cli import _run_cli


def _program(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "main.poly"
    path.write_text("fn main() -> i64 {\n" + body + "\n}\n", encoding="utf-8")
    return path


def test_true_condition_compiles_to_nothing(tmp_path: Path) -> None:
    path = _program(tmp_path, 'static_assert!(1 + 1 == 2, "math");\nprintln!(7);\n0')
    result = _run_cli("run", str(path))
    assert result.returncode == 0, result.stderr
    assert "7" in result.stdout.split()


def test_false_condition_stops_the_build(tmp_path: Path) -> None:
    path = _program(tmp_path, 'static_assert!(1 + 1 == 3, "math broke");\n0')
    result = _run_cli("check", str(path), "--json")
    assert result.returncode != 0
    assert "math broke" in result.stdout


def test_negation_and_comparisons(tmp_path: Path) -> None:
    path = _program(
        tmp_path,
        "static_assert!(!(2 > 3));\n"
        'static_assert!("abc" == "abc");\n'
        "static_assert!(true && !false);\n"
        "0",
    )
    result = _run_cli("check", str(path))
    assert result.returncode == 0, result.stderr


def test_non_constant_condition_is_rejected(tmp_path: Path) -> None:
    path = _program(tmp_path, "let n = 3;\nstatic_assert!(n == 3);\n0")
    result = _run_cli("check", str(path), "--json")
    assert result.returncode != 0
    assert "constant" in json.dumps(json.loads(result.stdout))


def test_message_must_be_a_literal(tmp_path: Path) -> None:
    path = _program(tmp_path, "static_assert!(true, 1);\n0")
    result = _run_cli("check", str(path), "--json")
    assert result.returncode != 0
    assert "message" in result.stdout


def test_expression_position_is_rejected(tmp_path: Path) -> None:
    path = _program(tmp_path, "let v = static_assert!(true);\nv")
    result = _run_cli("check", str(path), "--json")
    assert result.returncode != 0
    assert "statement" in result.stdout


def test_every_backend_sees_no_statement(tmp_path: Path) -> None:
    path = _program(tmp_path, "static_assert!(2 * 3 == 6);\n0")
    for backend in ("python", "wasm", "zig"):
        result = _run_cli("build", str(path), "--backend", backend)
        assert result.returncode == 0, (backend, result.stderr)
