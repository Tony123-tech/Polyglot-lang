"""The long run publishes counters a watcher can read without its PID."""

from __future__ import annotations

import json

from tools import fuzz_driver, fuzz_report, fuzz_watch


def test_progress_is_atomic_and_renderable(tmp_path):
    path = tmp_path / "progress.json"
    stats = fuzz_report.RunStats(mode="deep", cases=2500, seconds=20.0)
    stats.statuses["agree"] = 2499
    fuzz_driver._write_progress(path, stats, 10000, [], finished=False)
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    assert snapshot["cases"] == 2500
    assert snapshot["target"] == 10000
    assert snapshot["rate"] == 125.0
    assert snapshot["complete"] is False
    assert "2,500/10,000" in fuzz_watch.render(snapshot)
    assert "running" in fuzz_watch.render(snapshot)
    assert not path.with_name(path.name + ".tmp").exists()


def test_a_finished_snapshot_says_done(tmp_path):
    path = tmp_path / "progress.json"
    stats = fuzz_report.RunStats(mode="fast", cases=10, seconds=1.0)
    fuzz_driver._write_progress(path, stats, 10, [], finished=True)
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    assert snapshot["complete"] is True
    assert fuzz_watch.render(snapshot).startswith("done")
