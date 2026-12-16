"""Tests for the conservative auto-fix bot."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from tools.bugfix_bot import (
    Finding,
    Risk,
    classify,
    fix_file,
    load_report,
)


def _finding(
    path: Path,
    line: int,
    symbol: str,
    message_id: str,
    obj: str = "",
) -> Finding:
    return Finding(
        message_id=message_id,
        symbol=symbol,
        message=f"test {symbol}",
        path=path,
        line=line,
        column=0,
        end_line=line,
        end_column=0,
        obj=obj,
        risk=classify(symbol, message_id),
    )


def _source(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "sample.py"
    path.write_text(text, encoding="utf-8")
    return path


def test_risk_classification():
    assert classify("unused-import", "W0611") == Risk.SAFE
    assert classify("unused-variable", "W0612") == Risk.SAFE
    assert classify("unnecessary-pass", "W0107") == Risk.SAFE
    assert classify("no-member", "E1101") == Risk.HIGH
    assert classify("undefined-variable", "E0602") == Risk.HIGH
    assert classify("unused-argument", "W0613") == Risk.MEDIUM


def test_remove_stdlib_imports(tmp_path):
    path = _source(
        tmp_path,
        "import json\nimport os\nfrom typing import Any\nVALUE = 1\n",
    )
    findings = [
        _finding(path, 1, "unused-import", "W0611", "json"),
        _finding(path, 2, "unused-import", "W0611", "os"),
        _finding(path, 3, "unused-import", "W0611", "Any"),
    ]
    result = fix_file(path, findings, tmp_path)
    assert len(result.applied) == 3
    text = result.changed[path]
    assert "import json" not in text
    assert "import os" not in text
    assert "typing" not in text
    assert text == "VALUE = 1\n"
    ast.parse(text)


def test_relative_import_and_init_are_left_alone(tmp_path):
    path = _source(tmp_path, "from .thing import value\n")
    result = fix_file(
        path,
        [_finding(path, 1, "unused-import", "W0611", "value")],
        tmp_path,
    )
    assert not result.changed
    assert result.skipped[0].reason == "fix not safe for this source shape"

    init = tmp_path / "__init__.py"
    init.write_text("from typing import Any\n", encoding="utf-8")
    result = fix_file(
        init,
        [_finding(init, 1, "unused-import", "W0611", "Any")],
        tmp_path,
    )
    assert not result.changed


def test_rename_unused_local_but_not_global(tmp_path):
    path = _source(
        tmp_path,
        "def f():\n    value = 1\n    return 2\n",
    )
    result = fix_file(
        path,
        [_finding(path, 2, "unused-variable", "W0612", "value")],
        tmp_path,
    )
    assert "    _ = 1" in result.changed[path]
    ast.parse(result.changed[path])

    global_path = _source(
        tmp_path,
        "def f():\n    global state\n    state = 1\n    return 2\n",
    )
    result = fix_file(
        global_path,
        [_finding(global_path, 3, "unused-variable", "W0612", "state")],
        tmp_path,
    )
    assert not result.changed


def test_remove_redundant_pass(tmp_path):
    path = _source(
        tmp_path,
        "def f():\n    value = 1\n    pass\n    return value\n",
    )
    result = fix_file(
        path,
        [_finding(path, 3, "unnecessary-pass", "W0107")],
        tmp_path,
    )
    assert result.changed[path] == ("def f():\n    value = 1\n    return value\n")
    ast.parse(result.changed[path])


def test_remove_unreachable_statements(tmp_path):
    path = _source(
        tmp_path,
        "def f():\n    return 1\n    value = 2\n    return value\n",
    )
    result = fix_file(
        path,
        [_finding(path, 3, "unreachable", "W0101")],
        tmp_path,
    )
    assert result.changed[path] == "def f():\n    return 1\n"
    ast.parse(result.changed[path])


def test_overlapping_edits_are_dropped(tmp_path):
    path = _source(
        tmp_path,
        "def f():\n    return 1\n    value = 2\n",
    )
    findings = [
        _finding(path, 3, "unreachable", "W0101"),
        _finding(path, 3, "unused-variable", "W0612", "value"),
    ]
    result = fix_file(path, findings, tmp_path)
    assert len(result.applied) == 1
    assert any("overlaps" in item.reason for item in result.skipped)
    ast.parse(result.changed[path])


def test_load_report_keeps_relative_paths(tmp_path):
    path = _source(tmp_path, "import json\n")
    report = tmp_path / "report.json"
    report.write_text(
        json.dumps(
            [
                {
                    "type": "warning",
                    "symbol": "unused-import",
                    "message-id": "W0611",
                    "message": "Unused import json",
                    "path": str(path),
                    "line": 1,
                    "column": 0,
                    "endLine": 1,
                    "endColumn": 20,
                    "obj": "json",
                }
            ]
        ),
        encoding="utf-8",
    )
    findings = load_report(report, tmp_path)
    assert len(findings) == 1
    assert findings[0].path == path
    assert findings[0].risk == Risk.SAFE
