"""Unmatched braces in a format string are a translation error, not a hang."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

UNCLOSED = """\
fn main() {
    println!("{foo");
}
"""

STRAY = """\
fn main() {
    println!("foo } bar");
}
"""


@pytest.mark.parametrize("source", [UNCLOSED, STRAY])
def test_unmatched_braces_are_rejected(tmp_path: Path, source: str) -> None:
    path = tmp_path / "braces.poly"
    path.write_text(source, encoding="utf-8")
    result = _run_cli("run", str(path), "--backend", "python")
    assert result.returncode != 0, result.stdout
    assert "invalid format string" in result.stderr
