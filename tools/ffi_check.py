"""Run the FFI export contract over files (the gate behind docs/ffi.md).

The checker lives in `compiler.analysis.ffi_surface` so the installed CLI and
this repo gate run the same rules; this module only turns findings into an exit
code and readable output.

Usage:
    python tools/ffi_check.py examples/ffi/math.poly
    python tools/ffi_check.py examples/ffi/*.poly --json
    python tools/ffi_check.py            # every example under examples/ffi
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from compiler.analysis.ffi_surface import Finding, check_source

ROOT = Path(__file__).resolve().parent.parent


def check_file(path: Path) -> list[Finding]:
    """Findings for one file; a parse failure is the caller's input problem."""
    return check_source(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ffi_check",
        description="Check `pub fn` signatures against the FFI contract.",
    )
    parser.add_argument("paths", nargs="*", metavar="FILE")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--quiet", action="store_true", help="Print only files with findings"
    )
    args = parser.parse_args(argv)

    paths = [Path(item) for item in args.paths] or sorted(
        (ROOT / "examples" / "ffi").glob("*.poly")
    )
    if not paths:
        print("ffi-check: no input files", file=sys.stderr)
        return 2

    report: list[dict[str, object]] = []
    broken = 0
    failed = 0
    for path in paths:
        try:
            findings = check_file(path)
        except Exception as error:  # parsing the user's source, not a checker bug
            print(f"{path}: parse error: {error}", file=sys.stderr)
            broken += 1
            continue
        report.append(
            {
                "path": str(path),
                "findings": [
                    {"code": f.code, "item": f.item, "message": f.message}
                    for f in findings
                ],
            }
        )
        if findings:
            failed += 1
            if not args.json:
                for finding in findings:
                    print(f"{path}: {finding.code} {finding.item}: {finding.message}")
        elif not args.quiet and not args.json:
            print(f"{path}: clean")

    if args.json:
        print(json.dumps(report, indent=2))
    if broken:
        return 2
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover - the CLI is tested through main()
    raise SystemExit(main())
