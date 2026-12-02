"""`sort_by(|a, b| b - a)` must compile: the closure is a comparator."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

SOURCE = """\
fn main() -> i64 {
    let mut v = vec![1, 3, 2];
    v.sort_by(|a, b| b - a);
    println!("{}", v[0]);
    return 0;
}
"""


def _run(tmp_path: Path, backend: str):
    path = tmp_path / "sort.poly"
    path.write_text(SOURCE, encoding="utf-8")
    previous = os.environ.get("POLYGLOT_CLI_SUBPROCESS")
    if backend == "native":
        os.environ["POLYGLOT_CLI_SUBPROCESS"] = "1"
    try:
        return _run_cli("run", str(path), "--backend", backend)
    finally:
        if backend == "native":
            if previous is None:
                del os.environ["POLYGLOT_CLI_SUBPROCESS"]
            else:
                os.environ["POLYGLOT_CLI_SUBPROCESS"] = previous


@pytest.mark.parametrize("backend", ["python", "native"])
def test_descending_comparator(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "3"
