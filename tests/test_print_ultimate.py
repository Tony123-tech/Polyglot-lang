"""Ultimate print surface: expression holes, Display/Debug, fallible writes."""

from __future__ import annotations

from pathlib import Path

from tests.test_print_builtins import _run


def test_expression_holes_all_four_lanes(tmp_path: Path) -> None:
    source = """fn main() -> i64 {
    let a = 2;
    let b = 3;
    print("sum = {a + b}");
    print("nested = {(a + b) * 2}");
    print("plain = {a}", end = "!");
    0
}
"""
    expected = "sum = 5\nnested = 10\nplain = 2!0\n"
    for backend in ("python", "native", "c99", "wasm"):
        completed = _run(tmp_path, backend, source)
        assert completed.returncode == 0, (backend, completed.stderr)
        assert completed.stdout == expected, (backend, completed.stdout)


def test_display_trait_feeds_print(tmp_path: Path) -> None:
    source = """struct P { x: i64 }

impl Display for P {
    fn to_display(&self) -> String {
        return "P!";
    }
}

fn main() -> i64 {
    print(P { x: 1 });
    0
}
"""
    for backend in ("python", "native"):
        completed = _run(tmp_path, backend, source)
        assert completed.returncode == 0, (backend, completed.stderr)
        assert completed.stdout == "P!\n0\n", (backend, completed.stdout)


def test_debug_trait_feeds_print_debug(tmp_path: Path) -> None:
    source = """struct P { x: i64 }

impl Debug for P {
    fn to_debug(&self) -> String {
        return "P-debug";
    }
}

fn main() -> i64 {
    print_debug(P { x: 1 });
    0
}
"""
    for backend in ("python", "native"):
        completed = _run(tmp_path, backend, source)
        assert completed.returncode == 0, (backend, completed.stderr)
        assert completed.stdout == "P-debug\n0\n", (backend, completed.stdout)


def test_try_print_propagates_with_question_mark(tmp_path: Path) -> None:
    source = """fn f() -> Result<i64, IOError> {
    try_print("a {1 + 2}")?;
    Ok(7)
}

fn main() -> i64 {
    match f() {
        Ok(v) => println!("{}", v),
        Err(e) => println!("err {}", e),
    }
    0
}
"""
    expected = "a 3\n7\n0\n"
    for backend in ("python", "native"):
        completed = _run(tmp_path, backend, source)
        assert completed.returncode == 0, (backend, completed.stderr)
        assert completed.stdout == expected, (backend, completed.stdout)


def test_try_print_is_explicitly_unavailable_on_c99_and_wasm(tmp_path: Path) -> None:
    source = """fn main() -> i64 {
    try_print("x");
    0
}
"""
    for backend in ("c99", "wasm"):
        completed = _run(tmp_path, backend, source)
        assert completed.returncode != 0
        assert "try_print" in completed.stderr, (backend, completed.stderr)


def test_wasm_print_debug_quotes_strings(tmp_path: Path) -> None:
    source = """fn main() -> i64 {
    print_debug("hi");
    0
}
"""
    completed = _run(tmp_path, "wasm", source)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == '"hi"\n0\n', completed.stdout


def test_print_diagnostics_name_the_allowed_keywords(tmp_path: Path) -> None:
    source = """fn main() {
    print(1, colour = "x");
}
"""
    completed = _run(tmp_path, "python", source)
    assert completed.returncode != 0
    assert "only `sep` and `end` are available" in completed.stderr


def test_print_diagnostics_require_literal_separators(tmp_path: Path) -> None:
    source = """fn main() {
    let s = "x";
    print(1, sep = s);
}
"""
    completed = _run(tmp_path, "python", source)
    assert completed.returncode != 0
    assert "must be a string literal" in completed.stderr
