"""The persistent worker: what it serves, what it refuses, and what it resets.

Three groups of assertions, because the design has three failure modes:

* **Routing** — a call this module cannot serve must fall through to a real
  spawn untouched, or a test that needs a process boundary silently stops
  testing one.
* **Isolation** — a case must not be able to move the environment, the working
  directory, the module table or the CLI's own module-level mutables into the
  next case. Each one is a separate test because each is a separate leak.
* **Fidelity** — the answer must be the answer a spawn would have given,
  including output a program writes straight to file descriptor 1 (the native
  lane does exactly that; a version of this module that only redirected
  `sys.stdout` lost every line it printed).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import api.cli
from tools import test_workers
from tools.test_workers import (
    ENV_IN_WORKER,
    ENV_REUSE_PARSER,
    WorkerPool,
    _Guard,
    _run_one,
    servable,
)

ROOT = Path(__file__).resolve().parent.parent

_GOOD = "fn main() -> i64 {\n  let a = 2;\n  println(a + 3);\n  a + 3\n}\n"


def _case(tmp_path: Path, source: str, name: str = "main.poly") -> Path:
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------


def test_the_cli_shape_is_served_and_names_its_backend() -> None:
    routing = servable(
        [sys.executable, "-m", "api.cli", "run", "x.poly", "--backend", "c99"],
        {"capture_output": True, "text": True},
    )
    assert routing is not None
    assert routing["backend"] == "c99"
    assert routing["args"] == ["run", "x.poly", "--backend", "c99"]


@pytest.mark.parametrize(
    "argv, kwargs",
    [
        # a different module: not ours to run
        ([sys.executable, "-m", "pytest", "--version"], {"capture_output": True}),
        # stdin makes the case a conversation with a process
        (
            [sys.executable, "-m", "api.cli", "run", "x.poly", "--backend", "python"],
            {"capture_output": True, "input": "1\n"},
        ),
        # a wall-clock timeout is a property of a fresh process
        (
            [sys.executable, "-m", "api.cli", "run", "x.poly", "--backend", "python"],
            {"capture_output": True, "timeout": 5},
        ),
        # a shell is a shell
        (
            [sys.executable, "-m", "api.cli", "run", "x.poly"],
            {"capture_output": True, "shell": True},
        ),
        # binary capture is not the text protocol
        (
            [sys.executable, "-m", "api.cli", "run", "x.poly"],
            {"capture_output": True, "text": False},
        ),
        # explicit pipes are the caller's own plumbing
        (
            [sys.executable, "-m", "api.cli", "run", "x.poly"],
            {"capture_output": True, "stdout": subprocess.PIPE},
        ),
        # "just run it", no capture asked for
        ([sys.executable, "-m", "api.cli", "run", "x.poly"], {}),
        # a different interpreter may not even be this build
        (["/bin/sh", "-m", "api.cli", "run", "x.poly"], {"capture_output": True}),
        # incomplete argv
        ([sys.executable, "-m", "api.cli"], {"capture_output": True}),
    ],
)
def test_argv_shapes_that_must_fall_through(argv, kwargs) -> None:
    assert servable(argv, kwargs) is None


def test_a_worker_serves_a_real_case(tmp_path: Path) -> None:
    pool = WorkerPool(verify_first=0)
    try:
        path = _case(tmp_path, _GOOD)
        result = pool.run(
            backend="python", args=["run", str(path), "--backend", "python"]
        )
        assert result is not None
        assert result.returncode == 0
        assert result.stdout == "5\n5\n"
        assert result.stderr == ""
    finally:
        pool.close()


def test_one_process_serves_many_cases(tmp_path: Path) -> None:
    pool = WorkerPool(verify_first=0)
    try:
        path = _case(tmp_path, _GOOD)
        for _ in range(3):
            result = pool.run(
                backend="python", args=["run", str(path), "--backend", "python"]
            )
            assert result is not None and result.returncode == 0
        assert pool.stats.spawned == 1
        assert pool.stats.served == 3
        assert pool.stats.reuse == 2
    finally:
        pool.close()


def test_a_verified_mismatch_retires_the_worker(tmp_path: Path, monkeypatch) -> None:
    """A disagreement costs a slow session, never a wrong answer."""
    pool = WorkerPool(verify_first=1)
    monkeypatch.setattr(
        test_workers,
        "_spawn_reference",
        lambda **_: {"returncode": 0, "stdout": "different\n", "stderr": ""},
    )
    try:
        path = _case(tmp_path, _GOOD)
        first = pool.run(backend="python", args=["run", str(path), "--backend", "python"])
        assert first is None, "the spawn's answer wins"
        assert pool.stats.mismatches == 1
        assert pool.stats.retired == 1
        second = pool.run(backend="python", args=["run", str(path), "--backend", "python"])
        assert second is None, "the retired backend stays on the old path"
    finally:
        pool.close()


# ---------------------------------------------------------------------------
# Isolation
# ---------------------------------------------------------------------------


def _serve_one(request: dict, fake_main) -> dict:
    guard = _Guard()
    try:
        return _run_one(guard, {"id": 1, **request}, fake_main)
    finally:
        guard.restore()


def test_the_environment_does_not_leak_between_cases() -> None:
    os.environ.pop("POLY_TEST_LEAK", None)

    def leaking(argv):
        os.environ["POLY_TEST_LEAK"] = "yes"
        return 0

    _serve_one({"args": []}, leaking)
    assert "POLY_TEST_LEAK" not in os.environ


def test_the_working_directory_does_not_leak(tmp_path: Path) -> None:
    original = os.getcwd()

    def wandering(argv):
        os.chdir(tmp_path)
        return 0

    _serve_one({"args": []}, wandering)
    assert os.getcwd() == original


def test_the_diagnostic_language_does_not_leak() -> None:
    before = api.cli._DIAG_LANG

    def switching(argv):
        api.cli._DIAG_LANG = "zh-Hans"
        return 0

    _serve_one({"args": []}, switching)
    assert api.cli._DIAG_LANG == before


def test_a_module_imported_by_a_case_is_dropped(tmp_path: Path, monkeypatch) -> None:
    """Generated code and lazy imports must not outlive the case that made them."""
    module = tmp_path / "poly_generated_probe.py"
    module.write_text("VALUE = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    sys.modules.pop("poly_generated_probe", None)

    def importing(argv):
        __import__("poly_generated_probe")
        return 0

    _serve_one({"args": []}, importing)
    assert "poly_generated_probe" not in sys.modules


def test_argv_and_path_do_not_leak() -> None:
    argv, path = list(sys.argv), list(sys.path)

    def meddling(argv_):
        sys.argv.append("--leak")
        sys.path.append("/tmp/leak")
        return 0

    _serve_one({"args": []}, meddling)
    assert sys.argv == argv
    assert sys.path == path


def test_an_env_overlay_applies_to_the_case_only() -> None:
    seen: list[str] = []

    def reading(argv):
        seen.append(os.environ.get("POLY_OVERLAY", "absent"))
        return 0

    _serve_one({"args": [], "env": {"POLY_OVERLAY": "1"}}, reading)
    _serve_one({"args": []}, reading)
    assert seen == ["1", "absent"]


# ---------------------------------------------------------------------------
# Fidelity
# ---------------------------------------------------------------------------


def test_output_written_to_descriptor_one_is_captured() -> None:
    """The native lane prints through fd 1, not `sys.stdout`."""

    def raw(argv):
        os.write(1, b"from rust\n")
        return 0

    result = _serve_one({"args": []}, raw)
    assert result["stdout"] == "from rust\n"


def test_a_failure_is_reported_not_swallowed() -> None:
    def exploding(argv):
        raise RuntimeError("boom")

    result = _serve_one({"args": []}, exploding)
    assert result["ok"] is False
    assert "boom" in result["error"]
    assert result["returncode"] == -1


def test_the_shim_returns_a_completed_process(tmp_path: Path) -> None:
    original = subprocess.run
    test_workers.install()
    try:
        path = _case(tmp_path, _GOOD)
        completed = subprocess.run(
            [sys.executable, "-m", "api.cli", "run", str(path), "--backend", "python"],
            capture_output=True,
            text=True,
            cwd=str(ROOT),
            check=False,
        )
        assert isinstance(completed, subprocess.CompletedProcess)
        assert completed.returncode == 0
        assert completed.stdout == "5\n5\n"
    finally:
        test_workers.uninstall()
    assert subprocess.run is original, "uninstall must put the real one back"


def test_the_shim_raises_where_run_would_raise(tmp_path: Path) -> None:
    test_workers.install()
    try:
        path = _case(tmp_path, 'fn main() -> i64 {\n  let x: i64 = "s";\n  x\n}\n')
        with pytest.raises(subprocess.CalledProcessError):
            subprocess.run(
                [sys.executable, "-m", "api.cli", "run", str(path), "--backend", "python"],
                capture_output=True,
                text=True,
                cwd=str(ROOT),
                check=True,
            )
    finally:
        test_workers.uninstall()


# ---------------------------------------------------------------------------
# Parser reuse (the reason a worker is worth having)
# ---------------------------------------------------------------------------


def test_the_parser_is_built_once_when_reuse_is_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _case(tmp_path, _GOOD)
    monkeypatch.setenv(ENV_REUSE_PARSER, "1")
    before = api.cli.parser_build_count()
    for _ in range(3):
        assert api.cli.main(["run", str(path), "--backend", "python"]) == 0
    assert api.cli.parser_build_count() - before == 1


def test_without_reuse_the_parser_is_rebuilt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default stays exactly what it was before the flag existed."""
    path = _case(tmp_path, _GOOD)
    monkeypatch.delenv(ENV_REUSE_PARSER, raising=False)
    before = api.cli.parser_build_count()
    for _ in range(2):
        assert api.cli.main(["run", str(path), "--backend", "python"]) == 0
    assert api.cli.parser_build_count() - before == 2


def test_reuse_and_rebuild_agree_on_what_the_cli_prints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _case(tmp_path, _GOOD)
    monkeypatch.delenv(ENV_REUSE_PARSER, raising=False)
    fresh_help = _capture(["run", "--help"])
    fresh_error = _capture(["run", str(tmp_path / "missing.poly")])
    monkeypatch.setenv(ENV_REUSE_PARSER, "1")
    reused_help = _capture(["run", "--help"])
    reused_error = _capture(["run", str(tmp_path / "missing.poly")])
    assert reused_help == fresh_help
    assert reused_error == fresh_error


def _capture(argv: list[str]) -> tuple[int, str, str]:
    import contextlib
    import io

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = api.cli.main(argv)
        except SystemExit as exit_request:
            code = exit_request.code if isinstance(exit_request.code, int) else 1
    return int(code), out.getvalue(), err.getvalue()


def test_the_worker_marks_its_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """The shim must not fire inside a worker, or a case would call itself."""
    monkeypatch.setenv(ENV_IN_WORKER, "1")
    routing = servable(
        [sys.executable, "-m", "api.cli", "run", "x.poly", "--backend", "python"],
        {"capture_output": True, "text": True},
    )
    assert routing is None


def test_metrics_files_are_summed_across_processes(tmp_path: Path) -> None:
    """Under xdist the work happens in the workers, so the totals must come
    from their files, not from the controller's own counters."""
    import json

    for index, served in enumerate((10, 15)):
        payload = {
            "pid": 1000 + index,
            "role": f"gw{index}",
            "workers": {"requests": served + 2, "served": served, "spawned": 1},
        }
        (tmp_path / f"metrics-{1000 + index}.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )
    totals = test_workers.collect_metrics(tmp_path)
    assert totals["served"] == 25
    assert totals["requests"] == 29
    assert totals["spawned"] == 2
    assert totals["reuse"] == 23
    assert totals["processes"] == 2
