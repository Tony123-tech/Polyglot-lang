"""The core-to-experiment import rule, and its seam list.

`docs/architecture-boundaries.md` ends by asking for one thing: a lint that
fails when `compiler/core/*` imports a peripheral module. These tests make the
lint's failure modes explicit, because a rule that only ever says "pass" is
indistinguishable from a rule that stopped running.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools import boundaries


def _tree(root: Path, files: dict[str, str]) -> Path:
    """Write *files* under *root*, creating parents, and return *root*."""
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_scan_reports_only_peripheral_imports():
    assert boundaries._peripheral("runtime.concurrency.rollout")
    assert boundaries._peripheral("runtime.hotpatch")
    assert boundaries._peripheral("zig")
    assert not boundaries._peripheral("runtime.diagnostics")
    assert not boundaries._peripheral("runtime.feature_gates")
    assert not boundaries._peripheral("runtime")
    assert not boundaries._peripheral("backends.python")


def test_a_core_module_importing_an_experiment_fails_the_gate(tmp_path, capsys):
    root = _tree(
        tmp_path,
        {
            "compiler/deep/mod.py": "from runtime.hotpatch import State\n",
            "backends/lane.py": "import zig.backend\n",
            "compiler/innocent.py": "from runtime.diagnostics import PillarError\n",
        },
    )
    assert (
        boundaries.main(["--root", str(root), "--allow", str(tmp_path / "none.json")])
        == 1
    )
    err = capsys.readouterr().err
    assert "compiler/deep/mod.py -> runtime.hotpatch crosses the line" in err
    assert "backends/lane.py -> zig.backend crosses the line" in err
    assert "runtime.diagnostics" not in err


def test_a_seam_with_a_reason_allows_exactly_that_import(tmp_path, capsys):
    root = _tree(tmp_path, {"compiler/mod.py": "from security.sandbox import meter\n"})
    seams = tmp_path / "seams.json"
    seams.write_text(
        json.dumps(
            [
                {
                    "module": "compiler/mod.py",
                    "imported": "security.sandbox",
                    "reason": "the analysis needs the sandbox's one bound",
                }
            ]
        ),
        encoding="utf-8",
    )
    assert boundaries.main(["--root", str(root), "--allow", str(seams)]) == 0
    assert "1 seam(s)" in capsys.readouterr().out


def test_a_seam_without_a_reason_is_a_problem(tmp_path, capsys):
    root = _tree(tmp_path, {"compiler/mod.py": "from zig.rollout import rows\n"})
    seams = tmp_path / "seams.json"
    seams.write_text(
        json.dumps([{"module": "compiler/mod.py", "imported": "zig.rollout"}]),
        encoding="utf-8",
    )
    assert boundaries.main(["--root", str(root), "--allow", str(seams)]) == 1
    err = capsys.readouterr().err
    assert "has no reason" in err
    assert "crosses the line" in err


def test_a_seam_no_import_needs_is_reported(tmp_path, capsys):
    """Otherwise the list grows into a blanket permission nobody re-reads."""
    root = _tree(tmp_path, {"compiler/mod.py": "from runtime.diagnostics import E\n"})
    seams = tmp_path / "seams.json"
    seams.write_text(
        json.dumps(
            [
                {
                    "module": "compiler/mod.py",
                    "imported": "zig.rollout",
                    "reason": "a fix that no longer imports it",
                }
            ]
        ),
        encoding="utf-8",
    )
    assert boundaries.main(["--root", str(root), "--allow", str(seams)]) == 1
    assert "matches no import any more" in capsys.readouterr().err


def test_relative_imports_and_stdlib_names_are_not_edges(tmp_path):
    root = _tree(
        tmp_path,
        {
            "compiler/mod.py": (
                "import json\nimport os.path\nfrom .sibling import thing\nfrom .. import other\n"
            )
        },
    )
    assert boundaries.scan(root) == []


def test_the_repository_itself_crosses_no_line():
    edges = boundaries.scan(boundaries.ROOT)
    seams, problems = boundaries.load_seams(boundaries.SEAMS)
    unseamed, stale = boundaries.audit(edges, seams)
    assert problems == []
    assert unseamed == []
    assert stale == []


def test_an_unreadable_module_aborts_instead_of_guessing(tmp_path, capsys):
    root = _tree(tmp_path, {"compiler/broken.py": "def (\n"})
    with pytest.raises(SystemExit) as caught:
        boundaries.main(["--root", str(root), "--allow", str(tmp_path / "none.json")])
    assert "cannot parse compiler/broken.py" in str(caught.value)
