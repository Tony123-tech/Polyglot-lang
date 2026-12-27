"""DX batch 4: cheatsheet, example comments, docs server, upgrade, editor skeleton."""

from __future__ import annotations

import io
import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from api.docs_server import index_lines, make_server
from api.upgrade import current_version, install_command, latest_version, report

ROOT = Path(__file__).resolve().parent.parent
CHEATSHEET = ROOT / "docs" / "cheatsheet.md"
EDITOR = ROOT / "editors" / "vscode"

BLOCK = re.compile(r"```polyglot\n(.*?)```", re.DOTALL)


def _run_cli(*args: str, cwd: Path | None = None):
    from tests.test_f1_cli import _run_cli as helper  # same env handling

    return helper(*args, cwd=cwd)


# -- cheatsheet -----------------------------------------------------------


def test_cheatsheet_is_linked_from_the_readme():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "docs/cheatsheet.md" in readme


def test_every_cheatsheet_block_runs_or_says_what_it_needs(tmp_path: Path):
    blocks = BLOCK.findall(CHEATSHEET.read_text(encoding="utf-8"))
    assert len(blocks) >= 10
    ran = 0
    for block in blocks:
        if "needs " in block:
            continue
        file = tmp_path / "block.poly"
        file.write_text(block, encoding="utf-8")
        result = _run_cli("run", str(file))
        assert result.returncode == 0, f"block failed:\n{block}\n{result.stderr}"
        assert result.stdout.strip() != "" or "println" in block
        ran += 1
    assert ran >= 10


def test_cheatsheet_documents_every_error_code():
    text = CHEATSHEET.read_text(encoding="utf-8")
    for code in [f"E00{n}" for n in range(1, 10)]:
        assert code in text


# -- examples -------------------------------------------------------------


def test_every_example_explains_itself_in_comments():
    for path in sorted((ROOT / "examples").glob("*.poly")):
        text = path.read_text(encoding="utf-8")
        comments = [line for line in text.splitlines() if line.strip().startswith("//")]
        assert len(comments) >= 2, f"{path.name} has {len(comments)} comment lines"


# -- docs server ----------------------------------------------------------


def test_docs_index_lists_the_cheatsheet():
    lines = index_lines()
    assert any("cheatsheet.md" in line for line in lines)


@pytest.fixture
def running_server():
    server = make_server(port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_docs_server_serves_the_directory(running_server: str):
    with urllib.request.urlopen(f"{running_server}/overview.md", timeout=5) as response:
        assert response.status == 200
    with urllib.request.urlopen(
        f"{running_server}/cheatsheet.md", timeout=5
    ) as response:
        assert "Polyglot cheat sheet" in response.read().decode("utf-8")


def test_docs_server_refuses_to_leave_the_directory(running_server: str):
    with pytest.raises(urllib.error.HTTPError) as caught:
        urllib.request.urlopen(f"{running_server}/../README.md", timeout=5)
    assert caught.value.code == 404
    with pytest.raises(urllib.error.HTTPError) as caught:
        urllib.request.urlopen(f"{running_server}/%2e%2e/README.md", timeout=5)
    assert caught.value.code == 404


def test_docs_command_lists_files_without_a_server():
    result = _run_cli("docs")
    assert result.returncode == 0
    assert "cheatsheet.md" in result.stdout
    assert "docs --serve" in result.stdout


# -- upgrade --------------------------------------------------------------


def test_current_version_comes_from_pyproject():
    assert current_version() == "0.5.0"


def test_offline_report_prints_the_command_but_claims_no_version():
    lines = report("0.4.0", None)
    text = "\n".join(lines)
    assert "unreachable" in text
    assert "pip install -U polyglot-lang" in text
    assert "never installs anything" in text


def test_report_names_the_exact_upgrade():
    text = "\n".join(report("0.4.0", "0.5.0"))
    assert "pip install -U polyglot-lang==0.5.0" in text
    assert install_command("polyglot-lang", None) == "pip install -U polyglot-lang"


def test_up_to_date_is_stated_not_installed():
    text = "\n".join(report("0.5.0", "0.5.0"))
    assert "up to date" in text


class _FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_latest_version_parses_the_index_payload():
    payload = json.dumps({"info": {"version": "0.5.0"}}).encode()

    def opener(url, timeout=None):
        assert "pypi.org" in url
        assert timeout == 1.0
        return _FakeResponse(payload)

    assert latest_version("polyglot-lang", timeout=1.0, opener=opener) == "0.5.0"


def test_latest_version_returns_none_when_the_network_fails():
    def opener(url, timeout=None):
        raise urllib.error.URLError("no route")

    assert latest_version("polyglot-lang", opener=opener) is None


def test_upgrade_command_reports_offline_and_exits_zero(monkeypatch):
    from api import upgrade

    monkeypatch.setattr(upgrade, "latest_version", lambda *a, **k: None)
    result = _run_cli("upgrade")
    assert result.returncode == 0
    assert "unknown" in result.stdout
    assert "pip install -U polyglot-lang" in result.stdout


def test_upgrade_offline_skips_the_index_request():
    result = _run_cli("upgrade", "--offline", "--json")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["latest"] is None
    assert "project" not in payload


# -- editor skeleton ------------------------------------------------------


def _json(name: str):
    return json.loads((EDITOR / name).read_text(encoding="utf-8"))


def test_editor_manifest_contributes_language_grammar_and_snippets():
    manifest = _json("package.json")
    language = manifest["contributes"]["languages"][0]
    assert language["id"] == "polyglot"
    assert ".poly" in language["extensions"]
    grammar = manifest["contributes"]["grammars"][0]
    assert grammar["scopeName"] == "source.polyglot"
    assert (EDITOR / grammar["path"].lstrip("./")).exists()
    snippet = manifest["contributes"]["snippets"][0]
    assert (EDITOR / snippet["path"].lstrip("./")).exists()
    assert "scripts" not in manifest


def test_editor_has_no_build_artefacts_in_the_tree():
    assert not (EDITOR / "node_modules").exists()
    assert not (EDITOR / "package-lock.json").exists()
    assert not list(EDITOR.rglob("*.vsix"))
    assert not list(EDITOR.rglob("*.pyc"))


def test_grammar_highlights_keywords_types_and_comments():
    grammar = _json("syntaxes/polyglot.tmLanguage.json")
    assert grammar["scopeName"] == "source.polyglot"
    assert set(grammar["fileTypes"]) == {"poly"}
    keywords = json.dumps(grammar["repository"]["keyword"])
    for word in ("fn", "let", "match", "impl"):
        assert word in keywords
    types = json.dumps(grammar["repository"]["type"])
    assert "String" in types and "i64" in types
    assert "comment.line.double-slash.polyglot" in json.dumps(
        grammar["repository"]["comment"]
    )


def test_language_configuration_sets_line_comments():
    configuration = _json("language-configuration.json")
    assert configuration["comments"]["lineComment"] == "//"
    assert ["{", "}"] in configuration["brackets"]


def test_snippet_prefixes_are_unique_and_well_formed():
    snippets = _json("snippets/polyglot.json")
    prefixes = [entry["prefix"] for entry in snippets.values()]
    assert len(prefixes) == len(set(prefixes))
    for name, entry in snippets.items():
        assert entry["body"], name
        assert entry["description"], name
    assert "main" in prefixes


def test_editor_readme_states_there_is_no_build_step():
    readme = (EDITOR / "README.md").read_text(encoding="utf-8")
    assert "No build step" in readme
    assert "polyglot lsp" in readme
