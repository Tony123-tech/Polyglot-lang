"""Per-module name spaces for `import` (E012, qualified calls)."""

from __future__ import annotations

import pytest

from compiler.analysis.namespacing import NamespaceError
from compiler.analysis.visibility import VisibilityError
from compiler.core.include_expander import load_program


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _names(program):
    return {getattr(item, "name", "") for item in program.items}


def test_two_modules_may_declare_the_same_function(tmp_path):
    _write(tmp_path / "utils.poly", "pub fn parse(x: i64) -> i64 { x + 1 }\n")
    _write(tmp_path / "helpers.poly", "pub fn parse(x: i64) -> i64 { x * 2 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\nimport helpers;\n"
        "fn main() -> i64 { helpers::parse(2) + utils::parse(2) }\n",
    )
    program = load_program(main)
    assert {"utils__parse", "helpers__parse", "main"} <= _names(program)


def test_unqualified_reference_to_two_exports_is_ambiguous(tmp_path):
    _write(tmp_path / "utils.poly", "pub fn parse(x: i64) -> i64 { x + 1 }\n")
    _write(tmp_path / "helpers.poly", "pub fn parse(x: i64) -> i64 { x * 2 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\nimport helpers;\nfn main() -> i64 { parse(2) }\n",
    )
    with pytest.raises(NamespaceError) as error:
        load_program(main)
    assert "E012" in str(error.value)
    assert "utils::parse" in str(error.value)


def test_unique_export_resolves_without_qualifying(tmp_path):
    _write(tmp_path / "utils.poly", "pub fn triple(x: i64) -> i64 { x * 3 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\nfn main() -> i64 { triple(2) }\n",
    )
    assert "utils__triple" in _names(load_program(main))


def test_qualified_private_call_is_rejected(tmp_path):
    _write(tmp_path / "utils.poly", "fn secret() -> i64 { 1 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\nfn main() -> i64 { utils::secret() }\n",
    )
    with pytest.raises(VisibilityError):
        load_program(main)


def test_program_without_imports_is_left_alone(tmp_path):
    main = _write(tmp_path / "main.poly", "fn main() -> i64 { 0 }\n")
    assert _names(load_program(main)) == {"main"}


def test_symbol_table_maps_back_to_the_authored_name(tmp_path):
    _write(tmp_path / "utils.poly", "pub fn parse(x: i64) -> i64 { x + 1 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\nfn main() -> i64 { parse(2) }\n",
    )
    program = load_program(main)
    assert program.symbols == {"utils__parse": "utils::parse"}


def test_symbols_command_prints_the_table(tmp_path, capsys):
    from api.cli import main

    _write(tmp_path / "utils.poly", "pub fn parse(x: i64) -> i64 { x + 1 }\n")
    entry = _write(
        tmp_path / "main.poly",
        "import utils;\nfn main() -> i64 { parse(2) }\n",
    )
    assert main(["symbols", str(entry)]) == 0
    assert "utils__parse -> utils::parse" in capsys.readouterr().out


def test_demangle_rewrites_only_whole_identifiers():
    from compiler.analysis.symbols import demangle

    text = "in utils__parse; utils__parser is different"
    assert demangle(text, {"utils__parse": "utils::parse"}) == (
        "in utils::parse; utils__parser is different"
    )


def test_stdlib_modules_use_their_own_name_space(tmp_path):
    main = _write(
        tmp_path / "main.poly",
        "import math;\nfn main() -> i64 { math::abs_i64(-3) }\n",
    )
    program = load_program(main)
    assert program.symbols.get("math__abs_i64") == "math::abs_i64"


def test_use_alias_binds_a_local_name_to_the_mangled_symbol(tmp_path):
    _write(tmp_path / "utils.poly", "pub fn parse(x: i64) -> i64 { x + 1 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\nuse utils::parse as p;\nfn main() -> i64 { p(2) }\n",
    )
    program = load_program(main)
    from backends.registry import get_backend

    assert get_backend("python", trusted=True).compile(program)["main"]() == 3


def test_use_without_alias_binds_the_leaf_name(tmp_path):
    _write(tmp_path / "utils.poly", "pub fn parse(x: i64) -> i64 { x + 2 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\nuse utils::parse;\nfn main() -> i64 { parse(2) }\n",
    )
    program = load_program(main)
    from backends.registry import get_backend

    assert get_backend("python", trusted=True).compile(program)["main"]() == 4


def test_use_alias_to_a_private_function_stays_unbound(tmp_path):
    _write(tmp_path / "utils.poly", "fn hidden(x: i64) -> i64 { x }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\nuse utils::hidden as h;\nfn main() -> i64 { 0 }\n",
    )
    program = load_program(main)
    names = _names(program)
    assert "utils__hidden" in names
    assert "h" not in names


def test_external_mod_declaration_loads_the_sibling_file(tmp_path):
    _write(tmp_path / "foo.poly", "pub fn helper() -> i64 { 7 }\n")
    main = _write(
        tmp_path / "main.poly", "mod foo;\nfn main() -> i64 { foo::helper() }\n"
    )
    program = load_program(main)
    assert {"foo__helper", "main"} & _names(program)
    from backends.registry import get_backend

    assert get_backend("python", trusted=True).compile(program)["main"]() == 7


def test_external_mod_declaration_can_load_index_file(tmp_path):
    _write(tmp_path / "shapes" / "index.poly", "pub fn unit() -> i64 { 1 }\n")
    main = _write(
        tmp_path / "main.poly", "mod shapes;\nfn main() -> i64 { shapes::unit() }\n"
    )
    program = load_program(main)
    from backends.registry import get_backend

    assert get_backend("python", trusted=True).compile(program)["main"]() == 1


def test_missing_external_mod_is_an_include_error(tmp_path):
    from compiler.core.include_expander import IncludeNotFoundError

    main = _write(tmp_path / "main.poly", "mod nowhere;\nfn main() -> i64 { 0 }\n")
    with pytest.raises(IncludeNotFoundError):
        load_program(main)
