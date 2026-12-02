"""Workspace manifests: `new --workspace` writes one, `workspace` reads it."""

from __future__ import annotations

from pathlib import Path

from tests.test_f1_cli import _run_cli


def _scaffold(tmp_path: Path) -> Path:
    result = _run_cli("new", str(tmp_path / "ws"), "--workspace")
    assert result.returncode == 0, result.stderr
    return tmp_path / "ws"


def test_new_workspace_writes_a_manifest_and_two_members(tmp_path: Path) -> None:
    root = _scaffold(tmp_path)
    assert "[workspace]" in (root / "polyglot.toml").read_text()
    for name in ("core", "app"):
        assert (root / name / "polyglot.toml").is_file()
        assert (root / name / "src" / "main.poly").is_file()


def test_workspace_list_names_the_members(tmp_path: Path) -> None:
    root = _scaffold(tmp_path)
    result = _run_cli("workspace", "list", "--root", str(root))
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0].startswith("core  ")
    assert lines[1].startswith("app  ")
    assert "src/main.poly" in lines[0]


def test_workspace_check_accepts_every_member(tmp_path: Path) -> None:
    root = _scaffold(tmp_path)
    result = _run_cli("workspace", "check", "--root", str(root))
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["core: ok", "app: ok"]


def test_workspace_check_reports_the_failing_member(tmp_path: Path) -> None:
    root = _scaffold(tmp_path)
    (root / "app" / "src" / "main.poly").write_text(
        "fn main() -> i64 {\n    let mut xs: Vec<i64> = vec![1];\n"
        "    let n: i64 = xs.len();\n    return n;\n}\n",
        encoding="utf-8",
    )
    result = _run_cli("workspace", "check", "--root", str(root))
    assert result.returncode == 1
    lines = result.stdout.splitlines()
    assert lines[:2] == ["core: ok", "app: failed"]
    assert "E001" in result.stderr
    assert lines[-1] == "error: 1 of 2 members failed"


def test_a_missing_member_is_a_manifest_error(tmp_path: Path) -> None:
    root = _scaffold(tmp_path)
    (root / "polyglot.toml").write_text('[workspace]\nmembers = ["core", "ghost"]\n')
    result = _run_cli("workspace", "list", "--root", str(root))
    assert result.returncode == 2
    assert "member 'ghost' is not a directory" in result.stderr


def test_plain_new_still_writes_one_file(tmp_path: Path) -> None:
    result = _run_cli("new", str(tmp_path / "solo"))
    assert result.returncode == 0, result.stderr
    solo = tmp_path / "solo"
    assert (solo / "main.poly").is_file()
    assert not (solo / "polyglot.toml").exists()
