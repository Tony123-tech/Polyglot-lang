"""Corpus management: partitions, merge, prune, import, priority, bad seeds, sync.

Items 23-30.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

PARTITIONS = ("smoke", "coverage", "bug-repro", "regression")


def partition_dir(root: Path, name: str) -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def merge_corpora(sources: list[Path], dest: Path) -> int:
    """Item 30: merge multiple corpus outputs."""
    dest.mkdir(parents=True, exist_ok=True)
    count = 0
    seen: set[str] = set()
    for src in sources:
        if not src.exists():
            continue
        for p in src.rglob("*.poly"):
            text = p.read_text(encoding="utf-8")
            if text in seen:
                continue
            seen.add(text)
            (dest / p.name).write_text(text, encoding="utf-8")
            count += 1
    return count


def semantic_dedup(texts: list[str]) -> list[str]:
    """Item 22: semantic dedup (normalize whitespace)."""
    out = []
    seen = set()
    for t in texts:
        key = " ".join(t.split())
        if key in seen:
            continue
        seen.add(key)
        out.append(t)
    return out


def prune_corpus(
    root: Path, keep_labels: set[str], label_of: dict[str, set[str]]
) -> int:
    """Item 25: retain seeds that hit new labels, remove redundant ones."""
    removed = 0
    for p in list(root.rglob("*.poly")):
        labs = label_of.get(p.name, set())
        if not (labs & keep_labels):
            p.unlink()
            removed += 1
    return removed


def import_external_seeds(src: Path, dest: Path) -> int:
    """Item 26."""
    dest.mkdir(parents=True, exist_ok=True)
    count = 0
    if src.is_file():
        files = [src]
    else:
        files = list(src.rglob("*.poly"))
    for p in files:
        (dest / p.name).write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
        count += 1
    return count


def bad_seeds(root: Path, parse_fail: set[str], timeouts: set[str]) -> list[Path]:
    """Item 29."""
    out = []
    for p in root.rglob("*.poly"):
        if p.name in parse_fail or p.name in timeouts:
            out.append(p)
    return out


def priority_score(labels_hit: set[str], missing: set[str]) -> int:
    """Item 28: favour seeds triggering multiple missing labels."""
    return len(labels_hit & missing)


def sync_corpus(src: Path, dest: Path) -> Path:
    """Item 24: compressed incremental sync."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(src, "rb") as f:
        data = f.read()
    out = dest.with_suffix(dest.suffix + ".gz")
    with gzip.open(out, "wb") as f:
        f.write(data)
    return out


def seed_metadata(path: Path, origin: str, labels: list[str], minimized: bool) -> dict:
    """Item 21."""
    import time

    return {
        "path": str(path),
        "origin": origin,
        "labels": labels,
        "created": time.time(),
        "minimized": minimized,
    }


def write_seed_metadata(path: Path, meta: dict) -> None:
    (path.with_suffix(path.suffix + ".meta.json")).write_text(
        json.dumps(meta, indent=2), encoding="utf-8"
    )
