"""Generate docs/errors/E0xx.md from the explainer metadata in api.cli."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    from api.cli import _ERROR_EXPLAINERS

    out_dir = ROOT / "docs" / "errors"
    out_dir.mkdir(parents=True, exist_ok=True)
    for code, entry in sorted(_ERROR_EXPLAINERS.items()):
        text = f"""# {code}: {entry["title"]}

**Meaning.** {entry["meaning"]}

## Minimal repro (wrong)

```poly
{entry["wrong"]}
```

## Fixed

```poly
{entry["fixed"]}
```

## Tip

{entry["tip"]}

## Metadata

- Code: `{code}`
- Stable: yes (E001-E019)
- Docs: [error codes](../../error-codes.md#{code})
"""
        (out_dir / f"{code}.md").write_text(text, encoding="utf-8")
    index = ["# Error code pages", ""]
    for code, entry in sorted(_ERROR_EXPLAINERS.items()):
        index.append(f"- [{code}: {entry['title']}]({code}.md)")
    (out_dir / "README.md").write_text("\n".join(index) + "\n", encoding="utf-8")
    print(f"wrote {len(_ERROR_EXPLAINERS)} error code pages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
