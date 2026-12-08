"""Regressions from the fifth bugs.md audit sweep (BUG-28).

`ResultErr` used to hard-code `Err::<i64, PyErr>` whenever no function-level
`Result` annotation was in scope. A closure, bare block or match whose `Ok`
arm carried a non-`i64` payload then failed to compile with E0308. The codegen
now derives `T` from the annotation, the closure return type or the sibling
`Ok` arm, and only falls back to `i64` when nothing constrains the type.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

ANNOTATED_CLOSURE = """
fn main() -> i64 {
    let f = |x: i64| -> Result<String, String> {
        if x > 0 { Err("bad".to_string()) } else { Ok("ok".to_string()) }
    };
    match f(1) { Ok(v) => println!("{}", v), Err(e) => println!("{}", e) }
    0
}
"""

INFERRED_CLOSURE = """
fn main() -> i64 {
    let f = |x: i64| if x > 0 { Err("bad".to_string()) } else { Ok("ok".to_string()) };
    match f(1) { Ok(v) => println!("{}", v), Err(e) => println!("{}", e) }
    0
}
"""

BARE_BLOCK = """
fn main() -> i64 {
    let r = { if true { Err("block".to_string()) } else { Ok("ok".to_string()) } };
    match r { Ok(v) => println!("{}", v), Err(e) => println!("{}", e) }
    0
}
"""

MATCH_ARMS = """
fn main() -> i64 {
    let r = match 1 { 0 => Ok("zero".to_string()), _ => Err("other".to_string()) };
    match r { Ok(v) => println!("{}", v), Err(e) => println!("{}", e) }
    0
}
"""


def _run(tmp_path: Path, source: str, backend: str):
    path = tmp_path / "audit.poly"
    path.write_text(source, encoding="utf-8")
    previous = os.environ.get("POLYGLOT_CLI_SUBPROCESS")
    if backend == "native":
        os.environ["POLYGLOT_CLI_SUBPROCESS"] = "1"
    try:
        return _run_cli("run", str(path), "--backend", backend)
    finally:
        if backend == "native":
            if previous is None:
                os.environ.pop("POLYGLOT_CLI_SUBPROCESS", None)
            else:
                os.environ["POLYGLOT_CLI_SUBPROCESS"] = previous


@pytest.mark.parametrize("backend", ["python", "native"])
@pytest.mark.native
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (ANNOTATED_CLOSURE, "bad"),
        (INFERRED_CLOSURE, "bad"),
        (BARE_BLOCK, "block"),
        (MATCH_ARMS, "other"),
    ],
)
def test_result_err_in_unannotated_scope(
    tmp_path: Path, backend: str, source: str, expected: str
) -> None:
    result = _run(tmp_path, source, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == expected
