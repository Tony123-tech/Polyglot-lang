"""The test artifact cache: what a key covers, and what a hit refuses to reuse.

Five properties, each of which is a way a build cache goes wrong:

* the same inputs give the same key (otherwise nothing is ever a hit),
* a changed source, backend, flag or compiler gives a different key
  (otherwise a stale artifact is served),
* a second build of the same key does not run the producer,
* a *failed* build is never served as a hit, and
* ``--no-cache`` runs the producer every time and says so in the counters.

The tests use their own root under ``tmp_path`` so a run of this file never
touches (or is influenced by) ``build/cache/test_artifacts``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tools import test_artifacts
from tools.test_artifacts import (
    ENV_NO_CACHE,
    ArtifactCache,
    summarise_documents,
)


@pytest.fixture()
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ArtifactCache:
    monkeypatch.delenv(ENV_NO_CACHE, raising=False)
    monkeypatch.setenv(test_artifacts.ENV_CACHE_DIR, str(tmp_path / "artifacts"))
    return ArtifactCache()


def _producer(writes: list[str], name: str = "out.bin"):
    calls = {"count": 0}

    def build(directory: Path) -> Path:
        calls["count"] += 1
        writes.append(f"build {calls['count']}")
        target = directory / name
        target.write_text(f"artifact {calls['count']}", encoding="utf-8")
        return target

    build.calls = calls  # type: ignore[attr-defined]
    return build


def test_the_same_inputs_give_the_same_key(cache: ArtifactCache) -> None:
    first = cache.key(source="fn main() {}", backend="c99", flags=("-O2",))
    second = cache.key(source="fn main() {}", backend="c99", flags=("-O2",))
    assert first == second
    assert len(first) == 32


@pytest.mark.parametrize(
    "changed",
    [
        {"source": "fn main() { 1 }"},
        {"backend": "zig"},
        {"kind": "exe"},
        {"flags": ("-O0",)},
        {"extra": "module=other"},
    ],
)
def test_every_input_is_in_the_key(cache: ArtifactCache, changed: dict) -> None:
    base = {
        "source": "fn main() { 0 }",
        "backend": "c99",
        "kind": "bin",
        "flags": ("-O2",),
        "extra": "",
    }
    baseline = cache.key(**base)
    assert cache.key(**{**base, **changed}) != baseline


def test_the_compiler_identity_is_in_the_key(cache: ArtifactCache) -> None:
    """A different compiler is a different artifact, even for identical input."""
    one = cache.key(source="x", backend="c99", cc="/usr/bin/cc")
    other = cache.key(source="x", backend="c99", cc="/usr/bin/nonexistent-cc")
    assert one != other


def test_a_second_build_reuses_the_first(cache: ArtifactCache) -> None:
    writes: list[str] = []
    producer = _producer(writes)
    key = cache.key(source="program", backend="c99")

    first = cache.build(key, producer)
    second = cache.build(key, producer)

    assert writes == ["build 1"], "the producer must run once"
    assert producer.calls["count"] == 1  # type: ignore[attr-defined]
    assert first.path == second.path
    assert second.path.read_text(encoding="utf-8") == "artifact 1"
    assert test_artifacts.stats().hits >= 1


def test_a_failed_build_is_recorded_and_never_reused(cache: ArtifactCache) -> None:
    attempts = {"count": 0}

    def failing(directory: Path) -> Path:
        attempts["count"] += 1
        raise RuntimeError(f"compiler exploded ({attempts['count']})")

    key = cache.key(source="broken", backend="c99")
    with pytest.raises(RuntimeError, match="compiler exploded"):
        cache.build(key, failing)
    assert cache.lookup(key) is None, "a failure is not a hit"

    marker = cache.directory(key) / "failed.json"
    assert marker.is_file()
    record = json.loads(marker.read_text(encoding="utf-8"))
    assert record["ok"] is False
    assert "compiler exploded" in record["error"]

    # The next attempt runs the producer again rather than answering from the
    # marker: the reason may have been transient.
    with pytest.raises(RuntimeError, match="compiler exploded"):
        cache.build(key, failing)
    assert attempts["count"] == 2


def test_no_cache_runs_the_producer_every_time(
    cache: ArtifactCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    writes: list[str] = []
    producer = _producer(writes)
    key = cache.key(source="program", backend="c99")

    cache.build(key, producer)
    monkeypatch.setenv(ENV_NO_CACHE, "1")
    cache.build(key, producer)

    assert writes == ["build 1", "build 2"]
    assert test_artifacts.stats().bypassed >= 1


def test_a_truncated_artifact_is_not_a_hit(cache: ArtifactCache) -> None:
    """A half-written file is worse than a rebuild, so the size is checked."""
    writes: list[str] = []
    producer = _producer(writes)
    key = cache.key(source="program", backend="c99")
    entry = cache.build(key, producer)

    entry.path.write_text("short", encoding="utf-8")
    assert cache.lookup(key) is None


def test_the_report_counts_entries_and_failures(
    cache: ArtifactCache, tmp_path: Path
) -> None:
    writes: list[str] = []
    producer = _producer(writes)
    cache.build(cache.key(source="one", backend="c99"), producer)
    cache.build(cache.key(source="two", backend="c99"), producer)

    def failing(directory: Path) -> Path:
        raise RuntimeError("no")

    with pytest.raises(RuntimeError):
        cache.build(cache.key(source="three", backend="c99"), failing)

    report = summarise_documents(cache.root)
    assert report["entries"] == 2
    assert report["failed"] == 1
    assert report["bytes"] > 0


def test_purge_removes_every_entry(cache: ArtifactCache) -> None:
    producer = _producer([])
    cache.build(cache.key(source="one", backend="c99"), producer)
    assert cache.purge() >= 1
    assert list(cache.root.glob("*/*")) == []


def test_the_root_follows_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(test_artifacts.ENV_CACHE_DIR, str(tmp_path / "elsewhere"))
    assert test_artifacts.ArtifactCache().root == tmp_path / "elsewhere"
    monkeypatch.delenv(ENV_NO_CACHE, raising=False)
    assert test_artifacts.ArtifactCache().enabled


def test_the_default_root_is_inside_the_build_tree() -> None:
    """`build/` is git-ignored and `make clean` reclaims it, so a stale entry
    can never outlive a checkout."""
    assert test_artifacts.DEFAULT_CACHE_DIR.parts[-3:] == (
        "build",
        "cache",
        "test_artifacts",
    )


def test_cache_metrics_files_are_summed_across_processes(tmp_path: Path) -> None:
    import json

    for index, hits in enumerate((3, 5)):
        payload = {"pid": 2000 + index, "cache": {"hits": hits, "misses": 2, "failures": 1}}
        (tmp_path / f"cache-metrics-{2000 + index}.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )
    totals = test_artifacts.collect_metrics(tmp_path)
    assert totals["hits"] == 8
    assert totals["misses"] == 4
    assert totals["failures"] == 2
    assert totals["hit_rate"] == pytest.approx(8 / 12, abs=1e-3)
