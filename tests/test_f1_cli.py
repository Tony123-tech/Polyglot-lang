"""F1: CLI, packaging delivery, and examples."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from zig.features import is_zig_only_source

ROOT = Path(__file__).resolve().parent.parent


class _CLIResult:
    """Stand-in for ``subprocess.CompletedProcess`` from an in-process call."""

    def __init__(self, returncode: int, stdout: str, stderr: str) -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _run_cli(*args: str, cwd: Path | None = None) -> _CLIResult:
    """Invoke the CLI in this process.

    A fresh interpreter per assertion used to dominate this module's runtime:
    every call paid import cost for the lexer, the parser and both backends,
    and the suite spawns several hundred of them. `main()` is already an
    ordinary function that returns an int, so the only thing the subprocess
    added was isolation. `POLYGLOT_CLI_SUBPROCESS=1` restores that isolation
    when a real process boundary is what is under test (and
    `test_cli_subprocess_boundary_still_works` keeps one such call in the
    suite so the entry point cannot rot unnoticed).
    """
    if os.environ.get("POLYGLOT_CLI_SUBPROCESS"):
        return _run_cli_subprocess(*args, cwd=cwd)

    from api.cli import main

    previous = os.getcwd()
    if cwd is not None:
        os.chdir(str(cwd))
    buffer_out, buffer_err = io.StringIO(), io.StringIO()
    try:
        with (
            contextlib.redirect_stdout(buffer_out),
            contextlib.redirect_stderr(buffer_err),
        ):
            try:
                code = main(list(args))
            except SystemExit as exit_request:
                code = exit_request.code if isinstance(exit_request.code, int) else 1
    finally:
        os.chdir(previous)
    return _CLIResult(int(code), buffer_out.getvalue(), buffer_err.getvalue())


def _run_cli_subprocess(*args: str, cwd: Path | None = None) -> _CLIResult:
    env = os.environ.copy()
    pythonpath = str(ROOT)
    if env.get("PYTHONPATH"):
        pythonpath = pythonpath + os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = pythonpath
    env.pop("POLYGLOT_CLI_SUBPROCESS", None)
    completed = subprocess.run(
        [sys.executable, "-m", "api.cli", *args],
        cwd=str(cwd or ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return _CLIResult(completed.returncode, completed.stdout, completed.stderr)


def _cli_main(argv: list[str]) -> int:
    from api.cli import main

    return main(argv)


def test_run_hello_exits_zero_and_prints_five():
    result = _run_cli("run", "examples/hello.poly")
    assert result.returncode == 0
    assert result.stdout.strip() == "5"
    assert result.stderr == ""


def test_run_type_error_exits_one_and_prints_five_line_error(tmp_path: Path):
    source = tmp_path / "bad.poly"
    source.write_text(
        "fn main() -> i64 {\n    let x: i64 = 1 as usize;\n    x\n}\n",
        encoding="utf-8",
    )
    result = _run_cli("run", str(source))
    assert result.returncode == 1
    lines = [line for line in result.stderr.strip().splitlines() if line.strip()]
    assert len(lines) >= 5
    assert lines[0].startswith("error")


def test_check_terminates_example_exits_zero():
    result = _run_cli("check", "examples/terminates.poly")
    assert result.returncode == 0
    assert result.stderr == ""


def test_error_format_json_includes_fix_hint(tmp_path: Path):
    source = "fn main() -> i64 {\n    let x: i64 = 1 as usize;\n    x\n}\n"
    path = tmp_path / "bad.poly"
    path.write_text(source, encoding="utf-8")

    result = _run_cli("check", str(path), "--error-format=json")
    assert result.returncode == 1
    payload = json.loads(result.stderr)

    assert payload["code"] == "E001"
    fix = payload["fix"]
    assert "as i64" in fix["message"]
    assert fix["edits"] == [
        {
            "range": {
                "start": {"line": 1, "character": 27},
                "end": {"line": 1, "character": 27},
            },
            "newText": " as i64",
        }
    ]


def test_cli_json_fix_matches_lsp_fix(tmp_path: Path):
    from api.lsp import _validate_document

    source = "fn main() -> i64 {\n    let x: i64 = 1 as usize;\n    x\n}\n"
    path = tmp_path / "bad.poly"
    path.write_text(source, encoding="utf-8")

    result = _run_cli("check", str(path), "--error-format=json")
    payload = json.loads(result.stderr)
    lsp_diagnostic = _validate_document(source, "file:///bad.poly")[0]

    assert payload["fix"] == lsp_diagnostic["fix"]


def test_five_line_text_block_is_unchanged(tmp_path: Path):
    source = "fn main() -> i64 {\n    let x: i64 = 1 as usize;\n    x\n}\n"
    path = tmp_path / "bad.poly"
    path.write_text(source, encoding="utf-8")

    result = _run_cli("check", str(path))
    assert result.returncode == 1
    start = source.index("1 as usize")
    expected = (
        "error[E001]: type mismatch at line 2, column 5\n"
        "  found:    usize\n"
        "  expected: i64\n"
        "  help: write `as i64` here\n"
        "  note: `as` may wrap or truncate the value; check the range first\n"
        f"  at: line 2, column 5 (span {start}..{start + len('1 as usize')})\n"
    )
    # The five lines are pinned byte-for-byte; anything after them is the
    # source frame, which is an addition and never a rewrite of the block.
    assert result.stderr.startswith(expected)
    tail = result.stderr[len(expected) :].strip().splitlines()
    assert tail and tail[0].strip() == "|"


def test_check_non_terminating_reports_error(tmp_path: Path):
    source = tmp_path / "nonterm.poly"
    source.write_text(
        "#[terminates]\nfn f(n: i64) -> i64 { f(n) }\n",
        encoding="utf-8",
    )
    result = _run_cli("check", str(source))
    assert result.returncode == 1
    assert "cannot prove termination" in result.stderr
    lines = [line for line in result.stderr.strip().splitlines() if line.strip()]
    assert len(lines) >= 5


@pytest.mark.skipif(shutil.which("cargo") is None, reason="cargo is unavailable")
def test_build_hello_produces_extension(tmp_path: Path):
    out_dir = tmp_path / "out"
    result = _run_cli(
        "build",
        "examples/hello.poly",
        "--backend",
        "native",
        "--out-dir",
        str(out_dir),
    )
    assert result.returncode == 0
    artifact = Path(result.stdout.strip())
    assert artifact.exists()
    assert artifact.suffix in {".so", ".dylib", ".pyd"}
    assert artifact.parent == out_dir


def test_examples_directory_runnable_files():
    examples = sorted(
        path
        for path in (ROOT / "examples").glob("*.poly")
        if not is_zig_only_source(path.read_text(encoding="utf-8"))
    )
    names = {path.name for path in examples}
    # Starter examples and the task-oriented ones must stay runnable.
    required = {
        "hello.poly",
        "fib.poly",
        "vec_ops.poly",
        "option_result.poly",
        "string_ops.poly",
        "hashmap.poly",
        "terminates.poly",
        "csv_sum.poly",
        "word_count.poly",
        "cli_report.poly",
    }
    assert required <= names, f"missing examples: {sorted(required - names)}"
    # Every example must be discoverable from examples/README.md.
    readme = (ROOT / "examples" / "README.md").read_text(encoding="utf-8")
    for name in names:
        assert name in readme, f"{name} is not listed in examples/README.md"
    for path in examples:
        result = _run_cli("check", str(path.relative_to(ROOT)))
        assert result.returncode == 0, f"check failed for {path.name}: {result.stderr}"
        result = _run_cli("run", str(path.relative_to(ROOT)))
        assert result.returncode == 0, f"run failed for {path.name}: {result.stderr}"


def test_cli_entry_point_via_main_import(capsys):
    code = _cli_main(["run", "examples/hello.poly"])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.strip() == "5"
    assert captured.err == ""


def _console_script() -> Path | None:
    """Locate the installed `polyglot` script without relying on PATH.

    `pip install -e .` writes the script into the running interpreter's scripts
    directory, which is only on PATH if the virtualenv happens to be activated.
    Resolving it from `sysconfig` keeps this test deterministic: the same install
    either has the script or does not, whether or not a shell sourced
    `.venv/bin/activate`. PATH is still consulted as a fallback for setups that
    put it somewhere unusual.
    """
    scripts = sysconfig.get_path("scripts")
    if scripts:
        candidate = Path(scripts) / "polyglot"
        if candidate.exists():
            return candidate
    found = shutil.which("polyglot")
    return Path(found) if found else None


def test_console_script_entry_point():
    """Verify the console script is registered and callable."""
    polyglot = _console_script()
    if polyglot is None:
        pytest.skip("polyglot console script not installed")
    result = subprocess.run(
        [str(polyglot), "run", "examples/hello.poly"],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout.strip() == "5"


@pytest.mark.skipif(shutil.which("cargo") is None, reason="cargo is unavailable")
@pytest.mark.slow
def test_built_extension_loads_and_runs(tmp_path):
    result = _run_cli("build", "examples/hello.poly", "--out-dir", str(tmp_path))
    assert result.returncode == 0
    # Find the .so/.dylib
    libs = list(tmp_path.glob("*.so")) + list(tmp_path.glob("*.dylib"))
    assert libs, "no extension produced"
    # Load it and call add
    from importlib.machinery import ExtensionFileLoader
    from importlib.util import module_from_spec, spec_from_loader

    loader = ExtensionFileLoader("hello", str(libs[0]))
    spec = spec_from_loader("hello", loader)
    assert spec is not None
    mod = module_from_spec(spec)
    loader.exec_module(mod)
    assert mod.add(2, 3) == 5


@pytest.mark.skipif(shutil.which("cargo") is None, reason="cargo is unavailable")
@pytest.mark.slow
def test_build_output_importable_by_stem(tmp_path: Path):
    result = _run_cli("build", "examples/hello.poly", "--out-dir", str(tmp_path))
    assert result.returncode == 0

    artifacts = (
        list(tmp_path.glob("*.so"))
        + list(tmp_path.glob("*.dylib"))
        + list(tmp_path.glob("*.pyd"))
    )
    assert artifacts, "no extension produced"
    artifact = artifacts[0]
    assert artifact.stem == "hello"

    from importlib.machinery import ExtensionFileLoader
    from importlib.util import module_from_spec, spec_from_loader

    loader = ExtensionFileLoader("hello", str(artifact))
    spec = spec_from_loader("hello", loader)
    assert spec is not None
    mod = module_from_spec(spec)
    loader.exec_module(mod)
    assert mod.add(2, 3) == 5


def test_cli_subprocess_boundary_still_works():
    """One real process boundary stays in the suite.

    Every other test in this module calls `main()` directly, which is cheap but
    skips `__main__`, argument propagation and the exit-code path a user actually
    hits. This is the canary for that surface.
    """
    result = _run_cli_subprocess("run", "examples/hello.poly")
    assert result.returncode == 0
    assert result.stdout.strip() == "5"


@pytest.fixture(autouse=True)
def _english_diagnostics(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the English diagnostic block these tests assert (SPEC 8.23)."""
    monkeypatch.setenv("POLYGLOT_LANG", "en")
