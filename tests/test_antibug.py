"""The anti-bug checker must fail on the bugs it claims to catch.

Each test builds a tiny fake repository and asserts one rule fires or stays
quiet. A rule with only a passing case is indistinguishable from a rule that
never runs, so every `auto` rule here is shown failing at least once.
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import pytest

from tools import antibug


def _write(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name, value in {
        "ROOT": tmp_path,
        "RULES": tmp_path / "docs" / "antibug" / "rules.md",
        "ERROR_CODES_DOC": tmp_path / "docs" / "error-codes.md",
        "I18N": tmp_path / "i18n",
        "ALLOWLIST": tmp_path / "tools" / "antibug-allow.json",
    }.items():
        monkeypatch.setattr(antibug, name, value)
    return tmp_path


def _minimal(root: Path) -> None:
    """The smallest tree on which every check can pass."""
    _rule_sheet(root)
    _error_doc(root, ["E001"])
    for name in ["en", "es", "hi", "ja", "ru", "yue", "zh-Hans", "zh-Hant"]:
        _write(root / "i18n" / f"{name}.yaml", 'messages:\n  "E001": a\n')
    _write(
        root / "SECURITY.md",
        "# Security\n\n## Threat model\n\nNo guarantee of anything.\n",
    )
    _write(
        root / "compiler" / "core" / "lexer.py",
        'KEYWORDS: dict[str, str] = {"fn": "FN"}\n',
    )
    _write(
        root / "compiler" / "core" / "parser.py",
        "def check_soft(word):\n    return word\n",
    )
    _write(root / "conftest.py", "CORE_ONLY_MODULES = set()\n")
    _write(root / "tests" / "test_a.py", '"""A."""\n')


IMPLEMENTED = {rule for rule, _ in antibug.rules()}


def _rule_sheet(root: Path, count: int = 100) -> None:
    lines = []
    for n in range(1, count + 1):
        marker = "〔auto〕" if f"AB-{n:03d}" in IMPLEMENTED else "〔review〕"
        lines.append(f"- **AB-{n:03d} rule {n}** {marker}")
    _write(root / "docs" / "antibug" / "rules.md", "\n".join(lines) + "\n")


def _error_doc(root: Path, codes: list[str]) -> None:
    rows = "\n".join(f"| `{code}` | x | y |" for code in codes)
    _write(
        root / "docs" / "error-codes.md", f"| Code | a | b |\n|---|---|---|\n{rows}\n"
    )


def test_rule_sheet_catches_gap_and_count(repo: Path) -> None:
    _rule_sheet(repo)
    assert antibug.check_rule_sheet() == []

    _rule_sheet(repo, count=99)
    findings = antibug.check_rule_sheet()
    assert all(f.rule == "AB-100" for f in findings)
    assert any("99 ids" in f.message for f in findings)


def test_rule_sheet_rejects_a_missing_marker(repo: Path) -> None:
    _rule_sheet(repo)
    path = repo / "docs" / "antibug" / "rules.md"
    path.write_text(
        path.read_text(encoding="utf-8").replace("〔review〕", "", 1), encoding="utf-8"
    )
    findings = antibug.check_rule_sheet()
    assert any("0 markers" in f.message for f in findings)


def test_rule_sheet_rejects_a_cite_with_no_check(repo: Path) -> None:
    _rule_sheet(repo)
    path = repo / "docs" / "antibug" / "rules.md"
    body = path.read_text(encoding="utf-8").replace(
        "- **AB-001 rule 1** 〔review〕", "- **AB-001 rule 1** 〔auto: AB-099〕", 1
    )
    path.write_text(body, encoding="utf-8")
    findings = antibug.check_rule_sheet()
    assert any("AB-099" in f.message and "no such check" in f.message for f in findings)


def test_rule_sheet_rejects_an_uncited_check(repo: Path) -> None:
    _rule_sheet(repo)
    path = repo / "docs" / "antibug" / "rules.md"
    body = path.read_text(encoding="utf-8").replace(
        "- **AB-100 rule 100** 〔auto〕", "- **AB-100 rule 100** 〔review〕", 1
    )
    path.write_text(body, encoding="utf-8")
    findings = antibug.check_rule_sheet()
    assert any("AB-100 is not cited" in f.message for f in findings)


def test_error_table_catches_gap_and_undocumented_code(repo: Path) -> None:
    _error_doc(repo, ["E001", "E002"])
    _write(repo / "compiler" / "unit.py", 'CODE = "E001"\n')
    assert antibug.check_error_table() == []

    _error_doc(repo, ["E001", "E003"])
    assert [f.rule for f in antibug.check_error_table()] == ["AB-067"]

    _error_doc(repo, ["E001"])
    _write(repo / "compiler" / "unit.py", 'CODE = "E009"\n')
    findings = antibug.check_error_table()
    assert [f.rule for f in findings] == ["AB-070"]
    assert "E009" in findings[0].message


def test_error_table_ignores_the_uncoded_sentinel(repo: Path) -> None:
    _error_doc(repo, ["E001"])
    _write(repo / "api" / "why.py", 'CODE = "E000"\n')
    assert antibug.check_error_table() == []


def test_catalogues_catch_missing_key(repo: Path) -> None:
    names = ["en", "es", "hi", "ja", "ru", "yue", "zh-Hans", "zh-Hant"]
    for name in names:
        _write(repo / "i18n" / f"{name}.yaml", 'messages:\n  "E001": a\n')
    assert antibug.check_catalogues() == []

    _write(repo / "i18n" / "ja.yaml", 'messages:\n  "E001": a\n  "E002": b\n')
    findings = antibug.check_catalogues()
    assert [f.rule for f in findings] == ["AB-069"]
    assert "E002" in findings[0].message


def test_print_is_allowed_only_in_entry_points(repo: Path) -> None:
    _write(repo / "compiler" / "cli.py", "def main():\n    print('ok')\n")
    assert antibug.check_no_print(set()) == []

    _write(
        repo / "compiler" / "cli.py",
        "def main():\n    print('ok')\n\n\ndef helper():\n    print('bad')\n",
    )
    findings = antibug.check_no_print(set())
    assert [f.rule for f in findings] == ["AB-051"]
    assert findings[0].line == 6

    assert antibug.check_no_print({("compiler/cli.py", "AB-051")}) == []


def test_broad_except_must_report(repo: Path) -> None:
    _write(
        repo / "backends" / "runner.py",
        """
        def run(fn):
            try:
                return fn()
            except Exception as error:
                raise
        """,
    )
    assert antibug.check_except_handlers(set()) == []

    _write(
        repo / "backends" / "runner.py",
        """
        def run(fn, report):
            try:
                return fn()
            except Exception as error:
                report.skipped["x"] = error
        """,
    )
    assert antibug.check_except_handlers(set()) == []

    _write(
        repo / "backends" / "runner.py",
        """
        def run(fn):
            try:
                return fn()
            except Exception:
                pass
        """,
    )
    findings = antibug.check_except_handlers(set())
    assert [f.rule for f in findings] == ["AB-061"]
    assert "swallows" in findings[0].message


def test_markers_need_an_issue_reference(repo: Path) -> None:
    _write(repo / "compiler" / "unit.py", "# TODO: tidy this up\nx = 1\n")
    findings = antibug.check_markers(set())
    assert [f.rule for f in findings] == ["AB-096"]

    _write(repo / "compiler" / "unit.py", "# TODO(#412): tidy this up\nx = 1\n")
    assert antibug.check_markers(set()) == []


def test_every_test_module_needs_a_docstring(repo: Path) -> None:
    _write(repo / "tests" / "test_ok.py", '"""Covers one thing."""\n')
    assert antibug.check_test_docstrings() == []

    _write(repo / "tests" / "test_bare.py", "def test_x():\n    assert True\n")
    findings = antibug.check_test_docstrings()
    assert [f.rule for f in findings] == ["AB-079"]
    assert findings[0].path == "tests/test_bare.py"


def test_core_only_modules_must_exist(repo: Path) -> None:
    _write(repo / "tests" / "test_a.py", '"""A."""\n')
    _write(repo / "conftest.py", 'CORE_ONLY_MODULES = {"test_a"}\n')
    assert antibug.check_core_modules() == []

    _write(repo / "conftest.py", 'CORE_ONLY_MODULES = {"test_a", "test_missing"}\n')
    findings = antibug.check_core_modules()
    assert [f.rule for f in findings] == ["AB-087"]
    assert "test_missing" in findings[0].message


def test_allowlist_entry_without_reason_is_refused(repo: Path) -> None:
    _write(repo / "tools" / "antibug-allow.json", json.dumps([]))
    assert antibug.load_allowlist() == set()

    _write(
        repo / "tools" / "antibug-allow.json",
        json.dumps([{"path": "compiler/unit.py", "rule": "AB-051", "reason": "demo"}]),
    )
    assert antibug.load_allowlist() == {("compiler/unit.py", "AB-051")}

    _write(
        repo / "tools" / "antibug-allow.json",
        json.dumps([{"path": "compiler/unit.py", "rule": "AB-051", "reason": "  "}]),
    )
    with pytest.raises(SystemExit):
        antibug.load_allowlist()


def test_soft_keyword_cannot_become_a_lexer_keyword(repo: Path) -> None:
    _write(
        repo / "compiler" / "core" / "lexer.py",
        'KEYWORDS: dict[str, str] = {"fn": "FN"}\n',
    )
    _write(
        repo / "compiler" / "core" / "parser.py",
        "def check_soft(word):\n    return word\n",
    )
    assert antibug.check_soft_keywords() == []

    _write(
        repo / "compiler" / "core" / "lexer.py",
        'KEYWORDS: dict[str, str] = {"fn": "FN", "guard": "GUARD"}\n',
    )
    findings = antibug.check_soft_keywords()
    assert [f.rule for f in findings] == ["AB-020"]
    assert "guard" in findings[0].message


def test_soft_keyword_needs_one_reader(repo: Path) -> None:
    _write(repo / "compiler" / "core" / "lexer.py", "KEYWORDS = {}\n")
    _write(repo / "compiler" / "core" / "parser.py", "def parse():\n    return 1\n")
    findings = antibug.check_soft_keywords()
    assert sorted(f.rule for f in findings) == ["AB-020", "AB-020"]


def test_limits_document_must_state_what_is_not_guaranteed(repo: Path) -> None:
    _write(repo / "SECURITY.md", "# Security\n\nNo guarantee here.\n")
    findings = antibug.check_limits_document()
    assert [f.rule for f in findings] == ["AB-050"]
    assert "threat model" in findings[0].message

    _write(
        repo / "SECURITY.md", "# Security\n\n## Threat model\n\nNothing is promised.\n"
    )
    assert [f.rule for f in antibug.check_limits_document()] == ["AB-050"]

    _write(
        repo / "SECURITY.md",
        "# Security\n\n## Threat model\n\nIt is not a guarantee of safety.\n",
    )
    assert antibug.check_limits_document() == []

    (repo / "SECURITY.md").unlink()
    assert [f.rule for f in antibug.check_limits_document()] == ["AB-050"]


def test_skip_without_reason_is_flagged(repo: Path) -> None:
    _write(repo / "tests" / "test_a.py", '"""A."""\n')
    _write(
        repo / "tests" / "test_skip.py",
        '"""A."""\nimport pytest\n\ndef test_x():\n    pytest.skip("needs cargo")\n',
    )
    assert antibug.check_skip_reasons() == []

    _write(
        repo / "tests" / "test_skip.py",
        '"""A."""\nimport pytest\n\ndef test_x():\n    pytest.skip()\n',
    )
    findings = antibug.check_skip_reasons()
    assert [f.rule for f in findings] == ["AB-085"]
    assert findings[0].line == 5

    _write(
        repo / "tests" / "test_skip.py",
        '"""A."""\nimport pytest\n\ndef test_x():\n    pytest.skip("")\n',
    )
    assert [f.rule for f in antibug.check_skip_reasons()] == ["AB-085"]


def test_main_reports_findings_on_stderr(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _minimal(repo)
    _rule_sheet(repo, count=3)
    assert antibug.main([]) == 1
    assert "AB-100" in capsys.readouterr().err

    _rule_sheet(repo)
    assert antibug.main([]) == 0
    assert "rule(s) hold" in capsys.readouterr().out
