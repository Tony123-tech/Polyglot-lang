"""`catch_unwind`: a language panic becomes a value the program can inspect."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

BOOM = """\
fn boom() -> i64 {
    panic("boom");
    return 0;
}
"""

RECOVER = (
    BOOM
    + """
fn main() -> i64 {
    let bad = catch_unwind(|| boom());
    match bad { Ok(v) => println!("ok {}", v), Err(e) => println!("err {}", e) }
    let ok = catch_unwind(|| 7);
    match ok { Ok(v) => println!("ok {}", v), Err(e) => println!("err {}", e) }
    return 0;
}
"""
)

OK_ONLY = (
    BOOM
    + """
fn main() -> i64 {
    match catch_unwind(|| 7) { Ok(v) => v, Err(e) => { println!("{}", e); 0 } }
}
"""
)

PROPAGATE = (
    BOOM
    + """
fn guarded() -> Result<i64, String> {
    let v = catch_unwind(|| boom())?;
    return Ok(v);
}

fn main() -> i64 {
    match guarded() { Ok(v) => v, Err(e) => { println!("{}", e); 0 } }
}
"""
)

CONTEXT = (
    BOOM
    + """
fn main() -> i64 {
    match catch_unwind(|| boom()).context("guarding") {
        Ok(v) => v,
        Err(e) => { println!("{}", e); 0 }
    }
}
"""
)

UNRECOVERED = (
    BOOM
    + """
fn main() -> i64 {
    println!("{}", boom());
    return 0;
}
"""
)


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "c.poly"
    path.write_text(source, encoding="utf-8")
    return path


def _run(tmp_path: Path, source: str, backend: str):
    # Native prints and panics from Rust, outside any in-process capture; a
    # real subprocess gives both backends the same pipe.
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
def test_recovered_panic_is_an_err_and_execution_continues(
    tmp_path: Path, backend: str
) -> None:
    result = _run(tmp_path, RECOVER, backend)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[:2] == ["err boom", "ok 7"]


@pytest.mark.parametrize("backend", ["python", "native"])
def test_no_panic_leaves_the_value(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, OK_ONLY, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "7"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_recovered_error_propagates_with_question_mark(
    tmp_path: Path, backend: str
) -> None:
    result = _run(tmp_path, PROPAGATE, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "boom"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_context_names_the_recovered_panic(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, CONTEXT, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "guarding: boom"


def test_an_uncaught_panic_still_stops_the_program(tmp_path: Path) -> None:
    """Recovery is opt-in: outside `catch_unwind` a panic remains fatal."""
    result = _run(tmp_path, UNRECOVERED, "python")
    assert result.returncode != 0
    assert "E002" in result.stderr
    assert "boom" in result.stderr
