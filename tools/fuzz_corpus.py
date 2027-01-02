"""The corpus: hand-written seeds, bug templates, and what a run decides to keep.

``tools/fuzz_targets.py`` is the hand-written half — 29 programs plus the
mutation operators. That file is the *taste* of the campaign: it says which
shapes are interesting. It is deliberately not edited by the fuzzer.

``tools/corner_cases.py`` expands the records in ``NOTES.md`` into programs
under ``tests/cases/bug``. Those are the third half, and they are the best
grammar skeletons the project has: every one of them is a program that was
known to reach a specific compiler decision, already syntactically valid. The
generator mutates them by path, so the campaign starts from fifty shapes it
never had to invent.

The rest lives under ``build/fuzz/corpus``: a case that reached a label nobody
had reached before is saved as a seed of its own, so the next run can mutate
*it* rather than starting again from the same 29 programs. Harvested seeds are
capped and ordered by arrival; deleting the directory is the reset button.

Every case is generated deterministically from ``(index)`` plus the seed
weights the store hands over, so a reduced case can always be reproduced by
the same index.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from compiler.core.lexer import LexError
from compiler.core.parser import ParseError
from tools import fuzz_artifacts, fuzz_state, fuzz_targets

CORPUS_CAP = 256
CORPUS_MAX_BYTES = 1024 * 1024
MAX_CORPUS_BYTES = CORPUS_MAX_BYTES
#: One case in this many mutates a bug template instead of a hand-written seed.
TEMPLATE_WINDOW = 5
#: Reading every bug case on every case would be worse than the fuzzing.
TEMPLATE_CAP = 96
#: A harvested seed nobody has mutated yet is the freshest thing in the corpus:
#: it is the one program that reached ground the hand-written seeds cannot. The
#: rotation used to ignore that and walk the list in arrival order, so a batch
#: of seventeen new seeds waited behind every older one.
HARVEST_NEWCOMER = 2.0
#: A harvested seed that keeps paying keeps its weight, one that paid once and
#: stopped decays to this floor; neither may fall out of the lottery entirely.
HARVEST_FLOOR = 0.35
#: The golden-ratio step spreads successive picks around the wheel instead of
#: hovering on one seed when one weight dominates.
WHEEL_STEP = 0.6180339887498949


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
    #: How many of the mutations only survived because a parse wall was solved.
    repairs: int = 0
    #: True for a B-tier template: the front end accepts it, the lanes do not
    #: agree on it, so it is worth mutating but not worth a differential run.
    exempt: bool = False


def corpus_dir(repo: Path) -> Path:
    return repo / "build" / "fuzz" / "corpus"


def template_seeds(repo: Path) -> list[Path]:
    """The programs `corner_cases.py` generated: valid, and each one a record."""
    root = repo / "tests" / "cases" / "bug"
    if not root.is_dir():
        return []
    return sorted(root.rglob("*.poly"))[:TEMPLATE_CAP]


def template_tiers(repo: Path) -> tuple[list[Path], list[Path]]:
    """Split the templates into the two that are worth mutating.

    An earlier rule demanded agreement and kept 0 of 53 files: every bug record
    is either an intentional diagnostic or carries a divergence the lanes never
    settled, so "must agree" removed the whole corpus. Three tiers say what each
    file is actually good for:

    * **A** — lowers and agrees unmutated. Triple the budget, safe to diff.
    * **B** — the front end accepts it, the lanes disagree. Still a rich syntax
      skeleton, so it is mutated, but a differential run on it would only
      re-report the known divergence: those cases are marked exempt.
    * **C** — the front end refuses it (a diagnostic record). Dropped: it can
      only produce refusals.
    """
    from compiler.lowering import driver as lowering
    from tools import fuzz_oracles

    agreed: list[Path] = []
    divergent: list[Path] = []
    for index, path in enumerate(template_seeds(repo)):
        text = path.read_text(encoding="utf-8")
        try:
            lowering.lower_text(text)
        except (LexError, ParseError, OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, UnicodeError, SyntaxError):  # noqa: S112 - a diagnostic template is just out
            continue
        verdict = fuzz_oracles.evaluate(
            index, text, name=path.parent.name, feature="template"
        )
        if verdict.status == "agree":
            agreed.append(path)
        else:
            divergent.append(path)
    return agreed, divergent


#: Example programs and stdlib modules are real syntax, not just mutation
#: targets. A file longer than this is a whole program with its own runtime
#: (gui.poly), so mutating it costs more than the grammar it teaches.
LIBRARY_MAX_LINES = 240
LIBRARY_CAP = 48


def library_seed_paths(repo: Path) -> list[Path]:
    """Programs under ``examples/`` and ``stdlib/`` that are worth mutating."""
    paths: list[Path] = []
    for root in (repo / "examples", repo / "stdlib"):
        if root.is_dir():
            paths.extend(sorted(root.rglob("*.poly")))
    kept: list[Path] = []
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if not text.strip() or len(text.splitlines()) > LIBRARY_MAX_LINES:
            continue
        kept.append(path)
    return kept[:LIBRARY_CAP]


def library_tiers(repo: Path) -> tuple[list[Path], list[Path]]:
    """Split library programs into agreeing and divergent, like the templates.

    Only a program the front end accepts and the Python lane lowers is kept:
    a record that lowers nothing can only produce refusals. The split matters
    because a divergent program is mutated but not diffed, so a known
    divergence is not reported again on every run.
    """
    from compiler.lowering import driver as lowering
    from tools import fuzz_oracles

    agreed: list[Path] = []
    divergent: list[Path] = []
    for index, path in enumerate(library_seed_paths(repo)):
        try:
            text = path.read_text(encoding="utf-8")
            lowering.lower_text(text)
        except (LexError, ParseError, OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, UnicodeError, SyntaxError):  # noqa: S112 - a refused file is just out
            continue
        verdict = fuzz_oracles.evaluate(index, text, name=path.stem, feature="library")
        if verdict.status == "agree":
            agreed.append(path)
        else:
            divergent.append(path)
    return agreed, divergent


def usable_templates(repo: Path) -> list[Path]:
    """The templates worth mutating: the A tier, and only the A tier.

    Kept for callers that want a clean corpus; the driver uses
    :func:`template_tiers` so the B tier can be mutated without being diffed.
    """
    agreed, _divergent = template_tiers(repo)
    return agreed


def load(repo: Path) -> list[Path]:
    """The harvested seeds, oldest first."""
    directory = corpus_dir(repo)
    if not directory.is_dir():
        return []
    return sorted(directory.glob("*.poly"))[:CORPUS_CAP]


def sanitize_source(text: str) -> str:
    """Redact paths and credentials before a seed is stored."""
    return fuzz_artifacts.redact_text(text)


def redact_text(text: str) -> str:
    return fuzz_artifacts.redact_text(text)


def cap_text(text: str, limit: int = CORPUS_MAX_BYTES) -> str:
    return fuzz_artifacts.cap_text(text, limit=limit)


def harvest(repo: Path, source: str, stamp: str, *, dedupe: bool = True) -> Path:
    """Keep a program that reached new ground, then prune the oldest over the cap.

    The store only harvests a case whose hits were new, so two different cases
    can still write the same bytes. A duplicate is dropped rather than saved:
    copies cost a read on every later run and teach the mutator nothing.
    """
    directory = corpus_dir(repo)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{stamp}.poly"
    sanitized = sanitize_source(source)
    new_fp = fuzz_artifacts.semantic_fingerprint(sanitized)
    if dedupe:
        for existing in sorted(directory.glob("*.poly")):
            if existing.name == path.name:
                continue
            try:
                if fuzz_artifacts.semantic_fingerprint(existing.read_text(encoding="utf-8")) == new_fp:
                    return existing
            except (OSError, UnicodeError):
                continue
    if not path.exists():
        path.write_text(sanitized, encoding="utf-8")
    fuzz_artifacts.prune_duplicates(directory, keep=path)
    existing = sorted(directory.glob("*.poly"))
    for old in existing[: max(0, len(existing) - CORPUS_CAP)]:
        old.unlink(missing_ok=True)
    # Keep the harvested corpus below its byte cap as well as its file cap.
    while existing and fuzz_artifacts._directory_size(directory) > CORPUS_MAX_BYTES:
        oldest = existing.pop(0)
        oldest.unlink(missing_ok=True)
    return path


def weights(cache: fuzz_state.Cache) -> list[float]:
    """One weight per hand-written seed: its labels times its own energy.

    The energy term is what stops a mature corpus from spending the whole
    budget on the seeds that were interesting in run one.
    """
    weights: list[float] = []
    for seed in fuzz_targets.SEEDS:
        weight = cache.weight_for(seed.expects, seed=seed.name)
        # std_llm seeds hang often; keep them in the corpus but deprioritise them
        # by default so they do not dominate a run.
        if seed.feature == "std_llm" and not getattr(
            fuzz_targets, "INCLUDE_LLM_MUTATIONS", False
        ):
            weight = max(0.1, weight * 0.1)
        weights.append(weight)
    return weights


def harvested_weights(cache: fuzz_state.Cache, paths: Iterable[Path]) -> list[float]:
    """One weight per harvested seed: a newcomer first, then its own energy.

    A seed the store has never picked is worth the most, because it is the only
    program in the corpus that demonstrably reached something new; after that
    the energy it earned decides. The floor keeps a cooled seed in the lottery,
    so a bug that only a stale seed can reach is not walled off forever.
    """
    weights: list[float] = []
    for path in paths:
        stat = cache.seeds.get(f"harvested:{path.stem}")
        if stat is None or not stat.picks:
            weights.append(HARVEST_NEWCOMER)
        else:
            weights.append(max(HARVEST_FLOOR, cache.energy(stat.key)))
    return weights


def pick_harvested(paths: list[Path], weights: list[float], slot: int) -> Path:
    """The *slot*-th pick from the weighted wheel, deterministically.

    The wheel is walked by a golden-ratio stride so consecutive slots land on
    different seeds; an index modulo the list length would have made every
    window a fixed rotation no weight could change.
    """
    if not paths:
        raise ValueError("no harvested seeds to pick from")
    total = sum(weights)
    if total <= 0:
        return paths[slot % len(paths)]
    point = ((slot * WHEEL_STEP) % 1.0) * total
    seen = 0.0
    for path, weight in zip(paths, weights):
        seen += weight
        if point < seen:
            return path
    return paths[-1]


def _apply_chain(
    base: str, chosen: Iterable[str], rng: random.Random
) -> tuple[str, tuple[str, ...], int]:
    """Apply mutations in order, repairing a parse wall instead of dropping it.

    A mutation that breaks the grammar used to be thrown away. The diagnostic
    names the token the parser wanted and where, so one insertion often saves
    the case; those are counted, because a campaign that solves many walls is
    reaching constructs its plain mutations cannot.
    """
    source = base
    applied: list[str] = []
    repairs = 0
    for name in chosen:
        mutated = fuzz_targets._apply_mutation(name, source, rng)
        problem = fuzz_targets.parse_error(mutated)
        if problem:
            fixed = fuzz_targets.repair(mutated, problem)
            if not fixed or fuzz_targets.parse_error(fixed):
                continue
            mutated = fixed
            repairs += 1
            applied.append(f"{name}+fix")
        else:
            applied.append(name)
        source = mutated
    return source, tuple(applied), repairs


def generate(
    index: int,
    cache: fuzz_state.Cache,
    harvested: list[Path],
    *,
    window: int = 8,
    templates: Iterable[Path] = (),
    template_window: int = TEMPLATE_WINDOW,
    exempt_templates: Iterable[Path] = (),
    harvest_weights: Sequence[float] | None = None,
) -> Case:
    """Build case *index*: mostly mutations of the hand-written seeds.

    Every *window*-th case mutates a harvested seed instead, which is how a
    program that once reached new ground keeps paying off; every
    *template_window*-th case mutates a corner-case program, which is how the
    campaign gets syntactically deep input without inventing it. The harvested
    pick is weighted by :func:`harvested_weights`, so a fresh seed is mutated
    before an old one that has stopped paying; *harvest_weights* lets the
    caller compute that once per round instead of once per case.
    """
    rng = random.Random(f"ultimate:{index}")
    # The cap prunes the oldest seeds, so a harvested path can disappear between
    # rounds; a missing one is skipped rather than crashing the worker.
    harvested = [path for path in harvested if path.exists()]
    if harvested and index % window == 0:
        wheel = (
            list(harvest_weights)
            if harvest_weights is not None and len(harvest_weights) == len(harvested)
            else harvested_weights(cache, harvested)
        )
        path = pick_harvested(harvested, wheel, index // window)
        base = path.read_text(encoding="utf-8")
        source, applied, repairs = _apply_chain(
            base, fuzz_targets._choose_mutations(rng, base, limit=2), rng
        )
        return Case(
            index=index,
            source=source,
            name=f"harvested:{path.stem}",
            feature="harvested",
            expects=(),
            mutations=applied,
            harvested=True,
            repairs=repairs,
        )
    pool = list(templates)
    exempt_set = set(exempt_templates)
    if pool and index % template_window == 0:
        path = pool[(index // template_window) % len(pool)]
        base = path.read_text(encoding="utf-8")
        source, applied, repairs = _apply_chain(
            base, fuzz_targets._choose_mutations(rng, base, limit=2), rng
        )
        return Case(
            index=index,
            source=source,
            name=f"template:{path.stem}",
            feature="template",
            expects=(),
            mutations=applied,
            repairs=repairs,
            exempt=path in exempt_set,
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
    source, applied, repairs = _apply_chain(
        seed_case.source,
        fuzz_targets._choose_mutations(rng, seed_case.source, limit=2),
        rng,
    )
    return Case(
        index=index,
        source=source,
        name=seed_case.name,
        feature=seed_case.feature,
        expects=seed_case.expects,
        mutations=applied,
        repairs=repairs,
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


def classify(
    status: str = "", kind: str = "", new_label: bool = False, allowed: bool = False
) -> str:
    """Classify a case into one of the corpus buckets.

    Buckets: interesting, boring, rejected, known-bug, generator-error,
    hang, flaky.
    """
    status = (status or "").strip().lower().replace("-", "_")
    kind = (kind or "").strip().lower().replace("-", "_")
    if status in {"hang"} or kind in {"hang"}:
        return "hang"
    if (
        status in {"generator_error", "generatorerror"}
        or kind
        in {
            "generator_error",
            "generatorerror",
        }
        or "generator" in kind
    ):
        return "generator-error"
    if status in {"flaky"} or kind in {"flaky"}:
        return "flaky"
    if status in {"front_end_refused", "reference_refused", "parse_error", "refused"}:
        return "rejected"
    if (
        allowed
        or status in {"known_bug", "knownbug"}
        or kind in {"known_bug", "knownbug"}
    ):
        return "known-bug"
    if (kind and kind != "agree" or new_label) and (status == "candidate" or new_label):
        return "interesting"
    if status == "candidate":
        return "interesting"
    return "boring"


def classify_case(*args: Any, **kwargs: Any) -> str:
    return classify(*args, **kwargs)


def classify_outcome(*args: Any, **kwargs: Any) -> str:
    return classify(*args, **kwargs)



def semantic_fingerprint(text: str) -> str:
    """Re-export of :func:`tools.fuzz_artifacts.semantic_fingerprint`."""
    return fuzz_artifacts.semantic_fingerprint(text)


def corner_case_paths(repo: Path) -> list[Path]:
    """The programs generated by ``tools/corner_cases.py`` (if present)."""
    root = repo / "tests" / "cases" / "bug"
    if not root.is_dir():
        return []
    return sorted(root.rglob("*.poly"))


def sync_corner_cases_to_corpus(repo: Path) -> int:
    """Merge corner-case programs into the persistent corpus (deduplicated)."""
    added = 0
    for path in corner_case_paths(repo):
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if not source.strip():
            continue
        from tools import fuzz_targets

        if fuzz_targets.parse_error(source):
            continue
        harvest(repo, source, f"corner_{path.stem}")
        added += 1
    return added


def prune_corpus(repo: Path) -> int:
    """Remove invalid / empty / unparseable seeds from the harvested corpus."""
    from tools import fuzz_targets

    directory = corpus_dir(repo)
    if not directory.is_dir():
        return 0
    removed = 0
    for path in sorted(directory.glob("*.poly")):
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            path.unlink(missing_ok=True)
            removed += 1
            continue
        if not source.strip() or fuzz_targets.parse_error(source):
            path.unlink(missing_ok=True)
            removed += 1
    # Deduplicate by semantic fingerprint too.
    removed += fuzz_artifacts.prune_duplicates(directory)
    return removed


# Aliases for callers that use other names.
merge_corner_cases_into_corpus = sync_corner_cases_to_corpus
prune_invalid_corpus = prune_corpus
prune_stale_corpus = prune_corpus
dedupe_corpus = lambda repo: fuzz_artifacts.prune_duplicates(corpus_dir(repo))


__all__ = [
    "CORPUS_CAP",
    "CORPUS_MAX_BYTES",
    "MAX_CORPUS_BYTES",
    "TEMPLATE_CAP",
    "TEMPLATE_WINDOW",
    "Case",
    "by_labels",
    "by_target",
    "cap_text",
    "corpus_dir",
    "generate",
    "generate_for",
    "harvest",
    "corner_case_paths",
    "sync_corner_cases_to_corpus",
    "prune_corpus",
    "semantic_fingerprint",
    "load",
    "redact_text",
    "sanitize_source",
    "template_seeds",
    "weights",
]
