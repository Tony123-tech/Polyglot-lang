"""Run the single-construct syntax suite, optionally against golden IR.

Every file in tests/cases/ is compiled on its own, verified with llvm-as and
executed with lli. A case passes when the observed exit status equals its
`// expect:` header, or when both the case and the compiler agree that the
program must be rejected.

Golden mode compares the generated IR with the committed snapshot in
tests/golden/, so an unintentional codegen change shows up as a diff instead of
silently passing.

Usage:
    python3 tests/run_suite.py                    # run every case
    python3 tests/run_suite.py -f struct          # only matching file names
    python3 tests/run_suite.py --check-golden     # also diff against snapshots
    python3 tests/run_suite.py --update-golden    # rewrite the snapshots
    python3 tests/run_suite.py --emit-ir build/ir # dump per-case .ll files

Exit status is 0 only when every case passes.
"""

from __future__ import annotations

import argparse
import pathlib
import shutil
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from compiler import compile_source  # noqa: E402

CASES_DIR = HERE / "cases"
GOLDEN_DIR = HERE / "golden"


def find_llvm_tool(name: str) -> str:
    for prefix in ("/opt/homebrew/opt/llvm/bin", "/usr/local/opt/llvm/bin"):
        candidate = pathlib.Path(prefix) / name
        if candidate.exists():
            return str(candidate)
    found = shutil.which(name)
    if found:
        return found
    raise FileNotFoundError(f"{name} not found; install LLVM or add it to PATH")


def read_expectation(path: pathlib.Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("// expect:"):
            return line.split(":", 1)[1].strip()
    raise ValueError(f"{path.name}: missing '// expect:' header")


def first_difference(expected: str, actual: str) -> str:
    """Describe the first differing line between two IR snapshots."""
    exp_lines = expected.splitlines()
    act_lines = actual.splitlines()
    for i in range(min(len(exp_lines), len(act_lines))):
        if exp_lines[i] != act_lines[i]:
            return (f"line {i + 1}: golden {exp_lines[i]!r} "
                    f"vs current {act_lines[i]!r}")
    if len(exp_lines) != len(act_lines):
        return f"line count: golden {len(exp_lines)} vs current {len(act_lines)}"
    return "trailing newline differs"


def run_case(path: pathlib.Path, llvm_as: str, lli: str) -> tuple[bool, str]:
    """Compile, verify and execute one case. Returns (passed, detail)."""
    expect = read_expectation(path)
    source = path.read_text(encoding="utf-8")
    return _run(path, source, expect, llvm_as, lli)


def _run(path: pathlib.Path, source: str, expect: str,
         llvm_as: str, lli: str) -> tuple[bool, str]:
    try:
        ir = compile_source(source)
    except Exception as exc:  # noqa: BLE001 - any front-end rejection counts
        if expect == "error":
            return True, f"rejected ({type(exc).__name__})"
        return False, f"compile raised {type(exc).__name__}: {exc}"

    if expect == "error":
        return False, "expected a rejection but the program compiled"

    tmp_ll = HERE / ".tmp_case.ll"
    tmp_bc = HERE / ".tmp_case.bc"
    tmp_ll.write_text(ir, encoding="utf-8")
    try:
        verify = subprocess.run(
            [llvm_as, str(tmp_ll), "-o", str(tmp_bc)],
            capture_output=True, text=True,
        )
        if verify.returncode != 0:
            first = verify.stderr.strip().splitlines()
            return False, "invalid IR: " + (first[0] if first else "llvm-as failed")
        run = subprocess.run([lli, str(tmp_ll)], capture_output=True, text=True)
    finally:
        tmp_ll.unlink(missing_ok=True)
        tmp_bc.unlink(missing_ok=True)

    want = int(expect) % 256
    got = run.returncode
    if got != want:
        return False, f"exit {got}, expected {want}"
    return True, f"exit {got}"


def golden_check(path: pathlib.Path, ir: str) -> tuple[bool, str]:
    """Compare freshly generated IR with the committed snapshot."""
    snapshot = GOLDEN_DIR / (path.stem + ".ll")
    if not snapshot.exists():
        return False, "missing golden (run --update-golden)"
    expected = snapshot.read_text(encoding="utf-8")
    if expected != ir:
        return False, "IR drift: " + first_difference(expected, ir)
    return True, "IR matches golden"


def main() -> int:
    parser = argparse.ArgumentParser(description="run the poly syntax suite")
    parser.add_argument("-f", "--filter", default="", help="substring of file name")
    parser.add_argument("--emit-ir", default=None, metavar="DIR",
                        help="write each case's IR here so it can be diffed")
    parser.add_argument("--check-golden", action="store_true",
                        help="fail when generated IR differs from tests/golden")
    parser.add_argument("--update-golden", action="store_true",
                        help="rewrite tests/golden from the current compiler")
    parser.add_argument("-q", "--quiet", action="store_true",
                        help="only print failures and the summary")
    args = parser.parse_args()

    llvm_as = find_llvm_tool("llvm-as")
    lli = find_llvm_tool("lli")

    cases = sorted(CASES_DIR.glob("*.poly"))
    if args.filter:
        cases = [c for c in cases if args.filter in c.name]
    if not cases:
        print("no cases matched", file=sys.stderr)
        return 1

    ir_dir = pathlib.Path(args.emit_ir) if args.emit_ir else None
    if args.update_golden:
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    failures: list[tuple[str, str]] = []

    for path in cases:
        expect = read_expectation(path)
        source = path.read_text(encoding="utf-8")

        passed, detail = _run(path, source, expect, llvm_as, lli)

        ir: str | None = None
        if expect != "error":
            try:
                ir = compile_source(source)
            except Exception:  # noqa: BLE001 - already reported by _run
                ir = None

        if ir is not None:
            if ir_dir is not None:
                ir_dir.mkdir(parents=True, exist_ok=True)
                (ir_dir / (path.stem + ".ll")).write_text(ir, encoding="utf-8")
            if args.update_golden:
                GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
                (GOLDEN_DIR / (path.stem + ".ll")).write_text(
                    ir, encoding="utf-8")
            elif args.check_golden and passed:
                ok, why = golden_check(path, ir)
                if not ok:
                    passed, detail = False, why
                else:
                    detail = f"{detail}, {why}"

        if not passed:
            failures.append((path.name, detail))
            print(f"FAIL {path.name}: {detail}")
        elif not args.quiet:
            print(f"pass {path.name}: {detail}")

    # A snapshot without a matching case means a case file was renamed away.
    stale: list[str] = []
    if not args.filter:
        case_stems = {c.stem for c in CASES_DIR.glob("*.poly")}
        orphans = [s for s in sorted(GOLDEN_DIR.glob("*.ll"))
                   if s.stem not in case_stems]
        if args.update_golden:
            for snap in orphans:
                snap.unlink()
        elif args.check_golden:
            stale = [snap.name for snap in orphans]
            for name in stale:
                print(f"STALE golden {name}: no matching case")

    elapsed = time.perf_counter() - started
    total = len(cases)
    print()
    print(f"{total - len(failures)}/{total} passed in {elapsed:.2f}s"
          + (f", {len(stale)} stale golden(s)" if stale else ""))
    if failures:
        print(f"{len(failures)} failing case(s):")
        for name, detail in failures:
            print(f"  - {name}: {detail}")
    return 1 if failures or stale else 0


if __name__ == "__main__":
    raise SystemExit(main())
