"""Batch 31: `--cfg` gating for `#[cfg(...)]` and `cfg!(...)`."""

from __future__ import annotations

from pathlib import Path

from tests.test_f1_cli import _run_cli

SOURCE = """fn fallback() -> i64 { 1 }
#[cfg(feature = "x")]
fn picked() -> i64 { 2 }
#[cfg(not(feature = "x"))]
fn other() -> i64 { 3 }
fn main() -> i64 {
    if cfg!(feature = "x") { picked() } else { fallback() }
}
"""


def _write(tmp_path: Path) -> Path:
    path = tmp_path / "cfg.poly"
    path.write_text(SOURCE, encoding="utf-8")
    return path


def test_zero_config_drops_gated_items(tmp_path: Path) -> None:
    path = _write(tmp_path)
    result = _run_cli("run", str(path))
    assert result.returncode == 0
    assert result.stdout.strip() == "1"


def test_cfg_value_selects_items_anywhere_in_argv(tmp_path: Path) -> None:
    path = _write(tmp_path)
    result = _run_cli("run", str(path), "--cfg", "feature=x")
    assert result.returncode == 0
    assert result.stdout.strip() == "2"
    result = _run_cli("--cfg", "feature=x", "run", str(path))
    assert result.returncode == 0
    assert result.stdout.strip() == "2"


def test_cfg_equals_form(tmp_path: Path) -> None:
    path = _write(tmp_path)
    result = _run_cli("run", str(path), "--cfg=feature=x")
    assert result.returncode == 0
    assert result.stdout.strip() == "2"


def test_cfg_bang_is_false_without_configuration(tmp_path: Path) -> None:
    path = tmp_path / "flag.poly"
    path.write_text(
        'fn main() -> i64 { if cfg!(feature = "x") { 2 } else { 1 } }\n',
        encoding="utf-8",
    )
    assert _run_cli("run", str(path)).stdout.strip() == "1"


def test_any_and_all_predicates() -> None:
    from compiler.analysis.cfg import configure, predicate

    configure({"feature": "x", "target_os": "linux"})
    assert predicate('all(feature = "x", target_os = "linux")')
    assert not predicate('all(feature = "x", target_os = "macos")')
    assert predicate('any(feature = "y", target_os = "linux")')
