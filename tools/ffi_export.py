"""Thin CLI wrapper around `compiler.analysis.ffi_export`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from api.ffi_export import export_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", default=["examples/ffi/math.poly"])
    parser.add_argument("--out-dir", default="build/ffi")
    parser.add_argument("--backends", default="python,c99,zig")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    backends = tuple(part.strip() for part in args.backends.split(",") if part.strip())
    failed = False
    for name in args.files:
        try:
            result = export_file(Path(name), Path(args.out_dir), backends)
        except Exception as error:
            print(f"{name}: error: {error}", file=sys.stderr)
            failed = True
            continue
        if args.json:
            print(
                json.dumps(
                    {
                        "stem": result.stem,
                        "written": {k: str(v) for k, v in result.written.items()},
                        "refused": result.refused,
                    },
                    indent=2,
                )
            )
        else:
            for backend, path in result.written.items():
                print(f"{name}: wrote {backend}: {path}")
            for backend, reason in result.refused.items():
                print(f"{name}: refused {backend}: {reason}", file=sys.stderr)
        failed = failed or not result.ok
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
