"""Unquoted `import` resolution: local project first, then installed, then stdlib."""

from __future__ import annotations

import pytest

from compiler.core import include_expander
from compiler.core.include_expander import (
    ImportNotFoundError,
    expand_includes,
    load_program,
)
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_bare_import_resolves_from_the_project(tmp_path):
    _write(tmp_path / "utils.poly", "pub fn triple(x: i64) -> i64 { x * 3 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\nfn main() -> i64 { triple(2) }\n",
    )
    program = expand_includes(parse(lex(main.read_text())), main)
    names = [item.name for item in program.items if hasattr(item, "name")]
    assert "utils__triple" in names


def test_explicit_poly_file_import(tmp_path):
    _write(tmp_path / "utils.poly", "pub fn triple(x: i64) -> i64 { x * 3 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils.poly;\nfn main() -> i64 { triple(4) }\n",
    )
    program = load_program(main)
    assert any(getattr(item, "name", "") == "utils__triple" for item in program.items)


def test_local_module_shadows_an_installed_one(tmp_path, monkeypatch):
    installed = tmp_path / "installed"
    _write(installed / "utils.poly", "pub fn triple(x: i64) -> i64 { x * 3 }\n")
    monkeypatch.setattr(include_expander, "INSTALLED_LIB_DIR", installed)
    local = _write(tmp_path / "utils.poly", "pub fn triple(x: i64) -> i64 { x * 4 }\n")
    _write(
        tmp_path / "main.poly",
        "import utils;\nfn main() -> i64 { triple(2) }\n",
    )
    with pytest.warns(UserWarning, match="shadows"):
        resolved = include_expander.resolve_import("utils", False, tmp_path)
    assert resolved == local


def test_missing_import_suggests_the_nearest_module(tmp_path):
    _write(tmp_path / "utils.poly", "pub fn triple(x: i64) -> i64 { x * 3 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utlis;\nfn main() -> i64 { 0 }\n",
    )
    with pytest.raises(ImportNotFoundError) as error:
        expand_includes(parse(lex(main.read_text())), main)
    assert "did you mean `utils`" in error.value.format()


def test_import_chain_is_expanded_transitively(tmp_path):
    _write(tmp_path / "base.poly", "pub fn one() -> i64 { 1 }\n")
    _write(
        tmp_path / "utils.poly",
        "import base;\nfn triple(x: i64) -> i64 { x * 3 + one() }\n",
    )
    main = _write(tmp_path / "main.poly", "import utils;\nfn main() -> i64 { 0 }\n")
    program = load_program(main)
    names = {getattr(item, "name", "") for item in program.items}
    assert {"base__one", "utils__triple"} <= names


def test_dotted_module_paths_are_rejected_until_scopes_exist():
    from compiler.core.parser import ParseError

    with pytest.raises(ParseError):
        parse(lex("import lib.utils;\nfn main() -> i64 { 0 }\n"))


def test_import_without_a_semicolon_is_a_parse_error():
    from compiler.core.parser import ParseError

    with pytest.raises(ParseError):
        parse(lex("import utils\nfn main() -> i64 { 0 }\n"))
