"""The store has to answer "what changed" correctly, or the schedule lies.

Three behaviours are pinned:

* the state machine goes uncovered → pending → covered, and a defect moves a
  label to known_bug without counting the same fingerprint twice;
* priority falls for covered work, rises with bug density, and rises again when
  a label has not been touched for several runs (the decay guard);
* a hash move either wipes the store (the generator changed) or demotes clean
  labels to pending (the compiler changed), never silently keeps them verified.
"""

from __future__ import annotations

import json
from pathlib import Path

from tools import fuzz_state


def cache_with(*keys: str) -> fuzz_state.Cache:
    cache = fuzz_state.Cache(compiler_hash="c1", targets_hash="t1")
    for key in keys:
        cache.targets[key] = fuzz_state.Target(key)
    return cache


def test_touch_moves_uncovered_to_pending_and_reports_only_the_first_time():
    cache = cache_with("python:expr_chain", "c99:stmt_let")
    assert cache.touch(["python:expr_chain"], "c1", 1) == ["python:expr_chain"]
    assert cache.targets["python:expr_chain"].state == fuzz_state.PENDING
    assert cache.touch(["python:expr_chain"], "c1", 1) == []
    cache.verify("python:expr_chain", "c1")
    assert cache.targets["python:expr_chain"].state == fuzz_state.COVERED
    assert cache.uncovered() == ["c99:stmt_let"]


def test_a_covered_label_goes_back_to_pending_when_the_compiler_hash_moves():
    cache = cache_with("python:expr_chain")
    cache.touch(["python:expr_chain"], "c1", 1)
    cache.verify("python:expr_chain", "c1")
    cache.touch(["python:expr_chain"], "c2", 2)
    assert cache.targets["python:expr_chain"].state == fuzz_state.PENDING
    assert cache.targets["python:expr_chain"].last_verified_compiler == "c1"


def test_density_counts_one_fingerprint_once_per_label():
    cache = cache_with("python:expr_chain")
    cache.attribute(["python:expr_chain"], "aaaa1111", "c1")
    cache.attribute(["python:expr_chain"], "aaaa1111", "c1")
    cache.attribute(["python:expr_chain"], "bbbb2222", "c1")
    target = cache.targets["python:expr_chain"]
    assert target.bugs == 2
    assert target.state == fuzz_state.KNOWN_BUG
    assert target.density == 2 / max(1, target.cases)


def test_priority_prefers_uncovered_over_covered():
    cache = cache_with("python:expr_chain", "c99:stmt_let")
    for _ in range(100):
        cache.touch(["python:expr_chain"], "c1", 1)
    cache.verify("python:expr_chain", "c1")
    assert cache.priority("c99:stmt_let", run=1) > cache.priority(
        "python:expr_chain", run=1
    )


def test_a_hot_label_outranks_a_label_with_one_bug_in_a_cold_corner():
    cache = cache_with("python:expr_chain", "python:wrap")
    for _ in range(100):
        cache.touch(["python:expr_chain"], "c1", 1)
    cache.attribute(["python:expr_chain"], "fp-hot", "c1")
    for _ in range(8000):
        cache.touch(["python:wrap"], "c1", 1)
    cache.attribute(["python:wrap"], "fp-cold", "c1")
    assert cache.targets["python:expr_chain"].hot is True
    assert cache.targets["python:wrap"].hot is False
    assert cache.priority("python:expr_chain", run=1) > cache.priority(
        "python:wrap", run=1
    )


def test_a_quiet_label_gets_a_revisit_bonus_after_the_decay_window():
    cache = cache_with("python:expr_chain")
    cache.touch(["python:expr_chain"], "c1", 1)
    cache.verify("python:expr_chain", "c1")
    fresh = cache.priority("python:expr_chain", run=1)
    stale = cache.priority("python:expr_chain", run=1 + fuzz_state.DECAY_RUNS)
    assert stale > fresh
    assert stale <= fuzz_state.BASE_WEIGHT[fuzz_state.COVERED] + fuzz_state.DECAY_CAP


def test_load_wipes_the_store_when_the_generator_hash_moved(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(
        json.dumps(
            {
                "schema": fuzz_state.SCHEMA,
                "compiler_hash": fuzz_state.compiler_hash(
                    Path(__file__).resolve().parents[1]
                ),
                "targets_hash": "no-longer-true",
                "runs": 7,
                "cases": 400,
                "targets": {"python:expr_chain": {"state": "covered", "cases": 9}},
            }
        ),
        encoding="utf-8",
    )
    cache = fuzz_state.load(path, repo=Path(__file__).resolve().parents[1])
    assert cache.runs == 7
    assert cache.cases == 400
    assert cache.rebuilds >= 1
    assert cache.targets  # rediscovered from the lanes
    assert all(target.cases == 0 for target in cache.targets.values())


def test_load_demotes_clean_labels_when_the_compiler_moved(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    labels = fuzz_state.discover(repo)
    path = tmp_path / "state.json"
    path.write_text(
        json.dumps(
            {
                "schema": fuzz_state.SCHEMA,
                "compiler_hash": "an-older-lowering",
                "targets_hash": fuzz_state.targets_hash(repo),
                "targets": {
                    labels[0]: {
                        "state": "covered",
                        "last_verified_compiler": "an-older-lowering",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    cache = fuzz_state.load(path, repo=repo)
    assert cache.compiler_hash != "an-older-lowering"
    assert cache.targets[labels[0]].state == fuzz_state.PENDING
    assert set(cache.targets) == set(labels)


def test_the_hashes_track_the_files_they_claim_to(tmp_path):
    (tmp_path / "compiler" / "lowering").mkdir(parents=True)
    (tmp_path / "tools").mkdir()
    lowering = tmp_path / "compiler" / "lowering" / "lane.py"
    lowering.write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "tools" / "fuzz_targets.py").write_text(
        "SEEDS = []\n", encoding="utf-8"
    )
    (tmp_path / "tools" / "fuzz_cache.py").write_text("X = 1\n", encoding="utf-8")
    first = fuzz_state.compiler_hash(tmp_path)
    lowering.write_text("x = 2\n", encoding="utf-8")
    assert fuzz_state.compiler_hash(tmp_path) != first
    generator = fuzz_state.targets_hash(tmp_path)
    (tmp_path / "tools" / "fuzz_targets.py").write_text(
        "SEEDS = [1]\n", encoding="utf-8"
    )
    assert fuzz_state.targets_hash(tmp_path) != generator


def test_save_is_atomic_and_round_trips(tmp_path):
    cache = cache_with("python:expr_chain")
    cache.touch(["python:expr_chain"], "c1", 1)
    cache.verify("python:expr_chain", "c1")
    path = tmp_path / "state.json"
    fuzz_state.save(cache, path)
    body = json.loads(path.read_text(encoding="utf-8"))
    assert body["schema"] == fuzz_state.SCHEMA
    assert body["targets"]["python:expr_chain"]["state"] == fuzz_state.COVERED
    assert not path.with_suffix(".tmp").exists()
