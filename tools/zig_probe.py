"""Run generated programs through the Zig compiler and compare them to the Python lane.

The fuzzer never executes Zig: a `zig build-exe` costs seconds per case, which
is why `--emit-lanes zig` stops at lowering and the `zig:` labels stay at zero.
This tool pays that cost on a small, explicit sample instead, so the Zig column
stops being "unmeasured" and becomes "measured on N cases", with the artifact of
every disagreement kept on disk.

What it can and cannot claim:

* It compares what a program *prints*. A divergence is a real disagreement
  between two lanes reading the same source, so it is reported as one.
* A program `polyglot check` rejects is counted as `front_end_rejected`: the
  lanes lower what parses, so comparing them there measures nothing.
* A lane that refuses to lower the program is counted as `zig_refused`, not as
  a bug: the Zig lane does not claim every construct, and the report names the
  refusal text so the gap can be read.
* A build failure is `zig_build_failed` with the compiler's message. That is a
  defect in the emitted Zig, but it is reported separately from a wrong answer
  because the two need different fixes.

Usage::

    python -m tools.zig_probe --cases 6 --artifacts build/fuzz/zig-probe
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from compiler.lowering import driver
from compiler.lowering.codegen.base import NotLowered
from tools import fast_fuzz, fuzz_corpus

BUILD_SECONDS = 180
RUN_SECONDS = 20
CHECK_SECONDS = 120
ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Probe:
    """One program's trip through both lanes."""

    index: int
    name: str
    verdict: str
    python_stdout: str = ""
    zig_stdout: str = ""
    detail: str = ""

    @property
    def agrees(self) -> bool:
        return self.verdict == "agree"


@dataclass
class Report:
    probes: list[Probe] = field(default_factory=list)

    def count(self, verdict: str) -> int:
        return sum(1 for probe in self.probes if probe.verdict == verdict)

    def lines(self) -> list[str]:
        total = len(self.probes)
        verdicts = sorted({probe.verdict for probe in self.probes})
        out = [
            f"{total} case(s): "
            + ", ".join(f"{verdict} {self.count(verdict)}" for verdict in verdicts)
        ]
        for probe in self.probes:
            if probe.agrees:
                continue
            out.append(f"  case {probe.index} ({probe.name}): {probe.verdict}")
            if probe.detail:
                out.append(f"    {probe.detail.splitlines()[0]}")
            if probe.python_stdout != probe.zig_stdout:
                out.append(f"    python: {probe.python_stdout!r}")
                out.append(f"    zig:    {probe.zig_stdout!r}")
        return out


def compare(index: int, name: str, python_stdout: str, zig_stdout: str) -> Probe:
    """Decide whether two lanes printed the same thing.

    Kept separate from the build/run plumbing so the comparison rule can be
    tested without a Zig toolchain: trailing newlines are normalised because a
    program that prints a final newline and one that does not are the same
    program to a reader, and everything else has to match exactly.
    """
    left = python_stdout.rstrip("\n")
    right = zig_stdout.rstrip("\n")
    verdict = "agree" if left == right else "mismatch"
    return Probe(index, name, verdict, python_stdout, zig_stdout)


def build_zig(source: str, work: Path) -> tuple[Path | None, str]:
    """Write the emitted Zig and build it. Answers (binary or None, message)."""
    work.mkdir(parents=True, exist_ok=True)
    source_path = work / "main.zig"
    source_path.write_text(source, encoding="utf-8")
    # Zig names the binary after the source file, so `main.zig` becomes `main`.
    binary = work / "main"
    try:
        done = subprocess.run(
            ["zig", "build-exe", source_path.name, "-O", "ReleaseFast", "-lc"],
            cwd=work,
            capture_output=True,
            text=True,
            timeout=BUILD_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, f"{type(error).__name__}: {error}"
    if done.returncode != 0:
        return None, (done.stderr or done.stdout).strip()
    return binary, ""


def run_binary(binary: Path, seconds: int = RUN_SECONDS) -> tuple[str, str]:
    """Run a built program. Answers (stdout, message; message empty on success)."""
    try:
        done = subprocess.run(
            [str(binary)],
            capture_output=True,
            text=True,
            timeout=seconds,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return "", f"{type(error).__name__}: {error}"
    if done.returncode != 0:
        return done.stdout, f"exit {done.returncode}: {(done.stderr or '').strip()}"
    return done.stdout, ""


def front_end_objection(source: str, work: Path) -> str:
    """Ask `polyglot check` whether this is a program at all.

    The lanes lower whatever parses, so a corpus case can reach the comparison
    carrying a diagnostic the reference would have rejected (`?.` on a `Vec`,
    say). Comparing lanes on a rejected program says nothing about either lane,
    so those cases are reported apart from the disagreements.
    """
    work.mkdir(parents=True, exist_ok=True)
    path = work / "main.poly"
    path.write_text(source, encoding="utf-8")
    try:
        done = subprocess.run(
            [sys.executable, "-m", "api.cli", "check", str(path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=CHECK_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"{type(error).__name__}: {error}"
    if done.returncode == 0:
        return ""
    return (done.stderr or done.stdout).strip()


def python_stdout(source: str) -> tuple[str, str]:
    """Run the program on the Python lane, printing what the lanes print.

    A `main() -> i64` prints its value on every compiled lane, so the Python
    side has to append it too; comparing only `stdout` would read that printed
    value as a Zig-only extra line.
    """
    python = driver.emit(driver.lower_text(source), "python", source_name="probe.poly")
    result = fast_fuzz._execute(python, run_main=True)
    if result["kind"] != "ok":
        return "", f"python lane {result['kind']}: {result.get('detail', '')}"
    text = result["stdout"]
    if result["value"] is not None:
        text += f"{result['value']}\n"
    return text, ""


def probe_case(index: int, source: str, name: str, artifacts: Path) -> Probe:
    """Send one program through both lanes and record which disagreement it is."""
    work = artifacts / f"case_{index:03d}"
    objection = front_end_objection(source, work)
    if objection:
        return Probe(index, name, "front_end_rejected", detail=objection)
    expected, problem = python_stdout(source)
    if problem:
        return Probe(index, name, "python_failed", detail=problem)
    try:
        zig_source = driver.emit(
            driver.lower_text(source), "zig", source_name=f"probe_{index}.poly"
        )
    except NotLowered as refusal:
        return Probe(
            index, name, "zig_refused", python_stdout=expected, detail=str(refusal)
        )
    except BaseException as error:  # an emitter crash is its own finding
        return Probe(
            index,
            name,
            "zig_emit_crash",
            python_stdout=expected,
            detail=f"{type(error).__name__}: {error}",
        )
    binary, build_error = build_zig(zig_source, work)
    if binary is None:
        return Probe(
            index, name, "zig_build_failed", python_stdout=expected, detail=build_error
        )
    got, run_error = run_binary(binary)
    if run_error:
        return Probe(
            index,
            name,
            "zig_run_failed",
            python_stdout=expected,
            zig_stdout=got,
            detail=run_error,
        )
    return compare(index, name, expected, got)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cases", type=int, default=6, help="how many programs to probe"
    )
    parser.add_argument("--start", type=int, default=0, help="corpus index to start at")
    parser.add_argument("--artifacts", default="build/fuzz/zig-probe")
    args = parser.parse_args(argv)

    if shutil.which("zig") is None:
        print("error: no `zig` on PATH; nothing can be compiled", file=sys.stderr)
        return 2

    from tools import fuzz_state

    artifacts = Path(args.artifacts)
    cache = fuzz_state.load(Path("build/fuzz/state.json"), repo=Path("."))
    report = Report()
    for offset in range(args.cases):
        index = args.start + offset
        case = fuzz_corpus.generate(index, cache, [])
        report.probes.append(probe_case(index, case.source, case.name, artifacts))

    for line in report.lines():
        print(line)
    mistrust = [
        p
        for p in report.probes
        if p.verdict in {"mismatch", "zig_build_failed", "zig_emit_crash"}
    ]
    print(
        f"agree {report.count('agree')}/{len(report.probes)}; {len(mistrust)} need a look"
    )
    return 1 if mistrust else 0


if __name__ == "__main__":
    raise SystemExit(main())
