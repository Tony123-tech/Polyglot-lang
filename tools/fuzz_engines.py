"""Third-party fuzz backends behind the harness's own verdict format.

The campaign in :mod:`tools.fast_fuzz` is self-contained: it generates a
program, runs two lanes in one process and compares them.  That is the oracle,
and it is the thing worth keeping.  What it is not is a *search*: the mutations
are chosen by hand, and a program neither seed nor mutation reaches is never
seen.

This module puts five established fuzzers on top of the same oracle, each for
what it is actually good at:

``hypothesis``   property tests over the generator, with shrinking.  A failing
                 example comes back as the smallest program that still fails.
``hypofuzz``     the same property tests, scheduled by coverage instead of run
                 once.  A long run of the property suite.
``atheris``      libFuzzer for Python: byte-level, coverage-guided.  Bytes are
                 decoded into *generator decisions* rather than program text —
                 a random program is almost always a parse error, and a parse
                 error reaches no lane, so the coverage signal would be noise.
``grammarinator`` an ANTLR grammar for the statement subset, generating
                 structurally valid programs that the parser accepts.  Its
                 output is harvested as corpus for the in-house campaign.
``schemathesis``  OpenAPI/GraphQL schemas.  It tests an API, not a compiler, so
                 it only runs when a schema is named.

Every backend writes what it finds through :func:`record`, so a case found by
Atheris is replayed by ``tools/fast_fuzz.py --replay`` exactly like one found
by the in-house generator.  Nothing here is a hard dependency: a backend whose
tool is missing reports ``skipped: <reason>`` and the exit code stays 0, which
is what keeps a plain ``pytest`` run from needing Atheris installed.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import os
import re
import resource
import shutil
import signal
import subprocess
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import fuzz_artifacts, fuzz_corpus, fuzz_state, fuzz_targets

REPO = Path(__file__).resolve().parent.parent
BUILD = REPO / "build" / "fuzz"

#: Keep fuzz subprocesses away from the caller's secret-bearing environment.
SAFE_ENV_KEYS = ("PATH", "PYTHONPATH", "LANG", "LC_ALL", "TMPDIR")
MEMORY_LIMIT_MB = 2048
CPU_LIMIT_SECONDS = 120
FILE_SIZE_LIMIT_MB = 64
SUBPROCESS_OUTPUT_CAP = 64 * 1024


def safe_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """A minimal environment for a fuzz subprocess."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(REPO),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8"),
    }
    tmpdir = os.environ.get("TMPDIR")
    if tmpdir:
        env["TMPDIR"] = tmpdir
    if extra:
        env.update(extra)
    return env


def _apply_resource_limits(timeout: float | None) -> None:
    """Best-effort resource limits for a forked fuzz child."""
    if timeout is not None:
        # A CPU limit is what turns a wedged child into a return; with no time
        # budget the run is bounded by its case count instead, so the limit is
        # left off rather than set to an arbitrary number.
        try:
            resource.setrlimit(
                resource.RLIMIT_CPU,
                (max(1, int(timeout) + 30), max(2, int(timeout) + 60)),
            )
        except (OSError, ValueError):
            pass
    try:
        resource.setrlimit(
            resource.RLIMIT_AS,
            (MEMORY_LIMIT_MB * 1024 * 1024, MEMORY_LIMIT_MB * 1024 * 1024),
        )
    except (OSError, ValueError):
        pass
    try:
        resource.setrlimit(
            resource.RLIMIT_FSIZE,
            (FILE_SIZE_LIMIT_MB * 1024 * 1024, FILE_SIZE_LIMIT_MB * 1024 * 1024),
        )
    except (OSError, ValueError):
        pass


def cap_output(text: str, limit: int = SUBPROCESS_OUTPUT_CAP) -> str:
    """Truncate captured subprocess output."""
    if not isinstance(text, str):
        text = str(text)
    if len(text.encode("utf-8", errors="replace")) <= limit:
        return text
    return text[: max(0, limit - 32)] + "\n...[truncated]\n"


def _kill_process_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except (ProcessLookupError, PermissionError, OSError):
            pass


PYTHON = Path(sys.executable)


def which(tool: str) -> str | None:
    """Find ``tool`` on ``PATH`` or in the interpreter's own ``bin``.

    The backends are console scripts installed beside the interpreter that runs
    this module, and that directory is on ``PATH`` only when the venv is
    activated.  A user who runs ``.venv/bin/python tools/fuzz_engines.py`` would
    otherwise be told a tool is missing while it sits next to the interpreter.
    """
    found = shutil.which(tool)
    if found:
        return found
    candidate = PYTHON.parent / tool
    return str(candidate) if candidate.exists() else None


BACKENDS = (
    "hypothesis",
    "hypofuzz",
    "atheris",
    "grammarinator",
    "schemathesis",
)

#: A verdict is only worth a case directory when the two lanes disagreed.  A
#: refused program, an unparsable one or a leak the C lane is known to produce
#: are outcomes of the *front end*, not evidence about a lane, so they are
#: counted and dropped.
BUG_STATUSES = frozenset({"candidate"})


@dataclass(frozen=True)
class Finding:
    """One backend's disagreement, in the shape the artifact writer wants."""

    backend: str
    source: str
    status: str
    detail: str
    fingerprint: str
    kind: str
    name: str
    feature: str


def availability(backend: str) -> str | None:
    """Return why ``backend`` cannot run here, or ``None`` when it can.

    The check imports nothing heavy and spawns nothing: it answers "is the tool
    installed", which is the only question that decides between a run and an
    honest skip.
    """
    if backend == "hypothesis":
        try:
            import hypothesis
        except ImportError:
            return "hypothesis is not installed (pip install hypothesis)"
        return None
    if backend == "hypofuzz":
        try:
            import hypothesis.extra.hypofuzz  # noqa: F401
        except ImportError:
            return "hypofuzz is not installed (pip install 'hypothesis[fuzz]')"
        if not (REPO / "tests" / "fuzz_properties").is_dir():
            return "tests/fuzz_properties does not exist"
        return None
    if backend == "atheris":
        try:
            import atheris  # noqa: F401
        except ImportError:
            return "atheris is not installed (pip install atheris)"
        return None
    if backend == "grammarinator":
        if which("grammarinator-generate") is None:
            return "grammarinator is not installed (pip install grammarinator)"
        if which("java") is None and which("antlr4") is None:
            return "grammarinator needs a Java runtime for ANTLR"
        if not GRAMMAR.exists():
            return f"no grammar at {GRAMMAR.relative_to(REPO)}"
        return None
    if backend == "schemathesis":
        if which("schemathesis") is None:
            return "schemathesis is not installed (pip install schemathesis)"
        return None
    return f"unknown backend {backend!r}"


@dataclass(frozen=True)
class Hang:
    """A case that outran its budget.

    Two lanes that agree on nothing because one of them is still running is not
    a divergence, and calling it one would make every property that draws a
    loop red.  A hang is recorded as its own status: the campaign's own
    verifier (``tools/fast_fuzz.py``) decides whether it is real, with a
    re-run on a quiet machine, and a fuzzer that invented a second, weaker
    verdict would just produce noise it cannot defend.
    """

    status: str = "hang"
    kind: str = "hang"
    detail: str = ""
    feature: str = ""
    fingerprint: str = ""
    lane: Any = None
    reference: Any = None
    walls: tuple[Any, ...] = ()


class _OutOfTime(Exception):
    """Raised from the SIGALRM handler inside :func:`_budget`."""


#: One case's wall clock budget.  The in-house campaign uses 250 ms because its
#: cases are cheap; a property test pays for pytest's own work around the call,
#: so the budget is larger and still far below a person's patience.
BUDGET_SECONDS = 5.0


@contextmanager
def _budget(seconds: float) -> Iterator[None]:
    """Bound one oracle call in wall clock time.

    Without this the whole property suite hangs on an infinite loop: one was
    found by exactly this suite (a mutant seed whose loop never moves its
    counter), and the symptom was a pytest run that never returned.  The alarm
    is the only mechanism that works here — a thread cannot be killed, and a
    subprocess per case would cost more than the compilation.
    """

    def expire(signum: int, frame: object) -> None:
        raise _OutOfTime(f"{seconds:.1f}s budget elapsed")

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def evaluate(
    source: str,
    *,
    name: str = "",
    feature: str = "",
    index: int = 0,
) -> Any:
    """Run one program through the funnel and return its verdict.

    Imported lazily: the oracle pulls in the whole compiler, and a backend that
    is only asked for its availability must not pay for that.

    A case that outruns :data:`BUDGET_SECONDS` comes back as a :class:`Hang`
    rather than raising, so a caller can count it and move on.
    """
    from tools import fuzz_oracles

    try:
        with _budget(BUDGET_SECONDS):
            return fuzz_oracles.evaluate(index, source, name=name, feature=feature)
    except _OutOfTime:
        return Hang(
            detail=f"no verdict within {BUDGET_SECONDS:.0f}s",
            feature=feature,
            fingerprint=hashlib.sha256(source.encode("utf-8")).hexdigest()[:12],
            lane=None,
            reference=None,
            walls=(),
        )


def allowed(verdict: Any, allow: dict[str, Any]) -> bool:
    """Is this candidate already a known, documented drift?

    The in-house campaign filters through ``tools/fuzz_allow.json`` before it
    counts a bug, and a second fuzzer that skipped the filter would report every
    entry in that file as new — the first Atheris run did exactly that with the
    `defer` case the file has carried for months.

    The file carries two shapes for an entry.  A kind maps to one rule dict, or
    to a *list* of rules with different reasons (`false_diag` is the second: a
    `defer` the reference refuses, and an `E014` the Python lane does not check).
    A rule matches when every constraint it states holds: `features`,
    `fingerprints`, `codes`.  A rule with no constraint matches the whole kind.
    """
    rules = allow.get("expected", {}).get(getattr(verdict, "kind", ""), None)
    if rules is None:
        return False
    entries = rules if isinstance(rules, list) else [rules]
    return any(_rule_matches(rule, verdict) for rule in entries)


def _rule_matches(rule: dict[str, Any], verdict: Any) -> bool:
    if not isinstance(rule, dict):
        return False
    features = rule.get("features")
    if features is not None and getattr(verdict, "feature", "") not in features:
        return False
    fingerprints = rule.get("fingerprints")
    if fingerprints is not None and getattr(verdict, "fingerprint", "") not in (
        fingerprints
    ):
        return False
    codes = rule.get("codes")
    if codes is not None:
        detail = getattr(verdict, "detail", "") or ""
        walls = getattr(verdict, "walls", ()) or ()
        seen = {getattr(wall, "key", "") for wall in walls}
        seen.update(re.findall(r"\bE\d{3}\b", detail))
        if not seen.intersection(codes):
            return False
    detail_contains = rule.get("detail_contains")
    if detail_contains is not None:
        detail = getattr(verdict, "detail", "") or ""
        needles = detail_contains if isinstance(detail_contains, (list, tuple)) else [detail_contains]
        if not any(needle in detail for needle in needles):
            return False
    return True


def load_allow(path: Path | None = None) -> dict[str, Any]:
    target = path or (REPO / "tools" / "fuzz_allow.json")
    if not target.exists():
        return {}
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def record(
    backend: str,
    source: str,
    verdict: Any,
    *,
    artifacts: Path,
    name: str = "",
    feature: str = "",
    index: int = 0,
) -> Path:
    """Write a disagreement as a case directory ``fast_fuzz --replay`` reads.

    One writer for all five backends: the campaign page, the minimizer and the
    replay path all speak this format already, and a second format would mean a
    second replay path.
    """
    fingerprint = getattr(verdict, "fingerprint", "") or f"{backend}-{index}"
    case = fuzz_artifacts.Case(
        fingerprint=fingerprint,
        kind=getattr(verdict, "kind", "") or backend,
        name=name or backend,
        feature=feature or backend,
        index=index,
        mutations=(backend,),
        compiler_hash=fuzz_state.compiler_hash(REPO),
        targets_hash=fuzz_state.targets_hash(REPO),
        run=0,
    )
    directory = artifacts / f"{backend}-{fuzz_artifacts.slug(fingerprint)}"
    payload = {
        "status": getattr(verdict, "status", "candidate"),
        "layer": getattr(verdict, "layer", 1),
        "detail": getattr(verdict, "detail", ""),
        "lane": _side(getattr(verdict, "lane", None), "the lane"),
        "reference": _side(getattr(verdict, "reference", None), "the reference"),
    }
    return fuzz_artifacts.write_case(directory, source, payload, case)


def _side(observation: Any, absent: str) -> dict[str, Any]:
    if observation is None:
        return {"kind": "", "detail": absent, "value": "", "stdout": ""}
    return {
        "kind": getattr(observation, "kind", ""),
        "error_type": "",
        "detail": getattr(observation, "detail", "") or "",
        "value": getattr(observation, "value", ""),
        "stdout": getattr(observation, "stdout", "") or "",
    }


# ---------------------------------------------------------------------------
# Atheris
# ---------------------------------------------------------------------------


#: Byte-level fuzzing over program text is wasted effort: a random byte string
#: is a parse error, a parse error reaches no lane, and libFuzzer then spends
#: its corpus on inputs whose coverage all sits in the lexer.  Atheris's bytes
#: are therefore decoded into *decisions* — which seed, which mutations in which
#: order — so every input that parses reaches at least one lane and the
#: coverage signal is about lowering, which is what has bugs.
def decode_decisions(data: bytes) -> fuzz_targets.Case:
    """Turn fuzz bytes into one generated case, deterministically."""
    if not data:
        return fuzz_targets.generate_case(0, 0)
    seed = fuzz_targets.SEEDS[data[0] % len(fuzz_targets.SEEDS)]
    index = int.from_bytes(data[1:5] or b"\0", "big")
    rng = __import__("random").Random(int.from_bytes(data[1:9] or b"\0", "big"))
    source = seed.source
    applied: list[str] = []
    for byte in data[9:]:
        available = fuzz_targets._mutations_for(source)
        if not available:
            break
        name = available[byte % len(available)]
        mutated = fuzz_targets._apply_mutation(name, source, rng)
        if fuzz_targets._parses(mutated):
            source = mutated
            applied.append(name)
        if len(applied) >= 3:
            break
    return fuzz_targets.Case(
        seed=0,
        index=index,
        name=seed.name,
        feature=seed.feature,
        expects=seed.expects,
        source=source,
        mutations=tuple(applied),
    )


def atheris_main(argv: Sequence[str] | None = None) -> int:
    """The libFuzzer entry point.

    libFuzzer owns ``argv``: it rejects an unknown flag by exiting, and it
    refuses a corpus directory that does not exist.  Both are handled here
    before ``Setup`` sees the list — ``--artifacts`` is ours and is removed, and
    the corpus directory is created — so the only flags left are libFuzzer's.
    """
    import atheris

    artifacts, _, rest = split_arguments(
        list(argv if argv is not None else sys.argv[1:])
    )
    allow = load_allow()
    corpus = BUILD / "atheris-corpus"
    corpus.mkdir(parents=True, exist_ok=True)
    # libFuzzer writes `crash-*` into the working directory by default, which is
    # the repository root.  A compiler finding belongs in build/ next to the
    # other artifacts, not in `git status`.
    artifacts_dir = BUILD / "atheris-artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()

    def one_input(data: bytes) -> None:
        # The oracle is allowed to disagree with itself; the *harness* is not
        # allowed to raise.  An exception here is a libFuzzer crash artifact in
        # the repository root, which reads like a compiler bug and is not one.
        try:
            _one_input(data)
        except Exception as error:
            _note(f"atheris: harness error on {len(data)} bytes: {error!r}")

    def _one_input(data: bytes) -> None:
        case = decode_decisions(data)
        verdict = evaluate(
            case.source, name=case.name, feature=case.feature, index=case.index
        )
        if verdict.status not in BUG_STATUSES:
            return
        if allowed(verdict, allow):
            return
        if verdict.fingerprint in seen:
            return
        seen.add(verdict.fingerprint)
        path = record(
            "atheris",
            case.source,
            verdict,
            artifacts=artifacts,
            name=case.name,
            feature=case.feature,
            index=case.index,
        )
        _note(f"atheris: {verdict.fingerprint} -> {path}")

    atheris.Setup(
        [sys.argv[0], *rest, str(corpus)], one_input, enable_python_coverage=True
    )
    atheris.Fuzz()
    return 0


def split_arguments(argv: Sequence[str]) -> tuple[Path, float, list[str]]:
    """Take this module's flags out of an argument list, keep the rest.

    Shared by every backend that has to hand its argv to a foreign tool, which
    is the same problem three times: libFuzzer exits on an unknown flag,
    ``pytest`` exits on one, and ``grammarinator-generate`` ignores what it does
    not know and quietly generates into the wrong file.
    """
    artifacts = BUILD
    seconds = 60.0
    rest: list[str] = []
    items = list(argv)
    index = 0
    while index < len(items):
        item = items[index]
        if item == "--artifacts" and index + 1 < len(items):
            artifacts = Path(items[index + 1])
            index += 2
            continue
        if item.startswith("--artifacts="):
            artifacts = Path(item.split("=", 1)[1])
            index += 1
            continue
        if item == "--seconds" and index + 1 < len(items):
            seconds = float(items[index + 1])
            index += 2
            continue
        if item.startswith("--seconds="):
            seconds = float(item.split("=", 1)[1])
            index += 1
            continue
        rest.append(item)
        index += 1
    return artifacts, seconds, rest


# ---------------------------------------------------------------------------
# Grammarinator
# ---------------------------------------------------------------------------

#: One batch may not displace the whole corpus.  `build/fuzz/corpus` is capped
#: at `CORPUS_CAP` (256) and prunes the oldest, so a 400-case batch that kept
#: every parseable program would evict every seed the campaign had earned.
HARVEST_BATCH_CAP = 64

GRAMMAR = REPO / "tools" / "fuzz_grammar" / "PolyglotStmts.g4"
GRAMMAR_BUILD = BUILD / "grammarinator"

_WRAPPER_HEAD = """fn main() -> i64 {
    let mut a: i64 = 1;
    let mut b: i64 = 2;
    let mut acc: i64 = 0;
"""

_WRAPPER_TAIL = """    acc
}
"""


#: Map a coverage-label suffix to the grammar alternative that reaches it.
#: The bias duplicates a matching alternative instead of changing grammarinator
#: itself, so it works with any grammarinator version and stays reviewable.
_BIAS_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("while_let", "whilelet"), "whileLetStmt"),
    (("while",), "whileStmt"),
    (("for", "loop"), "forStmt"),
    (("match", "pattern", "enum", "payload"), "optionMatch"),
    (("try",), "tryStmt"),
    (("method", "call", "chain", "wrap", "closure"), "methodCallStmt"),
    (("macro", "printf", "print", "str"), "print"),
    (("if", "branch"), "ifStmt"),
    (("let", "block", "const"), "letShadow"),
)


def bias_alternatives(missing_labels: Sequence[str]) -> dict[str, int]:
    """How many extra copies each grammar alternative should get."""
    counts: dict[str, int] = {}
    for label in missing_labels:
        suffix = label.split(":", 1)[-1].lower()
        for needles, alternative in _BIAS_RULES:
            if any(needle in suffix for needle in needles):
                counts[alternative] = counts.get(alternative, 0) + 1
                break
    return counts


def bias_grammar(
    text: str, missing_labels: Sequence[str]
) -> tuple[str, dict[str, int]]:
    """Duplicate grammar alternatives whose coverage labels are still missing.

    Grammarinator chooses uniformly among alternatives, so a grammar that is
    already well covered keeps producing the same shapes.  Repeating the
    alternatives named by the uncovered labels raises their probability without
    editing the checked-in grammar, and the returned counts say which rules
    were biased so the run can report it.
    """
    counts = bias_alternatives(missing_labels)
    if not counts:
        return text, {}
    lines = text.splitlines(keepends=True)
    start = None
    for index, line in enumerate(lines):
        if line.strip() == "statement":
            start = index + 1
            break
    if start is None:
        return text, {}
    end = start
    while end < len(lines) and not lines[end].lstrip().startswith(":"):
        end += 1
    if end >= len(lines):
        return text, {}
    end += 1
    while end < len(lines) and lines[end].strip() != ";":
        end += 1
    if end >= len(lines):
        return text, {}
    body = lines[start + 1 : end]
    biased: list[str] = []
    applied: dict[str, int] = {}
    for line in body:
        biased.append(line)
        stripped = line.strip()
        alternative = stripped.lstrip("| ").strip()
        if alternative in counts:
            copies = min(3, counts[alternative])
            for _ in range(copies):
                biased.append(line)
            applied[alternative] = applied.get(alternative, 0) + copies
    if not applied:
        return text, {}
    patched = lines[: start + 1] + biased + lines[end:]
    return "".join(patched), applied


def grammarinator_main(
    *,
    seconds: float | None,
    count: int,
    artifacts: Path,
    quiet: bool = False,
    harvest_cap: int = HARVEST_BATCH_CAP,
    bias_for_missing_coverage: bool = False,
    cache_path: Path | None = None,
    workers: int = 1,
    seed_dir: Path | None = None,
    minimize: bool = False,
) -> int:
    """Generate structured programs, keep the ones the parser accepts.

    Grammarinator is used as a seed factory, not an oracle: a generated program
    is parsed, and only a parseable one is worth anything to the campaign.  The
    kept programs are harvested through :func:`tools.fuzz_corpus.harvest` into
    ``build/fuzz/corpus`` — the directory the in-house campaign already draws
    from.  Writing them to a private ``build/fuzz/harvested`` instead, as this
    function used to, meant the seeds had to be carried into the next run by
    hand with ``--corpus-dir``: a grammar generator with no closed loop.
    """
    GRAMMAR_BUILD.mkdir(parents=True, exist_ok=True)
    processed = GRAMMAR_BUILD / "gen"
    processed.mkdir(parents=True, exist_ok=True)
    seeded = 0
    population: Path | None = None
    if seed_dir is not None:
        seed_path = Path(seed_dir)
        if seed_path.is_dir():
            # Starting examples: parseable seed programs join the corpus the
            # oracle path mutates, so they are useful even when the grammar
            # cannot parse the full-program seed text directly.
            for seed_file in sorted(seed_path.glob("*.poly")):
                try:
                    text = seed_file.read_text(encoding="utf-8")
                except (OSError, UnicodeError):
                    continue
                if not text.strip() or fuzz_targets.parse_error(text):
                    continue
                fuzz_corpus.harvest(REPO, text, f"seed_{_digest(text)}")
                seeded += 1
            if any(path.suffix.startswith(".grt") for path in seed_path.iterdir()):
                population = seed_path
    grammar_path = GRAMMAR
    biased: dict[str, int] = {}
    if bias_for_missing_coverage:
        from tools import fuzz_cache

        guide = fuzz_cache.load(cache_path or (BUILD / "coverage.json"), repo=REPO)
        missing = guide.uncovered
        biased_text, biased = bias_grammar(GRAMMAR.read_text(encoding="utf-8"), missing)
        if biased:
            grammar_path = GRAMMAR_BUILD / "biased.g4"
            grammar_path.write_text(biased_text, encoding="utf-8")
            if not quiet:
                detail = ", ".join(
                    f"{name} x{copies}" for name, copies in sorted(biased.items())
                )
                _note(f"grammarinator: biased grammar for missing coverage: {detail}")
    log = _run(
        [
            which("grammarinator-process") or "grammarinator-process",
            str(grammar_path),
            "-o",
            str(processed),
            "--no-actions",
        ],
        timeout=None if seconds is None else max(60.0, seconds),
    )
    if log.returncode != 0:
        _note(
            f"grammarinator: process failed\n{log.stdout[-2000:]}{log.stderr[-2000:]}"
        )
        return 1
    # `grammarinator-process` writes one module holding both the generator and
    # the unparser, and `grammarinator-generate` takes it as
    # `module.ClassName` with `--sys-path` pointing at its directory.  Earlier
    # releases took two files (`-l`/`-p`); this is the shape the tool installed
    # here uses, and `availability` is what keeps the difference honest.
    generator_module = next(iter(processed.glob("*Generator.py")), None)
    if generator_module is None:
        _note("grammarinator: process produced no generator module")
        return 1
    reference = f"{generator_module.stem}.{generator_module.stem}"
    raw = GRAMMAR_BUILD / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    for stale in raw.glob("case_*.poly"):
        stale.unlink()
    generated = _run(
        [
            which("grammarinator-generate") or "grammarinator-generate",
            "--sys-path",
            str(processed),
            reference,
            "-r",
            "program",
            # A statement that nests `if` freely is what makes the output
            # interesting; unbounded, the tree grows to megabytes of braces and
            # the two lanes spend their time in indentation.
            "-d",
            "10",
            "--max-tokens",
            "400",
            "-o",
            str(raw / "case_%d.poly"),
            "-n",
            str(count),
            "-j",
            str(max(1, workers)),
            *(["--population", str(population)] if population is not None else []),
        ],
        timeout=None if seconds is None else max(60.0, seconds),
    )
    if generated.returncode != 0:
        _note(
            f"grammarinator: generate failed\n{generated.stdout[-2000:]}{generated.stderr[-2000:]}"
        )
        return 1
    allow = load_allow()
    harvested = fuzz_corpus.corpus_dir(REPO)
    harvested.mkdir(parents=True, exist_ok=True)
    gen_errors_dir = BUILD / "generator_errors"
    gen_errors_dir.mkdir(parents=True, exist_ok=True)
    kept = 0
    parsed = 0
    over_cap = 0
    generator_errors = 0
    duplicates = 0
    # Seed deduplication: content, not file name, decides whether a generated
    # program is new to the corpus.  Scanning the existing corpus once keeps
    # the inner loop off disk.
    seen_digests: set[str] = set()
    for existing in sorted(harvested.glob("*.poly")):
        try:
            seen_digests.add(_digest(existing.read_text(encoding="utf-8")))
        except (OSError, UnicodeError):
            continue
    for path in sorted(raw.glob("case_*.poly")):
        try:
            body = path.read_text(encoding="utf-8", errors="replace").strip()
            if not body:
                continue
            source = _WRAPPER_HEAD + _indent(body) + _WRAPPER_TAIL
            # `parse_error` returns "" for a program that parses; the empty string
            # is falsy, so the check is truthiness, not `is not None`.
            problem = fuzz_targets.parse_error(source)
            if problem:
                generator_errors += 1
                try:
                    (gen_errors_dir / f"{path.stem}.poly").write_text(
                        source, encoding="utf-8"
                    )
                    (gen_errors_dir / f"{path.stem}.err").write_text(
                        str(problem), encoding="utf-8"
                    )
                except OSError:
                    pass
                continue
            parsed += 1
            digest = _digest(source)
            if digest in seen_digests:
                duplicates += 1
                continue
            # Content-addressed stamp: the same program generated twice is one
            # seed, and a different program generated under the same file name
            # is not silently dropped as a duplicate.
            if kept < harvest_cap:
                fuzz_corpus.harvest(REPO, source, f"grammarinator_{digest}")
                seen_digests.add(digest)
                kept += 1
            else:
                over_cap += 1
            verdict = evaluate(source, name="grammarinator", feature="harvested")
            if verdict.status in BUG_STATUSES and not allowed(verdict, allow):
                recorded = source
                if minimize:
                    fingerprint = getattr(verdict, "fingerprint", "")
                    kind = getattr(verdict, "kind", "")

                    def still_fails(
                        candidate: str, kind=kind, fingerprint=fingerprint
                    ) -> bool:
                        again = evaluate(
                            candidate, name="grammarinator", feature="harvested"
                        )
                        return (
                            getattr(again, "kind", "") == kind
                            and getattr(again, "fingerprint", "") == fingerprint
                        )

                    reduced = fuzz_artifacts.minimize(source, still_fails, attempts=120)
                    if reduced.strip():
                        recorded = reduced
                record(
                    "grammarinator",
                    recorded,
                    verdict,
                    artifacts=artifacts,
                    name="grammarinator",
                    feature="harvested",
                )
        except Exception as error:
            generator_errors += 1
            try:
                (gen_errors_dir / f"{path.stem}.poly").write_text(
                    source
                    if "source" in locals()
                    else path.read_text(encoding="utf-8", errors="replace"),
                    encoding="utf-8",
                )
                (gen_errors_dir / f"{path.stem}.err").write_text(
                    f"{type(error).__name__}: {error}", encoding="utf-8"
                )
            except OSError:
                pass
            continue
    if not quiet:
        note = (
            f"grammarinator: {count} generated, {parsed} parsed, {kept} harvested"
            f" -> {harvested}"
        )
        if over_cap:
            note += f", {over_cap} over the {harvest_cap}-seed batch cap"
        if duplicates:
            note += f", {duplicates} duplicates skipped"
        if seeded:
            note += f", {seeded} starting seeds synced"
        note += f", {generator_errors} generator errors"
        _note(note)
    return 0


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _indent(body: str) -> str:
    return "".join(
        f"    {line}\n" if line.strip() else "\n" for line in body.splitlines()
    )


def _run(
    command: Sequence[str],
    *,
    timeout: float | None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    """Run one subprocess with a timeout, safe env and output cap.

    ``timeout=None`` waits for the child to finish on its own: the tool's own
    ``--runs``/``-n`` count is then the only bound, which is what
    ``--keep-going`` means for a backend that cannot be given a case target.
    """
    env = safe_env(extra_env)
    process = subprocess.Popen(
        list(command),
        cwd=REPO,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
        env=env,
        preexec_fn=functools.partial(_apply_resource_limits, timeout),  # noqa: PLW1509
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_process_group(process)
        try:
            stdout, stderr = process.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            _kill_process_group(process)
            stdout, stderr = "", ""
    return subprocess.CompletedProcess(
        args=list(command),
        returncode=process.returncode if process.returncode is not None else 124,
        stdout=cap_output(stdout or ""),
        stderr=cap_output(stderr or ""),
    )


# ---------------------------------------------------------------------------
# Hypothesis and Atheris backends, driven as subprocesses
# ---------------------------------------------------------------------------


def hypothesis_main(
    *,
    seconds: float | None,
    seed: int,
    artifacts: Path,
    max_examples: int,
    quiet: bool = False,
) -> int:
    """Run the property suite once, recording whatever fails.

    The properties write their own case directories (through :func:`record`), so
    this function is a scheduler: it runs pytest with the fuzz profiles and
    reports whether anything failed.  ``hypothesis`` shrinks a failure before
    pytest sees it, which is why the recorded program is the small one.
    """
    command = [
        str(PYTHON),
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:randomly",
        str(REPO / "tests" / "fuzz_properties"),
        f"--hypothesis-seed={seed}",
        "--hypothesis-profile=fuzz",
    ]
    env = {"POLYGLOT_FUZZ_EXAMPLES": str(max_examples)} if max_examples else {}
    # Hypothesis ends on its own example count, so `--keep-going` hands it no
    # subprocess deadline at all instead of a 300 s one it never asked for.
    timeout = None if seconds is None else max(seconds, 60.0) * 4
    result = _run(command, timeout=timeout, extra_env=env)
    if not quiet:
        _note(f"hypothesis: exit {result.returncode}")
        tail = (result.stdout + result.stderr).strip().splitlines()[-12:]
        for line in tail:
            _note(f"  {line}")
    directories = sorted(
        path for path in artifacts.glob("hypothesis-*") if path.is_dir()
    )
    for directory in directories:
        _note(f"  case: {directory}")
    return 0 if result.returncode in (0, 5) else result.returncode


def hypofuzz_main(
    *,
    seconds: float,
    seed: int,
    artifacts: Path,
    quiet: bool = False,
) -> int:
    """Let HypoFuzz schedule the same property suite for a wall-clock budget."""
    # The console script, not `python -m hypothesis`: the package has no
    # `__main__`, so the module form fails with a message that looks like the
    # tool is missing.
    # `hypothesis fuzz` takes its own options and everything after `--` goes to
    # pytest, so the pytest flags must not sit beside `fuzz`.
    command = [
        which("hypothesis") or str(PYTHON),
        "fuzz",
        "--",
        str(REPO / "tests" / "fuzz_properties"),
        "-q",
        "-p",
        "no:cacheprovider",
    ]
    # HypoFuzz refuses to run without a database on the *loaded* profile, which
    # is the `fuzz` profile here; the default one is deliberately database-free
    # so a plain pytest run leaves nothing behind.
    #
    # It also never exits on its own: a fuzzer is meant to be interrupted, and
    # `--seconds` is the interruption.  Being killed at the budget is the normal
    # end of the run, not a failure, so the return code is not what decides.
    code, output = _run_bounded(
        command,
        seconds=max(1.0, seconds),
        extra_env={"POLYGLOT_HYPOTHESIS_PROFILE": "fuzz"},
    )
    if not quiet:
        _note(f"hypofuzz: stopped after {seconds:.0f}s (exit {code})")
        for line in output.strip().splitlines()[-12:]:
            _note(f"  {line}")
    findings = sorted(
        path
        for path in BUILD.glob("hypothesis-*")
        if path.is_dir() and re.fullmatch(r"hypothesis-[0-9a-f]{12}", path.name)
    )
    if not quiet and findings:
        _note(f"hypofuzz: {len(findings)} case(s) recorded by the property suite")
    return 0


def _run_bounded(
    command: Sequence[str],
    *,
    seconds: float,
    extra_env: dict[str, str] | None = None,
) -> tuple[int, str]:
    """Run a long-lived child for at most ``seconds`` and stop it.

    Used for the backends that do not take a time budget of their own
    (HypoFuzz).  The output goes to a file rather than a pipe on purpose: the
    child here is pytest, which forks xdist workers that inherit the pipe, so a
    pipe stays open until the *grandchildren* exit and ``communicate`` waits for
    that — the first version of this function hung three minutes past its
    budget for exactly that reason.  A file has no such reader.
    """
    BUILD.mkdir(parents=True, exist_ok=True)
    log = BUILD / "hypofuzz.log"
    with log.open("w", encoding="utf-8") as sink:
        process = subprocess.Popen(
            list(command),
            cwd=REPO,
            stdout=sink,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            start_new_session=True,
            env=safe_env(extra_env),
            preexec_fn=functools.partial(_apply_resource_limits, seconds),  # noqa: PLW1509
        )
        try:
            process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            # The whole process group, not just pytest: the workers are the
            # ones holding the CPU.
            try:
                os.killpg(os.getpgid(process.pid), signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(process.pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
    output = log.read_text(encoding="utf-8", errors="replace")
    return process.returncode or 0, cap_output(output, limit=SUBPROCESS_OUTPUT_CAP * 4)


# ---------------------------------------------------------------------------
# Schemathesis
# ---------------------------------------------------------------------------


def schemathesis_main(
    *,
    schema: Path | None,
    seconds: float | None,
    artifacts: Path,
    max_examples: int,
    quiet: bool = False,
) -> int:
    """Fuzz an OpenAPI/GraphQL schema, if one was named.

    There is no schema in this repository — the compiler is a CLI, not a
    service — so this backend exists for the day a service does, and refuses
    honestly until then instead of inventing a target.
    """
    if schema is None:
        _note("schemathesis: skipped: no --schema given (there is no service to fuzz)")
        return 0
    if not schema.exists():
        _note(f"schemathesis: skipped: {schema} does not exist")
        return 0
    command = [
        which("schemathesis") or "schemathesis",
        "run",
        str(schema),
        "--max-examples",
        str(max_examples or 50),
        "--request-timeout",
        # This is a per-request timeout, not a run budget, so an unbounded run
        # still needs a number here.
        str(int(max(1.0, 30.0 if seconds is None else seconds))),
    ]
    result = _run(command, timeout=None if seconds is None else max(seconds, 60.0) * 4)
    notes = artifacts / "schemathesis"
    notes.mkdir(parents=True, exist_ok=True)
    (notes / "run.txt").write_text(
        f"$ {' '.join(command)}\n\n{result.stdout}\n{result.stderr}",
        encoding="utf-8",
    )
    if not quiet:
        _note(f"schemathesis: exit {result.returncode} -> {notes / 'run.txt'}")
    return 0 if result.returncode == 0 else result.returncode


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


#: What a backend that can only be stopped by a wall clock gets when
#: `--keep-going` removed the budget. Large enough that the case target ends
#: the run first, small enough that a wedged tool still comes back.
UNBOUNDED_FALLBACK_SECONDS = 3600.0


def run(
    backend: str,
    *,
    seconds: float | None = 60.0,
    seed: int = 1,
    artifacts: Path = BUILD,
    harvest: int = 100,
    harvest_cap: int = HARVEST_BATCH_CAP,
    bias_for_missing_coverage: bool = False,
    cache_path: Path | None = None,
    workers: int = 1,
    seed_dir: Path | None = None,
    minimize: bool = False,
    schema: Path | None = None,
    max_examples: int = 0,
    quiet: bool = False,
) -> int:
    """Run one backend, or report why it cannot run.

    ``seconds=None`` is `--keep-going`: no time budget, so the backend's own
    case target (``--cases`` as ``-runs``/examples, or ``-n`` programs for
    grammarinator) decides when the run ends. A backend with no count of its
    own says so and falls back to :data:`UNBOUNDED_FALLBACK_SECONDS`.
    """
    reason = availability(backend)
    if reason is not None:
        _note(f"{backend}: skipped: {reason}")
        return 0
    artifacts.mkdir(parents=True, exist_ok=True)
    if backend == "hypothesis":
        return hypothesis_main(
            seconds=seconds,
            seed=seed,
            artifacts=artifacts,
            max_examples=max_examples,
            quiet=quiet,
        )
    if backend == "hypofuzz":
        if seconds is None:
            # HypoFuzz has no case target to honour: it schedules forever and is
            # stopped by the clock alone. Saying so beats silently capping again.
            _note(
                f"hypofuzz: no case target; falling back to "
                f"{UNBOUNDED_FALLBACK_SECONDS:.0f}s instead of --keep-going"
            )
            seconds = UNBOUNDED_FALLBACK_SECONDS
        return hypofuzz_main(
            seconds=seconds, seed=seed, artifacts=artifacts, quiet=quiet
        )
    if backend == "atheris":
        # libFuzzer's own `-runs=N` is the count `--cases` maps onto; without a
        # budget the time flag is omitted instead of defaulting to 300 s.
        runs = (
            ["-runs=" + str(max_examples)] if seconds is None and max_examples else []
        )
        time_flag = (
            [] if seconds is None else [f"-max_total_time={int(max(1.0, seconds))}"]
        )
        return atheris_main(
            [
                *time_flag,
                *runs,
                "-rss_limit_mb=2048",
                "--artifacts",
                str(artifacts),
            ]
        )
    if backend == "grammarinator":
        return grammarinator_main(
            seconds=seconds,
            count=harvest,
            artifacts=artifacts,
            quiet=quiet,
            harvest_cap=harvest_cap,
            bias_for_missing_coverage=bias_for_missing_coverage,
            cache_path=cache_path,
            workers=workers,
            seed_dir=seed_dir,
            minimize=minimize,
        )
    if backend == "schemathesis":
        return schemathesis_main(
            schema=schema,
            seconds=seconds,
            artifacts=artifacts,
            max_examples=max_examples,
            quiet=quiet,
        )
    _note(f"{backend}: skipped: unknown backend")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fuzz_engines",
        description="Third-party fuzz backends over the shared-lowering oracle.",
    )
    parser.add_argument("backend", choices=BACKENDS, nargs="?")
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--seed", type=int, default=fuzz_targets.DEFAULT_SEED)
    parser.add_argument("--artifacts", type=Path, default=BUILD)
    parser.add_argument("--harvest", type=int, default=100, metavar="N")
    parser.add_argument(
        "--harvest-cap",
        type=int,
        default=HARVEST_BATCH_CAP,
        metavar="N",
        help="max grammarinator seeds written to the corpus per batch",
    )
    parser.add_argument(
        "--bias-for-missing-coverage",
        action="store_true",
        help="bias the grammar toward syntax whose coverage labels are missing",
    )
    parser.add_argument(
        "--cache",
        type=Path,
        default=BUILD / "coverage.json",
        help="coverage cache to read missing labels from",
    )
    parser.add_argument("--schema", type=Path)
    parser.add_argument("--max-examples", type=int, default=0)
    parser.add_argument("--workers", type=int, default=1, metavar="N")
    parser.add_argument(
        "--seed-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help="starting seed directory for grammarinator",
    )
    parser.add_argument(
        "--minimize",
        action="store_true",
        help="shrink recorded grammarinator candidates while the verdict holds",
    )
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument(
        "--list",
        action="store_true",
        help="print each backend and whether it can run here",
    )
    args = parser.parse_args(argv)
    if args.list:
        for backend in BACKENDS:
            reason = availability(backend)
            print(f"{backend:14} {'ready' if reason is None else 'skipped: ' + reason}")
        return 0
    if args.backend is None:
        parser.error("pick a backend, or pass --list")
    return run(
        args.backend,
        seconds=args.seconds,
        seed=args.seed,
        artifacts=args.artifacts,
        harvest=args.harvest,
        harvest_cap=args.harvest_cap,
        bias_for_missing_coverage=args.bias_for_missing_coverage,
        cache_path=args.cache,
        workers=args.workers,
        seed_dir=args.seed_dir,
        minimize=args.minimize,
        schema=args.schema,
        max_examples=args.max_examples,
        quiet=args.quiet,
    )


def _note(message: str) -> None:
    print(message, file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
