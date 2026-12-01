"""Batch 21: impl Trait returns and the stdin/result-file exec surface."""

from __future__ import annotations

import json

from tests.test_f1_cli import _run_cli


def test_impl_trait_return_runs(tmp_path) -> None:
    path = tmp_path / "main.poly"
    path.write_text("fn make() -> impl Clone { 1 }\nfn main() -> i64 { make() }\n")
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert result.stdout.strip().splitlines()[-1] == "1"


def test_exec_writes_a_result_file(tmp_path) -> None:
    path = tmp_path / "main.poly"
    path.write_text("fn main() -> i64 { 1 }\n")
    out = tmp_path / "result.json"
    result = _run_cli("exec", str(path), "--result-file", str(out))
    assert result.returncode == 0
    payload = json.loads(out.read_text())
    assert payload["ok"] is True
    assert payload["return_value"] == 1


def test_exec_reads_stdin(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "sys.stdin", __import__("io").StringIO("fn main() -> i64 { 7 }\n")
    )
    result = _run_cli("exec", "--stdin")
    assert result.returncode == 0


def test_compile_reads_stdin(monkeypatch) -> None:
    monkeypatch.setattr(
        "sys.stdin", __import__("io").StringIO("fn main() -> i64 { 1 }\n")
    )
    result = _run_cli("compile", "--stdin", "--backend", "python", "--trusted")
    assert result.returncode == 0


def test_run_error_format_json(tmp_path) -> None:
    path = tmp_path / "main.poly"
    path.write_text(
        "fn main() -> i64 {\n    let xs: Vec<i64> = Vec::new();\n    xs.len()\n}\n"
    )
    result = _run_cli("run", str(path), "--error-format", "json")
    assert result.returncode == 1
    payload = json.loads(result.stderr.strip().splitlines()[-1])
    assert payload["code"] == "E001"
