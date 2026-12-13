"""The state store the ultimate fuzzer schedules from.

The fast pass in ``fuzz_cache.py`` remembers one thing: which branch labels a
previous run reached. That is enough to weight seeds, and not enough to decide
what to attack next, because it cannot tell the difference between

* a label that was covered and whose code is still the same,
* a label that was covered by a case that has since been fixed,
* and a label that produced two bugs and is therefore a bad neighbourhood.

This store keeps the three hashes that decide whether its contents still mean
anything, a state machine per label, and a bug density per label so that the
scheduler can aim at the code that has been producing defects.

States: ``uncovered`` -> ``covered`` -> ``pending_revalidate`` (compiler moved)
-> ``covered`` (verified under the new hash), with ``known_bug`` whenever a
fingerprint was attributed to the label, and ``fixed`` when the record was
closed. Time decay lifts anything that has not been touched for a few runs, so
a label cannot fall out of the schedule for good.

The file lives under ``build/fuzz/state.json``: a run artifact, not a
repository file.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA = "3"
UNCOVERED = "uncovered"
COVERED = "covered"
PENDING = "pending_revalidate"
KNOWN_BUG = "known_bug"
FIXED = "fixed"
STATES = (UNCOVERED, COVERED, PENDING, KNOWN_BUG, FIXED)

# How much a label in each state deserves the next slice of the budget.
BASE_WEIGHT = {
    UNCOVERED: 1.0,
    PENDING: 0.9,
    KNOWN_BUG: 0.7,
    COVERED: 0.25,
    FIXED: 0.3,
}
# A label untouched for this many runs gets a revisit bonus, so the schedule
# cannot starve it by accident.
DECAY_RUNS = 3
DECAY_BONUS = 0.25


def compiler_hash(repo: Path) -> str:
    """Hash the lowering sources the labels and the lanes are read from."""
    digest = hashlib.sha256()
    root = repo / "compiler" / "lowering"
    for path in sorted(root.rglob("*.py")):
        digest.update(path.relative_to(repo).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def targets_hash(repo: Path) -> str:
    """Hash the generator: seeds, mutations and the label prefixes.

    A change here invalidates every hit, because the hits were produced by a
    different question.
    """
    digest = hashlib.sha256()
    for name in ("fuzz_targets.py", "fuzz_cache.py"):
        path = repo / "tools" / name
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


@dataclass
class Target:
    """One branch label, what the store knows about it, and how it behaves."""

    key: str
    state: str = UNCOVERED
    cases: int = 0
    bugs: int = 0
    last_hit_compiler: str = ""
    last_verified_compiler: str = ""
    last_touch_run: int = 0
    fingerprints: list[str] = field(default_factory=list)

    @property
    def density(self) -> float:
        """Bugs per case, floored at one case so a first bug is not infinite."""
        return self.bugs / max(self.cases, 1)

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "state": self.state,
            "cases": self.cases,
            "bugs": self.bugs,
            "last_hit_compiler": self.last_hit_compiler,
            "last_verified_compiler": self.last_verified_compiler,
            "last_touch_run": self.last_touch_run,
            "fingerprints": list(self.fingerprints),
        }


@dataclass
class Cache:
    """The whole store: hashes, per-label state, and the run counters."""

    schema: str = SCHEMA
    compiler_hash: str = ""
    targets_hash: str = ""
    targets: dict[str, Target] = field(default_factory=dict)
    runs: int = 0
    cases: int = 0
    rebuilds: int = 0
    harvested: int = 0

    # -- reading ------------------------------------------------------

    def uncovered(self) -> list[str]:
        return [
            key for key, target in self.targets.items() if target.state == UNCOVERED
        ]

    def pending(self) -> list[str]:
        return [key for key, target in self.targets.items() if target.state == PENDING]

    def coverage(self) -> float:
        if not self.targets:
            return 0.0
        reached = sum(1 for t in self.targets.values() if t.state != UNCOVERED)
        return reached / len(self.targets)

    def counts(self) -> dict[str, int]:
        counts = {state: 0 for state in STATES}
        for target in self.targets.values():
            counts[target.state] = counts.get(target.state, 0) + 1
        return counts

    def priority(self, key: str, run: int | None = None) -> float:
        """How much this label deserves the budget right now."""
        target = self.targets.get(key)
        if target is None:
            return 0.0
        weight = BASE_WEIGHT[target.state]
        weight += min(1.0, target.density * 3.0)
        now = self.runs if run is None else run
        if now - target.last_touch_run >= DECAY_RUNS:
            weight += DECAY_BONUS
        return weight

    def weight_for(self, expects: Iterable[str]) -> float:
        """The best priority among the labels a seed says it reaches."""
        best = 0.05
        for key in self.targets:
            if any(part in key for part in expects):
                best = max(best, self.priority(key))
        return best

    # -- writing ------------------------------------------------------

    def touch(self, hits: Iterable[str], compiler: str, run: int) -> list[str]:
        """Record that a case reached *hits*; return the labels that were new."""
        fresh: list[str] = []
        for key in hits:
            target = self.targets.setdefault(key, Target(key))
            target.cases += 1
            target.last_touch_run = run
            target.last_hit_compiler = compiler
            if target.state == UNCOVERED:
                fresh.append(key)
                target.state = PENDING
            elif target.state == COVERED and target.last_verified_compiler != compiler:
                target.state = PENDING
        return fresh

    def verify(self, key: str, compiler: str) -> None:
        """A clean case ran under the current compiler: the label is verified."""
        target = self.targets.get(key)
        if target is None or target.state == KNOWN_BUG:
            return
        target.last_verified_compiler = compiler
        target.state = COVERED

    def attribute(self, labels: Iterable[str], fingerprint: str, compiler: str) -> None:
        """Charge one fingerprint to the labels it came from."""
        for key in labels:
            target = self.targets.setdefault(key, Target(key))
            target.state = KNOWN_BUG
            target.last_hit_compiler = compiler
            if fingerprint not in target.fingerprints:
                target.fingerprints.append(fingerprint)
                target.bugs += 1

    def mark_fixed(self, key: str) -> bool:
        """Close a target's bug record without deleting its history."""
        target = self.targets.get(key)
        if target is None:
            return False
        target.state = FIXED
        return True

    def harvest(self, count: int = 1) -> None:
        self.harvested += count

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "compiler_hash": self.compiler_hash,
            "targets_hash": self.targets_hash,
            "runs": self.runs,
            "cases": self.cases,
            "rebuilds": self.rebuilds,
            "harvested": self.harvested,
            "targets": {key: target.as_dict() for key, target in self.targets.items()},
        }


def discover(repo: Path) -> list[str]:
    """The labels, read from the IR and the lanes (one implementation shared)."""
    from tools import fuzz_cache

    return fuzz_cache.discover_targets(repo)


def load(path: Path, *, repo: Path) -> Cache:
    """Read the store, or rebuild it when any hash says it no longer applies."""

    body: dict[str, Any] = {}
    if path.exists():
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            body = {}
    cache = Cache(
        schema=str(body.get("schema", "")),
        compiler_hash=str(body.get("compiler_hash", "")),
        targets_hash=str(body.get("targets_hash", "")),
        runs=int(body.get("runs", 0)),
        cases=int(body.get("cases", 0)),
        rebuilds=int(body.get("rebuilds", 0)),
        harvested=int(body.get("harvested", 0)),
    )
    for key, raw in dict(body.get("targets", {})).items():
        cache.targets[key] = Target(
            key=key,
            state=str(raw.get("state", UNCOVERED)),
            cases=int(raw.get("cases", 0)),
            bugs=int(raw.get("bugs", 0)),
            last_hit_compiler=str(raw.get("last_hit_compiler", "")),
            last_verified_compiler=str(raw.get("last_verified_compiler", "")),
            last_touch_run=int(raw.get("last_touch_run", 0)),
            fingerprints=list(raw.get("fingerprints", [])),
        )

    current_compiler = compiler_hash(repo)
    current_targets = targets_hash(repo)
    labels = discover(repo)

    # The generator moved: every hit answered a different question.
    if cache.targets_hash and cache.targets_hash != current_targets:
        cache = Cache(
            compiler_hash=current_compiler,
            targets_hash=current_targets,
            runs=cache.runs,
            cases=cache.cases,
            rebuilds=cache.rebuilds + 1,
            harvested=cache.harvested,
        )
    elif not cache.targets_hash:
        cache.targets_hash = current_targets

    # The lowering moved: labels are rebuilt, surviving hits go up for review,
    # and a label that newly appeared is uncovered.
    if cache.compiler_hash != current_compiler or set(cache.targets) != set(labels):
        cache.rebuilds += 1
        kept = {
            key: target for key, target in cache.targets.items() if key in set(labels)
        }
        cache.targets = {}
        for key in labels:
            target = kept.get(key, Target(key))
            if (
                target.state == COVERED
                and target.last_verified_compiler != current_compiler
            ):
                target.state = PENDING
            cache.targets[key] = target
        cache.compiler_hash = current_compiler
    cache.schema = SCHEMA
    return cache


def save(cache: Cache, path: Path) -> None:
    """Write the store atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(cache.as_dict(), indent=2, sort_keys=True), encoding="utf-8"
    )
    temporary.replace(path)


__all__ = [
    "COVERED",
    "FIXED",
    "KNOWN_BUG",
    "PENDING",
    "SCHEMA",
    "STATES",
    "UNCOVERED",
    "Cache",
    "Target",
    "compiler_hash",
    "discover",
    "load",
    "save",
    "targets_hash",
]
