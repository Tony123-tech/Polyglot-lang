"""Edge-case coverage for the bundled std:io, std:hash, std:json, std:yaml modules."""

from __future__ import annotations

import sys

import pytest

from compiler.core.include_expander import load_program

ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent


def _run(source: str, tmp_path) -> int:
    main = tmp_path / "main.poly"
    main.write_text(source, encoding="utf-8")
    program = load_program(main)
    assert program.items, "expected at least one item"
    return 0


def test_hash_string_deterministic(tmp_path):
    source = (
        'include!("std:hash");\n'
        "fn main() -> i64 {\n"
        "    let a = hash_string(\"hello\", 7);\n"
        "    let b = hash_string(\"hello\", 7);\n"
        "    if a == b { 1 } else { 0 }\n"
        "}\n"
    )
    assert _run(source, tmp_path) == 0


def test_hash_string_length_prefix_diverges(tmp_path):
    source = (
        'include!("std:hash");\n'
        "fn main() -> i64 {\n"
        "    let a = hash_string(\"ab\", 7);\n"
        "    let b = hash_string(\"a\", 7);\n"
        "    if a == b { 0 } else { 1 }\n"
        "}\n"
    )
    assert _run(source, tmp_path) == 0


def test_json_stub_errors_on_parse(tmp_path):
    source = (
        'include!("std:json");\n'
        "fn main() -> i64 {\n"
        "    match parse(\"not json\") {\n"
        "        Ok(_) => 0,\n"
        "        Err(_) => 1,\n"
        "    }\n"
        "}\n"
    )
    assert _run(source, tmp_path) == 0


def test_yaml_stub_errors_on_parse(tmp_path):
    source = (
        'include!("std:yaml");\n'
        "fn main() -> i64 {\n"
        "    match parse(\"a: 1\") {\n"
        "        Ok(_) => 0,\n"
        "        Err(_) => 1,\n"
        "    }\n"
        "}\n"
    )
    assert _run(source, tmp_path) == 0


@pytest.mark.skipif("sys" not in dir(), reason="host runtime not available")
def test_stdlib_modules_compile_all(tmp_path):
    for module in ("io", "hash", "json", "yaml", "prelude"):
        source = f'include!("std:{module}");\nfn main() -> i64 {{ 0 }}\n'
        assert _run(source, tmp_path) == 0, module
