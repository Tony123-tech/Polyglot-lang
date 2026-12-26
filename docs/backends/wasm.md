# WASM backend

Emits `.wat` (`.wasm` with `--emit-wasm`) and runs it through wasmtime. Tier 2
compute island: no host I/O, clock or randomness. Unsupported host access is
reported as E013.

- Support matrix: [support.json](../../backends/wasm/support.json)
- Known issues: [known-issues.md](../../backends/wasm/known-issues.md)
