"""`PhantomData<T>` is a zero-cost marker the language can now carry.

The marker holds no value; its only job is to name a type parameter in a
struct. It is Copy for every `T`, and `{:?}` prints one word on both backends
so the host's fully-qualified type path never leaks into program output.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

HOLDER = """\
#[derive(Debug, Copy, Clone)]
struct Holder {
    marker: PhantomData<Vec<i64>>,
    x: i64,
}

fn main() -> i64 {
    let a = Holder { marker: PhantomData::<Vec<i64>>, x: 1 };
    let b = a;
    println!("{:?}", a);
    return b.x;
}
"""

BARE = """\
fn main() -> i64 {
    let m = PhantomData::<i64>;
    println!("{:?}", m);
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
def test_a_marker_field_is_carried_and_copy(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, HOLDER, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "Holder { marker: PhantomData, x: 1 }"
    assert result.stdout.splitlines()[1] == "1"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_a_bare_marker_prints_one_word(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, BARE, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "PhantomData"
