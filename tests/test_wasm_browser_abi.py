"""The WASM module from JavaScript's point of view.

Assembles the WAT with ``wasmtime.wat2wasm``, then runs the binary in Node's
``WebAssembly`` implementation with the documented ``env`` imports. This is the
contract a browser or Node host has to implement, so it is checked against a
real JS engine rather than a Python mock.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from backends.wasm.codegen import WasmCodegen
from compiler.core.lexer import lex
from compiler.core.parser import parse

wasmtime = pytest.importorskip("wasmtime")
NODE = shutil.which("node")

PROGRAM = """
fn echo(text: String) -> String { text + "!" }
fn main() -> i64 {
    println("hi");
    print(7);
    3
}
"""

JS = r"""
const fs = require("fs");
const bytes = fs.readFileSync(process.argv[2]);
const out = [];
let exportsRef = null;

function decode(ptr, len) {
    const bytesView = new Uint8Array(exportsRef.memory.buffer, ptr + 4, len);
    return new TextDecoder().decode(bytesView);
}

const imports = {
    env: {
        __poly_print_i64: (v) => out.push(String(v)),
        __poly_print_bool: (v) => out.push(v ? "true" : "false"),
        __poly_print_f64: (v) => out.push(Number.isInteger(v) ? String(v) : String(v)),
        __poly_print_str: (p, n) => out.push(decode(p, n)),
        __poly_print_newline: () => out.push("\n"),
    },
};

(async () => {
    const { instance } = await WebAssembly.instantiate(bytes, imports);
    exportsRef = instance.exports;
    const run = instance.exports.polyglot_run();

    const encoder = new TextEncoder();
    const text = encoder.encode("from js");
    const ptr = instance.exports.polyglot_alloc(text.length + 5);
    new DataView(instance.exports.memory.buffer).setUint32(ptr, text.length, true);
    new Uint8Array(instance.exports.memory.buffer, ptr + 4, text.length).set(text);
    const echoedPtr = instance.exports.echo(ptr);
    const echoedLen = new DataView(instance.exports.memory.buffer).getUint32(echoedPtr, true);
    const echoed = decode(echoedPtr, echoedLen);
    instance.exports.polyglot_free(ptr);
    instance.exports.polyglot_free(echoedPtr);

    console.log(JSON.stringify({ run: Number(run), out, echoed }));
})();
"""


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_module_runs_under_node_webassembly(tmp_path) -> None:
    wat = WasmCodegen().generate(parse(lex(PROGRAM)))
    binary = tmp_path / "module.wasm"
    binary.write_bytes(wasmtime.wat2wasm(wat))
    script = tmp_path / "harness.js"
    script.write_text(JS, encoding="utf-8")

    completed = subprocess.run(
        [NODE, str(script), str(binary)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["run"] == 3
    assert payload["out"] == ["hi", "\n", "7", "\n"]
    assert payload["echoed"] == "from js!"


def test_cli_writes_binary_module(tmp_path) -> None:
    from api.cli import main

    source = tmp_path / "hello.poly"
    source.write_text(PROGRAM, encoding="utf-8")
    exit_code = main(
        [
            "build",
            str(source),
            "--backend",
            "wasm",
            "--emit-wasm",
            "--out-dir",
            str(tmp_path),
        ]
    )
    assert exit_code == 0
    binary = tmp_path / "hello.wasm"
    assert binary.exists()
    assert binary.read_bytes()[:4] == b"\x00asm"
