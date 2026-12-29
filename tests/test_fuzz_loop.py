"""The conservative fuzz loop: seeds, round cadence, paging and logging."""

from __future__ import annotations

from tools import fuzz_loop


def test_copy_seeds_preserves_existing_files(tmp_path) -> None:
    source = tmp_path / "fuzz_seeds"
    target = tmp_path / "build" / "fuzz" / "seeds"
    source.mkdir()
    target.mkdir(parents=True)
    (source / "a.poly").write_text("fn main() -> i64 { 1 }\n", encoding="utf-8")
    (source / "b.poly").write_text("fn main() -> i64 { 2 }\n", encoding="utf-8")
    (target / "keep.poly").write_text("fn main() -> i64 { 9 }\n", encoding="utf-8")
    assert fuzz_loop.copy_seeds(source, target) == 2
    assert (target / "a.poly").exists()
    assert (target / "b.poly").exists()
    assert (target / "keep.poly").exists()


def test_grammarinator_command_has_the_requested_flags(tmp_path) -> None:
    args = fuzz_loop.build_parser().parse_args(
        [
            "--cases",
            "30",
            "--workers",
            "1",
            "--seed-target",
            str(tmp_path / "seeds"),
            "--cache",
            str(tmp_path / "coverage.json"),
            "--artifacts",
            str(tmp_path / "artifacts"),
        ]
    )
    command = fuzz_loop.grammarinator_command(args, workers=1)
    assert "--backend" in command and "grammarinator" in command
    assert "--cases" in command and "30" in command
    assert "--keep-going" in command
    assert "--minimize" in command
    assert "--seed-dir" in command
    assert str(tmp_path / "seeds") in command


def test_loop_runs_every_third_round_replay_and_logs(tmp_path, monkeypatch) -> None:
    log_path = tmp_path / "fuzz_loop_final.txt"
    args = fuzz_loop.build_parser().parse_args(
        [
            "--rounds",
            "4",
            "--cases",
            "30",
            "--workers",
            "1",
            "--sleep",
            "40",
            "--seeds-dir",
            str(tmp_path / "seeds-src"),
            "--seed-target",
            str(tmp_path / "seeds"),
            "--corpus-dir",
            str(tmp_path / "corpus"),
            "--cache",
            str(tmp_path / "coverage.json"),
            "--artifacts",
            str(tmp_path / "artifacts"),
            "--log",
            str(log_path),
        ]
    )
    commands: list[list[str]] = []
    sleeps: list[float] = []

    def fake_logged(command, log_path):
        commands.append([str(part) for part in command])
        fuzz_loop._append(log_path, "$ " + " ".join(str(part) for part in command))
        return 0

    monkeypatch.setattr(fuzz_loop, "_run_logged", fake_logged)
    monkeypatch.setattr(fuzz_loop, "sync_seeds_to_corpus", lambda *_a, **_k: 0)
    monkeypatch.setattr(fuzz_loop.time, "sleep", lambda seconds: sleeps.append(seconds))
    monkeypatch.setattr(fuzz_loop, "pressure", lambda _args: (False, 0.0, 1))

    assert fuzz_loop.run_loop(args) == 0
    grammarinator_runs = [cmd for cmd in commands if "--backend" in cmd]
    clears = [cmd for cmd in commands if "--clear-coverage" in cmd]
    corpus_runs = [cmd for cmd in commands if "--corpus-dir" in cmd]
    missing_runs = [cmd for cmd in commands if "--missing-labels" in cmd]
    assert len(grammarinator_runs) == 4
    assert len(clears) == 1
    # One initial seed evaluation + one full corpus re-evaluation after round 3.
    assert len(corpus_runs) == 2
    assert len(missing_runs) == 4
    assert sleeps == [40.0, 40.0, 40.0]
    assert log_path.exists()
    text = log_path.read_text(encoding="utf-8")
    assert "--clear-coverage" in text
    assert "round 3" in text
    assert "replay" in text


def test_paging_reduces_workers_and_lengthens_sleep(tmp_path, monkeypatch) -> None:
    log_path = tmp_path / "loop.txt"
    args = fuzz_loop.build_parser().parse_args(
        [
            "--rounds",
            "2",
            "--workers",
            "3",
            "--sleep",
            "40",
            "--seeds-dir",
            str(tmp_path / "seeds-src"),
            "--seed-target",
            str(tmp_path / "seeds"),
            "--cache",
            str(tmp_path / "coverage.json"),
            "--artifacts",
            str(tmp_path / "artifacts"),
            "--log",
            str(log_path),
        ]
    )
    commands: list[list[str]] = []
    sleeps: list[float] = []
    monkeypatch.setattr(
        fuzz_loop,
        "_run_logged",
        lambda command, _log: commands.append(list(command)) or 0,
    )
    monkeypatch.setattr(fuzz_loop, "sync_seeds_to_corpus", lambda *_a, **_k: 0)
    monkeypatch.setattr(fuzz_loop.time, "sleep", lambda seconds: sleeps.append(seconds))
    monkeypatch.setattr(fuzz_loop, "pressure", lambda _args: (True, 0.75, 1))

    assert fuzz_loop.run_loop(args) == 0
    grammarinator_runs = [cmd for cmd in commands if "--backend" in cmd]
    assert grammarinator_runs
    assert all("1" in cmd[cmd.index("--workers") + 1] for cmd in grammarinator_runs)
    assert sleeps == [80.0]
    assert "paging" in log_path.read_text(encoding="utf-8")
