"""Go-to-definition across `import` using the symbol table."""

from __future__ import annotations

from api.lsp import ServerState, handle_request


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _open(path):
    text = path.read_text(encoding="utf-8")
    state = ServerState()
    handle_request(
        state,
        "textDocument/didOpen",
        {"textDocument": {"uri": path.as_uri(), "text": text}},
    )
    return state, path.as_uri(), text


def test_qualified_call_jumps_into_the_imported_file(tmp_path):
    _write(tmp_path / "utils.poly", "pub fn triple(x: i64) -> i64 { x * 3 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\nfn main() -> i64 { utils::triple(2) }\n",
    )
    state, uri, text = _open(main)
    column = text.splitlines()[1].index("triple") + 2
    result = handle_request(
        state,
        "textDocument/definition",
        {"textDocument": {"uri": uri}, "position": {"line": 1, "character": column}},
    )
    assert result is not None
    assert result["uri"].endswith("utils.poly")
    assert result["range"]["start"] == {"line": 0, "character": 7}


def test_unqualified_unique_name_also_jumps(tmp_path):
    _write(tmp_path / "utils.poly", "pub fn triple(x: i64) -> i64 { x * 3 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\nfn main() -> i64 { triple(2) }\n",
    )
    state, uri, text = _open(main)
    column = text.splitlines()[1].index("triple") + 1
    result = handle_request(
        state,
        "textDocument/definition",
        {"textDocument": {"uri": uri}, "position": {"line": 1, "character": column}},
    )
    assert result is not None and result["uri"].endswith("utils.poly")
