"""The comment audit prunes its walk instead of filtering after `rglob`."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import audit_comments


def test_skipped_directories_are_never_descended(tmp_path: Path) -> None:
    source = tmp_path / "api"
    source.mkdir()
    (source / "main.py").write_text("# ok\n", encoding="utf-8")
    for name in ("build", ".venv", ".git", "__pycache__"):
        hidden = tmp_path / name
        hidden.mkdir()
        (hidden / "noise.py").write_text("# should never be read\n", encoding="utf-8")
    seen = {
        path.relative_to(tmp_path).as_posix() for path in audit_comments.walk(tmp_path)
    }
    assert seen == {"api/main.py"}


def test_every_declared_skip_directory_is_pruned(tmp_path: Path) -> None:
    for name in sorted(audit_comments.SKIP_DIRS):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "x.py").write_text("# x\n", encoding="utf-8")
    assert list(audit_comments.walk(tmp_path)) == []
