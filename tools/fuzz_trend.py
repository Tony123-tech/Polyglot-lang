"""Text-based coverage trend over repeated runs (item 33)."""

from __future__ import annotations

from pathlib import Path


def trend(snapshots: list[dict]) -> str:
    lines = ["run\tcovered\ttotal\tcoverage"]
    for s in snapshots:
        lines.append(
            f"{s.get('timestamp', '')}\t{s.get('covered', 0)}\t{s.get('total', 0)}\t{s.get('coverage', 0)}"
        )
    return "\n".join(lines)


def read_snapshots(path: Path) -> list[dict]:
    import json

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return data.get("snapshots", [])
