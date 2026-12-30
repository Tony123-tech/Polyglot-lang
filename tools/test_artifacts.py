"""A content-addressed cache for artifacts the test suite builds.

The slow lane is dominated by work that produces a *file* and then throws the
knowledge of it away: a C translation unit turned into a shared object, a Zig
binary, a merged native test module. The build tools themselves are already
fast at a cache hit; the cost is paying for them again on every run because
nothing in the test path remembers what it built.

This module is that memory. One rule decides everything:

    key = sha256(backend, kind, flags, source, toolchain identity)

Four things can make an artifact wrong, and each one is in the key, so a stale
hit is not possible by construction:

* the **source** text (not a path: two tests write the same path with
  different text, which is exactly how a path-keyed cache goes stale),
* the **backend** and the **kind** of artifact (a shared object and an
  executable are never interchangeable),
* the **flags** (a different `-O` level is a different artifact),
* the **toolchain identity** — ``cc --version`` for C, ``zig version`` for Zig,
  the interpreter for anything that is a Python module. A path-keyed cache
  that covers the compiler *path* still hands a GCC-built object to a clang
  that took its place, and the native backend learned that lesson the hard way
  with PyO3 extensions built for one interpreter and imported by another.

Failures are recorded but never reused: a build that failed is a fact about
that source and that toolchain, and the next run must try again, because the
reason may have been a transient one (a killed linker, a full disk). The
`.failed` marker exists so a human can see what happened, not so the cache can
answer "no" faster.

Everything is off unless the test runner turns it on: ``POLYGLOT_TEST_CACHE_DIR``
points it at ``build/cache/test_artifacts``, and ``--no-cache`` (which sets
``POLYGLOT_NO_CACHE=1``) bypasses it for debugging a build that is being served
from a key somebody suspects.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parent.parent

#: The cache directory the test runner uses. `build/` is git-ignored and
#: `make clean` reclaims it, so a stale entry can never outlive a checkout.
DEFAULT_CACHE_DIR = ROOT / "build" / "cache" / "test_artifacts"

ENV_CACHE_DIR = "POLYGLOT_TEST_CACHE_DIR"
ENV_NO_CACHE = "POLYGLOT_NO_CACHE"

#: A build that takes longer than this is not worth a cache entry beyond the
#: one it produces anyway; the number is only used for the report, so a test
#: can assert "the second build was a hit, not another compile".
_FAST_ENOUGH_MS = 1000


def cache_root() -> Path:
    """Where artifacts go, honouring ``POLYGLOT_TEST_CACHE_DIR``."""
    override = os.environ.get(ENV_CACHE_DIR)
    return Path(override) if override else DEFAULT_CACHE_DIR


def cache_enabled() -> bool:
    """Cache on unless ``POLYGLOT_NO_CACHE`` says otherwise.

    The default is *on* when a root has been configured (the test runner sets
    one) and *off* when nothing did, so importing this module in a library
    context does not silently start writing under `build/`.
    """
    if os.environ.get(ENV_NO_CACHE) in {"1", "true", "yes"}:
        return False
    return bool(os.environ.get(ENV_CACHE_DIR))


# ---------------------------------------------------------------------------
# Toolchain identity
# ---------------------------------------------------------------------------

_TOOLCHAIN_CACHE: dict[str, str] = {}


def _run_version(command: Iterable[str]) -> str:
    try:
        completed = subprocess.run(
            list(command),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - host dependent
        return "unavailable"
    output = (completed.stdout or "") + (completed.stderr or "")
    return output.strip() or f"exit {completed.returncode}"


def toolchain_id(backend: str, *, cc: str | None = None) -> str:
    """A short hash identifying the toolchain that produces ``backend``'s artifacts.

    ``cc``/``gcc``/``clang`` report their version on the first line and their
    configuration on the next several, and a different build of the same
    compiler is a different artifact producer. Zig prints its version alone,
    which is enough because the binary is versioned. For the Python-backed
    lanes the interpreter *is* the toolchain.
    """
    key = f"{backend}\0{cc or ''}"
    if key in _TOOLCHAIN_CACHE:
        return _TOOLCHAIN_CACHE[key]

    if backend == "c99":
        compiler = cc or _find_cc_quiet()
        identity = f"c99\0{compiler}\0{_run_version((compiler, '--version'))}"
    elif backend == "zig":
        identity = f"zig\0{_run_version(('zig', 'version'))}"
    elif backend == "native":
        identity = f"native\0{sys.version}\0{_run_version(('cargo', '--version'))}"
    else:
        identity = f"{backend}\0{sys.version}"

    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    _TOOLCHAIN_CACHE[key] = digest
    return digest


def _find_cc_quiet() -> str:
    for candidate in ("cc", "gcc", "clang"):
        found = shutil.which(candidate)
        if found:
            return found
    return "none"


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


@dataclass
class CacheStats:
    """Counters a test run reports so a hit rate is a measurement, not a claim."""

    hits: int = 0
    misses: int = 0
    failures: int = 0
    bypassed: int = 0
    build_ms: float = 0.0
    hit_ms: float = 0.0

    @property
    def lookups(self) -> int:
        return self.hits + self.misses

    @property
    def hit_rate(self) -> float:
        return (self.hits / self.lookups) if self.lookups else 0.0

    def as_dict(self) -> dict[str, object]:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "failures": self.failures,
            "bypassed": self.bypassed,
            "lookups": self.lookups,
            "hit_rate": round(self.hit_rate, 4),
            "build_ms": round(self.build_ms, 2),
            "hit_ms": round(self.hit_ms, 2),
        }


_STATS = CacheStats()


def stats() -> CacheStats:
    """This process's counters. Every xdist worker has its own; the runner sums them."""
    return _STATS


def dump_metrics(path: Path) -> None:
    """Write this process's counters for the controller to aggregate."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"pid": os.getpid(), "cache": stats().as_dict()}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    temporary.replace(path)


def collect_metrics(directory: Path) -> dict[str, object]:
    """Sum every ``cache-metrics-*.json`` a session left behind."""
    totals: dict[str, float] = {
        "hits": 0,
        "misses": 0,
        "failures": 0,
        "bypassed": 0,
        "build_ms": 0.0,
        "hit_ms": 0.0,
    }
    files = sorted(directory.glob("cache-metrics-*.json")) if directory.is_dir() else []
    for item in files:
        try:
            payload = json.loads(item.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        numbers = payload.get("cache", {})
        for key in totals:
            totals[key] += float(numbers.get(key, 0) or 0)
    lookups = totals["hits"] + totals["misses"]
    totals["hit_rate"] = round(totals["hits"] / lookups, 4) if lookups else 0.0
    totals["processes"] = len(files)
    return totals


# ---------------------------------------------------------------------------
# The cache
# ---------------------------------------------------------------------------


@dataclass
class Entry:
    """What a hit returns: the artifact plus the record that describes it."""

    key: str
    path: Path
    meta: dict[str, object] = field(default_factory=dict)


class ArtifactCache:
    """The cache itself. One instance per kind of artifact, or one shared.

    ``ArtifactCache()`` reads the environment on every call, so a test can set
    ``POLYGLOT_NO_CACHE=1`` for one case and see the bypass without rebuilding
    the object.
    """

    def __init__(self, root: Path | None = None) -> None:
        self._explicit_root = root

    @property
    def root(self) -> Path:
        return Path(self._explicit_root) if self._explicit_root else cache_root()

    @property
    def enabled(self) -> bool:
        if self._explicit_root is not None and not os.environ.get(ENV_NO_CACHE):
            return True
        return cache_enabled()

    # -- keys -------------------------------------------------------------

    def key(
        self,
        *,
        source: str,
        backend: str,
        kind: str = "bin",
        flags: Iterable[str] = (),
        cc: str | None = None,
        extra: str = "",
    ) -> str:
        """The content key. Every input that can change the artifact is in it."""
        digest = hashlib.sha256()
        digest.update(backend.encode("utf-8"))
        digest.update(b"\0")
        digest.update(kind.encode("utf-8"))
        digest.update(b"\0")
        digest.update("\n".join(flags).encode("utf-8"))
        digest.update(b"\0")
        digest.update(toolchain_id(backend, cc=cc).encode("utf-8"))
        digest.update(b"\0")
        digest.update(extra.encode("utf-8"))
        digest.update(b"\0")
        digest.update(source.encode("utf-8"))
        return digest.hexdigest()[:32]

    def directory(self, key: str) -> Path:
        # Two levels, so a directory listing stays usable when the cache holds
        # thousands of entries: `build/cache/test_artifacts/ab/abcdef.../`.
        return self.root / key[:2] / key

    # -- lookup / build ---------------------------------------------------

    def lookup(self, key: str, *, artifact_name: str | None = None) -> Entry | None:
        """Return the entry for ``key`` if a *successful* build is on disk."""
        start = time.perf_counter()
        directory = self.directory(key)
        meta_path = directory / "meta.json"
        if not meta_path.is_file():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not meta.get("ok"):
            # A failed marker is never a hit, even if the file is somehow there.
            return None
        name = artifact_name or str(meta.get("artifact", ""))
        if not name:
            return None
        path = directory / name
        if not path.is_file():
            return None
        if int(meta.get("size", -1)) != path.stat().st_size:
            # Truncated write: a half-copied artifact is worse than a rebuild.
            return None
        _STATS.hits += 1
        _STATS.hit_ms += (time.perf_counter() - start) * 1000
        return Entry(key=key, path=path, meta=meta)

    def build(
        self,
        key: str,
        producer: Callable[[Path], Path],
        *,
        meta: dict[str, object] | None = None,
        artifact_name: str | None = None,
    ) -> Entry:
        """Run ``producer(directory)`` and record the artifact it wrote.

        The producer receives the private directory and returns the path it
        produced. A raised exception is recorded as a failure and re-raised:
        the caller's error path is unchanged, and the next run tries again.
        """
        if not self.enabled:
            _STATS.bypassed += 1
            scratch = self.root / "bypass" / f"{key[:16]}-{os.getpid()}-{int(time.time() * 1000)}"
            scratch.mkdir(parents=True, exist_ok=True)
            path = producer(scratch)
            return Entry(key=key, path=Path(path), meta={"ok": True, "bypassed": True})

        directory = self.directory(key)
        sha_hit = self.lookup(key, artifact_name=artifact_name)
        if sha_hit is not None:
            return sha_hit

        _STATS.misses += 1
        started = time.perf_counter()
        self.root.mkdir(parents=True, exist_ok=True)
        work = directory.with_name(directory.name + ".partial")
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True, exist_ok=True)
        try:
            produced = Path(producer(work))
        except BaseException as error:  # noqa: BLE001 - recorded, then re-raised
            _STATS.failures += 1
            self._record_failure(directory, work, key, error)
            raise
        elapsed = (time.perf_counter() - started) * 1000
        _STATS.build_ms += elapsed

        # Move into place atomically: a reader that raced us sees either the
        # previous directory (none) or the finished one, never a half-written
        # `meta.json` beside a missing artifact.
        if produced.parent != work:
            target = work / produced.name
            shutil.move(str(produced), target)
            produced = target
        record = {
            "ok": True,
            "key": key,
            "artifact": produced.name,
            "size": produced.stat().st_size,
            "build_ms": round(elapsed, 2),
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        record.update(meta or {})
        (work / "meta.json").write_text(
            json.dumps(record, indent=2), encoding="utf-8"
        )
        shutil.rmtree(directory, ignore_errors=True)
        try:
            work.rename(directory)
        except OSError:  # pragma: no cover - another worker won the race
            shutil.rmtree(work, ignore_errors=True)
            hit = self.lookup(key, artifact_name=produced.name)
            if hit is None:
                raise
            return hit
        return Entry(key=key, path=directory / produced.name, meta=record)

    def _record_failure(
        self, directory: Path, work: Path, key: str, error: BaseException
    ) -> None:
        record = {
            "ok": False,
            "key": key,
            "error": f"{type(error).__name__}: {error}"[:2000],
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        try:
            shutil.rmtree(directory, ignore_errors=True)
            work.mkdir(parents=True, exist_ok=True)
            (work / "failed.json").write_text(
                json.dumps(record, indent=2), encoding="utf-8"
            )
            work.rename(directory)
        except OSError:  # pragma: no cover - a failed cache write is not fatal
            shutil.rmtree(work, ignore_errors=True)

    # -- maintenance ------------------------------------------------------

    def purge(self) -> int:
        """Delete every entry, returning how many directories went away."""
        if not self.root.is_dir():
            return 0
        count = 0
        for child in self.root.iterdir():
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
                count += 1
            else:
                child.unlink(missing_ok=True)
        return count

    def size_bytes(self) -> int:
        if not self.root.is_dir():
            return 0
        return sum(p.stat().st_size for p in self.root.rglob("*") if p.is_file())


_DEFAULT = ArtifactCache()


def default_cache() -> ArtifactCache:
    return _DEFAULT


def build_or_reuse(
    *,
    source: str,
    backend: str,
    kind: str,
    producer: Callable[[Path], Path],
    flags: Iterable[str] = (),
    cc: str | None = None,
    extra: str = "",
    meta: dict[str, object] | None = None,
) -> Entry:
    """The one-line entry point: key it, reuse it, or build it.

    Callers that own a build already pass their arguments to a compiler; this
    wraps that call so a hit returns the same path a miss would have.
    """
    cache = default_cache()
    key = cache.key(
        source=source, backend=backend, kind=kind, flags=flags, cc=cc, extra=extra
    )
    return cache.build(key, producer, meta=meta)


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def summarise_documents(root: Path | None = None) -> dict[str, object]:
    """Count entries on disk under ``root`` for the ``--report`` command."""
    root = Path(root) if root else cache_root()
    ok = failed = 0
    bytes_total = 0
    if root.is_dir():
        for meta_path in root.glob("*/*/meta.json"):
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if meta.get("ok"):
                ok += 1
        failed = len(list(root.glob("*/*/failed.json")))
        bytes_total = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
    return {
        "root": str(root),
        "entries": ok,
        "failed": failed,
        "bytes": bytes_total,
        "mib": round(bytes_total / (1024 * 1024), 2),
    }


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Inspect the test artifact cache.")
    parser.add_argument("--report", action="store_true", help="count entries on disk")
    parser.add_argument("--purge", action="store_true", help="delete every entry")
    parser.add_argument("--root", type=Path, default=None)
    args = parser.parse_args(argv)

    cache = ArtifactCache(args.root)
    if args.purge:
        removed = cache.purge()
        print(f"purged {removed} entries under {cache.root}")
        return 0
    report = summarise_documents(args.root)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
