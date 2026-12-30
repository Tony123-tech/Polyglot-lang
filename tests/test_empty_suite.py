"""An empty block body is legal, and both Python paths must still say something.

`loop { }` bodies, `if x > 0 { }`, `while i < n { }`, `for i in 0..0 { }` and an
arm spelled `1 => { },` are all legal Polyglot: a block runs statements and has
no tail, so an empty one contributes nothing. Both Python emitters used to print
the header and then dedent straight out of it, which is not Python:

```python
if (x > 0):
return x
```

The reference crashed inside `compile(module, "<polyglot>", "exec")` with
`ValueError: empty body on If`, surfaced to the user as a bare host error with
no position; the Python lane produced a module that only failed later, at
`exec`, with `IndentationError`. The fix on each side is the same statement --
`pass` -- and this file pins both.
"""

from __future__ import annotations

import ast
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from compiler.lowering import driver
from compiler.lowering.codegen.python_lane import PythonLane

EMPTY_IF = """\
fn main() -> i64 {
    let x = 1;
    if x > 0 {
    }
    x
}
"""

EMPTY_ELSE = """\
fn main() -> i64 {
    let mut x = 1;
    if x > 5 {
        x = 2;
    } else {
    }
    x
}
"""

EMPTY_WHILE = """\
fn main() -> i64 {
    let mut i = 0;
    while i < 0 {
    }
    i + 1
}
"""

EMPTY_FOR = """\
fn main() -> i64 {
    for i in 0..0 {
    }
    1
}
"""

EMPTY_ARM = """\
fn main() -> i64 {
    let v = 1;
    let mut total = 0;
    match v {
        1 => { },
        _ => { total = 3; },
    };
    total + v
}
"""

EMPTY_ARM_LAST = """\
fn main() -> i64 {
    let v = 7;
    let mut total = 0;
    match v {
        1 => { total = 5; },
        _ => { },
    };
    total + v
}
"""

DEFER_ONLY_BLOCK = """\
fn main() -> i64 {
    let mut n = 0;
    {
        defer n = n + 1;
    }
    n
}
"""

CASES = {
    "empty_if": (EMPTY_IF, "1"),
    "empty_else": (EMPTY_ELSE, "1"),
    "empty_while": (EMPTY_WHILE, "1"),
    "empty_for": (EMPTY_FOR, "1"),
    "empty_arm": (EMPTY_ARM, "1"),
    "empty_arm_last": (EMPTY_ARM_LAST, "7"),
}

BLOCK_NODES = (ast.If, ast.While, ast.For, ast.With, ast.Try, ast.FunctionDef)


def _emit_to_file(tmp_path: Path, source: str, name: str) -> Path:
    path = tmp_path / f"{name}.poly"
    path.write_text(source, encoding="utf-8")
    return path


def _lane(source: str) -> tuple[str, str, str]:
    code = PythonLane().emit(driver.lower_text(source))
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return result.stdout.strip(), result.stderr.strip(), code


def _reference(tmp_path: Path, source: str, name: str) -> str:
    finished = subprocess.run(
        [
            sys.executable,
            "-m",
            "api.cli",
            "run",
            str(_emit_to_file(tmp_path, source, name)),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert finished.returncode == 0, finished.stderr
    return finished.stdout.strip()


@pytest.mark.parametrize("name", sorted(CASES))
def test_an_empty_body_runs_on_both_paths(tmp_path: Path, name: str) -> None:
    source, expected = CASES[name]
    assert _reference(tmp_path, source, name) == expected
    stdout, stderr, _ = _lane(source)
    assert stderr == ""
    assert stdout == expected


def test_a_defer_only_block_still_has_a_suite(tmp_path: Path) -> None:
    """The `defer` marker is not a statement, so its block can empty out.

    Both Python paths lower it now — the lane to `try`/`finally` and the
    reference translator to the same shape — so the block is checked on each,
    and the reference's `finally` is the suite Python needs under the header.
    """
    stdout, stderr, code = _lane(DEFER_ONLY_BLOCK)
    assert stderr == ""
    assert stdout == "1"
    assert "finally:" in code
    assert _reference(tmp_path, DEFER_ONLY_BLOCK, "defer_only") == "1"


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_lane_emits_a_suite_for_every_block(name: str) -> None:
    """The bug was a header with nothing under it, so check the emitted tree."""
    _, _, code = _lane(CASES[name][0])
    tree = ast.parse(code)  # raises SyntaxError on a suite-less header
    for node in ast.walk(tree):
        if isinstance(node, BLOCK_NODES):
            assert node.body, f"{type(node).__name__} has no body"


def test_the_reference_no_longer_raises_a_host_error(tmp_path: Path) -> None:
    """The user-visible symptom was `error: empty body on If`, not a diagnostic."""
    finished = subprocess.run(
        [
            sys.executable,
            "-m",
            "api.cli",
            "run",
            str(_emit_to_file(tmp_path, EMPTY_ARM, "arm")),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert "empty body on" not in finished.stderr + finished.stdout
    assert finished.stdout.strip() == "1"


@pytest.mark.parametrize("name", ["empty_if", "empty_while", "empty_for", "empty_arm"])
def test_the_c99_lane_lowers_the_same_shapes(tmp_path: Path, name: str) -> None:
    """The shared lowering already emits `;` for an empty block; keep it that way."""
    compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if compiler is None:
        pytest.skip("no C compiler on this machine")
    source, expected = CASES[name]
    text = driver.emit(driver.lower_text(source), "c99", source_name=f"{name}.poly")
    c_path = tmp_path / f"{name}.c"
    binary = tmp_path / name
    c_path.write_text(text, encoding="utf-8")
    build = subprocess.run(
        [compiler, "-std=gnu11", "-o", str(binary), str(c_path)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert build.returncode == 0, build.stderr
    finished = subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.strip() == expected
