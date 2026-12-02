"""`ptr::alloc` makes a heap slot; `read`, `write` and `free` go through it.

Copies of the handle alias the same slot: writing through one is visible
through the other. There is no address-of operator yet, so a pointer is a
handle to a slot rather than `&x as *const T`.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

POINTER = """\
fn main() -> i64 {
    let p = ptr::alloc(5);
    println!("{}", ptr::read(p));
    ptr::write(p, 9);
    let q = p;
    ptr::write(q, 11);
    println!("{}", ptr::read(p));
    ptr::free(p);
    return 0;
}
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "p.poly"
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
def test_pointer_reads_and_writes_one_slot(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, POINTER, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:2] == ["5", "11"]
