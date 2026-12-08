"""Non-exhaustive enums, lazy Iterator::map, and Fn-family bounds."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from backends.rust.codegen import RustCodegen
from compiler.analysis.monomorph import monomorphize
from compiler.core.lexer import lex
from compiler.core.parser import parse
from tests._native_parity import parity_backends
from tests.test_interpolation import ROOT


def _run(source: str, tmp_path: Path, backend: str) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "main.poly"
    path.write_text(source, encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env.pop("POLYGLOT_CLI_SUBPROCESS", None)
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path), "--backend", backend],
        check=False,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
    )


def test_non_exhaustive_attribute_survives_parsing() -> None:
    program = parse(lex("#[non_exhaustive]\nenum Status { Ready, Busy }\n"))
    enum = program.items[0]
    assert [attr.name for attr in enum.attributes] == ["non_exhaustive"]


def test_rust_codegen_emits_non_exhaustive() -> None:
    program = monomorphize(
        parse(lex("#[non_exhaustive]\nenum Status { Ready, Busy }\n"))
    )
    generated = RustCodegen(module_name="m").generate(program)
    assert "#[non_exhaustive]" in generated


def test_non_exhaustive_enum_runs_on_both_backends(tmp_path: Path) -> None:
    source = """#[non_exhaustive]
enum Status { Ready, Busy }
fn main() -> i64 { 0 }
"""
    for backend in parity_backends():
        completed = _run(source, tmp_path, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        assert "0" in completed.stdout


def test_iterator_map_is_lazy_and_collects(tmp_path: Path) -> None:
    source = """fn effect(value: i64) -> i64 {
    println!("map {}", value);
    value + 1
}

fn main() -> i64 {
    let v: Vec<i64> = vec![1, 2, 3];
    let mapped = v.iter().map(|x| effect(x));
    println!("before");
    let collected: Vec<i64> = mapped.collect();
    println!("{:?}", collected);
    0
}
"""
    for backend in parity_backends():
        completed = _run(source, tmp_path, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
        assert lines[0] == "before", (backend, completed.stdout)
        assert lines[1:4] == ["map 1", "map 2", "map 3"], (backend, completed.stdout)
        assert lines[4] == "[2, 3, 4]", (backend, completed.stdout)


def test_iterator_map_chain_stays_lazy(tmp_path: Path) -> None:
    source = """fn main() -> i64 {
    let v: Vec<i64> = vec![1, 2, 3, 4];
    let kept: Vec<i64> = v.iter().map(|x| x + 1).filter(|x| x > 2).collect();
    println!("{:?}", kept);
    0
}
"""
    for backend in parity_backends():
        completed = _run(source, tmp_path, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        assert "[3, 4, 5]" in completed.stdout, (backend, completed.stdout)


def test_fn_family_bounds_lower_to_native_generics(tmp_path: Path) -> None:
    source = """fn apply_fn<F>(f: F, x: i64) -> i64 where F: Fn(i64) -> i64 { f(x) }
fn apply_mut<F>(mut f: F, x: i64) -> i64 where F: FnMut(i64) -> i64 { f(x) + f(x) }
fn apply_once<F>(f: F, x: i64) -> i64 where F: FnOnce(i64) -> i64 { f(x) }
fn main() -> i64 { apply_fn(|x| x + 1, 41) + apply_mut(|x| x + 1, 20) - apply_once(|x| x + 1, 41) }
"""
    program = monomorphize(parse(lex(source)))
    generated = RustCodegen(module_name="m").generate(program)
    assert "fn apply_fn<F>" in generated
    assert "where F: Fn(i64) -> i64" in generated
    assert "fn apply_mut<F>" in generated
    assert "where F: FnMut(i64) -> i64" in generated
    assert "fn apply_once<F>" in generated
    assert "where F: FnOnce(i64) -> i64" in generated
    for backend in parity_backends():
        completed = _run(source, tmp_path, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        assert completed.stdout.strip().endswith("42"), (backend, completed.stdout)
