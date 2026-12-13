"""The corpus: hand-written seeds, plus the programs a run decides are worth
keeping.

``tools/fuzz_targets.py`` is the hand-written half — 27 programs plus the
mutation operators. That file is the *taste* of the campaign: it says which
shapes are interesting. It is deliberately not edited by the fuzzer.

The other half lives under ``build/fuzz/corpus``: a case that reached a label
nobody had reached before is saved as a seed of its own, so the next run can
mutate *it* rather than starting again from the same 27 programs. Harvested
seeds are capped and ordered by arrival; deleting the directory is the reset
button.

Every case is generated deterministically from ``(index)`` plus the seed
weights the store hands over, so a reduced case can always be reproduced by
the same index.
"""

from __future__ import annotations

import random
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from tools import fuzz_state, fuzz_targets

CORPUS_CAP = 256


@dataclass(frozen=True)
class Case:
    """One program to run, with the provenance the report needs."""

    index: int
    source: str
    name: str
    feature: str
    expects: tuple[str, ...]
    mutations: tuple[str, ...]
    harvested: bool = False


def corpus_dir(repo: Path) -> Path:
    return repo / "build" / "fuzz" / "corpus"


def load(repo: Path) -> list[Path]:
    """The harvested seeds, oldest first."""
    directory = corpus_dir(repo)
    if not directory.is_dir():
        return []
    return sorted(directory.glob("*.poly"))[:CORPUS_CAP]


def harvest(repo: Path, source: str, stamp: str) -> Path:
    """Keep a program that reached new ground, then prune the oldest over the cap."""
    directory = corpus_dir(repo)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{stamp}.poly"
    if not path.exists():
        path.write_text(source, encoding="utf-8")
    existing = sorted(directory.glob("*.poly"))
    for old in existing[: max(0, len(existing) - CORPUS_CAP)]:
        old.unlink(missing_ok=True)
    return path


def weights(cache: fuzz_state.Cache) -> list[float]:
    """One weight per hand-written seed, from the labels it says it reaches."""
    return [cache.weight_for(seed.expects) for seed in fuzz_targets.SEEDS]


def generate(
    index: int,
    cache: fuzz_state.Cache,
    harvested: list[Path],
    *,
    window: int = 8,
) -> Case:
    """Build case *index*: mostly mutations of the hand-written seeds.

    Every *window*-th case mutates a harvested seed instead, which is how a
    program that once reached new ground keeps paying off.
    """
    rng = random.Random(f"ultimate:{index}")
    if harvested and index % window == 0:
        path = harvested[(index // window) % len(harvested)]
        base = path.read_text(encoding="utf-8")
        chosen = fuzz_targets._choose_mutations(rng, limit=2)
        source = base
        applied: tuple[str, ...] = ()
        for name in chosen:
            mutated = fuzz_targets._apply_mutation(name, source, rng)
            if fuzz_targets._parses(mutated):
                source, applied = mutated, (*applied, name)
        return Case(
            index=index,
            source=source,
            name=f"harvested:{path.stem}",
            feature="harvested",
            expects=(),
            mutations=applied,
            harvested=True,
        )
    case = fuzz_targets.generate_case(fuzz_targets.DEFAULT_SEED, index, weights(cache))
    seed = next(item for item in fuzz_targets.SEEDS if item.name == case.name)
    return Case(
        index=index,
        source=case.source,
        name=case.name,
        feature=case.feature,
        expects=seed.expects,
        mutations=case.mutations,
    )


def generate_for(seed_case: Case, index: int) -> Case:
    """Mutate one chosen seed deterministically (the ``--target`` schedule)."""
    rng = random.Random(f"target:{seed_case.name}:{index}")
    chosen = fuzz_targets._choose_mutations(rng, limit=2)
    source = seed_case.source
    applied: tuple[str, ...] = ()
    for name in chosen:
        mutated = fuzz_targets._apply_mutation(name, source, rng)
        if fuzz_targets._parses(mutated):
            source, applied = mutated, (*applied, name)
    return Case(
        index=index,
        source=source,
        name=seed_case.name,
        feature=seed_case.feature,
        expects=seed_case.expects,
        mutations=applied,
    )


def by_target(repo: Path, target: str) -> list[Case]:
    """The untouched seeds whose labels mention *target* (a substring match)."""
    cases: list[Case] = []
    for position, seed in enumerate(fuzz_targets.SEEDS):
        if not any(target in part for part in (*seed.expects, seed.feature, seed.name)):
            continue
        cases.append(
            Case(
                index=position,
                source=seed.source,
                name=seed.name,
                feature=seed.feature,
                expects=seed.expects,
                mutations=(),
            )
        )
    return cases


def by_labels(repo: Path, keys: Iterable[str]) -> list[Case]:
    """Seeds that claim to reach at least one of the chosen labels.

    This is how a glob or ``@hot`` target turns into a case stream: the labels
    are picked from the store, then the seeds whose tag list mentions them are
    the ones that can pay the debt.
    """
    wanted = tuple(keys)
    if not wanted:
        return []
    cases: list[Case] = []
    for position, seed in enumerate(fuzz_targets.SEEDS):
        if not any(any(part in key for part in seed.expects) for key in wanted):
            continue
        cases.append(
            Case(
                index=position,
                source=seed.source,
                name=seed.name,
                feature=seed.feature,
                expects=seed.expects,
                mutations=(),
            )
        )
    return cases


__all__ = [
    "CORPUS_CAP",
    "Case",
    "by_target",
    "corpus_dir",
    "generate",
    "generate_for",
    "harvest",
    "load",
    "weights",
]
