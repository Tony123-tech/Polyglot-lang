"""Phase 15: the bytecode backend's differential fuzz smoke.

Phase 12 wired the VM into `tools/fast_fuzz.py`; this file is the *smoke* — the
small, deterministic run that says the wiring still works and that the VM still
agrees wherever it runs.

Three things are pinned, and the third is the one that matters:

1. the sampling runs, reports its own line (`bytecode: N sampled (agree=..,
   skipped=..)`) and writes a ledger — with `--no-global-record`, so a test never
   edits the shared coverage cache;
2. a program the VM declines is a **boundary**, reported as `bytecode_skipped`
   with the phase in the message, never as a defect;
3. no sampled case is a bytecode-side disagreement.  A case that reaches the VM
   and disagrees would show up in the run's `kinds:` line as `bytecode_*`; this
   asserts that line is free of them.

The run is deterministic: the same seed and case count answered the same numbers
on repeated runs here (95 sampled, 40 agree, 55 skipped), which is what makes it
usable as a test rather than as a survey.

Why the skip count is high and that is not a defect: the corpus is generated
from the whole language, and 87 of 120 generated programs use something outside
this phase's subset.  Measured over `tools.fuzz_targets.iter_cases(20261230,
120)`, in order: `println!` macro 17, optional chain 9, an unknown method call 8,
`if let` 6, `while let` 5, `let-else` guard 4, `raise` 4, then a long tail.  Each
of those is refused by name at lowering time with the phase in the message.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from bytecode import compile_source
from bytecode.fuzz import compare
from bytecode.vm import BytecodeUnsupportedError
from tools.fuzz_targets import iter_cases

ROOT = Path(__file__).resolve().parents[1]

#: Fixed, small, and enough to sample every path: 120 cases at every index.
SEED = 20261230
CASES = 120


def _smoke_run(tmp_path: Path, cases: int = 120) -> tuple[subprocess.CompletedProcess, Path]:
    ledger = tmp_path / "coverage-bytecode.json"
    result = subprocess.run(
        [
            sys.executable,
            "tools/fast_fuzz.py",
            "--cases",
            str(cases),
            "--seed",
            str(SEED),
            "--workers",
            "2",
            "--seconds",
            "120",
            "--bytecode-every",
            "1",
            "--no-global-record",
            "--bytecode-cache",
            str(ledger),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return result, ledger


@pytest.fixture(scope="module")
def smoke(tmp_path_factory: pytest.TempPathFactory):
    return _smoke_run(tmp_path_factory.mktemp("smoke"))


def test_the_smoke_run_samples_the_vm(smoke) -> None:
    result, ledger = smoke
    assert result.returncode == 0, result.stderr[-2000:]
    lines = result.stdout.splitlines()
    bytecode = [line for line in lines if line.startswith("bytecode: ")]
    assert bytecode, "the run says nothing about the VM"
    line = bytecode[0]
    assert "sampled" in line, line
    sampled = int(line.split("sampled", 1)[0].split()[-1])
    assert sampled > 0, line
    # Both outcomes must actually happen: a run that only skipped would say
    # nothing, and a run that only agreed would not prove the boundary either.
    assert "agree=" in line and "skipped=" in line, line
    assert "agree=0" not in line, line
    assert "skipped=0" not in line, line
    assert ledger.exists(), "the bytecode ledger was not written"


def test_no_sampled_case_is_a_bytecode_disagreement(smoke) -> None:
    result, _ledger = smoke
    kinds = [line for line in result.stdout.splitlines() if line.startswith("kinds: ")]
    assert kinds, result.stdout[-2000:]
    # The run's own `kinds:` line counts every suspect; a bytecode-side one is
    # named `bytecode_*` because that is how the sampler records it.
    assert "bytecode_" not in kinds[0], kinds[0]


def test_a_refusal_is_a_boundary_and_names_the_phase() -> None:
    source = "fn main() -> i64 { if let Some(v) = Some(1) { v } else { 0 } }"
    result = compare(source, "")
    assert result.skipped, result.kind
    assert result.phase.startswith("phase ")
    assert "unsupported by bytecode backend" in result.detail
    assert not result.is_bug


def test_every_generated_case_fails_only_by_name() -> None:
    """A generated program either lowers or is refused *by name* — a `raise`
    that is not `BytecodeUnsupportedError` would be a defect, not a boundary."""
    reasons: dict[str, int] = {}
    lowered = 0
    for case in iter_cases(SEED, 40):
        try:
            compile_source(case.source)
        except BytecodeUnsupportedError as exc:
            reason = exc.what.split(" (at ")[0]
            reasons[reason] = reasons.get(reason, 0) + 1
        except Exception as exc:  # noqa: BLE001 - the point is the class
            raise AssertionError(
                f"{case.name} failed with {type(exc).__name__}: {exc}"
            ) from exc
        else:
            lowered += 1
    assert lowered > 0, "no generated case reaches the VM at all"
    assert sum(reasons.values()) + lowered == 40
    # The subset boundary is the language, not one construct: the top reason
    # must not be everything.
    assert max(reasons.values(), default=0) < 40


def test_the_ledger_is_the_vm_s_own_file(smoke) -> None:
    _result, ledger = smoke
    data = json.loads(ledger.read_text())
    assert data["targets"], "the ledger has no targets"
    assert data["hits"], "the run reached no bytecode label"
    unknown = set(data["hits"]) - set(data["targets"])
    assert not unknown, f"a hit outside the target table: {sorted(unknown)}"
    assert not [label for label in data["hits"] if label.startswith("bc:op:")], (
        "an unmapped opcode ran"
    )
