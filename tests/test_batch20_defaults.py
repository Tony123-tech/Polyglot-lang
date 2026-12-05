"""Batch 20: Default impls, Send/Sync bounds, and the skip-list audit."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from compiler.core.lexer import lex
from compiler.core.parser import parse
from compiler.types.traits import trait_check_bound
from tests.test_f1_cli import _run_cli
from zig import compile_zig

SOURCE = """struct P { x: i64 }

impl Default for P {
    fn default() -> P { P { x: 0 } }
}

fn main() -> i64 {
    let p = P::default();
    p.x + 1
}
"""


def test_default_impl_runs_on_python(tmp_path) -> None:
    path = tmp_path / "main.poly"
    path.write_text(SOURCE)
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert result.stdout.strip().splitlines()[-1] == "1"


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig toolchain not installed")
def test_default_impl_runs_on_zig() -> None:
    namespace = compile_zig(parse(lex(SOURCE)))
    assert namespace["main"]() == 1


def test_send_and_sync_hold_for_primitives_only() -> None:
    for trait in ("Send", "Sync"):
        assert trait_check_bound(trait, "i64", {})["satisfied"]
        assert not trait_check_bound(trait, "P", {})["satisfied"]


def test_skip_list_rows_carry_a_reason() -> None:
    text = Path("docs/skipped-items.md").read_text(encoding="utf-8")
    rows = [line for line in text.splitlines() if re.match(r"\|\s*\d+\s*\|", line)]
    assert rows, "the skip table should not be empty"
    for row in rows:
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        assert len(cells) >= 3 and cells[2], row
