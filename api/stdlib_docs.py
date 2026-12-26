"""Generate markdown reference pages for stdlib modules."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STDLIB = ROOT / "stdlib"
ITEM_RE = re.compile(
    r"^pub\s+(fn|struct|enum|const)\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE
)


def build_module_page(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    header = []
    for line in text.splitlines():
        if line.startswith("//"):
            header.append(line.lstrip("/").strip())
        else:
            break
    items = ITEM_RE.findall(text)
    lines = [f"# std:{path.stem}", ""]
    if header:
        lines.extend(header)
        lines.append("")
    lines.append("## Public API")
    lines.append("")
    if not items:
        lines.append("No public items declared.")
    else:
        for kind, name in items:
            lines.append(f"- `{name}` ({kind})")
    lines.append("")
    lines.append(
        "This page is generated from the `.poly` source; run `polyglot doc --stdlib` "
        "to refresh it."
    )
    return "\n".join(lines) + "\n"


def generate(out_dir: Path | None = None) -> list[Path]:
    target = out_dir or (ROOT / "docs" / "stdlib")
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    index = ["# Standard library reference", ""]
    for path in sorted(STDLIB.glob("*.poly")):
        text = build_module_page(path)
        out = target / f"{path.stem}.md"
        out.write_text(text, encoding="utf-8")
        written.append(out)
        index.append(f"- [std:{path.stem}]({path.stem}.md)")
    (target / "README.md").write_text("\n".join(index) + "\n", encoding="utf-8")
    return written
