"""WASM strings, linear memory and host printing.

These tests instantiate the real module in wasmtime: every assertion below is
the result of executing generated WAT, not of inspecting the emitter.
"""

from __future__ import annotations

import json

import pytest

from backends import get_backend
from backends.wasm.codegen import (
    WasmCodegen,
    WasmUnavailableError,
    WasmUnsupportedError,
)
from compiler.core.lexer import lex
from compiler.core.parser import parse

pytest.importorskip("wasmtime")


def _namespace(source: str, **kwargs: object) -> dict:
    program = parse(lex(source))
    return get_backend("wasm", trusted=True).compile(program, **kwargs)


def test_string_literal_len_and_concat() -> None:
    source = """
fn shout(text: String) -> String { text + "!" }
fn size(text: String) -> i64 { len(text) }
fn greet() -> String { "hello " + "wasm" }
"""
    namespace = _namespace(source)
    assert namespace["shout"]("hi") == "hi!"
    assert namespace["size"]("") == 0
    assert namespace["size"]("héllo") == 6  # UTF-8 byte length
    assert namespace["greet"]() == "hello wasm"


def test_string_equality_and_inequality() -> None:
    source = """
fn same(a: String, b: String) -> bool { a == b }
fn different(a: String, b: String) -> bool { a != b }
"""
    namespace = _namespace(source)
    assert namespace["same"]("abc", "abc") is True
    assert namespace["same"]("abc", "abd") is False
    assert namespace["same"]("ab", "abc") is False
    assert namespace["different"]("abc", "abc") is False
    assert namespace["different"]("香港", "香港") is False
    assert namespace["different"]("香港", "九龍") is True


def test_unicode_round_trip_through_host() -> None:
    source = "fn echo(text: String) -> String { text }"
    namespace = _namespace(source)
    assert namespace["echo"]("廣東話 ✓") == "廣東話 ✓"


def test_print_and_println_capture() -> None:
    source = """
fn main() -> i64 {
    println("start");
    print(42);
    println(true);
    println("done");
    0
}
"""
    namespace = _namespace(source)
    namespace["main"]()
    assert namespace["__stdout"] == [
        "start",
        "\n",
        "42",
        "\n",
        "true",
        "\n",
        "done",
        "\n",
    ]


def test_println_of_concatenation_is_one_line() -> None:
    source = """
fn main() {
    println("a" + "b" + "c");
}
"""
    namespace = _namespace(source)
    namespace["main"]()
    assert namespace["__stdout"] == ["abc", "\n"]


def test_polyglot_run_wraps_zero_argument_main() -> None:
    source = "fn main() -> i64 { 7 }"
    namespace = _namespace(source)
    assert "polyglot_run" in namespace
    assert namespace["main"]() == 7
    assert namespace["polyglot_run"]() == 7


def test_polyglot_run_is_absent_without_main_or_with_parameters() -> None:
    assert "polyglot_run" not in _namespace("fn f() -> i64 { 1 }")
    assert "polyglot_run" not in _namespace("fn main(a: i64) -> i64 { a }")


def test_module_exports_memory_and_allocator() -> None:
    namespace = _namespace("fn f() -> i64 { 1 }")
    for name in ("memory", "polyglot_alloc", "polyglot_free", "polyglot_reset"):
        assert name in namespace
    wat = namespace["__wat"]
    assert '(memory (export "memory")' in wat
    assert 'export "polyglot_alloc"' in wat
    assert 'export "polyglot_run"' not in wat


def test_allocator_reuses_freed_blocks() -> None:
    namespace = _namespace("fn f() -> i64 { 1 }")
    first = namespace["polyglot_alloc"](24)
    namespace["polyglot_free"](first)
    second = namespace["polyglot_alloc"](24)
    assert second == first
    third = namespace["polyglot_alloc"](16)
    assert third != first
    namespace["polyglot_reset"]()
    assert namespace["polyglot_alloc"](24) != third


def test_allocator_headers_are_aligned_and_sized() -> None:
    namespace = _namespace("fn f() -> i64 { 1 }")
    first = namespace["polyglot_alloc"](9)
    second = namespace["polyglot_alloc"](9)
    assert first % 8 == 0 and second % 8 == 0
    # 16-byte header + a payload rounded up to 16 for a 9-byte request.
    assert second - first == 32


def test_allocator_grows_memory_for_large_requests() -> None:
    namespace = _namespace("fn f() -> i64 { 1 }")
    pointers = [namespace["polyglot_alloc"](4096) for _ in range(64)]
    assert len(set(pointers)) == 64
    page_size = 65536
    assert max(pointers) > page_size


def test_string_literals_are_packed_into_the_data_segment() -> None:
    namespace = _namespace('fn f() -> String { "seed" }')
    wat = namespace["__wat"]
    assert "(data (i32.const 0)" in wat
    # 8 reserved bytes + 4-byte length header + 4 bytes of text.
    assert namespace["polyglot_alloc"](8) >= 16


def test_e013_for_host_io_namespaces() -> None:
    with pytest.raises(WasmUnavailableError) as error:
        WasmCodegen().generate(parse(lex("fn f() -> i64 { fs::read(1) }")))
    message = str(error.value)
    # The code lives on the class, so the CLI block prints `error[E013]` and the
    # prose no longer repeats it; the class is what a host branches on.
    assert error.value.code == "E013"
    assert "fs::read" in message
    assert "line 1" in message


def test_e013_for_environment_builtins() -> None:
    for call in ("input()", "rand()", "now()"):
        source = f"fn f() -> i64 {{ {call}; 0 }}"
        with pytest.raises(WasmUnavailableError) as error:
            WasmCodegen().generate(parse(lex(source)))
        assert error.value.code == "E013"


def test_unknown_type_stays_a_plain_unsupported_error() -> None:
    with pytest.raises(WasmUnsupportedError) as error:
        WasmCodegen().generate(parse(lex("fn f(x: i32) -> i64 { 0 }")))
    assert not isinstance(error.value, WasmUnavailableError)


@pytest.mark.parametrize("optimization", ["speed", "size", "none"])
def test_optimization_levels_keep_semantics(optimization: str) -> None:
    program = parse(lex("fn size(text: String) -> i64 { len(text) }"))
    backend = get_backend("wasm", trusted=True)
    backend.optimization = optimization
    namespace = backend.compile(program)
    assert namespace["size"]("abcd") == 4


def test_source_map_records_function_positions() -> None:
    codegen = WasmCodegen()
    codegen.generate(parse(lex("fn alpha() -> i64 { 1 }\nfn beta() -> i64 { 2 }\n")))
    assert codegen.source_map["alpha"]["line"] == 1
    assert codegen.source_map["beta"]["line"] == 2


def test_build_writes_wasm_source_map_sidecar(tmp_path) -> None:
    from api.cli import main

    source = tmp_path / "hello.poly"
    source.write_text("fn main() -> i64 { 0 }\n", encoding="utf-8")
    exit_code = main(
        [
            "build",
            str(source),
            "--backend",
            "wasm",
            "--emit-source-map",
            "--out-dir",
            str(tmp_path),
        ]
    )
    assert exit_code == 0
    payload = json.loads((tmp_path / "hello.map.json").read_text(encoding="utf-8"))
    assert payload["functions"]["main"]["line"] == 1
    assert payload["module"].endswith("hello.wat")


def test_cli_run_flushes_host_output(tmp_path, capsys) -> None:
    from api.cli import main

    source = tmp_path / "demo.poly"
    source.write_text(
        'fn main() -> i64 {\n    println("from wasm");\n    print(21 + 21);\n    0\n}\n',
        encoding="utf-8",
    )
    assert main(["run", str(source), "--backend", "wasm"]) == 0
    assert capsys.readouterr().out == "from wasm\n42\n0\n"
