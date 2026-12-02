"""`Box<T>`, `Rc<T>` and `Arc<T>` are owning pointers on both backends.

Native stores a real `Box`/`Arc`; Python stores the value plus a counter for
the shared handles. In both cases `*x` reads through the pointer and a struct
may hold one as a field.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

BOX = """\
struct Holder { b: Box<Vec<i64>>, s: Box<String> }

fn main() -> i64 {
    let h = Holder { b: Box::new(vec![1, 2, 3]), s: Box::new("hi") };
    println!("{} {}", h.b.len(), *h.s);
    let n = Box::new(4);
    println!("{}", *n);
    return 0;
}
"""

SHARED = """\
struct H { r: Rc<i64>, a: Arc<String> }

fn main() -> i64 {
    let h = H { r: Rc::new(5), a: Arc::new("hi") };
    println!("{} {}", *h.r, *h.a);
    let copy = h.r.clone();
    println!("{}", Rc::strong_count(&h.r));
    return *copy;
}
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "o.poly"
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
def test_box_reads_through_and_holds_fields(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, BOX, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:2] == ["3 hi", "4"]


@pytest.mark.parametrize("backend", ["python", "native"])
def test_shared_handles_count_and_read_through(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, SHARED, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:3] == ["5 hi", "2", "5"]
