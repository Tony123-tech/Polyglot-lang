"""Result and Option combinators agree on both lowerings."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests._native_parity import parity_backends
from tests.test_interpolation import ROOT

RESULT_CHAIN = """
fn parse(n: i64) -> Result<i64, String> {
    if n > 0 {
        Ok(n)
    } else {
        Err("negative")
    }
}

fn main() -> i64 {
    match parse(2).map(|v| v + 1) {
        Ok(v) => println!("map={}", v),
        Err(e) => println!("map-err={}", e),
    }
    match parse(0).map(|v| v + 1) {
        Ok(v) => println!("map2={}", v),
        Err(e) => println!("map-err={}", e),
    }
    match parse(2).and_then(|v| Ok(v * 3)) {
        Ok(v) => println!("and_then={}", v),
        Err(e) => println!("and-err={}", e),
    }
    match parse(0).and_then(|v| Ok(v * 3)) {
        Ok(v) => println!("and2={}", v),
        Err(e) => println!("and-err={}", e),
    }
    match parse(0).or_else(|_m| Ok(9)) {
        Ok(v) => println!("or_else={}", v),
        Err(e) => println!("or-err={}", e),
    }
    0
}
"""

OPTION_CHAIN = """
fn positive(n: i64) -> Option<i64> {
    if n > 0 {
        Some(n)
    } else {
        None
    }
}

fn main() -> i64 {
    match positive(5).filter(|v| v > 3) {
        Some(v) => println!("filter={}", v),
        None => println!("filter-none"),
    }
    match positive(2).filter(|v| v > 3) {
        Some(v) => println!("filter2={}", v),
        None => println!("filter-none"),
    }
    match positive(4).and_then(|v| Some(v * 2)) {
        Some(v) => println!("and_then={}", v),
        None => println!("and-none"),
    }
    match positive(0).map(|v| v + 1) {
        Some(v) => println!("map={}", v),
        None => println!("map-none"),
    }
    println!("or={}", positive(0).or(Some(8)).unwrap_or(0));
    println!("unwrap_or={}", positive(3).unwrap_or(7));
    println!("unwrap_or_else={}", positive(0).unwrap_or_else(|| 5));
    match positive(2).ok_or("missing") {
        Ok(v) => println!("ok_or={}", v),
        Err(m) => println!("ok_or-err={}", m),
    }
    0
}
"""


def _run(body: str, tmp_path: Path, backend: str) -> subprocess.CompletedProcess[str]:
    program = tmp_path / "main.poly"
    program.write_text(body, encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env.pop("POLYGLOT_CLI_SUBPROCESS", None)
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(program), "--backend", backend],
        check=False,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
    )


def _outputs(body: str, tmp_path: Path) -> dict[str, list[str]]:
    seen: dict[str, list[str]] = {}
    for backend in parity_backends():
        completed = _run(body, tmp_path, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        seen[backend] = [line for line in completed.stdout.splitlines() if line.strip()]
    return seen


def test_result_chains(tmp_path: Path) -> None:
    seen = _outputs(RESULT_CHAIN, tmp_path)
    expected = [
        "map=3",
        "map-err=negative",
        "and_then=6",
        "and-err=negative",
        "or_else=9",
    ]
    assert seen["python"][:5] == expected
    assert seen["native"][:5] == expected


def test_option_chains(tmp_path: Path) -> None:
    seen = _outputs(OPTION_CHAIN, tmp_path)
    expected = [
        "filter=5",
        "filter-none",
        "and_then=8",
        "map-none",
        "or=8",
        "unwrap_or=3",
        "unwrap_or_else=5",
        "ok_or=2",
    ]
    assert seen["python"][:8] == expected
    assert seen["native"][:8] == expected


def test_combinator_parity(tmp_path: Path) -> None:
    for body in (RESULT_CHAIN, OPTION_CHAIN):
        seen = _outputs(body, tmp_path)
        assert seen["python"] == seen["native"], body


MIXED = """
fn pick(o: Option<i64>) -> Result<i64, String> {
    let v = o?;
    Ok(v + 1)
}

fn main() -> i64 {
    0
}
"""

SAME = """
fn half(n: i64) -> Result<i64, String> {
    if n > 0 {
        Ok(n)
    } else {
        Err("zero")
    }
}

fn twice(n: i64) -> Result<i64, String> {
    let v = half(n)?;
    Ok(v * 2)
}

fn main() -> i64 {
    match twice(3) {
        Ok(v) => println!("ok={}", v),
        Err(e) => println!("err={}", e),
    }
    0
}
"""


def test_mixed_question_mark_is_rejected(tmp_path: Path) -> None:
    messages = []
    for backend in parity_backends():
        completed = _run(MIXED, tmp_path, backend)
        assert completed.returncode != 0, backend
        assert "MixedQuestionMark" in completed.stderr, (backend, completed.stderr)
        messages.append(completed.stderr.splitlines()[0])
    assert messages[0] == messages[1]


def test_same_carrier_question_mark_still_works(tmp_path: Path) -> None:
    seen = _outputs(SAME, tmp_path)
    assert seen["python"][:1] == ["ok=6"]
    assert seen["native"][:1] == ["ok=6"]


OPTION_QUESTION = """
fn half(n: i64) -> Option<i64> {
    if n < 2 {
        None
    } else {
        Some(n / 2)
    }
}

fn twice(n: i64) -> Option<i64> {
    let a: i64 = half(n)?;
    let b: i64 = half(a)?;
    Some(a + b)
}

fn main() -> i64 {
    match twice(12) {
        Some(v) => println!("some={}", v),
        None => println!("none"),
    }
    match twice(1) {
        Some(v) => println!("some2={}", v),
        None => println!("none2"),
    }
    0
}
"""


def test_option_question_mark_propagates_none(tmp_path: Path) -> None:
    """`?` on an `Option` leaves the function as `None`; the carrier matches.

    The runtime used to raise `E014` ("`?` cannot unwrap an `Option`") here,
    which made a legal Option-to-Option `?` a run-time panic even though
    `question_marks` allows the carrier and `check` passes.
    """
    seen = _outputs(OPTION_QUESTION, tmp_path)
    assert seen["python"][:2] == ["some=9", "none2"]
    for backend, lines in seen.items():
        assert lines[:2] == ["some=9", "none2"], backend
