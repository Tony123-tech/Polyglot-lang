"""DX batch 1: `polyglot explain` shows a wrong and a fixed example."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from api.cli import _ERROR_EXPLAINERS

ROOT = Path(__file__).resolve().parent.parent


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    pythonpath = str(ROOT)
    if env.get("PYTHONPATH"):
        pythonpath = pythonpath + os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = pythonpath
    env.pop("POLYGLOT_LANG", None)
    return subprocess.run(
        [sys.executable, "-m", "api.cli", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _check_source(source: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "t.poly"
        path.write_text(source, encoding="utf-8")
        return _run("check", str(path), "--lang", "en")


def test_every_public_code_has_a_wrong_and_a_fixed_example():
    for code in [f"E{index:03d}" for index in range(1, 10)]:
        entry = _ERROR_EXPLAINERS[code]
        assert entry["wrong"].strip(), code
        assert entry["fixed"].strip(), code
        assert entry["wrong"] != entry["fixed"], code
        assert entry["title"] and entry["meaning"] and entry["tip"], code


def test_explain_names_both_halves_and_never_says_right():
    for code in [f"E{index:03d}" for index in range(1, 10)]:
        result = _run("explain", code, "--lang", "en")
        assert result.returncode == 0
        assert "  Wrong:" in result.stdout, code
        assert "  Fixed:" in result.stdout, code
        assert "Right:" not in result.stdout, code


def test_e009_example_is_the_error_it_describes():
    entry = _ERROR_EXPLAINERS["E009"]
    wrong = _check_source(entry["wrong"] + "\n")
    assert wrong.returncode == 1
    assert "error[E009]" in wrong.stderr
    assert "used after move" in wrong.stderr
    fixed = _check_source(entry["fixed"] + "\n")
    assert fixed.returncode == 0, fixed.stderr


def test_e001_example_is_the_error_it_describes():
    entry = _ERROR_EXPLAINERS["E001"]
    program = (
        "fn f(xs: Vec<i64>) -> i64 {\n    "
        + entry["wrong"]
        + "\n}\nfn main() -> i64 { 0 }\n"
    )
    wrong = _check_source(program)
    assert "error[E001]" in wrong.stderr
    fixed = (
        "fn f(xs: Vec<i64>) -> i64 {\n    "
        + entry["fixed"]
        + "\n}\nfn main() -> i64 { 0 }\n"
    )
    assert _check_source(fixed).returncode == 0


def test_e002_example_is_the_error_it_describes():
    entry = _ERROR_EXPLAINERS["E002"]
    wrong = _check_source("#[terminates]\n" + entry["wrong"] + "\n")
    assert "error[E002]" in wrong.stderr
    fixed = _check_source("#[terminates]\n" + entry["fixed"] + "\n")
    assert fixed.returncode == 0, fixed.stderr


def test_unknown_code_is_refused_and_lists_known_codes():
    result = _run("explain", "E999")
    assert result.returncode == 1
    assert "unknown code" in result.stderr
    assert "E009" in result.stderr
