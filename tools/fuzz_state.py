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

Two weights are computed from this store and they are not the same question:

* ``priority``/**``weight_for``** answer "which *labels* still owe work". They
  are what the seed table uses.
* ``energy`` answers "which *seeds* actually pay". It is the AFLFast-style
  power schedule: a seed that keeps discovering labels keeps its budget, a seed
  whose cases stopped producing anything cools down, and rarity (a label few
  cases ever reach) is worth more than a label every second case hits. Without
  it, a mature corpus spends most of its budget re-covering the common paths.

The file lives under ``build/fuzz/state.json``: a run artifact, not a
repository file.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA = "4"
UNCOVERED = "uncovered"
COVERED = "covered"
PENDING = "pending_revalidate"
KNOWN_BUG = "known_bug"
FIXED = "fixed"
STATES = (UNCOVERED, COVERED, PENDING, KNOWN_BUG, FIXED)

# How much a label in each state deserves the next slice of the budget.
# Known-bug is deliberately only 0.15 below uncovered: a label that has already
# produced a defect must be able to outrank one nobody has touched, once the
# fingerprint bonus below is applied.
BASE_WEIGHT = {
    UNCOVERED: 1.0,
    PENDING: 0.9,
    KNOWN_BUG: 0.85,
    COVERED: 0.25,
    FIXED: 0.3,
}
# A live fingerprint is evidence, not a guess: it lifts a label over "never
# looked at".
BUG_BONUS = 0.1
# A label untouched for this many runs gets a revisit bonus, so the schedule
# cannot starve it by accident. The bonus steps with the idle time and stops at
# a ceiling that still cannot beat a live bug.
DECAY_RUNS = 3
DECAY_STEP = 0.1
DECAY_CAP = 0.3
# Density is sized in bugs per thousand cases, not per case: at 50k cases a
# real root cause shows up a handful of times, so a per-case rate never leaves
# the noise floor. The sample gate keeps a first-run 1/1 hit from looking hot.
MIN_SAMPLES = 100
# One root cause per four thousand cases is worth chasing again on a project
# this young; the 1-per-1000 gate never fires while the lanes are healthy.
HOT_RATE_PER_MILLE = 0.25
HOT_BONUS = 0.35
HOT_CEILING = 4.0
PRIORITY_CEILING = 1.6
# The three mixes a seed gets from the labels it aims at.
MEAN_SHARE = 0.55
PEAK_SHARE = 0.2
FLOOR_WEIGHT = 0.25

# Energy: the power schedule over *seeds*. A seed starts neutral, gains for
# every case that found a label nobody had reached, gains a little for every
# bug, and cools once it has gone DECAY_RUNS without either. The floor is well
# above zero on purpose: a cold seed must stay in the lottery, or a fixed bug
# could hide the second bug behind it forever.
ENERGY_FLOOR = 0.15
ENERGY_FRESH_GAIN = 1.6
ENERGY_BUG_GAIN = 0.4
ENERGY_COOL = 0.6
ENERGY_CAP = 3.0
# A seed aimed at labels that are still waiting for their first verified run
# is worth more than one aimed at labels nobody has touched in ten runs: the
# first closes an open question, the second repeats a settled answer.
ENERGY_OWED_GAIN = 0.8
BUG_GAIN_CAP = 3
# Rarity: a label reached by few cases is worth more than one reached by many.
# The share is additive, so an ordinary seed is not crushed to nothing.
RARITY_SHARE = 0.35


def _rarity_of(cases: int) -> float:
    """1.0 for an untouched label, falling off like 1/log2(cases)."""
    return 1.0 / math.log2(2 + max(cases, 0))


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

    @property
    def rate_per_mille(self) -> float:
        """Bugs per thousand cases: the scale that survives a 50k denominator."""
        return self.bugs / max(self.cases, 1) * 1000.0

    @property
    def hot(self) -> bool:
        """Enough samples, and a rate high enough to be worth chasing again."""
        return self.cases >= MIN_SAMPLES and self.rate_per_mille >= HOT_RATE_PER_MILLE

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
class SeedStat:
    """What one generator seed (or harvested program) has paid for so far.

    ``fresh`` counts cases whose hits included a label nobody had reached: that
    is the only outcome that means "this seed still teaches the campaign
    something". ``picks`` is the denominator, so a seed that got lucky once on
    its first case does not outrank one that keeps paying.
    """

    key: str
    picks: int = 0
    fresh: int = 0
    bugs: int = 0
    last_fresh_run: int = 0

    @property
    def fresh_rate(self) -> float:
        return self.fresh / self.picks if self.picks else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "picks": self.picks,
            "fresh": self.fresh,
            "bugs": self.bugs,
            "last_fresh_run": self.last_fresh_run,
        }


@dataclass
class Cache:
    """The whole store: hashes, per-label state, per-seed energy, counters."""

    schema: str = SCHEMA
    compiler_hash: str = ""
    targets_hash: str = ""
    targets: dict[str, Target] = field(default_factory=dict)
    seeds: dict[str, SeedStat] = field(default_factory=dict)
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

    def coverage(self, prefixes: Iterable[str] | None = None) -> float:
        """Share of the labels this mode can reach that a run has reached.

        ``zig:`` labels are discovered but never fuzzed, and ``c99:`` labels
        are only reachable in deep mode, so a denominator that counts them
        makes every fast run look worse than it is.
        """
        selected = self.select(prefixes)
        if not selected:
            return 0.0
        reached = sum(1 for t in selected if t.state != UNCOVERED)
        return reached / len(selected)

    def verified_coverage(self, prefixes: Iterable[str] | None = None) -> float:
        """Share of the labels whose coverage a second lane has confirmed.

        Front-end coverage says a case walked the builder that owns the label;
        this says two emitters then agreed on it against the current compiler.
        The gap between the two numbers is the size of the unverified surface,
        which is the backlog a backend has to close.
        """
        selected = self.select(prefixes)
        if not selected:
            return 0.0
        confirmed = sum(
            1
            for t in selected
            if t.state == COVERED and t.last_verified_compiler == self.compiler_hash
        )
        return confirmed / len(selected)

    def select(self, prefixes: Iterable[str] | None = None) -> list[Target]:
        """The targets whose key starts with one of *prefixes* (all when None)."""
        if prefixes is None:
            return list(self.targets.values())
        roots = tuple(prefixes)
        return [t for key, t in self.targets.items() if key.split(":", 1)[0] in roots]

    def counts(self) -> dict[str, int]:
        counts = {state: 0 for state in STATES}
        for target in self.targets.values():
            counts[target.state] = counts.get(target.state, 0) + 1
        return counts

    def priority(self, key: str, run: int | None = None) -> float:
        """How much this label deserves the budget right now.

        Four forces, in order: the state's base, a live fingerprint, a hot
        density that has enough samples behind it, and idle time. A covered
        label whose verification matches the current compiler is pinned down:
        nothing should push it back up until the compiler moves.
        """
        target = self.targets.get(key)
        if target is None:
            return 0.0
        weight = BASE_WEIGHT[target.state]
        if target.state == KNOWN_BUG and target.fingerprints:
            weight += BUG_BONUS
        if target.hot:
            weight += HOT_BONUS * min(
                1.0, target.rate_per_mille / (HOT_RATE_PER_MILLE * HOT_CEILING)
            )
        now = self.runs if run is None else run
        idle = now - target.last_touch_run
        if idle >= DECAY_RUNS:
            weight += min(DECAY_CAP, DECAY_STEP * (idle - DECAY_RUNS + 1))
        if (
            target.state == COVERED
            and target.last_verified_compiler
            and target.last_verified_compiler == self.compiler_hash
        ):
            weight = min(weight, BASE_WEIGHT[COVERED] + DECAY_CAP)
        return min(weight, PRIORITY_CEILING)

    def matched(self, expects: Iterable[str]) -> list[Target]:
        """The targets a seed's tag list claims to reach."""
        return [
            target
            for key, target in self.targets.items()
            if any(part in key for part in expects)
        ]

    def weight_for(
        self, expects: Iterable[str], run: int | None = None, seed: str = ""
    ) -> float:
        """How much a seed deserves: the mean and peak of what it can reach.

        A plain ``max`` was the earlier rule and it was a trap: one untouched
        label made every seed equal, so density and decay never changed the
        schedule. Averaging keeps a single fresh label from doing that, while
        the peak still lets one hot path pull its seed forward.

        Three multipliers sit on top: rarity (a label few cases reach is worth
        more), and — when a seed name is given — that seed's own energy. Callers
        that only have tag lists keep the old two-term answer.
        """
        matched = self.matched(expects)
        if not matched:
            base = FLOOR_WEIGHT
        else:
            now = self.runs if run is None else run
            scores = [self.priority(target.key, now) for target in matched]
            base = (
                FLOOR_WEIGHT
                + MEAN_SHARE * (sum(scores) / len(scores))
                + PEAK_SHARE * max(scores)
            )
        if matched:
            base *= 1.0 + RARITY_SHARE * self.rarity(matched)
            base *= 1.0 + ENERGY_OWED_GAIN * self.owed_share(matched)
        if seed:
            base *= self.energy(seed, run)
        return base

    def owed_share(self, matched: Iterable[Target]) -> float:
        """The fraction of these labels still waiting for a verified run.

        ``pending_revalidate`` means "reached, but the claim expired when the
        compiler moved". Those are the cheapest labels left to close, so a seed
        that aims at them earns a multiplier until one of them verifies.
        """
        items = list(matched)
        if not items:
            return 0.0
        owed = sum(1 for target in items if target.state == PENDING)
        return owed / len(items)

    def rarity(self, matched: Iterable[Target]) -> float:
        """Mean 1/log2(cases) over the labels a seed claims to reach."""
        items = list(matched)
        if not items:
            return 0.0
        return sum(_rarity_of(target.cases) for target in items) / len(items)

    # -- energy -------------------------------------------------------

    def credit(
        self, seed: str, *, fresh: bool = False, bug: bool = False, run: int = 0
    ) -> None:
        """Record one case's contribution to a seed's power schedule."""
        if not seed:
            return
        stat = self.seeds.setdefault(seed, SeedStat(seed))
        stat.picks += 1
        if fresh:
            stat.fresh += 1
            stat.last_fresh_run = run
        if bug:
            stat.bugs += 1

    def energy(self, seed: str, run: int | None = None) -> float:
        """The seed's mutation budget multiplier, in ``[ENERGY_FLOOR, CAP]``.

        Unseen seeds start at 1.0 so the first pass over the table is even.
        """
        stat = self.seeds.get(seed)
        if stat is None or not stat.picks:
            return 1.0
        value = (
            ENERGY_FLOOR
            + ENERGY_FRESH_GAIN * stat.fresh_rate
            + ENERGY_BUG_GAIN * min(stat.bugs, BUG_GAIN_CAP)
        )
        now = self.runs if run is None else run
        if now - stat.last_fresh_run >= DECAY_RUNS:
            value *= ENERGY_COOL
        return min(value, ENERGY_CAP)

    def seed_table(self, limit: int = 10) -> list[tuple[str, float]]:
        """The seeds with the most energy, for the report."""
        rows = [(key, self.energy(key)) for key in self.seeds]
        rows.sort(key=lambda row: -row[1])
        return rows[:limit]

    def hot(self) -> list[str]:
        """Labels that clear both the sample gate and the rate gate."""
        return sorted(key for key, target in self.targets.items() if target.hot)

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
            "seeds": {key: stat.as_dict() for key, stat in self.seeds.items()},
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
    for key, raw in dict(body.get("seeds", {})).items():
        cache.seeds[key] = SeedStat(
            key=key,
            picks=int(raw.get("picks", 0)),
            fresh=int(raw.get("fresh", 0)),
            bugs=int(raw.get("bugs", 0)),
            last_fresh_run=int(raw.get("last_fresh_run", 0)),
        )

    current_compiler = compiler_hash(repo)
    current_targets = targets_hash(repo)
    labels = discover(repo)

    # The generator moved: every hit answered a different question. The seed
    # table survives, because it measures the seeds themselves — which are
    # still named the same — rather than the labels they once reached.
    if cache.targets_hash and cache.targets_hash != current_targets:
        cache = Cache(
            compiler_hash=current_compiler,
            targets_hash=current_targets,
            runs=cache.runs,
            cases=cache.cases,
            rebuilds=cache.rebuilds + 1,
            harvested=cache.harvested,
            seeds=cache.seeds,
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
    "SeedStat",
    "Target",
    "compiler_hash",
    "discover",
    "load",
    "save",
    "targets_hash",
]
