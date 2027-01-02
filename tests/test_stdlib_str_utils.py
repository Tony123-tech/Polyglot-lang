"""std:str_utils string helpers: suffix trimming, match trimming, line splitting.

The string helpers lower to the zig lane; the wasm lane folds strings at compile
time and is xfailed under `wasm-1`.
"""

from __future__ import annotations

import shutil

import pytest

from backends import get_backend
from backends.python.translator import compile_rust
from compiler.core.include_expander import load_program


def _module_namespace(tmp_path, module: str):
    path = tmp_path / "probe.poly"
    path.write_text(
        f'include!("{module}");\nfn main() -> i64 {{ 0 }}\n',
        encoding="utf-8",
    )
    return compile_rust(load_program(path))


# ---------------------------------------------------------------------------
# Python facade checks
# ---------------------------------------------------------------------------


def test_remove_suffix_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["remove_suffix"]
    assert f("foobar", "bar") == "foo"
    assert f("foobar", "zzz") == "foobar"
    assert f("abc", "") == "abc"
    assert f("", "x") == ""


def test_trim_start_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["trim_start_matches"]
    assert f("ababx", "ab") == "x"
    assert f("xab", "ab") == "xab"
    assert f("abc", "") == "abc"


def test_trim_end_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["trim_end_matches"]
    assert f("xabab", "ab") == "x"
    assert f("abx", "ab") == "abx"
    assert f("abc", "") == "abc"


def test_split_lines_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["split_lines"]
    assert f("a\r\nb\nc\n") == ["a", "b", "c"]
    assert f("a\nb") == ["a", "b"]
    assert f("single") == ["single"]
    assert f("") == []
    assert f("\n") == [""]
    assert f("\n\n") == ["", ""]
    assert f("x\r\ny\r\nz") == ["x", "y", "z"]


def test_parse_i64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["parse_i64"]
    assert f("  -42 ") == -42
    assert f("  7  ") == 7
    assert f("12x") == 12
    assert f("-") == 0


def test_parse_i64_strict_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["parse_i64_strict"]
    assert f("42").unwrap() == 42
    assert f("-42").unwrap() == -42
    assert f("+7").unwrap() == 7
    assert f("12x").is_none()
    assert f(" 42").is_none()
    assert f("-").is_none()
    assert f("").is_none()


def test_parse_digits_i64_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["parse_digits_i64"]
    assert f("42").unwrap() == 42
    assert f("-7").is_none()
    assert f("12x").is_none()
    assert f("").is_none()


def test_char_slice_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["char_slice"]
    assert f("abc", 1, 3) == "bc"
    assert f("hello", 1, 4) == "ell"
    assert f("中文x", 0, 2) == "中文"
    assert f("abc", 0, 9) == "abc"
    assert f("abc", -2, 2) == "ab"


def test_is_alnum_text_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["is_alnum_text"]
    for value in ["a1", "Z9", "abc", "123", "a b", "a-b", "", "a1!"]:
        assert f(value) == value.isalnum()


def test_is_space_text_matches_model(tmp_path) -> None:
    ns = _module_namespace(tmp_path, "std:str_utils")
    f = ns["is_space_text"]
    for value in [" ", "\t\n", "a", "", "a b", "\r"]:
        assert f(value) == value.isspace()


# ---------------------------------------------------------------------------
# Lane probes
# ---------------------------------------------------------------------------

SUFFIX_PROBE = """\
include!("std:str_utils");

fn main() -> i64 {
    let a = remove_suffix("foobar", "bar");
    let b = remove_suffix("foobar", "zzz");
    if a == "foo" && b == "foobar" { 0 } else { 1 }
}
"""


@pytest.mark.parametrize("lane", ["python", "zig", "wasm"])
def test_remove_suffix_lane_probe(tmp_path, lane: str) -> None:
    if lane == "wasm":
        pytest.importorskip("wasmtime")
        pytest.xfail("wasm-1: vector/string evaluation at compile time")
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "suffix.poly"
    path.write_text(SUFFIX_PROBE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 0


TRIM_PROBE = """\
include!("std:str_utils");

fn main() -> i64 {
    let a = trim_start_matches("ababx", "ab");
    let b = trim_end_matches("xabab", "ab");
    if a == "x" && b == "x" { 0 } else { 1 }
}
"""


@pytest.mark.parametrize("lane", ["python", "zig", "wasm"])
def test_trim_matches_lane_probe(tmp_path, lane: str) -> None:
    if lane == "wasm":
        pytest.importorskip("wasmtime")
        pytest.xfail("wasm-1: vector/string evaluation at compile time")
    if lane == "zig" and shutil.which("zig") is None:
        pytest.skip("zig toolchain not installed")
    path = tmp_path / "trim.poly"
    path.write_text(TRIM_PROBE, encoding="utf-8")
    namespace = get_backend(lane, trusted=True).compile(load_program(path))
    assert namespace["main"]() == 0
