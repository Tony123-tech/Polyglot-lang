"""`pub` visibility across imports (E011)."""

from __future__ import annotations

import pytest

from compiler.analysis.visibility import VisibilityError, check_visibility
from compiler.core.include_expander import load_program
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _module(tmp_path, name, text, main_text):
    _write(tmp_path / f"{name}.poly", text)
    return _write(tmp_path / "main.poly", main_text)


def test_pub_function_crosses_the_import_boundary(tmp_path):
    main = _module(
        tmp_path,
        "utils",
        "pub fn add(x: i64) -> i64 { x + 1 }\n",
        "import utils;\nfn main() -> i64 { add(1) }\n",
    )
    program = load_program(main)
    assert any(getattr(item, "name", "") == "utils__add" for item in program.items)


def test_private_function_is_rejected_from_another_module(tmp_path):
    main = _module(
        tmp_path,
        "utils",
        "fn secret(x: i64) -> i64 { x + 1 }\n",
        "import utils;\nfn main() -> i64 { secret(1) }\n",
    )
    with pytest.raises(VisibilityError) as error:
        load_program(main)
    assert "`secret` is private" in error.value.format()
    assert error.value.code == "E011"


def test_private_helper_called_inside_its_own_module_is_allowed(tmp_path):
    main = _module(
        tmp_path,
        "utils",
        "fn secret(x: i64) -> i64 { x + 1 }\npub fn add(x: i64) -> i64 { secret(x) }\n",
        "import utils;\nfn main() -> i64 { add(1) }\n",
    )
    program = load_program(main)
    assert {"utils__secret", "utils__add", "main"} <= {
        getattr(item, "name", "") for item in program.items
    }


def test_local_binding_with_the_same_name_does_not_trigger(tmp_path):
    main = _module(
        tmp_path,
        "utils",
        "fn value() -> i64 { 1 }\n",
        "import utils;\nfn main() -> i64 { let value: i64 = 2; value }\n",
    )
    program = load_program(main)
    assert len(program.items) == 2


def test_private_struct_type_is_rejected(tmp_path):
    main = _module(
        tmp_path,
        "utils",
        "struct Hidden { x: i64 }\npub fn make() -> i64 { 1 }\n",
        "import utils;\nfn main() -> Hidden { Hidden { x: 1 } }\n",
    )
    with pytest.raises(VisibilityError):
        load_program(main)


def test_single_file_program_is_never_checked():
    program = parse(lex("fn helper() -> i64 { 1 }\nfn main() -> i64 { helper() }\n"))
    check_visibility(program.items, {id(item): "<program>" for item in program.items})


def test_stdlib_exports_are_pub(tmp_path):
    main = _write(
        tmp_path / "main.poly",
        "import math;\nfn main() -> i64 { abs_i64(-3) }\n",
    )
    program = load_program(main)
    assert any(
        getattr(item, "name", "") in {"abs_i64", "math__abs_i64"}
        for item in program.items
    )
