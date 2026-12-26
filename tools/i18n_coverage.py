"""Report translation coverage for i18n catalogs.

The English catalog is the source of truth. Each other catalog is compared by
message key. `--check --min PERCENT` exits non-zero when coverage is too low.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
I18N = ROOT / "i18n"
KEY_RE = re.compile(r'^\s*"([^"]+)"\s*:', re.MULTILINE)


def keys(path: Path) -> set[str]:
    try:
        return set(KEY_RE.findall(path.read_text(encoding="utf-8")))
    except OSError:
        return set()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--min", type=float, default=90.0, dest="minimum")
    args = parser.parse_args(argv)

    source = keys(I18N / "en.yaml")
    if not source:
        print("i18n-coverage: i18n/en.yaml has no keys", file=sys.stderr)
        return 2
    rows = []
    missing_any = False
    for path in sorted(I18N.glob("*.yaml")):
        if path.name == "en.yaml":
            continue
        present = keys(path)
        missing = sorted(source - present)
        extra = sorted(present - source)
        percent = 100.0 * (len(source) - len(missing)) / len(source)
        rows.append(
            {
                "lang": path.stem,
                "total": len(source),
                "translated": len(source) - len(missing),
                "percent": round(percent, 1),
                "missing": missing,
                "extra": extra,
            }
        )
        if percent < args.minimum:
            missing_any = True
    if args.json:
        import json

        print(json.dumps({"source": len(source), "languages": rows}, indent=2))
    else:
        for row in rows:
            print(
                f"{row['lang']}: {row['translated']}/{row['total']} "
                f"({row['percent']:.1f}%)"
            )
            if row["missing"]:
                print(f"  missing: {', '.join(row['missing'][:5])}")
            if row["extra"]:
                print(f"  extra: {', '.join(row['extra'][:5])}")
    if args.check and missing_any:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
