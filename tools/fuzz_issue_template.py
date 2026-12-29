"""Auto-populate bug issue template (item 48)."""

from __future__ import annotations


def render(candidate: dict) -> str:
    fp = candidate.get("fingerprint", "")
    kind = candidate.get("kind", "")
    detail = candidate.get("detail", "")
    source = candidate.get("source", "")
    replay = candidate.get("replay", "")
    return (
        f"## Bug candidate {fp}\n\n"
        f"**Kind:** {kind}\n\n"
        f"**Detail:**\n```\n{detail}\n```\n\n"
        f"**Replay:**\n```\n{replay}\n```\n\n"
        f"**Sample:**\n```poly\n{source}\n```\n"
    )
