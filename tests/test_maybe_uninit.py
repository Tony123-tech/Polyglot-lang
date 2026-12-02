"""`MaybeUninit<T>` holds storage that has no value until one is written.

`write` fills it and `assume_init` reads it back once; reading before a write
fails with "read of uninitialised MaybeUninit" on both backends.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

WRITE_THEN_READ = """\
fn main() -> i64 {
    let mut m = MaybeUninit::<i64>::uninit();
    m.write(5);
    println!("{}", m.assume_init());
    let mut n = MaybeUninit::new("hi");
    println!("{}", n.assume_init());
    return 0;
}
"""

READ_BEFORE_WRITE = """\
fn main() -> i64 {
    let mut m = MaybeUninit::<i64>::uninit();
    println!("{}", m.assume_init());
    return 0;
}
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "m.poly"
    path.write_text(source, encoding="utf-8")
    return path


def _run(tmp_path: Path, source: str, backend: str):
    previous = os.environ.get("POLYGLOT_CLI_SUBPROCESS")
    if backend == "native":
        os.environ["POLYGLOT_CLI_SUBPROCESS"] = "1"
    try:
        return _run_cli("run", str(_write(tmp_path, source)), "--backend", backend)
    finally:
        if backend == "native":
            if previous is None:
                del os.environ["POLYGLOT_CLI_SUBPROCESS"]
            else:
                os.environ["POLYGLOT_CLI_SUBPROCESS"] = previous


@pytest.mark.parametrize("backend", ["python", "native"])
def test_maybe_uninit_write_then_read(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, WRITE_THEN_READ, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:2] == ["5", "hi"]


@pytest.mark.parametrize("backend", ["python", "native"])
def test_maybe_uninit_reads_only_after_write(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, READ_BEFORE_WRITE, backend)
    assert result.returncode != 0, result.stdout
    assert "uninitialised MaybeUninit" in result.stderr
