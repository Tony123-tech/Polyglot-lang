"""The Homebrew formula stays pinned to the version the repository ships."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tools.update_homebrew import (
    current,
    main,
    project_version,
    release_url,
    rewrite,
)

FORMULA = """class Polyglot < Formula
  url "https://example.invalid/v0.4.0.tar.gz"
  sha256 "aaaa"
  version "0.4.0"
end
"""


def test_the_project_version_comes_from_pyproject() -> None:
    text = Path("pyproject.toml").read_text()
    assert project_version(text)
    assert project_version('[project]\nversion = "9.9.9"\n') == "9.9.9"


def test_the_release_url_is_the_tag_tarball() -> None:
    assert release_url("1.2.3").endswith("/refs/tags/v1.2.3.tar.gz")


def test_rewriting_moves_all_three_facts_together() -> None:
    updated = rewrite(FORMULA, release_url("1.2.3"), "bbbb", "1.2.3")
    url, sha, version = current(updated)
    assert url == release_url("1.2.3")
    assert (sha, version) == ("bbbb", "1.2.3")
    assert current(FORMULA)[2] == "0.4.0"


def test_rewriting_is_idempotent() -> None:
    once = rewrite(FORMULA, release_url("1.2.3"), "bbbb", "1.2.3")
    assert rewrite(once, release_url("1.2.3"), "bbbb", "1.2.3") == once


def test_a_stale_formula_is_reported_without_being_written(tmp_path: Path) -> None:
    target = tmp_path / "polyglot.rb"
    target.write_text(FORMULA)
    code = main(
        ["--formula", str(target), "--version", "1.2.3", "--sha256", "bbbb", "--check"]
    )
    assert code == 1
    assert target.read_text() == FORMULA


def test_a_current_formula_passes_the_check(tmp_path: Path) -> None:
    target = tmp_path / "polyglot.rb"
    target.write_text(FORMULA)
    assert main(["--formula", str(target), "--sha256", "cccc"]) == 0
    assert main(["--formula", str(target), "--check"]) == 0


def test_a_missing_formula_is_an_error_not_a_crash(tmp_path: Path) -> None:
    assert main(["--formula", str(tmp_path / "absent.rb")]) == 2


def test_the_cli_runs_as_a_script() -> None:
    result = subprocess.run(
        [sys.executable, "tools/update_homebrew.py", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "--check" in result.stdout
