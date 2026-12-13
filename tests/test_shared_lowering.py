"""The shared lowering layer: one IR, three lanes, and honest refusals.

The corpus under `tests/cases/shared_lowering` is the contract:

* every program lowers with no hole (`gaps == {}`), so the tree is total;
* the Python lane reproduces the reference backend's stdout, so the IR is the
  semantics the author already agreed to;
* the C99 and Zig lanes compile and reproduce that same stdout, so the lanes
  read the same facts instead of re-deriving them;
* a lane that cannot spell a node refuses by name with E002, so a hole is a
  sentence in a report rather than a silent drift.

The compiler round-trips are skipped, not failed, when the toolchain is not on
this machine: a missing `cc` says nothing about the lowering.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from functools import cache
from pathlib import Path

import pytest

from compiler.lowering import driver
from compiler.lowering.codegen.base import NotLowered

ROOT = Path(__file__).resolve().parent
CASES = ROOT / "cases" / "shared_lowering"
CORPUS = sorted(path.stem for path in CASES.glob("*.poly"))

#: Programs whose stdout the reference backend already prints, so a lane can
#: be compared against it. `defers` is not here: the reference rejects
#: `DeferStmt`, so it has a written-down expectation instead.
ORACLED = [name for name in CORPUS if name != "defers"]

#: The one program the reference backend refuses, with the output the Python
#: lane is expected to produce.
DEFERS_EXPECTED = "caught 2\nframe done\n5\n"


def _path(name: str) -> Path:
    return CASES / f"{name}.poly"


def _module(name: str):
    return driver.lower_text(_path(name).read_text(encoding="utf-8"))


@cache
def _reference(name: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(_path(name))],
        cwd=str(ROOT.parent),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _zig() -> str | None:
    found = shutil.which("zig")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "zig"
    return str(candidate) if candidate.exists() else None


# ---------------------------------------------------------------------------
# The tree is total
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", CORPUS)
def test_the_corpus_lowers_with_no_gap(name: str) -> None:
    assert driver.gaps(_module(name)) == {}


@pytest.mark.parametrize("name", CORPUS)
def test_every_expression_carries_a_settled_type(name: str) -> None:
    """A lane is allowed to refuse, but not to *need* a type the pass skipped."""
    from compiler.lowering import ir as irl

    module = _module(name)
    for node in irl.walk(module.items):
        if isinstance(node, irl.Expr) and isinstance(
            node,
            (
                irl.EInt,
                irl.EStr,
                irl.EBool,
                irl.EChar,
                irl.EVar,
                irl.ECall,
                irl.EMethod,
                irl.EField,
            ),
        ):
            assert node.ty is not None, (
                f"{type(node).__name__} at {node.loc} has no type"
            )


def test_the_lane_table_names_its_holes() -> None:
    for lane in driver.LANE_CLASSES:
        table = driver.capabilities(lane)
        assert table, lane
        assert any("no lowering" in sentence for sentence in table.values()), lane


# ---------------------------------------------------------------------------
# Python lane: the reference semantics, once
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ORACLED)
def test_the_python_lane_matches_the_reference_stdout(name: str) -> None:
    reference = _reference(name)
    if reference.returncode != 0:
        pytest.skip(f"the reference backend refused {name}")
    text = driver.emit(_module(name), "python", source_name=f"{name}.poly")
    finished = subprocess.run(
        [sys.executable, "-c", text],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout == reference.stdout


def test_the_python_lane_runs_the_program_the_reference_refuses() -> None:
    text = driver.emit(_module("defers"), "python", source_name="defers.poly")
    finished = subprocess.run(
        [sys.executable, "-c", text],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert finished.returncode == 0, finished.stderr
    assert finished.stdout == DEFERS_EXPECTED


# ---------------------------------------------------------------------------
# C99 lane: one translation unit, compiled
# ---------------------------------------------------------------------------


def _cc() -> str | None:
    return shutil.which("cc") or shutil.which("gcc")


@pytest.mark.parametrize("name", ORACLED)
def test_the_c99_lane_compiles_and_matches_the_reference(
    name: str, tmp_path: Path
) -> None:
    compiler = _cc()
    if compiler is None:
        pytest.skip("no C compiler on this machine")
    reference = _reference(name)
    if reference.returncode != 0:
        pytest.skip(f"the reference backend refused {name}")
    text = driver.emit(_module(name), "c99", source_name=f"{name}.poly")
    source = tmp_path / f"{name}.c"
    binary = tmp_path / name
    source.write_text(text, encoding="utf-8")
    build = subprocess.run(
        [
            compiler,
            "-std=gnu11",
            "-Wall",
            "-Werror",
            "-Wno-unused-function",
            "-Wno-unused-variable",
            "-o",
            str(binary),
            str(source),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert build.returncode == 0, build.stderr
    finished = subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=120
    )
    assert finished.returncode == 0
    assert finished.stdout == reference.stdout


def test_the_c99_lane_refuses_the_exception_surface_by_name() -> None:
    with pytest.raises(NotLowered) as refusal:
        driver.emit(_module("defers"), "c99")
    assert refusal.value.lane == "c99"
    assert "exception" in str(refusal.value)


# ---------------------------------------------------------------------------
# Zig lane: one translation unit, compiled
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ORACLED)
def test_the_zig_lane_compiles_and_matches_the_reference(
    name: str, tmp_path: Path
) -> None:
    zig = _zig()
    if zig is None:
        pytest.skip("no zig on this machine")
    reference = _reference(name)
    if reference.returncode != 0:
        pytest.skip(f"the reference backend refused {name}")
    text = driver.emit(_module(name), "zig", source_name=f"{name}.poly")
    source = tmp_path / f"{name}.zig"
    binary = tmp_path / name
    source.write_text(text, encoding="utf-8")
    build = subprocess.run(
        [zig, "build-exe", "-lc", f"-femit-bin={binary}", str(source)],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert build.returncode == 0, build.stderr
    finished = subprocess.run(
        [str(binary)], check=False, capture_output=True, text=True, timeout=120
    )
    assert finished.returncode == 0
    assert finished.stdout == reference.stdout


def test_the_zig_lane_refuses_the_exception_surface_by_name() -> None:
    with pytest.raises(NotLowered) as refusal:
        driver.emit(_module("defers"), "zig")
    assert refusal.value.lane == "zig"
    assert "exception" in str(refusal.value)


# ---------------------------------------------------------------------------
# The command line front door
# ---------------------------------------------------------------------------


def test_emit_writes_the_text_to_a_file(tmp_path: Path) -> None:
    from api.cli import main

    out = tmp_path / "chains.c"
    assert (
        main(
            [
                "lowering",
                "emit",
                str(_path("chains")),
                "--lane",
                "c99",
                "--out",
                str(out),
            ]
        )
        == 0
    )
    assert "pl_main" in out.read_text(encoding="utf-8")


def test_emit_prints_a_refusal_with_its_code(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from api.cli import main

    assert main(["lowering", "emit", str(_path("defers")), "--lane", "zig"]) == 1
    err = capsys.readouterr().err
    assert "E002" in err
    assert "exception" in err


def test_lanes_prints_the_capability_table(capsys: pytest.CaptureFixture[str]) -> None:
    from api.cli import main

    assert main(["lowering", "lanes"]) == 0
    out = capsys.readouterr().out
    for lane in ("python", "c99", "zig"):
        assert f"{lane}:" in out


def test_gaps_says_a_clean_program_has_none(capsys: pytest.CaptureFixture[str]) -> None:
    from api.cli import main

    assert main(["lowering", "gaps", str(_path("surface")), "--json"]) == 0
    assert capsys.readouterr().out.strip() == "{}"
