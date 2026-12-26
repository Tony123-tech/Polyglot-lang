"""Generate docs/stdlib/*.md from the public items in stdlib/*.poly."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    from api.stdlib_docs import generate

    written = generate()
    print(f"wrote {len(written)} stdlib docs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
