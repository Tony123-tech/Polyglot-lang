# Internals

## Pipeline

1. Parse source into AST.
2. Expand includes and macros.
3. Type check and borrow check.
4. Lower to IR.
5. Backend code generation.
6. Link and run.

## Key modules

- `compiler/` front-end and type system.
- `backends/` code generators.
- `stdlib/` standard library.
- `api/` CLI and tooling.
- `runtime/` host-side bridges.

## Diagnostics

- Error codes `E001`–`E019`.
- SARIF output for CI.
EOF