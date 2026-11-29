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
