"""The ultimate driver: plan, run, remember, and explain.

It replaces `fast_fuzz.py`'s sweep loop with four extra pieces that the plain
loop cannot do:

* **A store** (`fuzz_state`): per-label state machine, bug density, decay, and
  three hashes that decide what survives a change to the compiler or to the
  generator. Cases are drawn from seeds weighted by what the store knows, so a
  label that keeps producing defects crowds out the ones that have been quiet.
* **A funnel** (`fuzz_oracles`): cheap run comparison on every case, diagnostic
  comparison only when the run agreed, a C build and sanitizers only in `deep`.
* **Executable artifacts** (`fuzz_artifacts`): a directory per fingerprint with
  a reproduces-itself script and, when asked, a delta-debugged reduction.
* **A corpus** (`fuzz_corpus`) that grows: a case that reached a label for the
  first time is kept and mutated on later runs.

Modes:

* ``fast``  — layers 1 and 2, in-process only. This is the 5-minute 50k pass.
* ``deep``  — the same, plus layer 3 on every ``--every``-th clean case.
* ``sanity`` — the untouched seeds once, no mutations: a smoke test for a
  change that touched the lowering.

The loop is deliberately the same shape as before: a generator of cases, an
unordered pool of workers, a deadline, a fingerprint-keyed count. What is new is
what happens to each outcome before it is counted.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import multiprocessing as mp
import os
import signal
import sys
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import (
    fast_fuzz,
    fuzz_artifacts,
    fuzz_corpus,
    fuzz_oracles,
    fuzz_report,
    fuzz_state,
    fuzz_targets,
)

REPO = Path(__file__).resolve().parent.parent
BUILD = REPO / "build" / "fuzz"

# One case per worker dispatch. Raising this amortises pickle cost but makes a
# late deadline overshoot by a whole batch, which matters at 200 cases/s.
BATCH = 16

#: How often a long run publishes its counters. A progress file is rewritten
#: atomically, so a watcher never reads half a document.
PROGRESS_EVERY = 1000
PROGRESS_SECONDS = 5.0

_STOP = False


def _request_stop(signum: int, frame: object) -> None:
    """Turn SIGINT/SIGTERM into an orderly stop so state is saved."""
    del signum, frame
    global _STOP
    _STOP = True


def _init_pool_worker(c99_every: int = 0) -> None:
    """Initialise a worker and restore SIGTERM so the pool can terminate it.

    Workers are forked from the parent *after* the parent installs
    ``_request_stop``. That handler is inherited, so ``pool.terminate()``
    (which sends SIGTERM) only set a flag in the stuck worker and ``join()``
    waited forever. CI and deadline stops then appeared to hang.
    """
    fast_fuzz._init_worker(c99_every)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.SIG_IGN)


def _write_progress(
    path: Path | None,
    stats: fuzz_report.RunStats,
    target: int,
    candidates: Sequence[dict[str, Any]],
    finished: bool,
) -> None:
    """Publish one atomic snapshot for `tools/fuzz_watch.py`."""
    if path is None:
        return
    elapsed = stats.seconds
    rate = stats.rates()
    eta = (target - stats.cases) / rate if rate > 0 and stats.cases < target else 0.0
    payload = {
        "cases": stats.cases,
        "target": target,
        "seconds": round(elapsed, 2),
        "rate": round(rate, 1),
        "eta_seconds": round(eta, 1),
        "mode": stats.mode,
        "statuses": dict(stats.statuses),
        "kinds": dict(stats.kinds),
        "candidates": [
            {
                "kind": item.get("kind", ""),
                "fingerprint": item.get("fingerprint", ""),
                "feature": item.get("feature", ""),
                "index": item.get("index", -1),
            }
            for item in candidates
        ],
        "finished": finished,
        "complete": stats.cases >= target,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_name(path.name + ".tmp")
    scratch.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(scratch, path)


def coverage_scope(mode: str) -> tuple[str, ...]:
    """Which label families this mode can actually reach.

    ``zig:`` is never fuzzed and ``c99:`` only runs in deep mode; counting
    them in the fast denominator makes a healthy run look uncovered.
    """
    if mode == "deep":
        return ("base", "python", "ir", "c99")
    if mode == "explore":
        return ("base", "python", "ir")
    return ("base", "python", "ir")


def _expected(
    reason_map: dict[str, Any],
    kind: str,
    feature: str,
    fingerprint: str,
    detail: str = "",
) -> str | None:
    """The allow-file's excuse for this drift, if it has one.

    A kind may carry one entry or a list of them. A list is what keeps an
    excuse narrow: ``false_diag`` for the exception surface and ``false_diag``
    for a single unenforced diagnostic code are different claims, and merging
    them into one entry would excuse every future drift of that kind.
    """
    entry = reason_map.get(kind)
    if entry is None:
        return None
    entries = entry if isinstance(entry, list) else [entry]
    for candidate in entries:
        if not isinstance(candidate, dict):
            continue
        known = candidate.get("fingerprints")
        if isinstance(known, list) and known and fingerprint not in known:
            continue
        features = candidate.get("features", [])
        if features and feature not in features:
            continue
        codes = candidate.get("codes", [])
        if codes and not any(code in detail for code in codes):
            continue
        return str(candidate.get("reason", "expected"))
    return None


def _work(
    spec: tuple[int, str, str, str, tuple[str, ...], bool, bool, bool],
) -> dict[str, Any]:
    """Execute one case in a worker: this is the only function that compiles."""
    index, source, name, feature, mutations, deep, sanitize, differential = spec
    verdict = fuzz_oracles.evaluate(
        index,
        source,
        name=name,
        feature=feature,
        mutations=mutations,
        deep=deep,
        sanitize=sanitize,
        differential=differential,
    )
    payload = verdict.as_dict()
    payload["source"] = verdict.source
    payload["hits"] = list(verdict.hits)
    payload["origin"] = list(verdict.origin)
    payload["deep"] = deep
    payload["sanitize"] = sanitize
    payload["differential"] = differential
    payload["wall_keys"] = [wall.key for wall in verdict.walls]
    return payload


def resolve_target(
    cache: fuzz_state.Cache, target: str | None, run: int
) -> list[fuzz_corpus.Case] | None:
    """Turn ``--target`` into a seed list.

    Three forms: a substring (``expr_chain``), a glob over labels
    (``c99:*``), and two names that read the store — ``@hot`` (enough
    samples and a bug rate above the gate) and ``@bug`` (a live
    fingerprint). ``@hot`` falls back to the whole corpus with a warning
    rather than refusing to run: an empty hot set is information, not an
    error.
    """
    if target is None:
        return None
    if target.startswith("@"):
        if target == "@hot":
            keys = cache.hot()
        elif target == "@bug":
            keys = sorted(key for key, t in cache.targets.items() if t.fingerprints)
        else:
            raise SystemExit(f"unknown @target {target!r}; use @hot or @bug")
        if not keys:
            print(f"warning: {target} is empty, running the whole corpus")
            return None
        cases = fuzz_corpus.by_labels(REPO, keys)
        if not cases:
            raise SystemExit(f"{target} selected {len(keys)} label(s) no seed reaches")
        return cases
    if any(ch in target for ch in "*?["):
        keys = [key for key in cache.targets if fnmatch.fnmatchcase(key, target)]
        if not keys:
            raise SystemExit(f"no label matches {target!r}")
        cases = fuzz_corpus.by_labels(REPO, keys)
        if not cases:
            raise SystemExit(
                f"{len(keys)} label(s) match {target!r} but no seed reaches them"
            )
        return cases
    cases = fuzz_corpus.by_target(REPO, target)
    if not cases:
        raise SystemExit(f"no seed mentions {target!r}")
    return cases


def scheduled_hot(
    cache: fuzz_state.Cache, run: int, every: int
) -> list[fuzz_corpus.Case] | None:
    """The case list for a scheduled hot round, or ``None`` for a normal one.

    Every Nth run spends its whole budget on the labels that clear the density
    gate, instead of hoping the weighted sampler happens to land on them. An
    empty hot set falls back to the normal stream: the schedule should not
    stall waiting for a hot label to appear.
    """
    if every <= 0 or run % every:
        return None
    keys = cache.hot()
    if not keys:
        return None
    return fuzz_corpus.by_labels(REPO, keys) or None


def _specs(
    cases: int,
    cache: fuzz_state.Cache,
    harvested: list[Path],
    *,
    fixed: list[fuzz_corpus.Case] | None,
    deep: bool,
    every: int,
    sanitize: bool,
    templates: Sequence[Path] = (),
    diff_every: int = 0,
    exempt_templates: Sequence[Path] = (),
) -> Iterator[tuple[int, str, str, str, tuple[str, ...], bool, bool, bool]]:
    """The case stream: deterministic, weighted by the store, never materialised.

    Three samplings ride on the index, because the stream has no other clock:
    ``every`` decides which cases pay for a C build, ``diff_every`` which pay
    for a second emitter, and the corpus itself decides which cases style.
    """
    for index in range(cases):
        if fixed:
            seed = fixed[index % len(fixed)]
            case = fuzz_corpus.generate_for(seed, index)
        else:
            case = fuzz_corpus.generate(
                index,
                cache,
                harvested,
                templates=templates,
                exempt_templates=exempt_templates,
            )
        sampled = deep and (index % max(1, every) == 0)
        # A B-tier template is known to diverge unmutated; diffing it would only
        # re-report the divergence it was seeded from.
        differential = (
            deep and diff_every > 0 and index % max(1, diff_every) == 0
        ) and not case.exempt
        yield (
            index,
            case.source,
            case.name,
            case.feature,
            case.mutations,
            sampled,
            sampled and sanitize,
            differential,
        )


def _confirmed_flake(payload: dict[str, Any]) -> bool:
    """Re-run a timeout once before believing it.

    Under two-core load the per-case alarm occasionally fires late on a case
    that finishes in five milliseconds. A hang is rare and expensive to
    believe, so it gets one serial second opinion.
    """
    verdict = fuzz_oracles.evaluate(
        payload["index"],
        payload["source"],
        name=payload["name"],
        feature=payload["feature"],
        mutations=tuple(payload["mutations"]),
    )
    return not (verdict.status == "candidate" and verdict.kind == payload["kind"])


def _minimize(
    source: str,
    fingerprint: str,
    *,
    deep: bool,
    attempts: int,
    feature: str = "",
    sanitize: bool = False,
) -> str:
    """Delta-debug *source* while the same fingerprint keeps coming back.

    The fingerprint includes the seed's feature, so a reduction that re-runs
    without it can never match and silently gives up. Deep cases also rebuild
    the C lane; reuse the sanitizer setting so the reduced program keeps the
    same oracle.
    """

    def still_bugs(candidate: str) -> bool:
        verdict = fuzz_oracles.evaluate(
            0,
            candidate,
            feature=feature,
            deep=deep,
            sanitize=sanitize,
        )
        return verdict.fingerprint == fingerprint

    return fuzz_artifacts.minimize(source, still_bugs, attempts=attempts)


def run(
    *,
    cases: int,
    seconds: float,
    workers: int,
    mode: str,
    every: int,
    target: str | None,
    state_path: Path,
    artifacts: Path,
    minimize: bool,
    minimize_cap: int,
    sanitize: bool,
    allow_path: Path,
    hot_every: int = 0,
    quiet: bool = False,
    progress_path: Path | None = None,
    rounds: int = 1,
    diff_every: int = 0,
    grammar: bool = True,
) -> tuple[fuzz_state.Cache, fuzz_report.RunStats]:
    """Run the budget and fold every outcome into the store.

    ``rounds > 1`` is the persistent campaign: one worker pool for the whole
    run, and between rounds the state is written, the corpus is re-read and the
    schedule is recomputed. That matters because the expensive part of a round
    is not the cases, it is importing the backend and warming the pools — a
    watcher that restarted the driver every few hundred cases spent most of its
    time in startup.
    """
    fast_fuzz._init_worker(0)  # the parent needs the alarm and the counters too
    cache = fuzz_state.load(state_path, repo=REPO)
    deep_mode = mode == "deep"
    explore = mode == "explore"
    stats = fuzz_report.RunStats(mode=mode, scope=coverage_scope(mode))
    seen: set[str] = set()
    candidates: list[dict[str, Any]] = []
    allow = fast_fuzz._load_allow(allow_path)
    expected_map = dict(allow.get("expected", {}))
    if grammar:
        agreed, divergent = fuzz_corpus.template_tiers(REPO)
        templates: Sequence[Path] = tuple(agreed) + tuple(divergent)
        exempt_templates: Sequence[Path] = tuple(divergent)
    else:
        templates, exempt_templates = (), ()

    started = time.perf_counter()
    if not quiet and grammar:
        total = len(fuzz_corpus.template_seeds(REPO))
        print(
            f"templates: {len(templates)} of {total} survive the funnel "
            f"(A={len(agreed)} agreeing, B={len(divergent)} divergent, "
            f"C={total - len(templates)} refused up front)"
        )
    global _STOP
    _STOP = False
    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    last_progress_at = started
    last_progress_cases = 0
    _write_progress(progress_path, stats, cases, candidates, finished=False)
    context = mp.get_context("fork")
    pool = context.Pool(
        processes=max(1, workers),
        initializer=_init_pool_worker,
        initargs=(0,),
    )
    plan = max(1, rounds)
    per_round_cases = max(1, cases // plan)
    per_round_seconds = seconds / plan
    completed = 0
    try:
        for _ in range(plan):
            stamp_run = cache.runs + 1
            harvested = fuzz_corpus.load(REPO)
            deadline = time.perf_counter() + per_round_seconds
            fixed = resolve_target(cache, target, stamp_run)
            if fixed is None:
                fixed = scheduled_hot(cache, stamp_run, hot_every)
                stats.hot_round = fixed is not None
            specs = _specs(
                per_round_cases,
                cache,
                harvested,
                fixed=fixed,
                deep=deep_mode,
                every=every,
                sanitize=sanitize,
                templates=templates,
                diff_every=diff_every,
                exempt_templates=exempt_templates,
            )
            empty = True
            for payload in pool.imap_unordered(_work, specs, chunksize=1):
                empty = False
                stats.cases += 1
                stats.seconds = time.perf_counter() - started
                status = payload["status"]
                stats.statuses[status] = stats.statuses.get(status, 0) + 1
                for key in payload.get("wall_keys", ()):
                    stats.walls[key] = stats.walls.get(key, 0) + 1
                    stats.wall_detail.setdefault(key, payload.get("detail", ""))
                for lane, outcome in sorted(_lanes(payload).items()):
                    stats.lanes[f"{lane}:{outcome}"] = (
                        stats.lanes.get(f"{lane}:{outcome}", 0) + 1
                    )
                if any("+fix" in name for name in payload["mutations"]):
                    stats.repairs += 1
                now = time.perf_counter()
                # Checkpoint before any ``continue`` below: the agreeing majority
                # used to skip this block entirely, so a healthy run reported
                # ``0 cases`` and looked hung for minutes.
                if (
                    stats.cases - last_progress_cases >= PROGRESS_EVERY
                    or now - last_progress_at >= PROGRESS_SECONDS
                ):
                    _write_progress(
                        progress_path, stats, cases, candidates, finished=False
                    )
                    last_progress_cases = stats.cases
                    last_progress_at = now
                if _STOP or now >= deadline:
                    break
                hits = tuple(payload.get("hits", ()))
                if status == "parse_error":
                    stats.parse_errors += 1
                    cache.credit(payload["name"], run=stamp_run)
                    continue
                if status == "lane_refuses":
                    # A refusal names the node the emitter lacks. Before writing
                    # it off, try saying the same program without that node: a
                    # rewrite that lowers cleanly is a seed that gets past the
                    # hole the generator cannot patch.
                    repaired = fuzz_targets.lowering_repair(
                        payload["source"], payload.get("detail", "")
                    )
                    if repaired:
                        stats.repairs += 1
                        fuzz_corpus.harvest(
                            REPO,
                            repaired,
                            f"{stamp_run:03d}-{payload['index']:06d}-"
                            f"{fuzz_artifacts.slug(payload['name'])}-wallfix",
                        )
                if status in {"lane_refuses", "refused_by_front_end"}:
                    cache.credit(payload["name"], run=stamp_run)
                    # Explore mode asks only "did the case reach its labels?".
                    # A lane with no lowering still walked the front end and the
                    # IR builders, so the labels it names are genuinely covered;
                    # leaving them pending only hides that map behind an
                    # unimplemented emitter.
                    if explore and hits:
                        for label in hits:
                            cache.verify(label, cache.compiler_hash)
                        stats.exempt += 1
                    continue
                fresh = cache.touch(hits, cache.compiler_hash, stamp_run)
                cache.credit(
                    payload["name"],
                    fresh=bool(fresh),
                    bug=status == "candidate",
                    run=stamp_run,
                )
                if fresh:
                    stats.fresh += 1
                if fresh and status == "agree" and mode != "sanity":
                    fuzz_corpus.harvest(
                        REPO,
                        payload["source"],
                        f"{stamp_run:03d}-{payload['index']:06d}-{fuzz_artifacts.slug(payload['name'])}",
                    )
                    cache.harvest(1)
                    stats.harvested += 1
                if status == "agree":
                    for label in hits:
                        cache.verify(label, cache.compiler_hash)
                    continue
                if status != "candidate":
                    continue
                kind = payload["kind"]
                if kind in {"lane_hang", "reference_hang"} and _confirmed_flake(
                    payload
                ):
                    stats.statuses["flake"] = stats.statuses.get("flake", 0) + 1
                    continue
                stats.kinds[kind] = stats.kinds.get(kind, 0) + 1
                excuse = _expected(
                    expected_map,
                    kind,
                    payload["feature"],
                    payload["fingerprint"],
                    payload.get("detail", ""),
                )
                if excuse is not None:
                    # A documented drift still executed the lowering branches: the
                    # exception surface is Python-lane only and the reference
                    # refuses it by design. Revalidate those labels so coverage
                    # does not stay pending forever on an expected refusal.
                    for label in hits:
                        cache.verify(label, cache.compiler_hash)
                    stats.statuses["expected"] = stats.statuses.get("expected", 0) + 1
                    continue
                fingerprint = payload["fingerprint"]
                if fingerprint in seen:
                    stats.known += 1
                    continue
                seen.add(fingerprint)
                origin = tuple(payload.get("origin", ()))
                cache.attribute(origin or hits, fingerprint, cache.compiler_hash)
                record = fuzz_artifacts.Case(
                    fingerprint=fingerprint,
                    kind=kind,
                    name=payload["name"],
                    feature=payload["feature"],
                    index=payload["index"],
                    mutations=tuple(payload["mutations"]),
                    compiler_hash=cache.compiler_hash,
                    targets_hash=cache.targets_hash,
                    run=stamp_run,
                )
                directory = artifacts / "cases" / f"{kind}_{fingerprint}"
                reduced = None
                if minimize and len(candidates) < minimize_cap:
                    reduced = _minimize(
                        payload["source"],
                        fingerprint,
                        deep=deep_mode,
                        attempts=160,
                        feature=payload["feature"],
                        sanitize=payload["sanitize"],
                    )
                fuzz_artifacts.write_case(
                    directory, payload["source"], payload, record, minimized=reduced
                )
                candidates.append(
                    {
                        "kind": kind,
                        "fingerprint": fingerprint,
                        "layer": payload["layer"],
                        "detail": payload["detail"],
                        "feature": payload["feature"],
                        "name": payload["name"],
                        "index": payload["index"],
                        "mutations": list(payload["mutations"]),
                        "path": str(directory),
                        "reduced": reduced is not None
                        and reduced.strip() != payload["source"].strip(),
                    }
                )
                if not quiet:
                    print(f"[{kind}] {fingerprint} {payload['detail'][:110]}")
                now = time.perf_counter()
                if _STOP or now >= deadline:
                    break
            cache.runs = stamp_run
            completed += 1
            stats.rounds = completed
            fuzz_state.save(cache, state_path)
            _write_progress(progress_path, stats, cases, candidates, finished=False)
            if empty or _STOP or time.perf_counter() >= started + seconds:
                break
    finally:
        pool.terminate()
        pool.join()

    stats.seconds = time.perf_counter() - started
    stats.bugs = candidates
    cache.cases += stats.cases
    fuzz_state.save(cache, state_path)
    _write_progress(progress_path, stats, cases, candidates, finished=True)
    return cache, stats


def _lanes(payload: dict[str, Any]) -> dict[str, str]:
    """What each non-Python emitter did on this case, for the report.

    Only the outcomes worth counting are kept: "ok" is the silent majority, and
    a missing key means the case never reached that lane.
    """
    outcomes: dict[str, str] = {}
    for lane, text in dict(payload.get("extra", {})).items():
        if lane not in {"c99", "zig"}:
            continue
        text = str(text)
        if text.startswith("refused"):
            outcomes[lane] = "refused"
        elif text.startswith("exit"):
            outcomes[lane] = "exit"
        elif text in {"no C compiler", "no zig toolchain", "did not finish"}:
            outcomes[lane] = text
        else:
            outcomes[lane] = "ran"
    return outcomes


def baseline(*, deep: bool, artifacts: Path, quiet: bool) -> int:
    """Run the untouched seeds once and print a parity table."""
    fast_fuzz._init_worker(0)
    artifacts.mkdir(parents=True, exist_ok=True)
    rows: list[tuple[str, str, str, str]] = []
    bugs = 0
    for index, seed in enumerate(fuzz_targets.SEEDS):
        verdict = fuzz_oracles.evaluate(
            index,
            seed.source,
            name=seed.name,
            feature=seed.feature,
            deep=deep,
            sanitize=deep,
        )
        detail = verdict.detail
        if verdict.kind == "sanitizer_fail":
            detail = f"c99 sanitizer: {detail}"
        elif verdict.extra:
            detail = " ".join(f"{key}: {value}" for key, value in verdict.extra.items())
        rows.append((seed.name, seed.feature, verdict.status, detail))
        if verdict.status == "candidate" and verdict.fingerprint:
            bugs += 1
            record = fuzz_artifacts.Case(
                fingerprint=verdict.fingerprint,
                kind=verdict.kind,
                name=seed.name,
                feature=seed.feature,
                index=index,
                mutations=(),
                compiler_hash="",
                targets_hash="",
                run=0,
            )
            fuzz_artifacts.write_case(
                artifacts / f"{verdict.kind}_{verdict.fingerprint}",
                seed.source,
                verdict.as_dict(),
                record,
            )
    width = max(len(row[0]) for row in rows) if rows else 0
    for name, feature, status, detail in rows:
        print(f"{name:<{width}}  {feature:<14}  {status:<26}  {detail[:90]}")
    print(f"\n{bugs} of {len(rows)} seeds disagree")
    return 0


def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fuzz_driver",
        description="Layered differential fuzz for the shared lowering lanes.",
    )
    parser.add_argument("--cases", type=int, default=50000)
    parser.add_argument("--seconds", type=float, default=300.0)
    parser.add_argument("--workers", type=int, default=max(1, os.cpu_count() or 1))
    parser.add_argument(
        "--mode",
        choices=("fast", "deep", "sanity", "explore"),
        default="fast",
        help="explore skips the differential lanes and credits refusals to coverage",
    )
    parser.add_argument(
        "--every",
        type=int,
        default=8,
        metavar="N",
        help="in deep mode, run the C build and sanitizers on every Nth clean case",
    )
    parser.add_argument(
        "--target", metavar="LABEL", help="only fuzz seeds mentioning this label"
    )
    parser.add_argument(
        "--hot-every",
        type=int,
        default=0,
        metavar="N",
        help="every Nth run spends its budget on the hot labels (0 = never)",
    )
    parser.add_argument("--state", type=Path, default=BUILD / "state.json")
    parser.add_argument("--artifacts", type=Path, default=BUILD)
    parser.add_argument(
        "--rounds",
        type=int,
        default=1,
        metavar="N",
        help="persistent campaign: keep the pool and re-schedule N times",
    )
    parser.add_argument(
        "--diff-every",
        type=int,
        default=0,
        metavar="N",
        help="in deep mode, on every Nth clean case also build zig and C -O2 (0 = off)",
    )
    parser.add_argument(
        "--no-grammar",
        dest="grammar",
        action="store_false",
        help="do not mutate the corner-case templates",
    )
    parser.add_argument(
        "--minimize", action="store_true", help="delta-debug new candidates"
    )
    parser.add_argument("--minimize-cap", type=int, default=4)
    parser.add_argument(
        "--sanitize", action="store_true", help="add ASan/UBSan to the C build"
    )
    parser.add_argument(
        "--allow", type=Path, default=REPO / "tools" / "fuzz_allow.json"
    )
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument(
        "--progress",
        type=Path,
        default=None,
        metavar="PATH",
        help="atomically publish counters for tools/fuzz_watch.py (default: "
        "ARTIFACTS/progress.json)",
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    if args.baseline:
        return baseline(
            deep=args.mode == "deep", artifacts=args.artifacts, quiet=args.quiet
        )

    cases = len(fuzz_targets.SEEDS) if args.mode == "sanity" else args.cases
    cache, stats = run(
        cases=cases,
        seconds=args.seconds,
        workers=args.workers,
        mode="fast" if args.mode == "sanity" else args.mode,
        every=args.every,
        target=args.target,
        state_path=args.state,
        artifacts=args.artifacts,
        minimize=args.minimize,
        minimize_cap=max(0, args.minimize_cap),
        sanitize=args.sanitize,
        allow_path=args.allow,
        hot_every=args.hot_every,
        quiet=args.quiet,
        progress_path=args.progress or (args.artifacts / "progress.json"),
        rounds=max(1, args.rounds),
        diff_every=max(0, args.diff_every),
        grammar=args.grammar,
    )
    report = fuzz_report.write(cache, stats, args.artifacts)
    print(
        f"{stats.cases} cases in {stats.seconds:.1f}s ({stats.rates():.0f}/s), "
        f"{len(stats.bugs)} distinct bugs, {stats.harvested} seeds harvested, "
        f"coverage {cache.coverage(stats.scope):.0%} in scope"
    )
    print(f"report: {report}")
    if args.json:
        print(
            json.dumps(
                {
                    "cases": stats.cases,
                    "seconds": round(stats.seconds, 2),
                    "statuses": stats.statuses,
                    "kinds": stats.kinds,
                    "bugs": stats.bugs,
                    "harvested": stats.harvested,
                    "coverage": round(cache.coverage(), 4),
                },
                indent=2,
            )
        )
    return 0


__all__ = ["BATCH", "BUILD", "REPO", "baseline", "run"]


if __name__ == "__main__":
    raise SystemExit(_main())
