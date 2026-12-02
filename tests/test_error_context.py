"""Error context chains: `Result::context` on both lowerings."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

BASE = """\
fn dig(s: String) -> Result<i64, String> {
    if s == "ok" { return Ok(7); }
    return Err("bad digit");
}
"""

CHAIN = (
    BASE
    + """
fn load(s: String) -> Result<i64, String> {
    let v = dig(s).context("reading config").context("outer")?;
    return Ok(v);
}

fn main() -> i64 {
    match load("x") { Ok(v) => v, Err(e) => { println!("{}", e); 0 } }
}
"""
)

OK_PATH = (
    BASE
    + """
fn main() -> i64 {
    match dig("ok").context("reading config") { Ok(v) => v, Err(e) => { println!("{}", e); 0 } }
}
"""
)

SINGLE = (
    BASE
    + """
fn main() -> i64 {
    match dig("x").context("reading config") { Ok(v) => v, Err(e) => { println!("{}", e); 0 } }
}
"""
)

BARE = (
    BASE
    + """
fn main() -> i64 {
    match dig("x") { Ok(v) => v, Err(e) => { println!("{}", e); 0 } }
}
"""
)


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "e.poly"
    path.write_text(source, encoding="utf-8")
    return path


def _run(tmp_path: Path, source: str, backend: str):
    # Native prints from Rust straight to the process's own stdout, which an
    # in-process capture cannot see; give it a real process boundary so both
    # backends' output ends up in the same pipe.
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
def test_single_context_names_the_layer(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, SINGLE, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "reading config: bad digit"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_chained_context_is_outer_to_inner(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, CHAIN, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "outer: reading config: bad digit"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_context_on_ok_leaves_the_value(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, OK_PATH, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "7"


@pytest.mark.parametrize("backend", ["python", "native"])
def test_err_in_a_match_expression_is_the_message(tmp_path: Path, backend: str) -> None:
    """The expression form must bind the message too, not the host exception."""
    result = _run(tmp_path, BARE, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "bad digit"
