"""Field-level `pub` across imports (E011)."""

from __future__ import annotations

import pytest

from compiler.analysis.visibility import VisibilityError
from compiler.core.include_expander import load_program


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_private_field_literal_across_modules_is_rejected(tmp_path):
    _write(tmp_path / "utils.poly", "pub struct Hidden { pub x: i64, y: i64 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\nfn main() -> i64 { let h = utils::Hidden { x: 1, y: 2 }; h.x }\n",
    )
    with pytest.raises(VisibilityError) as error:
        load_program(main)
    assert "Hidden.y" in str(error.value)


def test_all_pub_fields_are_allowed(tmp_path):
    _write(tmp_path / "utils.poly", "pub struct Pair { pub x: i64, pub y: i64 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\nfn main() -> i64 { let p = utils::Pair { x: 1, y: 2 }; p.x }\n",
    )
    assert load_program(main).items


def test_private_field_in_a_pattern_is_rejected(tmp_path):
    _write(tmp_path / "utils.poly", "pub struct Pair { pub x: i64, y: i64 }\n")
    main = _write(
        tmp_path / "main.poly",
        "import utils;\n"
        "fn main() -> i64 { let p = utils::Pair { x: 1, y: 2 }; "
        "match p { utils::Pair { x, y } => x } }\n",
    )
    with pytest.raises(VisibilityError):
        load_program(main)


def test_same_module_construction_is_allowed(tmp_path):
    main = _write(
        tmp_path / "main.poly",
        "struct Secret { x: i64 }\nfn main() -> i64 { let s = Secret { x: 1 }; s.x }\n",
    )
    assert load_program(main).items
