"""Standalone fuzz-inspect: inspect one sample, list labels it hits and backend paths.

Item 50.
"""

from __future__ import annotations

from pathlib import Path

from tools import fast_fuzz


def _labels_for_source(source: str) -> set[str]:
    # Reuse fast_fuzz instrumentation by running the sample through the lanes.
    try:
        return set(fast_fuzz._labels_for_source(source))  # type: ignore[attr-defined]
    except AttributeError:
        return set()


def inspect(path: Path, args=None) -> int:
    source = path.read_text(encoding="utf-8")
    print(f"sample: {path}")
    print("backend paths exercised:")
    # Run through python lane to gather hit labels
    labels = set()
    try:
        labels = fast_fuzz.collect_labels_for_source(source)
    except AttributeError:
        labels = _labels_for_source(source)
    print(f"labels hit ({len(labels)}):")
    for lab in sorted(labels):
        print(f"  {lab}")
    return 0
